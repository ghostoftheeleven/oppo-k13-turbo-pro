#!/usr/bin/env python3
"""Check product selection using Kati output, with no build-host paths or properties in the report."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage import FLAVORS, VARIANTS, contents, hashes, require, sha

PROPERTY_VARS = (
    "PRODUCT_SYSTEM_PROPERTIES",
    "PRODUCT_SYSTEM_EXT_PROPERTIES",
    "PRODUCT_ODM_PROPERTIES",
    "PRODUCT_PRODUCT_PROPERTIES",
    "PRODUCT_VENDOR_PROPERTIES",
    "PRODUCT_PROPERTY_OVERRIDES",
    "PRODUCT_DEFAULT_PROPERTY_OVERRIDES",
)
SPECIAL = [
    "ple110_framework_matrix",
    "ple110_audio_matrix_202504",
    "Ple110DisplayGeometryOverlay",
    "Ple110DisplayRefreshOverlay",
]
IMAGES = ("system", "system_ext", "product")
EXCLUDED = (
    "boot",
    "init_boot",
    "vendor_boot",
    "recovery",
    "vendor",
    "odm",
    "system_dlkm",
    "vendor_dlkm",
    "userdata",
    "super_empty",
)
RELEASES = {"lineage": ("BP4A.251205.006", "2026-12-01"), "aosp": ("BP2A.250605.031.A2", "2025-06-05")}
COMMON = {
    "TARGET_DEVICE": "OP5E03L1",
    "PRODUCT_MODEL": "PLE110",
    "PRODUCT_MANUFACTURER": "OPPO",
    "PRODUCT_BRAND": "K13Lab",
    "TARGET_BOARD_PLATFORM": "sun",
    "TARGET_ARCH": "arm64",
    "TARGET_2ND_ARCH": "",
    "TARGET_2ND_CPU_ABI": "",
    "TARGET_CPU_ABI_LIST": "arm64-v8a",
    "TARGET_SUPPORTS_32_BIT_APPS": "false",
    "TARGET_SUPPORTS_64_BIT_APPS": "true",
    "TARGET_NO_KERNEL": "true",
    "TARGET_NO_BOOTLOADER": "true",
    "TARGET_NO_RECOVERY": "true",
    "TARGET_SCREEN_DENSITY": "560",
    "BOARD_SHIPPING_API_LEVEL": "202404",
    "VSR_VENDOR_API_LEVEL": "202404",
    "BOARD_API_LEVEL": "202504",
    "BOARD_GENFS_LABELS_VERSION": "202504",
    "PLATFORM_SEPOLICY_VERSION": "202504",
    "BOARD_SEPOLICY_VERS": "202504",
    "PRODUCT_SHIPPING_API_LEVEL": "35",
    "PLATFORM_VERSION": "16",
    "PLATFORM_SDK_VERSION": "36",
    "PRODUCT_VIRTUAL_AB_OTA": "true",
    "PRODUCT_VIRTUAL_AB_COMPRESSION_FACTOR": "4096",
    "PRODUCT_VIRTUAL_AB_COMPRESSION_METHOD": "lz4",
    "PRODUCT_USE_DYNAMIC_PARTITIONS": "true",
    "PRODUCT_USE_DYNAMIC_PARTITION_SIZE": "true",
    "PRODUCT_BUILD_SUPER_PARTITION": "false",
    "PRODUCT_BUILD_RAMDISK_IMAGE": "false",
    "PRODUCT_BUILD_PVMFW_IMAGE": "false",
    "AB_OTA_PARTITIONS": " ".join(IMAGES),
    "BOARD_BOOT_HEADER_VERSION": "4",
    "BOARD_KERNEL_PAGESIZE": "4096",
    "BOARD_AVB_ENABLE": "true",
    "BUILDING_VBMETA_IMAGE": "true",
    "BOARD_AVB_VBMETA_SYSTEM": " ".join(IMAGES),
    "BOARD_AVB_VBMETA_SYSTEM_ALGORITHM": "SHA256_RSA4096",
    "BOARD_AVB_VBMETA_SYSTEM_KEY_PATH": "external/avb/test/data/testkey_rsa4096.pem",
    "BOARD_AVB_VBMETA_SYSTEM_ROLLBACK_INDEX_LOCATION": "2",
    "BOARD_SYSTEM_DLKMIMAGE_FILE_SYSTEM_TYPE": "erofs",
    "BOARD_VENDOR_DLKMIMAGE_FILE_SYSTEM_TYPE": "ext4",
    "TARGET_COPY_OUT_SYSTEM_DLKM": "system_dlkm",
    "TARGET_COPY_OUT_VENDOR_DLKM": "vendor_dlkm",
    "TARGET_COPY_OUT_PRODUCT": "product",
    "TARGET_COPY_OUT_SYSTEM_EXT": "system_ext",
    "TARGET_COPY_OUT_ODM": "odm",
}
for partition in IMAGES:
    COMMON[f"BOARD_{partition.upper()}IMAGE_FILE_SYSTEM_TYPE"] = "erofs"
    COMMON[f"BUILDING_{partition.upper()}_IMAGE"] = "true"
for partition in EXCLUDED:
    COMMON[f"PRODUCT_BUILD_{partition.upper()}_IMAGE"] = "false"
    COMMON[f"BUILDING_{partition.upper()}_IMAGE"] = ""


def validate(log, variant, flavor):
    require(flavor in FLAVORS, "Неизвестный вариант сборки")
    product, release = VARIANTS[variant]
    is_los = variant == "lineage"
    line = f"CHECKED_TARGET {product} {release} {flavor} " + ("OP5E03L1" if is_los else "-")
    finish = f"CHECKED_DUMPVARS {product}-{release}-{flavor}"
    lines = log.splitlines()
    markers = [
        row.strip() for row in lines if row.strip().startswith(("CHECKED_TARGET", "CHECKED_DUMPVARS"))
    ]
    require(
        markers == [line, finish] and lines[-1] == finish and line in lines,
        "Нужны уникальные и согласованные метки выбора и окончания dumpvars",
    )
    require(not any(row.startswith("mv: bad ") for row in lines), "Конфликт записи файла при сборке")
    require(not re.search(r"(?im)(^error:|: error:|dumpvars failed|^FAILED:)", log), "Есть ошибки Kati")
    records = re.findall(
        r"^([A-Z][A-Z_0-9]*)='([^'\n]*)'$", "\n".join(lines[lines.index(line) + 1 : -1]), re.M
    )
    values = dict(records)
    require(len(records) == len(values), "Повтор значения dumpvars")
    # These two platform revisions leave TARGET_RELEASE empty in Kati.
    # The shell also checks the selected release before writing both markers.
    require(values.get("TARGET_RELEASE") in ("", release), "Не совпадает TARGET_RELEASE")
    expected = dict(COMMON, TARGET_PRODUCT=product, PRODUCT_NAME=product, TARGET_BUILD_VARIANT=flavor)
    build_id, security = RELEASES[variant]
    expected.update(
        BUILD_ID=build_id,
        PLATFORM_SECURITY_PATCH=security,
        BOARD_AVB_VBMETA_SYSTEM_ROLLBACK_INDEX=str(
            int(datetime.fromisoformat(security).replace(tzinfo=timezone.utc).timestamp())
        ),
    )
    if is_los:
        expected.update(
            LINEAGE_BUILD="OP5E03L1",
            LINEAGE_BUILDTYPE="UNOFFICIAL",
            TARGET_SCREEN_HEIGHT="2800",
            TARGET_SCREEN_WIDTH="1280",
            SYSTEM_EXT_PUBLIC_SEPOLICY_DIRS="device/lineage/sepolicy/common/public",
            SYSTEM_EXT_PRIVATE_SEPOLICY_DIRS="device/lineage/sepolicy/common/private",
        )
        require(
            re.fullmatch(
                r"23\.2-[0-9]{8}-UNOFFICIAL-PLE110Lab-OP5E03L1", values.get("LINEAGE_VERSION", "")
            ),
            "Неверная лабораторная версия LineageOS",
        )
    for key, wanted in expected.items():
        require(values.get(key) == wanted, f"Другое значение переменной {key}")
    require(
        values.get("PRODUCT_LOCALES", "").startswith("ru_RU ")
        and {"ru_RU", "en_US", "zh_CN"} <= set(values["PRODUCT_LOCALES"].split()),
        "Неполный набор языков",
    )
    packages = values["PRODUCT_PACKAGES"].split()
    required_packages = [*SPECIAL, "Settings", "Launcher3QuickStep", "init.zygote64.rc"]
    zygotes = [
        (k, p)
        for k in PROPERTY_VARS
        for p in values[k].split()
        if p.startswith(("ro.zygote=", "ro.zygote?="))
    ]
    # AOSP base_system.mk contributes one known optional assignment in the same partition.
    # post_process_props.override_optional_props removes it if the mandatory assignment is present.
    match = [("PRODUCT_VENDOR_PROPERTIES", "ro.zygote=zygote64")]
    optional = ("PRODUCT_VENDOR_PROPERTIES", "ro.zygote?=zygote32")
    require(
        zygotes == match or (not is_los and zygotes == match + [optional]),
        "Цель должна соответствовать zygote64 на PLE110",
    )
    if is_los:
        required_packages.extend(["LineageParts", "Seedvault", "Aperture"])
    for package in required_packages:
        require(package in packages, f"Модуль {package} отсутствует в списке продукта")
    props = [
        v
        for k in PROPERTY_VARS
        for v in values[k].split()
        if v.startswith(("ro.sf.lcd_density=", "ro.sf.lcd_density?="))
    ]
    require(
        props == ["ro.sf.lcd_density=560"] and props[0] in values["PRODUCT_PRODUCT_PROPERTIES"].split(),
        "Неоднозначная плотность дисплея",
    )
    return {
        "target": f"{product}-{release}-{flavor}",
        "values": expected,
        "lineage_version": values["LINEAGE_VERSION"] if is_los else None,
        "selected_modules": required_packages,
        "total_product_entries": len(packages),
        "module_list_sha256": sha("\n".join(sorted(packages)).encode()),
        "default_locale": "ru_RU",
        "density_source": "PRODUCT_PRODUCT_PROPERTIES",
    }


def collect(folder, prefix, profile, variants=VARIANTS):
    require(re.fullmatch(r"[A-Za-z0-9_-]+", prefix), "Недопустимое имя набора журналов")
    results = {}
    for variant in variants:
        item = hashes(variant, contents(variant, profile))
        item["evaluated"] = {}
        for flavor in FLAVORS:
            log = folder / f"{prefix}-{variant}-{flavor}.log"
            require(
                log.is_file() and log.stat().st_size <= 1024 * 1024, "Нет небольшого журнала " + log.name
            )
            item["evaluated"][flavor] = validate(log.read_text(encoding="utf-8"), variant, flavor)
        results[variant] = item
    return {
        "format": "ple110-android-product-v1",
        "stage": "lunch and dumpvars",
        "device_inspected": False,
        "image_compilation_tested_by_this_check": False,
        "targets": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--prefix", default="pick")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--variant", choices=[*VARIANTS, "both"], default="both")
    args = parser.parse_args()
    try:
        data = collect(
            args.logs, args.prefix, args.profile, VARIANTS if args.variant == "both" else [args.variant]
        )
        print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True))
    except OSError as error:
        parser.exit(1, f"Не удалось прочитать файлы проверки · {type(error).__name__}\n")
    except (ValueError, KeyError) as error:
        parser.exit(1, f"Ошибка · {error}\n")


if __name__ == "__main__":
    main()
