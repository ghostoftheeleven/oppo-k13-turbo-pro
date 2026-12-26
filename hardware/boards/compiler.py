# SPDX-License-Identifier: GPL-2.0-only
"""Offline compilation only. There is deliberately no reference-image argument."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
from collections import Counter
from pathlib import Path

import board_profile as p
import overlay
from fdt import Tree, require


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def command(args, log):
    with log.open("ab") as out:
        try:
            subprocess.run(args, check=True, stdout=out, stderr=out, timeout=180)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"Ошибка {Path(args[0]).name}, подробности в {log}") from error


def patched_power(text):
    """Insert declarations next to their use in a temporary translation unit."""
    for prop, profile in (
        ("oplus,sub_btb_curr_limit", "GAUGE"),
        ("oplus,quick_mode_gain_support", "SOH"),
        ("oplus,plc_strategy-data = <&buck_simple_strategy>", "PLC"),
    ):
        require(text.count(prop) == 1, "changed charger anchor " + prop)
        pos = text.rfind("\n", 0, text.index(prop)) + 1
        macro = f"PLE110_{profile}_PROFILE"
        text = (
            text[:pos]
            + f'#define {macro}\n#include "knighth-charge.dtsi"\n#undef {macro}\n'
            + text[pos:]
        )
    return text


def root_order(tech):
    return [
        src
        for src in p.COMPONENTS
        if (0, 0) in overlay.tuple_set(tech[src].nums("/", "qcom,board-id"), 2)
    ]


class Compiler:
    def __init__(self, roots, tools, out, clang):
        self.roots = roots
        self.tools = tools
        self.out = out
        self.clang = clang
        self.deps = {}
        self.logs = {}
        out.mkdir(parents=True, exist_ok=True)
        self.vfs = out / "profile.json"
        staged = out / "profile-power.dtsi"
        modules = roots["modules"]
        charger = modules / p.POWER
        staged.write_text(patched_power(charger.read_text()), encoding="utf-8")
        substitutions = [(charger, staged)] + [
            (modules / x, roots["companion"] / x) for x in p.PANEL_FILES
        ]
        self.vfs.write_text(
            json.dumps(
                {
                    "version": 0,
                    "use-external-names": False,
                    "roots": [
                        {"type": "file", "name": str(src), "external-contents": str(patch)}
                        for src, patch in substitutions
                    ],
                }
            ),
            encoding="utf-8",
        )

    def _deps(self, dep, entry, alias, patched):
        names = shlex.split(dep.read_text().replace("\\\n", " "))
        require(names[0] == "target:", "unexpected Clang dependency output")
        files = set()
        for value in names[1:]:
            path = Path(value).resolve()
            if alias and path == alias:
                continue
            for repo, root in self.roots.items():
                if path.is_relative_to(root):
                    rel = path.relative_to(root)
                    if patched and repo == "modules" and rel in p.PANEL_FILES:
                        repo = "companion"
                    files.add(repo + "/" + rel.as_posix())
                    break
            else:
                raise ValueError("include outside source roots: " + path.name)
        self.deps[entry] = sorted(files)
        return files

    def compile(self, src, patched=True):
        target = src.with_suffix(".dtb" if src in p.ROOTS else ".dtbo").name
        if not patched:
            target = "original-" + target
        obj = self.out / target
        pp = self.out / (target + ".pp")
        dep = self.out / (target + ".d")
        log = self.out / (target + ".log")
        v = self.roots["oppo"]
        m = self.roots["modules"]
        dt = m / p.DT
        qcom = m / p.QCOM
        includes = [
            v / "include",
            v / "scripts/dtc/include-prefixes",
            dt,
            dt / "qcom",
            qcom / "audio-kernel/include",
            qcom / "camera-kernel",
            qcom / "synx-kernel",
            self.roots["local"] / "patches",
        ]
        alias = None
        if src in p.ROOTS and patched:
            alias = self.out / (target + ".wrapper")
            alias.write_text(
                f'#include "{src.name}"\n#include "tuna-pmxr2230.dtsi"\n', encoding="utf-8"
            )
        command(
            [
                self.clang,
                "-E",
                "-x",
                "assembler-with-cpp",
                "-nostdinc",
                "-undef",
                "-D__DTS__",
                "-MD",
                "-MT",
                "target",
                "-MF",
                dep,
                *(["-ivfsoverlay", self.vfs] if patched else []),
                *(arg for path in includes for arg in ("-I", path)),
                alias or m / src,
                "-o",
                pp,
            ],
            log,
        )
        deps = self._deps(dep, target, alias, patched)
        require("modules/" + str(src) in deps, "translation unit missing from dependency file")
        command([self.tools / "dtc", "-@", "-I", "dts", "-O", "dtb", "-o", obj, pp], log)
        warnings = Counter(re.findall(r"Warning \(([^)]+)\)", log.read_text()))
        self.logs[target] = {
            "warnings": sum(warnings.values()),
            "classes": dict(sorted(warnings.items())),
        }
        return obj

    def combine(self, items, out):
        """Validate independent namespaces before invoking the pinned append-order tool."""
        parts = [Tree.read(f) for f in items]
        independent = Tree(overlay.build(parts))
        log = self.out / (out.name + ".merge.log")
        command([self.tools / "combine", "-i", *items, "-o", out], log)
        for prop in ("qcom,msm-id", "oplus,hw-id"):
            command(
                [
                    self.tools / "fdtput",
                    "-t",
                    "i",
                    out,
                    "/",
                    prop,
                    *map(str, overlay.SELECTORS[prop]),
                ],
                log,
            )
        packed = Tree.read(out)
        require(
            packed.nodes == independent.nodes, "overlay packing changed a node, property or fixup"
        )
        require(
            packed.reservations == independent.reservations
            and packed.boot_cpu == independent.boot_cpu,
            "packed overlay metadata mismatch",
        )
        return overlay.validate(packed)

    def compile_all(self, export, baseline=False):
        export.mkdir(parents=True, exist_ok=True)
        obj = {src: self.compile(src) for src in p.ROOTS + p.COMPONENTS + p.BOARD_PARTS}
        tech = {src: Tree.read(obj[src]) for src in p.COMPONENTS}
        require(root_order(tech) == p.COMPONENTS, "component loses wildcard board-id")
        builds = {}
        for soc, model in p.BASES.items():
            source = p.DT / "qcom" / (model + ".dts")
            base = Tree.read(obj[source])
            require(
                base.selectors() == {"qcom,msm-id": [soc, p.REVISION], "qcom,board-id": [0, 0]},
                "unexpected base selectors",
            )
            addons = [
                part
                for part in p.COMPONENTS
                if (soc, p.REVISION) in overlay.tuple_set(tech[part].nums("/", "qcom,msm-id"), 2)
            ]
            paths = [obj[part] for part in addons]
            name = model + ".dtb"
            builds[name] = [x.name for x in paths]
            command(
                [self.tools / "append", "-i", obj[source], "-o", export / name, *paths],
                self.out / (name + ".merge.log"),
            )
            if baseline:
                stock = self.compile(source, False)
                command(
                    [
                        self.tools / "append",
                        "-i",
                        stock,
                        "-o",
                        self.out / ("original-merged-" + name),
                        *paths,
                    ],
                    self.out / (name + ".merge.log"),
                )
        items = [obj[src] for src in p.BOARD_PARTS]
        builds[p.BOARD_FILE] = [x.name for x in items]
        refs = self.combine(items, export / p.BOARD_FILE)
        if baseline:
            raw = [
                self.compile(src, False)
                if src in (p.BOARD_PARTS[0], p.BOARD_PARTS[4])
                else obj[src]
                for src in p.BOARD_PARTS
            ]
            self.combine(raw, self.out / "original-profile.dtbo")
        for filename, expected in p.EXPECTED.items():
            require(
                digest((export / filename).read_bytes()) == expected,
                "C.58 hash mismatch: " + filename,
            )
        return {"recipe": builds, "linkage": refs, "dtc": self.logs}
