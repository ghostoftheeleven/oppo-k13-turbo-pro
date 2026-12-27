#!/usr/bin/env python3
"""Read only the PLE110 properties needed to interpret the lock status. No state changes."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHONE = json.loads((ROOT / "profiles/ple110.json").read_bytes())
PROPS = (
    "ro.product.model",
    "ro.product.device",
    "ro.build.version.ota",
    "ro.build.display.id",
    "ro.build.version.release",
    "ro.build.version.security_patch",
    "ro.boot.flash.locked",
    "ro.boot.vbmeta.device_state",
    "ro.boot.verifiedbootstate",
    "ro.boot.veritymode",
    "ro.oem_unlock_supported",
    "ro.boot.vbmeta.size",
    "ro.boot.vbmeta.digest",
)
# The remote shell input consists exclusively of fixed property names.
ADB = ("adb", "-d", "shell", " && ".join("getprop " + name for name in PROPS))
UNKNOWN = "unknown"


class Problem(Exception):
    """Safe errors only. Never pass through an external command, serial or log."""


def execute(args):
    try:
        process = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=12,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise Problem("Нет ответа за 12 секунд. Проверьте подключение и выбранный режим.") from None
    except OSError:
        raise Problem("Не удалось запустить Android Platform Tools. Проверьте PATH.") from None
    if process.returncode != 0:
        raise Problem(
            "Запрос завершился ошибкой. Проверьте режим, доступ и наличие ровно одного устройства."
        )
    if len(process.stdout) + len(process.stderr) > 8192:
        raise Problem("Неожиданный объём ответа.")
    try:
        data = process.stdout.decode("ascii")
        if args[0] == "fastboot":
            data += "\n" + process.stderr.decode("ascii")
            if re.search(r"\b(?:failed|error)\b", data, re.I):
                raise Problem("Fastboot не подтвердил успешное выполнение запроса.")
        return data
    except UnicodeError:
        raise Problem("Неподдерживаемый ответ Platform Tools.") from None


def choice(value, *allowed):
    return value if value in allowed else UNKNOWN


def current_lock(flash, state):
    if not flash or not state:
        return UNKNOWN
    if (flash, state) in {("1", "locked"), ("0", "unlocked")}:
        return state
    if flash in {"0", "1"} and state in {"locked", "unlocked"}:
        return "conflict"
    return UNKNOWN


def adb_status(reply, mode="adb"):
    values = reply.splitlines()
    if len(values) != len(PROPS) or any(len(s) > 160 for s in values):
        raise Problem("Неполный или неожиданный ответ Android.")
    d = dict(zip(PROPS, values))
    if d["ro.product.model"] != PHONE["model"] or d["ro.product.device"] != PHONE["device"]:
        raise Problem("Не подтверждены одновременно модель PLE110 и код OP5E03L1.")
    match = UNKNOWN
    metadata = UNKNOWN
    for key, b in PHONE["builds"].items():
        if (
            d["ro.build.version.ota"],
            d["ro.build.display.id"],
            d["ro.build.version.release"],
            d["ro.build.version.security_patch"],
        ) == (b["ota"], b["display"], b["android"], b["security_patch"]):
            match = key
            size = d["ro.boot.vbmeta.size"]
            digest = d["ro.boot.vbmeta.digest"]
            if size.isdigit() and re.fullmatch("[0-9a-fA-F]{64}", digest):
                metadata = (
                    "match"
                    if (size, digest.lower()) == (str(b["vbmeta_bytes"]), b["vbmeta_sha256"])
                    else "different"
                )
            break
    return {
        "mode": mode,
        "model": PHONE["model"],
        "build": match,
        "vbmeta_reference": metadata,
        "lock": current_lock(d["ro.boot.flash.locked"], d["ro.boot.vbmeta.device_state"]),
        "verified_boot": choice(d["ro.boot.verifiedbootstate"], "green", "orange", "yellow", "red"),
        "verity": choice(d["ro.boot.veritymode"], "enforcing", "eio", "logging", "disabled", "restart"),
        "oem_support_property": choice(d["ro.oem_unlock_supported"], "0", "1"),
        "switch_position": UNKNOWN,
        "unlock_ability": UNKNOWN,
        "oppo_approval": UNKNOWN,
    }


def demo():
    build = PHONE["builds"]["c58"]
    values = [
        PHONE["model"],
        PHONE["device"],
        build["ota"],
        build["display"],
        build["android"],
        build["security_patch"],
        "1",
        "locked",
        "green",
        "enforcing",
        "",
        str(build["vbmeta_bytes"]),
        build["vbmeta_sha256"],
    ]
    return adb_status("\n".join(values) + "\n", "demo")


def response(text, key, values):
    pattern = r"^\s*(?:\(bootloader\)\s*)?" + re.escape(key) + r"\s*:\s*(\S+)\s*$"
    final = re.compile(r"(?:OKAY(?:\s+\[\s*\d+(?:\.\d+)?s\])?|Finished\. Total time: \d+(?:\.\d+)?s)")
    found = None
    for line in text.splitlines():
        line = line.strip()
        if not line or final.fullmatch(line):
            continue
        match = re.fullmatch(pattern, line, re.I)
        if not match or found is not None:
            return UNKNOWN
        found = match[1]
    return choice(found, *values)


def fastboot_status(run):
    # Narrow whitelist. No reboot, boot, partition writes, lock state change or network target.
    lines = [s.strip() for s in run(("fastboot", "devices", "-l")).splitlines() if s.strip()]
    match = (
        re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}[ \t]+(?P<label>(?i:fastbootd?))[ \t]+"
            r"(?P<usb>usb:[1-9]\d{0,2}-[1-9]\d{0,2}(?:\.[1-9]\d{0,2}){0,6})",
            lines[0],
            re.ASCII,
        )
        if len(lines) == 1
        else None
    )
    if not match:
        raise Problem("Нужен ровно один локальный fastboot с USB-путём. Телефон не перезагружался.")
    # Use the enumerated USB path, so the serial never appears in a command line.
    prefix = ("fastboot", "-s", match["usb"])
    result = {
        "mode": "fastboot",
        "transport": UNKNOWN,
        "model": UNKNOWN,
        "lock": UNKNOWN,
        "unlock_ability": UNKNOWN,
        "oppo_approval": UNKNOWN,
    }
    userspace = response(run(prefix + ("getvar", "is-userspace")), "is-userspace", {"yes", "no"})
    if userspace == "yes":
        result["transport"] = "fastbootd"
        return result
    # Never promote a fastbootd listing to bootloader on a conflicting reply.
    if userspace != "no" or match["label"].lower() == "fastbootd":
        return result
    result["transport"] = "bootloader"
    device = response(run(prefix + ("getvar", "product")), "product", {PHONE["model"], PHONE["device"]})
    if device == UNKNOWN:
        raise Problem("Fastboot не подтвердил модель PLE110 или OP5E03L1. Проверка прервана.")
    result["model"] = PHONE["model"]
    status = run(prefix + ("flashing", "get_unlock_ability"))
    result["unlock_ability"] = response(status, "get_unlock_ability", {"0", "1"})
    return result


def render(info):
    labels = {
        "mode": "Режим",
        "transport": "Интерфейс",
        "model": "Модель",
        "build": "Заводская база",
        "vbmeta_reference": "Сверка VBMeta с образцом",
        "lock": "Состояние загрузчика",
        "verified_boot": "Verified Boot",
        "verity": "Режим dm-verity",
        "oem_support_property": "Свойство ro.oem_unlock_supported",
        "switch_position": "Положение переключателя OEM",
        "unlock_ability": "Стандартный флаг get_unlock_ability",
        "oppo_approval": "Одобрение OPPO",
    }
    display = {
        UNKNOWN: "нет данных",
        "a28": "A.28",
        "c58": "C.58",
        "conflict": "противоречивые данные",
        "locked": "заблокирован",
        "unlocked": "разблокирован",
        "match": "совпадает",
        "different": "отличается",
    }
    lines = []
    if info["mode"] == "demo":
        lines.append("Демонстрация на синтетических данных. Телефон не опрашивался.")
    for key, value in info.items():
        lines.append(f"{labels[key]} — {display.get(value, value)}")
    if info.get("transport") == "fastbootd":
        lines.append("Отвечает пользовательский fastbootd. Допуск загрузчика не проверялся.")
    elif info.get("transport") == UNKNOWN:
        lines.append("Режим не подтверждён. Проверка остановлена до запроса модели и допуска.")
    if info.get("lock") == "conflict":
        lines.append("Два признака расходятся. Делать вывод о состоянии загрузчика нельзя.")
    if info.get("unlock_ability") == "1":
        lines.append(
            "Получен положительный ответ по одному условию Android. Разрешение OPPO проверяется отдельно."
        )
    if info.get("unlock_ability") == "0":
        lines.append("На момент запроса условие Android не выполнено.")
    lines.append("Данные и настройки устройства не изменялись.")
    return "\n".join(lines)


def main(argv=None):
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(
                2,
                "Проверьте аргументы. Выберите один режим из --demo, --adb и --fastboot. Справка доступна по --help.\n",
            )

    parser = SafeParser(
        allow_abbrev=False, description="Проверка PLE110 без перезагрузки и изменения настроек."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--demo", action="store_true", help="Пример, без вызова внешних команд")
    group.add_argument("--adb", action="store_true", help="Чтение свойств через авторизованный USB ADB")
    group.add_argument("--fastboot", action="store_true", help="Только если аппарат уже в fastboot")
    parser.add_argument("--json", action="store_true", help="Обезличенный отчёт")
    args = parser.parse_args(argv)
    try:
        if args.demo:
            info = demo()
        elif args.adb:
            info = adb_status(execute(ADB))
        else:
            info = fastboot_status(execute)
    except Problem as error:
        print(f"Проверка не завершена. {error}", file=sys.stderr)
        return 2
    print(json.dumps(info, sort_keys=True, ensure_ascii=False, indent=2) if args.json else render(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
