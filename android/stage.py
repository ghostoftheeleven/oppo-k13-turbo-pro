#!/usr/bin/env python3
"""Stage a PLE110 device directory from reviewed sources and locally generated VINTF data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
REL = Path("device/oppo/OP5E03L1")
TREE = REPO / REL
VARIANTS = {"lineage": ("lineage_OP5E03L1", "bp4a"), "aosp": ("k13_ple110", "bp2a")}
VINTF = {"Android.bp", "BoardConfigVintf.mk", "audio_202504.xml", "device.xml", "ple110_vintf.mk"}
FLAVORS = ("user", "userdebug")
OVERLAYS = [
    "overlay/ple110_overlays.mk",
    *(f"overlay/Geometry/res/values-sw{width}dp/bar.xml" for width in (320, 330, 360, 365, 423, 430)),
    *(
        f"overlay/{kind}/{path}"
        for kind in ("Geometry", "Refresh")
        for path in (
            "Android.bp",
            "AndroidManifest.xml",
            "res/values/display.xml",
            f"res/xml/ple110_{kind.lower()}.xml",
        )
    ),
]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def read(path):
    require(
        not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 1024 * 1024,
        f"Отсутствует обычный файл допустимого размера · {path.name}",
    )
    return path.read_bytes()


def select_instances(raw, selected):
    """Copy only literal AIDL instances, in document order, from an already pinned matrix."""
    require(b"<!DOCTYPE" not in raw.upper(), "DTD в исходных данных")
    base = ET.fromstring(raw)
    require(base.tag == "compatibility-matrix" and base.get("type") == "framework", "Неверный тип FCM")
    expected = {int(k): v for k, v in selected.items()}
    require(len(expected) == len(selected) and expected, "Неоднозначные индексы")
    out = ET.Element(base.tag, base.attrib)
    count = 0
    for hal in base.findall("hal"):
        for iface in hal.findall("interface"):
            for node in list(iface):
                if node.tag == "name":
                    continue
                if node.tag != "instance":
                    iface.remove(node)
                    continue
                count += 1
                if count not in expected:
                    iface.remove(node)
                    continue
                version = expected.pop(count)
                require(hal.get("format") == "aidl", "Ожидается AIDL")
                require(len(hal.findall("version")) <= 1, "Несколько версий HAL")
                spec = hal.findtext("version", "1")
                require(re.fullmatch(r"[1-9]\d*(?:-[1-9]\d*)?", spec), "Неверный диапазон HAL")
                bounds = list(map(int, spec.split("-")))
                require(
                    type(version) is int and bounds[0] <= version <= bounds[-1], "Версия вне диапазона"
                )
            if not iface.findall("instance"):
                hal.remove(iface)
        if hal.findall("interface"):
            require(all(x.tag in {"name", "version", "interface"} for x in hal), "Неизвестные поля HAL")
            out.append(hal)
    require(not expected and len(out.findall(".//instance")) == len(selected), "Ошибка выборки HAL")
    ET.indent(out, space="    ")
    return ET.tostring(out, encoding="utf-8") + b"\n"


def make_vintf(directory):
    templates = HERE / "vintf"
    profile = json.loads(read(templates / "c58.json"))
    require(directory.is_dir() and not directory.is_symlink(), "Укажите каталог system/etc/vintf из C.58")
    files = {}
    for name, digest in profile["templates"].items():
        require(name in {"Android.bp", "BoardConfigVintf.mk", "ple110_vintf.mk"}, "Лишний шаблон")
        data = read(templates / ("Android.bp.in" if name == "Android.bp" else name))
        require(sha(data) == digest, f"Шаблон изменён · {name}")
        files[name] = data
    for name, data in profile["matrices"].items():
        require(
            data["source"] in {"compatibility_matrix.device.xml", "compatibility_matrix.202504.xml"},
            "Неверный источник",
        )
        source = read(directory / data["source"])
        require(sha(source) == data["input_sha256"], "Не совпал SHA-256 матрицы C.58 · " + data["source"])
        result = select_instances(source, data["instances_1based"])
        require(sha(result) == data["output_sha256"], "Не совпал SHA-256 результата · " + name)
        files[name] = result
    require(set(files) == VINTF, "Набор файлов VINTF не совпал")
    return files


def contents(variant, profile):
    product, release = VARIANTS[variant]
    product_dir = TREE if variant == "lineage" else HERE / "aosp"
    files = {f: read(TREE / f) for f in ("BoardConfig.mk", "device.mk")}
    for f in ("AndroidProducts.mk", product + ".mk"):
        files[f] = read(product_dir / f)
    for flavor in FLAVORS:
        goal = f"{product}-{release}-{flavor}"
        entries = files["AndroidProducts.mk"].decode("utf-8").replace("\\", "").split()
        require(entries.count(goal) == 1, f"Не определена цель {goal}")
    for overlay in OVERLAYS:
        files[overlay] = read(TREE / overlay)
    for f, data in make_vintf(profile).items():
        files["vintf/" + f] = data
    return files


def hashes(variant, files):
    return {
        "variant": variant,
        "device": REL.as_posix(),
        "product": VARIANTS[variant][0],
        "release": VARIANTS[variant][1],
        "files": {k: sha(v) for k, v in sorted(files.items())},
    }


def check(directory, files):
    require(
        directory.resolve() == directory.absolute() and directory.is_dir(),
        "Проверьте путь к исходникам устройства",
    )
    entries = set()
    for path in directory.rglob("*"):
        rel = path.relative_to(directory).as_posix()
        require(not path.is_symlink(), f"В дереве обнаружена ссылка · {rel}")
        if path.is_dir():
            require(any(f.startswith(rel + "/") for f in files), f"Лишний каталог · {rel}")
            continue
        require(rel in files and read(path) == files[rel], f"Отличается файл · {rel}")
        entries.add(rel)
    require(entries == set(files), "Недостающие файлы · " + ", ".join(sorted(set(files) - entries)))


def stage(variant, directory, profile, verify=False):
    directory = directory.absolute()
    require(
        directory.resolve() == directory
        and (not directory.is_relative_to(REPO) or directory.is_relative_to(REPO / "out")),
        "Нужен частный рабочий каталог вне Git или в out/ без символьных ссылок",
    )
    files = contents(variant, profile)
    if not verify:
        require(not os.path.lexists(directory), "Каталог уже существует, используйте --check")
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, body in sorted(files.items()):
            path = directory / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(body)
            path.chmod(0o600)
    check(directory, files)
    return hashes(variant, files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="lineage")
    parser.add_argument("--profile", required=True, type=Path, help="Каталог system/etc/vintf из C.58")
    parser.add_argument("--out", required=True, type=Path, help=f"Новый каталог {REL.as_posix()}")
    parser.add_argument("--check", action="store_true", help="Только сверить имеющийся каталог")
    args = parser.parse_args()
    try:
        result = stage(args.variant, args.out, args.profile, args.check)
    except OSError as exc:
        parser.exit(1, f"Ошибка доступа к дереву Android · {type(exc).__name__}\n")
    except (ValueError, KeyError, ET.ParseError) as exc:
        parser.exit(1, f"Ошибка · {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
