# SPDX-License-Identifier: GPL-2.0-only
"""Fetch the exact public subset once. A build uses only rehashed local files."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

import board_profile as p
from compiler import digest
from fdt import require


def read_limited(path, maximum):
    # knighth_overlay_common.dtsi is an empty include at this revision.
    require(
        path.is_file() and path.stat().st_size == maximum,
        "Нет файла или изменён размер: " + str(path),
    )
    with path.open("rb") as file:
        return file.read(maximum + 1)


def manifest():
    lock = json.loads((p.HERE / "inputs.lock.json").read_text(encoding="utf-8"))
    require(lock["schema"] == "ple110.dts.inputs.v1", "unexpected input manifest")
    repos = {**p.SOURCES, **p.TOOLS}
    expect = {
        k: {
            "url": url if url.startswith("https://") else "https://github.com/" + url,
            "commit": sha,
        }
        for k, (url, sha) in repos.items()
    }
    require(lock["repositories"] == expect, "unexpected source commits")
    require(lock["files"] and lock["units"], "empty input manifest")
    for name, meta in lock["files"].items():
        path = Path(name)
        require(
            not path.is_absolute()
            and ".." not in path.parts
            and str(path) == name
            and len(path.parts) > 1
            and path.parts[0] in {*repos, "local"},
            "unexpected source path",
        )
        require(
            0 <= meta["bytes"] <= 2 << 20 and re.fullmatch("[0-9a-f]{64}", meta["sha256"]),
            "invalid manifest entry",
        )
    require(
        set().union(*lock["units"].values())
        == {n for n in lock["files"] if n.partition("/")[0] not in p.TOOLS},
        "unit list diverges from manifest",
    )
    return lock


def license_counts(lock):
    def counts(rows):
        tags = Counter(lock["files"][name]["spdx"] for name in rows)
        return {"files": len(rows), "spdx": dict(sorted(tags.items()))}

    units = lock["units"]
    main = set().union(*(deps for key, deps in units.items() if not key.startswith("original-")))
    base = set().union(
        *(
            deps
            for key, deps in units.items()
            if not key.startswith("original-")
            and not any(part.stem + ".dtbo" == key for part in p.BOARD_PARTS)
        )
    )
    all_inputs = set().union(*units.values())
    return {
        "dts_with_baseline": counts(all_inputs),
        "dts_used": counts(main),
        "bases": counts(base),
        "overlay": counts(set().union(*(units[part.stem + ".dtbo"] for part in p.BOARD_PARTS))),
        "host": counts(lock["files"].keys() - all_inputs),
        "needs_manual_review": sorted(
            name for name in main if lock["files"][name]["spdx"] == "NOASSERTION"
        ),
    }


def checked(data, name, meta):
    require(
        len(data) == meta["bytes"] and digest(data) == meta["sha256"],
        "Размер или SHA-256 расходится с inputs.lock.json: " + name,
    )
    return data


def from_git(folder, revision, path):
    return subprocess.run(
        ["git", "-C", folder, "cat-file", "blob", revision + ":" + path],
        check=True,
        stdout=subprocess.PIPE,
        timeout=30,
    ).stdout


def download_tools(names, repo, tmp):
    """Never check out or run repository scripts, hooks or submodules."""
    url, rev = p.TOOLS[repo]
    folder = tmp / repo
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "init", "--quiet", folder], check=True, timeout=30
    )
    subprocess.run(
        [
            "git",
            "-C",
            folder,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "pack.threads=2",
            "fetch",
            "--quiet",
            "--depth=1",
            "--no-tags",
            url,
            rev,
        ],
        check=True,
        timeout=180,
    )
    for name in names:
        yield name, from_git(folder, rev, name.split("/", 1)[1])


def download_dts(repo, path, size):
    project, rev = p.SOURCES[repo]
    url = f"https://raw.githubusercontent.com/{project}/{rev}/" + urllib.parse.quote(
        path, safe="/,"
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as response:
                return response.read(size + 1)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def check_subpath(root, name):
    path = root / name
    require(
        not path.is_symlink() and path.resolve().is_relative_to(root.resolve()),
        "unsafe link " + name,
    )
    return path


def prepare(lock, work, sources, offline):
    """Populate a private verified cache. Partial downloads are never reused."""
    cache = check_subpath(work, "cache")
    cache.mkdir(exist_ok=True, mode=0o700)
    index = lock["files"]
    pending = {}
    stats = Counter()
    for name, meta in index.items():
        repo, path = name.split("/", 1)
        target = p.HERE / path if repo == "local" else check_subpath(cache, name)
        if target.is_file():
            checked(read_limited(target, meta["bytes"]), name, meta)
            stats["ready"] += 1
            continue
        require(repo != "local", "нет локальной заплаты " + path)
        pending.setdefault(repo, []).append(name)

    def put(name, data):
        target = check_subpath(cache, name)
        data = checked(data, name, index[name])
        target.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            out.write(data)
        os.replace(out.name, target)

    for repo, names in pending.items():
        need = []
        for name in names:
            src = sources / name if sources is not None else None
            if src is not None and src.is_file():
                put(name, read_limited(src, index[name]["bytes"]))
                stats["local"] += 1
            else:
                need.append(name)
        if not need:
            continue
        require(not offline, f"Вне сети нет исходника {need[0]}. Выполните prepare.")
        print("Получаю", repo, "·", len(need), "файлов", flush=True)
        if repo in p.TOOLS:
            with tempfile.TemporaryDirectory(dir=work) as temp:
                for name, data in download_tools(need, repo, Path(temp)):
                    put(name, data)
                    stats["fetched"] += 1
        else:
            for name in need:
                path = name.split("/", 1)[1]
                put(name, download_dts(repo, path, index[name]["bytes"]))
                stats["fetched"] += 1
    return dict(stats)


def snapshot(lock, work, output=None):
    """Copy only the allowlisted files into a fresh build directory."""
    cache = check_subpath(work, "cache")
    if output:
        output.mkdir(mode=0o700)
    for name, meta in lock["files"].items():
        repo, path = name.split("/", 1)
        src = p.HERE / path if repo == "local" else check_subpath(cache, name)
        data = checked(read_limited(src, meta["bytes"]), name, meta)
        if output:
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    if output:
        # clang -MD recorded their canonical targets, not these two git links.
        for name, target in (
            ("arm/msm/qcom_dma_heap_dt_constants.h", "../../../linux/qcom_dma_heap_dt_constants.h"),
            ("input/linux-event-codes.h", "../../uapi/linux/input-event-codes.h"),
        ):
            link = output / "oppo/include/dt-bindings" / name
            link.parent.mkdir(exist_ok=True, parents=True)
            require((link.parent / target).is_file(), "missing header: " + target)
            link.symlink_to(target)
        return {repo: output / repo for repo in (*p.SOURCES, *p.TOOLS, "local")}
