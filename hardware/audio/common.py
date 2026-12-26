# SPDX-License-Identifier: Apache-2.0
"""Shared helpers for a read-only, file-pinned PLE110 host experiment."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT = 16 << 20


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stamp(data):
    return {"bytes": len(data), "sha256": digest(data)}


def stamp_file(path):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    return {"bytes": size, "sha256": h.hexdigest()}


def checked_file(path, limit=LIMIT):
    require(path.is_file() and path.stat().st_size <= limit, "Размер или тип файла · " + path.name)
    return path.read_bytes()


def read_json(name):
    return json.loads(checked_file(HERE / name))


def formatted(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def cmd(argv, work=None, *, source=None, timeout=60):
    # No shell, PATH and native library location only from trusted local setup.
    name = Path(argv[0]).name
    env = {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "PATH": os.environ.get("PATH", os.defpath)}
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    if work:
        env.update(HOME=str(work), TMPDIR=str(work), XDG_CACHE_HOME=str(work))
    result = subprocess.run(
        argv,
        cwd=work,
        input=source,
        capture_output=True,
        check=False,
        timeout=timeout,
        env=env,
    )
    if result.returncode:
        # Keep a compiler diagnostic, but don't include raw stock XML or any APK data.
        note = ""
        if name in ("clang++", "clang", "javac", "java", "aidl", "ld.lld"):
            note = result.stderr[-1100:].decode(errors="replace").strip()
        require(False, f"{name} · код завершения {result.returncode} {note}".rstrip())
    return result.stdout


def tool(name):
    path = shutil.which(name)
    require(path is not None, "Не найдена программа " + name)
    return Path(path).absolute()


def xml(data):
    require(0 < len(data) <= LIMIT, "Размер XML вне диапазона")
    data.decode("utf-8-sig")
    require(
        b"\x00" not in data and not re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.IGNORECASE),
        "Неподдерживаемая декларация XML",
    )
    return ET.fromstring(data)


def verified_relative(name):
    require(
        re.fullmatch(r"[a-zA-Z0-9._+@/-]+", name)
        and not any(part in ("", ".", "..") for part in name.split("/")),
        "Некорректный путь",
    )
    return name


def verified_sdk(sdk, name):
    rel = "build-tools/36.0.0/" + name
    path = sdk / rel
    require(
        stamp_file(path) == read_json("sdk.lock.json")["build_tools"][rel], "Версия SDK · " + rel
    )
    return path


def aggregate_paths(root, paths):
    """Stable digest including relative path, byte size and content of each file."""
    entries = {}
    for path in sorted(set(paths)):
        key = verified_relative(path.relative_to(root).as_posix())
        require(path.resolve().is_relative_to(root.resolve()), "Ссылка за пределами исходников")
        entries[key] = stamp_file(path)
    return {"files": len(entries), "tree_sha256": digest(formatted(entries).encode())}
