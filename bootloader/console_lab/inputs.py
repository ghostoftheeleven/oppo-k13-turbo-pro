# SPDX-License-Identifier: GPL-2.0-only
"""Build a temporary, non-flashable guest from already extracted reference files."""

from __future__ import annotations

import contextlib
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from bootloader.oemlock import inventory
from bootloader.oemlock.inventory import digest, need
from recovery import inspect_images

HERE = Path(__file__).resolve().parent
REPORTS = HERE.parent / "reports"
MODULE = "qcom_dynamic_ramoops.ko"
FIXTURES = ("retained_file", "early_fastboot", "retained_property", "updated_file", "history_only")
ROUTES = ("direct", "paused_reset", "intermediate")


def image(directory, build, part):
    spec = inspect_images.PROFILES[build]["images"][part]
    path = directory / (part + ".img")
    need(stat.S_ISREG(path.lstat().st_mode), "Нужен обычный файл " + part)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_size == spec["size"], "Неверный размер " + part)
        data = f.read(spec["size"] + 1)
    layout = inspect_images.inspect(data, part, spec)
    start = layout["page_size"]
    if part == "boot":
        return data[start : start + layout["kernel_size"]]
    packed = data[start : start + layout["ramdisk_size"]]
    raw = subprocess.run(
        ["lz4", "-dc"], input=packed, check=True, capture_output=True, timeout=60
    ).stdout
    need(raw.startswith(b"070701") and len(raw) % 4 == 0, "Неверный формат ramdisk")
    if part != "vendor_boot":
        return raw
    # Only copy this one module to stdout. No paths from the archive are extracted.
    module = subprocess.run(
        ["cpio", "--quiet", "-i", "--to-stdout", "lib/modules/" + MODULE],
        input=raw,
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout
    need(module.startswith(b"\x7fELF"), "Не найден модуль консоли")
    return module


def programs(directory, build, temp):
    tools = {"dump.erofs": "dump.erofs", "debugfs": "debugfs"}
    with contextlib.ExitStack() as stack:
        system = inventory.regular(
            directory / "system.img", *inventory.PINS[build]["system"], stack
        )
        before = inventory.signature(system)
        fs = inventory.Filesystem(system, tools, temp)
        files = {
            "system/bin/bootstat": fs.read("/system/bin/bootstat"),
            "system/lib64/libstatslog.so": fs.read("/system/lib64/libstatslog.so"),
            "system/lib64/bs-libs/libbase.so": fs.read("/system/lib64/libbase.so"),
        }
        with tempfile.TemporaryFile(dir=temp) as apex, tempfile.TemporaryFile(dir=temp) as payload:
            fs.copy("/system/apex/com.android.os.statsd.apex", apex, inventory.LIMIT_APEX)
            name, _ = inventory.unpack(apex, payload, False, temp)
            need(name == "com.android.os.statsd", "Неожиданный APEX")
            libs = inventory.Filesystem(payload, tools, temp)
            for lib in ("libstatspull.so", "libstatssocket.so"):
                files["system/lib64/" + lib] = libs.read("/lib64/" + lib)
        need(inventory.signature(system) == before, "Файл system изменился")
    return files


def archive(files):
    """Small newc overlay: fixed in-guest paths, no host metadata, devices or symlinks."""
    data = bytearray()
    for ino, (path, body) in enumerate([*files.items(), ("TRAILER!!!", b"")], 1):
        name = path.encode("ascii") + b"\0"
        mode = stat.S_IFDIR | 0o755 if body is None else stat.S_IFREG | 0o755
        if path == "TRAILER!!!":
            mode = 0
        body = body or b""
        fields = (ino, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name), 0)
        data.extend(b"070701" + b"".join(b"%08x" % v for v in fields) + name)
        data.extend(bytes(-len(data) % 4))
        data.extend(body)
        data.extend(bytes(-len(data) % 4))
    return bytes(data)


def prepare(directory, build, temp):
    need(build in ("a28", "c58"), "Неизвестный профиль")
    need(directory.is_dir(), "Не найден каталог образов " + build)
    need(directory.resolve() == directory.absolute(), "Нужен каталог без ссылок")
    reference = json.loads((REPORTS / "bootstat.json").read_bytes())["samples"][build]
    kernel = image(directory, build, "boot")
    need(digest(kernel) == reference["kernel_sha256"], "Другое ядро")
    module = image(directory, build, "vendor_boot")
    programs_in_guest = programs(directory, build, temp)
    hashes = {name: digest(blob) for name, blob in programs_in_guest.items()}
    need(hashes == reference["system_files_sha256"], "Программы расходятся с контрольной серией")
    (temp / "Image").write_bytes(kernel)
    fixed = {
        "lib": None,
        "lib/modules": None,
        "lib/modules/" + MODULE: module,
        "lib/modules/modules.load": (MODULE + "\n").encode(),
        "lib/modules/modules.load.recovery": (MODULE + "\n").encode(),
        "lib/modules/modules.dep": (MODULE + ":\n").encode(),
        "system/etc/init/hw/init.rc": (HERE / "guest.rc").read_bytes(),
        "system/lib64/bs-libs": None,
        "console-lab.sh": (HERE / "guest.sh").read_bytes(),
        "console-lab-only": b"K13_DISKLESS_GUEST\n",
        **programs_in_guest,
    }
    base = (
        image(directory, build, "init_boot") + image(directory, build, "recovery") + archive(fixed)
    )
    return base, {
        "kernel_sha256": digest(kernel),
        "console_module_sha256": digest(module),
        "system_files_sha256": hashes,
    }


def write_case(temp, base, fixture):
    need(fixture in FIXTURES, "Неизвестный опыт")
    with (temp / "init.cpio").open("wb") as stream:
        stream.write(base)
        stream.write(archive({"console-lab-case": fixture.encode()}))
