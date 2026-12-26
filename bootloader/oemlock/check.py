#!/usr/bin/env python3
"""Reproduce all three OEM Lock reports from unmounted stock partitions without a phone."""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import inventory
import permissions
import services

INPUTS = {
    "system": (
        "/system/framework/services.jar",
        "/system/framework/framework.jar",
        "/system/framework/framework-res.apk",
        "/system/priv-app/Shell/Shell.apk",
    ),
    "system_ext": ("/priv-app/Settings/Settings.apk",),
}


def compare(build, kind, data):
    inventory.need(
        kind in {"permissions", "services", "inventory"} and build in inventory.PINS, "Неизвестный отчёт"
    )
    inventory.need(data["build"] == build, "Отчёт другой версии")
    expected = (HERE / f"{kind}-{build}.json").read_bytes()
    inventory.need(inventory.formatted(data).encode("utf-8") == expected, "Изменился отчёт " + kind)


def extract(build, stock, tmp):
    # Re-open and revalidate the two relevant partitions. The first scan closed its descriptors.
    erofs = shutil.which("dump.erofs")
    inventory.need(erofs, "Нужен dump.erofs")
    with contextlib.ExitStack() as stack:
        for part, names in INPUTS.items():
            fd = inventory.regular(stock / (part + ".img"), *inventory.PINS[build][part], stack)
            before = inventory.signature(fd)
            fs = inventory.Filesystem(fd, {"dump.erofs": erofs}, tmp)
            inventory.need(fs.kind == "erofs", "Для системных файлов ожидается EROFS")
            for name in names:
                out = tmp / Path(name).name
                with out.open("xb") as f:
                    fs.copy(name, f, 220 << 20)
            inventory.need(inventory.signature(fd) == before, "Раздел изменился при чтении")


def check(build, stock, tools):
    # Reject unsuitable SDK versions before handling the images.
    services.verify_input(tools / "dexdump", services.SDK)
    permissions.check_file(tools / "aapt2", permissions.AAPT)
    compare(build, "inventory", inventory.scan(build, stock))
    with tempfile.TemporaryDirectory(prefix="ple110-oem-") as directory:
        tmp = Path(directory)
        extract(build, stock, tmp)
        compare(build, "permissions", permissions.scan(build, tmp, tools / "aapt2"))
        compare(
            build,
            "services",
            services.scan(build, tmp / "services.jar", tools / "dexdump", tmp / "framework.jar"),
        )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Повторить три проверки OEM Lock на локальных образах PLE110"
    )
    parser.add_argument("--build", choices=tuple(inventory.PINS), required=True)
    parser.add_argument(
        "--stock", type=Path, required=True, help="Каталог с пятью разделами одного выпуска"
    )
    parser.add_argument(
        "--build-tools",
        type=Path,
        required=True,
        help="Каталог Android SDK Build Tools 36.0.0 для Linux x86_64",
    )
    args = parser.parse_args(argv)
    try:
        check(args.build, args.stock, args.build_tools)
    except (
        OSError,
        EOFError,
        ValueError,
        ParseError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as exc:
        # Never print local paths or output from SDK tools.
        message = str(exc) if isinstance(exc, inventory.InventoryError) else type(exc).__name__
        print("Не удалось подтвердить отчёты · " + message, file=sys.stderr)
        return 1
    print(
        f"{args.build} · VINTF, разрешения и служба OEM Lock совпали с тремя отчётами. Допуск OPPO неизвестен."
    )
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
