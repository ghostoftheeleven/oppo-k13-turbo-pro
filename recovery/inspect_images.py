#!/usr/bin/env python3
"""Verify the layout of five local, known PLE110 images. No ADB, flash or unpack operation."""

from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import os
import stat
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = json.loads((ROOT / "profiles/ple110.json").read_bytes())["builds"]
NAMES = ("boot", "init_boot", "vendor_boot", "recovery", "dtbo")
PAGE = 4096
LZ4 = bytes.fromhex("02214c18")


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def align(n):
    return (n + PAGE - 1) // PAGE * PAGE


def envelope(raw):
    require(len(raw) >= 2 * PAGE, "Малый размер раздела")
    magic, major, minor, payload, offset, size = struct.unpack_from(">4sIIQQQ", raw, len(raw) - 64)
    require((magic, major, minor) == (b"AVBf", 1, 0), "Неизвестный формат footer")
    require(
        PAGE <= payload <= offset
        and offset == align(payload)
        and size >= 256
        and offset + size <= len(raw) - 64,
        "Неверные границы VBMeta",
    )
    require(raw[offset : offset + 4] == b"AVB0", "Не найден заголовок VBMeta")
    return payload


def android(raw, part, end):
    require(part in ("boot", "init_boot", "recovery") and raw[:8] == b"ANDROID!", "Ожидается Android boot")
    kernel, ramdisk, _, hlen = struct.unpack_from("<4I", raw, 8)
    version = struct.unpack_from("<I", raw, 40)[0]
    signature = struct.unpack_from("<I", raw, 1580)[0]
    require((version, hlen) == (4, 1584), "Нужен заголовок v4")
    require(
        PAGE + align(kernel) + align(ramdisk) + align(signature) <= end <= len(raw),
        "Выход за границы Android boot",
    )
    if part == "boot":
        require(
            kernel >= 64 and ramdisk == 0 and raw[PAGE + 56 : PAGE + 60] == b"ARM\x64",
            "Ожидается отдельное ядро ARM64",
        )
    else:
        require(
            kernel == 0 and ramdisk >= 4 and raw[PAGE : PAGE + 4] == LZ4,
            "Ожидается отдельный ramdisk LZ4 legacy",
        )
    return {
        "header": version,
        "page_size": PAGE,
        "kernel_size": kernel,
        "ramdisk_size": ramdisk,
        "ramdisk_format": "lz4-legacy" if ramdisk else None,
        "signature_size": signature,
    }


def fdt(raw, offset, limit):
    require(0 <= offset and offset + 40 <= limit <= len(raw), "Слишком короткое дерево")
    magic, total = struct.unpack_from(">II", raw, offset)
    require(magic == 0xD00DFEED and total >= 40 and offset + total <= limit, "Неверный заголовок DT")
    return total


def vendor(raw, end):
    require(len(raw) >= PAGE and raw[:8] == b"VNDRBOOT", "Ожидается vendor_boot")
    version, page, _, _, ramdisk = struct.unpack_from("<5I", raw, 8)
    hlen, dtb = struct.unpack_from("<II", raw, 2096)
    total, count, entry, config = struct.unpack_from("<4I", raw, 2112)
    require((version, page, hlen) == (4, PAGE, 2128), "Ожидается vendor_boot v4 с шагом 4096")
    start = page + align(ramdisk)
    table = start + align(dtb)
    require(table + align(total) + align(config) <= end <= len(raw), "Выход за границы vendor_boot")
    require((total, count, entry) == (108, 1, 108), "Изменилась таблица vendor ramdisk")
    size, offset, kind = struct.unpack_from("<3I", raw, table)
    require(
        (size, offset, kind) == (ramdisk, 0, 1) and size >= 4 and raw[page : page + 4] == LZ4,
        "Неизвестный тип ramdisk",
    )
    pos = start
    trees = 0
    while pos < start + dtb:
        require(trees < 64, "Слишком много DTB")
        pos += fdt(raw, pos, start + dtb)
        trees += 1
    require(trees > 0, "Отсутствуют DTB")
    return {
        "header": version,
        "page_size": page,
        "ramdisk_size": ramdisk,
        "ramdisk_type": "platform",
        "ramdisk_format": "lz4-legacy",
        "dtb_count": trees,
        "dtb_bytes": dtb,
        "bootconfig_size": config,
    }


def dtbo(raw, end):
    magic, total, header, entry, count, start, page, version = struct.unpack_from(">8I", raw)
    require(
        (magic, total, header, entry, count, start, page, version)
        == (0xD7B7AB1E, end, 32, 32, 2, 32, PAGE, 0),
        "Неизвестная структура DTBO",
    )
    pos = start + entry * count
    require(pos <= end <= len(raw), "Таблица выходит за раздел DTBO")
    for i in range(count):
        size, offset = struct.unpack_from(">II", raw, start + i * entry)
        require(offset == pos and size == fdt(raw, offset, end), "Неверное смещение или размер DTBO")
        pos += size
    require(pos == end, "Лишние данные DTBO")
    return {"header": version, "page_size": page, "dtbo_count": count}


def inspect(raw, part, reference):
    require(len(raw) == reference["size"], "Неверная длина файла")
    require(hashlib.sha256(raw).hexdigest() == reference["sha256"], "SHA-256 не совпадает с профилем")
    end = envelope(raw)
    if part == "vendor_boot":
        return vendor(raw, end)
    if part == "dtbo":
        return dtbo(raw, end)
    return android(raw, part, end)


def analyze(directory, build):
    reference = PROFILES[build]
    require(
        directory.resolve() == Path(os.path.abspath(directory)) and directory.is_dir(),
        "Нужен обычный каталог без ссылок",
    )
    results = {}
    for name in NAMES:
        path = directory / (name + ".img")
        try:
            require(stat.S_ISREG(path.lstat().st_mode), "Ожидается обычный файл")
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                expect = reference["images"][name]
                require(
                    stat.S_ISREG(info.st_mode) and info.st_size == expect["size"],
                    "Неверный размер или тип файла",
                )
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
                    results[name] = inspect(raw, name, expect)
        except OSError as exc:
            raise ValueError(name + ".img · " + type(exc).__name__) from None
        except (ValueError, struct.error) as exc:
            raise ValueError(name + ".img · " + str(exc)) from exc
    return {
        "ota": reference["ota"],
        "matched_sha256": list(NAMES),
        "images": results,
        "device_tested": False,
        "signature_verification_performed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True, help="Каталог с пятью обычными файлами .img")
    parser.add_argument("--build", choices=sorted(PROFILES), required=True)
    args = parser.parse_args()
    try:
        report = analyze(args.stock, args.build)
    except OSError as exc:
        parser.exit(1, f"Ошибка доступа к образу · {type(exc).__name__}\n")
    except ValueError as exc:
        parser.exit(1, f"Ошибка · {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
