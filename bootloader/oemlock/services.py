#!/usr/bin/env python3
"""Check OEM Lock in pinned services.jar and framework.jar with Android SDK tools."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

SDK = "0944161e1e453ac40a16362ab42f4b1ee5e60eccf503cd87f4a6040c78247d02"
JARS = {
    "a28": "58ac170291f6a0daa4b5987f09f08ace6385a59d81d6c9c26baed135de6af0e5",
    "c58": "7f0a3a8fcaff818c2655f27256b6ab5657c27be1556312830b2dabc77c1488e3",
}
INTERFACES = {
    "a28": "32cc9d167f89bb4505a24ebcf17fa9ad56048bdcac48114356d944703cc87dc0",
    "c58": "409553e89e1524c7d58c321c03cc4b4ec323ede2c127c21d7b240fc6ce069b89",
}
STUB_FILTER = r"""
/^  Class descriptor  : / {
    active=($0 ~ /Landroid\/service\/oemlock\/IOemLockService\$Stub;/)
    show=0
    if(active) print
}
active && /^      name +: / {
    show=($0 ~ /(_enforcePermission|<clinit>)\047/)
    if(show) print
}
show && /\|[0-9a-f]+: / {print}
"""
COMMON = ("READ_OEM_UNLOCK_STATE", "OEM_UNLOCK_STATE")
CARRIER = ("MANAGE_CARRIER_OEM_UNLOCK_STATE",)
USER = ("MANAGE_USER_OEM_UNLOCK_STATE",)
GUARDS = {
    "isDeviceOemUnlocked": COMMON,
    "isOemUnlockAllowed": COMMON,
    "isOemUnlockAllowedByCarrier": CARRIER,
    "isOemUnlockAllowedByUser": USER,
}
STUB_KEYS = {"IOemLockService$Stub.<clinit>"} | {
    "IOemLockService$Stub." + k + "_enforcePermission" for k in GUARDS
}
# Only names and calls of the Android service are of interest. Never persist the disassembly.
FILTER = r"""
/^  Class descriptor  : / {
  active=($0 ~ /Lcom\/android\/server\/oemlock\/(OemLockService(\$2)?|PersistentDataBlockLock|VendorLockAidl|VendorLockHidl);/ || $0 ~ /Lcom\/android\/server\/SystemServer;/)
  show=0
  if(active) print
}
active && /^      name +: / {
  show=($0 ~ /\047(getOemLock|onStart|isOemUnlockAllowedByUser|isOemUnlockAllowedByDevice|isOemUnlockAllowedByCarrier|isOemUnlockAllowed|isDeviceOemUnlocked|startOtherServices|getOemLockHalService)\047/)
  if(show) print
}
show && /\|[0-9a-f]+: / {print}
"""

METHODS = {
    "SystemServer.startOtherServices": (
        '"ro.frp.pst"',
        "SystemProperties;.get:",
        "pdb/PersistentDataBlockService;",
        "OemLockService;.isHalPresent:",
        "oemlock/OemLockService;",
        "SystemServiceManager;.startService:",
    ),
    "OemLockService.onStart": ('"oem_lock"', ".publishBinderService:"),
    "VendorLockAidl.getOemLockHalService": (
        "IOemLock;.DESCRIPTOR:",
        '"/default"',
        ".waitForDeclaredService:",
        ".asInterface:",
    ),
    "VendorLockHidl.getOemLockHalService": ("/V1_0/IOemLock;.getService:",),
    "OemLockService$2.isDeviceOemUnlocked": (
        ".isDeviceOemUnlocked_enforcePermission:",
        '"ro.boot.flash.locked"',
        "SystemProperties;.get:",
        '"0"',
    ),
    "OemLockService$2.isOemUnlockAllowedByCarrier": (
        ".isOemUnlockAllowedByCarrier_enforcePermission:",
        "OemLock;.isOemUnlockAllowedByCarrier:",
    ),
    "OemLockService$2.isOemUnlockAllowedByUser": (
        ".isOemUnlockAllowedByUser_enforcePermission:",
        "OemLock;.isOemUnlockAllowedByDevice:",
    ),
    "OemLockService$2.isOemUnlockAllowed": (
        ".isOemUnlockAllowed_enforcePermission:",
        "OemLock;.isOemUnlockAllowedByCarrier:",
        "OemLock;.isOemUnlockAllowedByDevice:",
        "setPersistentDataBlockOemUnlockAllowedBit:",
    ),
    "PersistentDataBlockLock.isOemUnlockAllowedByCarrier": ('"no_oem_unlock"', ".hasUserRestriction:"),
    "PersistentDataBlockLock.isOemUnlockAllowedByDevice": (
        "PersistentDataBlockManager;.getOemUnlockEnabled:",
    ),
}
CHOOSER = "OemLockService.getOemLock"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def verify_input(path, expected):
    require(
        stat.S_ISREG(path.lstat().st_mode) and 0 < path.stat().st_size < 64 << 20,
        "Нужен обычный файл до 64 МиБ",
    )
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    require(hasher.hexdigest() == expected, "Не совпал SHA-256 файла с заданным профилем")


def read_methods(jar, dexdump, *, stub=False):
    verify_input(dexdump, SDK)
    env = {"PATH": os.defpath, "LC_ALL": "C"}
    with subprocess.Popen(
        [dexdump.resolve(), "-d", "-n", jar.resolve()],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
    ) as child:
        try:
            result = subprocess.run(
                ["awk", STUB_FILTER if stub else FILTER],
                stdin=child.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=150,
                env=env,
                check=True,
            )
            child.stdout.close()
            require(child.wait(timeout=10) == 0, "Не удалось прочитать файл Android SDK")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    require(0 < len(result.stdout) < 2 * 1024 * 1024, "Неверный размер выборки SDK")
    return parse(result.stdout.decode("utf-8", errors="replace"), keys=STUB_KEYS if stub else None)


def parse(text, keys=None):
    if keys is None:
        keys = set(METHODS) | {CHOOSER}
    methods = {}
    cls = key = None
    for line in text.splitlines():
        if line.startswith("  Class descriptor  : "):
            cls = line.rsplit("/", 1)[-1].split(";", 1)[0]
            key = None
        elif line.startswith("      name "):
            found = re.fullmatch(r"      name +: '([^']+)'", line)
            require(cls and found, "Неполное описание метода")
            key = cls + "." + found[1]
            if key in keys:
                require(key not in methods, "Дублируется метод Android")
                methods[key] = []
        elif key in methods and "|" in line:
            op = line.partition("|")[2].split(" // ", 1)[0].strip()
            require(re.fullmatch(r"[0-9a-f]{4,}: .+", op), "Неизвестный формат инструкции SDK")
            methods[key].append(op)
    return methods


def verify_choice(rows):
    """Check both null branches and their destinations. A match on string constants isn't enough."""
    addresses = []
    operations = []
    for row in rows:
        address, sep, operation = row.partition(": ")
        require(sep and re.fullmatch(r"[0-9a-f]{4,}", address), "Неверная позиция инструкции")
        addresses.append(int(address, 16))
        operations.append(operation)
    require(addresses == sorted(set(addresses)) and addresses, "Неоднозначный порядок команд")
    branches = []
    for i, op in enumerate(operations):
        if op.startswith("if-eqz "):
            match = re.fullmatch(r"if-eqz (v\d+), ([0-9a-f]+)", op)
            require(match and int(match[2], 16) in addresses, "Неизвестная ветвь выбора")
            branches.append((i, match[1], addresses.index(int(match[2], 16))))
        elif op.startswith(("goto", "if-")):
            raise ValueError("Лишняя ветвь выбора")
    require(len(branches) == 2, "Изменились условия выбора реализации")

    def returned(label, first, last):
        # Bound this check to the return arm of each null test.
        # Accept logging before construction but no other results or jumps.
        body = operations[first:last]
        require(len(body) >= 2, "Пустая ветвь выбора")
        matches = [
            (i, re.fullmatch(r"new-instance (v\d+), L[^ ]+/" + label + r";", op))
            for i, op in enumerate(body)
        ]
        constructors = [(i, m[1]) for i, m in matches if m]
        require(len(constructors) == 1, "Неоднозначное создание реализации")
        i, reg = constructors[0]
        require(
            all(op.startswith(("const-string ", "invoke-static ")) for op in body[:i]),
            "Лишние операции в ветви выбора",
        )
        require(body[-1] == "return-object " + reg, "Не подтверждён регистр возвращаемой реализации")
        init = body[i + 1 : -1]
        require(
            len(init) == 1
            and init[0].startswith("invoke-direct {" + reg + ",")
            and "/" + label + ";.<init>:" in init[0],
            "Не подтверждён вызов конструктора",
        )

    start = 0
    for label, (pos, reg, target) in zip(("VendorLockAidl", "VendorLockHidl"), branches):
        require(start + 2 <= pos < target < len(rows), "Неверная область выбора")
        require(
            f"/{label};.getOemLockHalService:" in operations[start]
            and operations[start + 1] == "move-result-object " + reg,
            "Изменился источник признака HAL",
        )
        require(
            all(
                re.match(r"const-string (v\d+), ", op) and op.split()[1].rstrip(",") != reg
                for op in operations[start + 2 : pos]
            ),
            "Изменился регистр сравнения",
        )
        returned(label, pos + 1, target)
        start = target
    returned("PersistentDataBlockLock", start, len(rows))
    return ["VendorLockAidl", "VendorLockHidl", "PersistentDataBlockLock"]


