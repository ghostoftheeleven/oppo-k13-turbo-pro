#!/usr/bin/env python3
"""Check the public source tree and consistency across the two PLE110 reference builds."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
LOCAL = re.compile(r"\[[^]\n]*\]\(([^)\s]+)\)")
RAW = re.compile(
    r"\.(?:img|bin|raw|zip|apk|apex|so|ko|dtb|dtbo|pem|key|p12|jks|keystore|log|elf|o|gz|xz|zst|7z|tar|jpg|webp|pb|der)$",
    re.I,
)
SECRET = re.compile(
    r"-{5}BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-{5}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{25,}|https?://[^/\s]+\:[^/\s]+@"
)
FORBIDDEN_DIRS = {
    ".work",
    ".local",
    ".cache",
    "out",
    "graphify-out",
    "dist",
    "vendor",
    "__pycache__",
    ".venv",
    ".codex-attachments",
}


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def tracked():
    if (ROOT / ".git").exists():
        entries = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
        return [ROOT / p.decode("utf-8") for p in entries if p]
    return [
        p
        for p in ROOT.rglob("*")
        if (p.is_file() or p.is_symlink()) and not set(p.relative_to(ROOT).parts) & FORBIDDEN_DIRS
    ]


def publication():
    files = tracked()
    names = {p.relative_to(ROOT).as_posix() for p in files}
    for p in files:
        rel = p.relative_to(ROOT)
        ensure(
            not set(rel.parts) & FORBIDDEN_DIRS and not RAW.search(p.name), f"Локальный артефакт · {rel}"
        )
        ensure(p.is_file() and not p.is_symlink() and p.resolve() == p, f"Необычный файл · {rel}")
        ensure(p.stat().st_size < 2 * 1024 * 1024, f"Проверьте размер · {rel}")
        body = p.read_text(encoding="utf-8")
        ensure("\0" not in body and not SECRET.search(body), f"Проверьте содержимое · {rel}")
        if p.suffix == ".json":
            json.loads(body)
        if p.suffix.lower() == ".md":
            for raw in LOCAL.findall(body):
                if raw.startswith(("#", "https://", "http://", "mailto:")):
                    continue
                target = (p.parent / unquote(raw.split("#", 1)[0])).resolve()
                ensure(target.is_relative_to(ROOT), f"Ссылка за пределами проекта · {rel}")
                dst = target.relative_to(ROOT).as_posix()
                ensure(
                    dst in names or any(path.startswith(dst + "/") for path in names),
                    f"Неработающая ссылка в {rel} · {raw}",
                )
    print(f"Проверены опубликованные файлы и локальные ссылки · {len(files)}")


def read(name):
    return json.loads((ROOT / name).read_bytes())


def references():
    profile = read("profiles/ple110.json")
    avb = read("bootloader/reports/avb.json")
    ui = read("bootloader/reports/visibility.json")
    dsu = read("bootloader/reports/dsu.json")
    ensure(profile["model"] == "PLE110" and profile["device"] == "OP5E03L1", "Неверная модель")
    ensure(
        avb["state_and_counters_simulated"] and not avb["real_device_inspected"], "Неверный источник AVB"
    )
    ensure(ui["oem_approval"] is None and not ui["device_tested"], "Данные интерфейса требуют проверки")
    ensure(not dsu["device_inspected"], "Происхождение DSU требует проверки")
    for key, b in profile["builds"].items():
        report = avb["samples"][key]
        ensure(report["libavb_slot_result"] == "OK" and report["vbmeta_count"] == 6, "Контроль AVB")
        for field in ("vbmeta_bytes", "vbmeta_sha256"):
            ensure(b[field] == report[field], f"{key} · {field}")
        ensure(len(ui["samples"][key]["ui_sha256"]) == 14, "Число проверок интерфейса изменилось")
        ensure(not dsu["samples"][key]["boot_has_ramdisk"], "Изменился тип boot")
        for part, spec in b["images"].items():
            ensure(spec["sha256"] == report["sources_sha256"][part], f"{key} · {part}")
    pinfile = (ROOT / "kernel/pins.sh").read_text()
    port = hashlib.sha256((ROOT / "kernel/port.json").read_bytes()).hexdigest()
    ensure(f"PORT_SHA={port}" in pinfile, "Ревизия отчёта ядра")
    print("Сверены профили A.28 и C.58, разметка и отчёты загрузки")


def main():
    try:
        publication()
        references()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"Ошибка проверки · {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
