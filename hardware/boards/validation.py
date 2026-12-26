# SPDX-License-Identifier: GPL-2.0-only
"""Check generated files, run Android's two overlay engines and compare results."""

from __future__ import annotations

import ctypes
import json
from collections import Counter

import audit
import board_profile as p
import overlay
import panels
from compiler import command, digest
from fdt import MAX_FDT, MAX_TABLE, Tree, entries, read_limited, require


def apply_android(run):
    """Only execute the tools just built from the isolated pinned source subset."""
    tools = run / "tools"
    files = run / "out"
    base = run / "obj"
    check = run / "check"
    check.mkdir()
    log = check / "verify.log"
    for model in p.BASES.values():
        print("AOSP libfdt и libufdt ·", model, flush=True)
        dtb = model + ".dtb"
        command(
            [
                tools / "fdtoverlay",
                "-i",
                files / dtb,
                "-o",
                check / (model + "-aosp.dtb"),
                files / p.BOARD_FILE,
            ],
            log,
        )
        command(
            [tools / "ufdt", files / dtb, files / p.BOARD_FILE, check / (model + "-ufdt.dtb")], log
        )
        command(
            [
                tools / "ufdt",
                base / ("original-merged-" + dtb),
                base / "original-profile.dtbo",
                check / (model + "-plain.dtb"),
            ],
            log,
        )
    full = ctypes.CDLL(str(tools / "aosp-dtc.so")).fdt_check_full
    full.argtypes = (ctypes.c_void_p, ctypes.c_size_t)
    full.restype = ctypes.c_int
    for folder, manifest in ((files, p.EXPECTED), (check, p.MERGED), (check, p.BASELINE)):
        for filename in manifest:
            data = read_limited(folder / filename, MAX_FDT)
            require(full(data, len(data)) == 0, "libfdt check_full failed on " + filename)


def checked_bytes(path, expected):
    require(not path.is_symlink(), "unexpected output symlink")
    data = read_limited(path, MAX_FDT)
    require(digest(data) == expected, "SHA-256 does not match: " + path.name)
    return data


def differences(old, new):
    """Property names only. Do not expose vendor command bytes in a report."""
    require(old.nodes.keys() == new.nodes.keys(), "unexpected node addition or removal")
    groups = Counter()
    changes = []
    for path in sorted(new.nodes):
        a, b = old.nodes[path], new.nodes[path]
        for key in sorted(a.keys() | b.keys()):
            if a.get(key) == b.get(key):
                continue
            if "AA610_P_3" in path:
                group = "AA610_P3"
            elif key == "oplus,dsi-pll-ssc-disalbed":  # DTS ABI spelling
                group = "DSI_PHY"
            elif key == "qcom,ires-ua":
                group = "PMXR2230"
            elif path in {
                "/soc/oplus,mms_gauge",
                "/soc/oplus,plc_charge",
                "/soc/oplus,smart_charge",
            }:
                group = "charger"
            else:
                raise ValueError("unexpected original-to-profile difference: " + path + ":" + key)
            require(key in b, "unexpected property removal")
            groups[group] += 1
            changes.append(
                {"node": path, "property": key, "action": "add" if key not in a else "change"}
            )
    require(
        groups == {"AA610_P3": 44, "DSI_PHY": 2, "charger": 5, "PMXR2230": 4},
        "unexpected change counts",
    )
    return {
        "groups": dict(sorted(groups.items())),
        "actions": dict(Counter(i["action"] for i in changes)),
        "fields": changes,
    }


def same_payload(a, b):
    """libufdt keeps the input base's symbol list. Compare the rest without normalization."""
    require((a.boot_cpu, a.reservations) == (b.boot_cpu, b.reservations), "header mismatch")
    require(a.nodes.keys() == b.nodes.keys(), "different sets of merged nodes")
    for path, props in a.nodes.items():
        if path != overlay.SYMS:
            require(props == b.nodes[path], "Android implementations disagree at " + path)
    primary = a.labels()
    secondary = b.labels()
    require(all(target in a.nodes for target in primary.values()), "bad merged label")
    require(
        secondary.items() <= primary.items() and len(primary) - len(secondary) == 400,
        "unexpected __symbols__ change",
    )


