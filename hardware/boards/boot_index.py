# SPDX-License-Identifier: GPL-2.0-only
"""Map Android's zero-based DT indices to the *unmodified C.58 order* only."""

from __future__ import annotations

import json
import re
import struct

import board_profile as p
from compiler import digest
from fdt import FDT_MAGIC, MAX_FDT, Tree, entries, read_limited, require
from overlay import SELECTORS

IMAGES = {
    "vendor_boot.img": (
        100663296,
        "56c2a171b7e705721e7772c3a8f8c17c4e9b6fe1ec13b300b80fd70ebafdaaa7",
    ),
    "dtbo.img": (25165824, "2ac7036810307dd5b14b3dd88952f4d9fe98af81d5a9773428d8f2f87c54dd89"),
}
INDEX_SHA256 = "692fd9a273259743e317b7d5b4cc802663b4e7cf51b7b100a3807d189abc2d65"


def index_number(raw):
    require(
        re.fullmatch(r"0|[1-9][0-9]{0,2}", raw), "Нужен один десятичный индекс без ведущих нулей"
    )
    return int(raw)


def checked_image(directory, name):
    n, expected = IMAGES[name]
    path = directory / name
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size == n,
        "Нужен обычный файл образа C.58 · " + name,
    )
    blob = read_limited(path, n)
    require(digest(blob) == expected, "Отличается от C.58 · " + name)
    return blob


def vendor_dtbs(image):
    """The vendor v4 DTB section is page aligned, individual FDTs are not."""
    require(len(image) >= 2128, "Короткий заголовок vendor_boot")
    magic, version, page, _, _, rd = struct.unpack_from("<8sIIIII", image)
    header, size, _, table_size, count, width, config_size = struct.unpack_from(
        "<IIQIIII", image, 2096
    )
    require(
        (magic, version, page, header) == (b"VNDRBOOT", 4, 4096, 2128), "Нужен vendor_boot v4 C.58"
    )
    require(table_size == count * width and count >= 1 and width == 108, "Таблица ramdisk")

    def aligned(value):
        return ((value + page - 1) // page) * page

    begin = aligned(header) + aligned(rd)
    end = begin + size
    table = begin + aligned(size)
    config = table + aligned(table_size)
    require(rd and size and config + config_size <= len(image), "Границы секций vendor_boot")
    pos = begin
    items = []
    while pos < end:
        require(pos + 40 <= end and len(items) < 64, "Заголовок в секции DTB")
        magic, n = struct.unpack_from(">II", image, pos)
        require(magic == FDT_MAGIC and 40 <= n <= MAX_FDT and pos + n <= end, "Границы DTB")
        raw = image[pos : pos + n]
        entry = Tree(raw)
        items.append(
            {
                "index": len(items),
                "offset": pos,
                "bytes": n,
                "sha256": digest(raw),
                "msm": entry.nums("/", "qcom,msm-id"),
                "board": entry.nums("/", "qcom,board-id"),
            }
        )
        pos += n
    require(pos == end, "Секция DTB содержит лишние байты")
    cfg = image[config : config + config_size]
    return {
        "version": version,
        "page_bytes": page,
        "header_bytes": header,
        "ramdisk_bytes": rd,
        "dtb_offset": begin,
        "dtb_bytes": size,
        "entries": items,
        "bootconfig_bytes": config_size,
        "bootconfig_lists_indices": any(
            k in cfg for k in (b"androidboot.dtb_idx", b"androidboot.dtbo_idx")
        ),
    }


def overlay_entries(image):
    page, items = entries(image)
    _, size, _, width, _, base, _, version = struct.unpack_from(">8I", image)
    rows = []
    for i, (fields, raw) in enumerate(items):
        start = struct.unpack_from(">I", image, base + i * width + 4)[0]
        rows.append(
            {
                "index": i,
                "offset": start,
                "bytes": len(raw),
                "sha256": digest(raw),
                "table_selectors": fields,
                "selectors": Tree(raw).selectors(),
            }
        )
    return {"version": version, "page_bytes": page, "table_bytes": size, "entries": rows}


def collect(directory):
    raw = {
        "schema": "ple110.boot-index.v1",
        "build": "PLE110_16.0.10.600(CN01)",
        "images": {n: {"bytes": size, "sha256": h} for n, (size, h) in IMAGES.items()},
        "vendor_boot": vendor_dtbs(checked_image(directory, "vendor_boot.img")),
        "dtbo": overlay_entries(checked_image(directory, "dtbo.img")),
    }
    check(raw)
    return raw


def check(data):
    bases = data["vendor_boot"]["entries"]
    overlays = data["dtbo"]["entries"]
    require(len(bases) == 13 and len(overlays) == 2, "Ожидалось 13 DTB и 2 DTBO")
    for idx, (code, label) in enumerate(p.BASES.items(), 10):
        row = bases[idx]
        require(
            row["index"] == idx
            and row["sha256"] == p.EXPECTED[label + ".dtb"]
            and row["msm"] == [code, p.REVISION]
            and row["board"] == [0, 0],
            "Несовпадение базы №" + str(idx),
        )
    require(overlays[0]["sha256"] == p.EXPECTED[p.BOARD_FILE], "Несовпадение 24067")
    for idx, project in enumerate((p.PROJECT, 24295)):
        row = overlays[idx]
        expected = {k: list(v) for k, v in SELECTORS.items()}
        expected["oplus,project-id"] = [project]
        require(
            row["index"] == idx
            and row["table_selectors"] == [0] * 6
            and row["selectors"] == expected,
            "Несовпадение селекторов DTBO",
        )


def reference(directory=None):
    raw = read_limited(p.HERE / "boot-index.json", 64 << 10)
    require(digest(raw) == INDEX_SHA256, "Изменена таблица индексов C.58")
    data = json.loads(raw)
    check(data)
    if directory is not None:
        require(collect(directory) == data, "Порядок C.58 не совпал с контрольным")
    return data


def identify(data, dtb, dtbo):
    check(data)
    require(dtb in (10, 11, 12), "Этот индекс не указывает на Tuna в C.58")
    require(dtbo == 0, "Этот индекс не указывает на проект 24067 в C.58")
    base = data["vendor_boot"]["entries"][dtb]
    overlay = data["dtbo"]["entries"][dtbo]
    code, rev = base["msm"]
    pairs = overlay["selectors"]["qcom,msm-id"]
    require((code, rev) in set(zip(pairs[::2], pairs[1::2])), "Наложение не для этой базы")
    return {
        "schema": "ple110.observed-index.v1",
        "reference": data["build"],
        "dtb": {"file": p.BASES[code] + ".dtb", **base},
        "dtbo": {"file": p.BOARD_FILE, **overlay},
        "soc_selector": code,
        "soc_revision_selector": rev,
        "project": p.PROJECT,
        "hardware_revision": None,
        "verified_live_fdt": False,
        "verified_custom_boot": False,
    }


def describe(row):
    print(
        "C.58 · "
        + (
            "Проверены оба образа"
            if row["checked_images"]
            else "Контрольный порядок, без чтения образов"
        )
    )
    for name in ("dtb", "dtbo"):
        entry = row[name]
        print(
            f"{name.upper()} №{entry['index']} · {entry['file']} · {entry['bytes']} байт · смещение {entry['offset']}"
        )
        print(f"  SHA-256 {entry['sha256']}")
    print(
        f"Селектор SoC {row['soc_selector']} / 0x{row['soc_revision_selector']:x} · проект {row['project']}"
    )
    print("Ревизия платы неизвестна. Перенумерация DT меняет смысл индексов.")
