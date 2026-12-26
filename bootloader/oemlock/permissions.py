#!/usr/bin/env python3
"""Compare four OEM lock permission declarations in stock Framework, Shell and Settings manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

AAPT = "1a6a396b9cd071f7040071fdd108718cb98c3c9f4960044f373b288993d19eb7"
FILES = {
    "framework-res.apk": "android",
    "Shell.apk": "com.android.shell",
    "Settings.apk": "com.android.settings",
}
HASHES = {
    "a28": {
        "framework-res.apk": "27f7c3ea2cd4b4aee32484dba0ed7276fb919075ad0c7b9c1e2c5c35087a435e",
        "Settings.apk": "32ed8a67ced700291859b4df6e701448c927e33dcbad28ca424726716e6ee70b",
        "Shell.apk": "342b83ce4ea71e17b81be374866e1a12d59095621ec088f9546880be337087ee",
    },
    "c58": {
        "framework-res.apk": "1b8bbd27fd1e5f2776be2c8f8e289304bbfe29ff4a3089f10b103ad68820322c",
        "Settings.apk": "6515f1e3d91b05fae329b1348d0690aed631175cdc87c078251e6dd1d67d427d",
        "Shell.apk": "38f50e7a7888e7383164dcb5844fd814f1ba4c1d59de2b35a58834929803be70",
    },
}
TRACKED = {
    "OEM_UNLOCK_STATE": 0x2,
    "MANAGE_CARRIER_OEM_UNLOCK_STATE": 0x12,
    "MANAGE_USER_OEM_UNLOCK_STATE": 0x12,
    "READ_OEM_UNLOCK_STATE": 0x12,
}
EXPECTED_COUNTS = {
    "a28": {"android": 32, "com.android.shell": 531, "com.android.settings": 183},
    "c58": {"android": 38, "com.android.shell": 568, "com.android.settings": 188},
}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def check_file(path, digest):
    item = path.lstat()
    require(
        stat.S_ISREG(item.st_mode) and 0 < item.st_size < 220 * 1024 * 1024,
        "Нужен обычный файл до 220 МиБ",
    )
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    require(h.hexdigest() == digest, "Не совпал SHA-256 входного файла")


def tree(raw, package):
    declarations = {}
    requested = []
    count = 0
    found = False
    for element in re.split(r"(?m)^ *E: ", raw)[1:]:
        require(bool(element.strip()), "Пустой элемент манифеста")
        name = element.split(maxsplit=1)[0]
        if name == "manifest":
            require(
                not found and re.findall(r'(?m)^ *A: package="([^"]+)"', element) == [package],
                "Неожиданное имя пакета",
            )
            found = True
        if name != "permission" and not name.startswith("uses-permission"):
            continue
        require(
            found
            and name
            in {"permission", "uses-permission", "uses-permission-sdk-23", "uses-permission-sdk-m"},
            "Неподдерживаемая декларация разрешения",
        )
        values = re.findall(r'android:name\(0x01010003\)="([^"]+)"', element)
        require(len(values) == 1, "Не удалось однозначно прочитать имя разрешения")
        full = values[0]
        if name != "permission":
            count += 1
        if not full.startswith("android.permission."):
            continue
        key = full.removeprefix("android.permission.")
        if key not in TRACKED:
            continue
        if name == "permission":
            bits = re.findall(r"android:protectionLevel\(0x01010009\)=(0x[0-9a-fA-F]+)\s", element)
            require(key not in declarations and len(bits) == 1, "Неоднозначный protectionLevel")
            declarations[key] = int(bits[0], 16)
        else:
            require(key not in requested, "Повтор запроса разрешения")
            requested.append(key)
    require(found and count, "Нет манифеста или запросов разрешений")
    return {
        "uses_permission_entries": count,
        "requested": sorted(requested),
        "declared_levels": declarations,
    }


def summarize(build, apps):
    require(set(apps) == set(FILES.values()), "Неполный набор пакетов")
    for package, expected in EXPECTED_COUNTS[build].items():
        require(apps[package]["uses_permission_entries"] == expected, "Изменилось число запросов")
    require(apps["android"]["declared_levels"] == TRACKED, "Изменились определения Android")
    require(
        not apps["android"]["requested"]
        and not any(
            apps[package]["declared_levels"] for package in ("com.android.settings", "com.android.shell")
        ),
        "Изменилась роль системного приложения",
    )
    require(not apps["com.android.shell"]["requested"], "Изменились требования Shell")
    require(
        apps["com.android.settings"]["requested"] == ["MANAGE_USER_OEM_UNLOCK_STATE", "OEM_UNLOCK_STATE"],
        "Изменились требования Settings",
    )
    return {
        "schema": "ple110.oemlock.permissions.v1",
        "build": build,
        "analysis": "manifest-only",
        "aapt2_sha256": AAPT,
        "inputs_sha256": HASHES[build],
        "packages": apps,
        "runtime_grants": None,
        "oppo_approval": None,
        "tested_on_phone": False,
    }


def scan(build, folder, tool):
    check_file(tool, AAPT)
    apps = {}
    for name, package in FILES.items():
        path = folder / name
        check_file(path, HASHES[build][name])
        result = subprocess.run(
            [tool.resolve(), "dump", "xmltree", "--file", "AndroidManifest.xml", path.resolve()],
            check=True,
            timeout=45,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath, "LC_ALL": "C"},
        )
        require(0 < len(result.stdout) < 2048 * 1024, "Неверный размер вывода aapt2")
        apps[package] = tree(result.stdout.decode("utf-8"), package)
    return summarize(build, apps)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build", choices=HASHES, required=True)
    p.add_argument("--apks", type=Path, required=True)
    p.add_argument("--aapt2", type=Path, required=True)
    args = p.parse_args()
    try:
        doc = scan(args.build, args.apks, args.aapt2)
    except (subprocess.SubprocessError, OSError, UnicodeError) as exc:
        p.exit(1, f"Ошибка проверки манифестов · {type(exc).__name__}\n")
    except ValueError as exc:
        p.exit(1, f"Не удалось проверить разрешения · {exc}\n")
    print(json.dumps(doc, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