def base_profile(tree, soc):
    require(
        tree.selectors() == {"qcom,msm-id": [soc, p.REVISION], "qcom,board-id": [0, 0]},
        "base selectors",
    )
    require(
        tree.text("/", "model") == [f"Qualcomm Technologies, Inc. {p.SOC_MODELS[soc]} SoC"],
        "base model",
    )
    require(not tree.reservations and tree.boot_cpu == 0, "base metadata")
    return tree.text("/", "model")[0]


def review(run):
    files = run / "out"
    check = run / "check"
    result = {}
    objects = {}
    for path, expected in p.EXPECTED.items():
        raw = checked_bytes(files / path, expected)
        tree = objects[path] = Tree(raw)
        result[path] = {
            "sha256": expected,
            "bytes": len(raw),
            "model": tree.text("/", "model")[0],
            "selectors": tree.selectors(),
            **tree.stats(),
        }
    board = objects[p.BOARD_FILE]
    require(board.selectors() == overlay.SELECTORS, "wrong combined board selectors")
    require(
        board.text("/", "model") == ["Qualcomm Technologies, Inc. Tuna MTP kiwi,knighth"],
        "overlay model",
    )
    combined = {}
    corrections = None
    screens = None
    for soc, model in p.BASES.items():
        base = objects[model + ".dtb"]
        base_profile(base, soc)
        links = overlay.validate(board, base)
        merged = {}
        for algo in ("aosp", "ufdt", "plain"):
            name = f"{model}-{algo}.dtb"
            expected = p.BASELINE[name] if algo == "plain" else p.MERGED[name]
            merged[algo] = Tree(checked_bytes(check / name, expected))
        primary = merged["aosp"]
        secondary = merged["ufdt"]
        same_payload(primary, secondary)
        require(secondary.labels() == base.labels(), "libufdt changed base symbols")
        changes = differences(merged["plain"], secondary)
        display = panels.inventory(primary)
        if corrections is None:
            corrections = changes
            screens = display
        require(corrections == changes, "SoC-dependent changes outside the profile")
        require(display == screens, "SoC-dependent panel descriptors")
        combined[model] = {
            "soc_id": soc,
            "references": links,
            "aosp_libfdt": primary.stats(),
            "aosp_libufdt": secondary.stats(),
            "non_symbol_mismatches": 0,
            "checks": audit.audit(primary, soc),
        }
    return {
        "local_files": result,
        "applied": combined,
        "combined_sha256": p.MERGED,
        "baseline_ufdt_sha256": p.BASELINE,
        "changes_from_unpatched": corrections,
        "selector_matrix": p.matrix(),
        "video_panels": screens,
    }


def compare_reference(files, folder):
    """Optional independent comparison. No source preparation or building occurs here."""
    image = read_limited(folder / "dtbo.img", MAX_TABLE)
    page, records = entries(image)
    require(
        page == 4096 and len(records) == 2 and all(not any(meta) for meta, _ in records),
        "unexpected C.58 DTBO index",
    )
    projects = [Tree(raw).nums("/", "oplus,project-id") for _, raw in records]
    require(projects == [[24067], [24295]], "missing PLE110 board or unexpected table order")
    references = {p.BOARD_FILE: records[0][1]}
    for index, (soc, model) in enumerate(p.BASES.items(), start=10):
        raw = read_limited(folder / f"vendor_dt{index}.dtb", MAX_FDT)
        base_profile(Tree(raw), soc)
        references[model + ".dtb"] = raw
    for name, raw in references.items():
        own = checked_bytes(files / name, p.EXPECTED[name])
        require(own == raw, "reference differs: " + name)
    return {
        "build": "PLE110_16.0.10.600(CN01) C.58",
        "base_indices": [10, 11, 12],
        "table_version": 0,
        "table_entry": 0,
        "table_projects": [24067, 24295],
        "table_page_size": page,
        "index_ids_all_zero": True,
        "exact_files": 4,
    }


def stringify(data):
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