def summarize(methods, build):
    require(set(methods) == set(METHODS) | {CHOOSER}, "Не найдены все ожидаемые методы системной службы")
    priority = verify_choice(methods[CHOOSER])
    digests = {}
    for key, rows in sorted(methods.items()):
        text = "\n".join(rows)
        cursor = 0
        for marker in METHODS.get(key, ()):
            start = text.find(marker, cursor)
            require(start >= cursor, "Не подтверждена последовательность вызовов · " + key)
            cursor = start + len(marker)
        digests[key] = hashlib.sha256(text.encode()).hexdigest()
    return {
        "schema": "ple110.oemlock.framework.v1",
        "build": build,
        "analysis": "offline-static",
        "services_sha256": JARS[build],
        "sdk_dexdump_sha256": SDK,
        "selection_order": priority,
        "service": "oem_lock",
        "lock_state_property": "ro.boot.flash.locked",
        "framework_check_includes": ["carrier", "device"],
        "framework_check_calls_persistent_state_sync": True,
        "permission_guards_seen": True,
        "implementation_at_runtime": None,
        "user_setting": None,
        "oppo_approval": None,
        "bootloader_ability": None,
        "tested_on_phone": False,
        "methods_sha256": digests,
    }


def stub_guards(methods):
    """Validate the four permission guards reached by the read methods of the service."""
    require(set(methods) == STUB_KEYS, "Нет всех ожидаемых проверок разрешений")
    prefix = "IOemLockService$Stub."
    clinit = "\n".join(methods[prefix + "<clinit>"])
    permission = r'"android\.permission\.([A-Z_]+)"'
    require(tuple(re.findall(permission, clinit)) == COMMON, "Изменились общие разрешения")
    result = {}
    for name, expected in GUARDS.items():
        code = "\n".join(methods[prefix + name + "_enforcePermission"])
        local = tuple(re.findall(permission, code))
        guard = re.findall(r"PermissionEnforcer;\.(enforce\w+):", code)
        if expected == COMMON:
            field = "IOemLockService$Stub;.PERMISSIONS_" + name + ":"
            require(
                not local
                and guard == ["enforcePermissionAnyOf"]
                and clinit.count(field) == 1
                and code.count(field) == 1
                and code.index(field) < code.index("enforcePermissionAnyOf:"),
                "Изменился список разрешений на чтение",
            )
        else:
            require(
                local == expected
                and guard == ["enforcePermission"]
                and code.index(expected[0]) < code.index("enforcePermission:"),
                "Изменились требования к разрешению",
            )
        result[name] = {"guard": guard[0], "permissions": list(expected)}
    return result


def scan(build, jar, dexdump, framework):
    verify_input(jar, JARS[build])
    verify_input(framework, INTERFACES[build])
    result = summarize(read_methods(jar, dexdump), build)
    result["framework_sha256"] = INTERFACES[build]
    result["interface_guards"] = stub_guards(read_methods(framework, dexdump, stub=True))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, choices=JARS)
    parser.add_argument("--services", required=True, type=Path)
    parser.add_argument("--dexdump", required=True, type=Path)
    parser.add_argument("--framework", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = scan(args.build, args.services, args.dexdump, args.framework)
    except (OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Не удалось прочитать локальные файлы · {type(exc).__name__}\n")
    except ValueError as exc:
        parser.exit(1, f"Проверка не пройдена · {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
