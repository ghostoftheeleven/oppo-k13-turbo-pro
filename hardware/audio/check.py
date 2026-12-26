#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""PLE110 C.58 offline audio and cooling integration checks."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from common import formatted, read_json, require
from native import NATIVE_FILES, check_legacy, check_projection, native_check
from stage import QTI_CONTEXT, audit
from stock import BUILD, ENABLED, PINNED_FILES, VA_SYSTEM, inspect_stock

SCHEMA = "ple110.hardware.v1"


def fresh(stock, sdk, los, workspace):
    if workspace:
        workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ple110-audio-", dir=workspace) as tmp:
        work = Path(tmp).resolve()
        result, data = inspect_stock(stock, work, sdk)
        raw = {"schema": SCHEMA, "stock": result}
        if los:
            raw["native"] = native_check(los, sdk, work, data, result["audio"])
    return raw


def verify(report):
    """Report consistency. This never implies a live device or HAL pass."""
    require(report["schema"] == SCHEMA and report["stock"]["build"] == BUILD, "Неверная база")
    stock = report["stock"]
    require(
        stock["pinned_files"] == PINNED_FILES and all(stock["file_markers"].values()),
        "Изменились разделы C.58",
    )
    properties = stock["audio"]["settings"]["declarations"]
    require(
        properties["system/build.prop"][VA_SYSTEM] == ["1", "1"]
        and properties["system_ext/etc/build.prop"][ENABLED] == ["true"],
        "Изменились свойства звука",
    )
    require(
        not any(stock["hal"]["sku_selection"]["odm_main_files"].values()), "Изменилось описание SKU"
    )
    require(
        stock["cooling"]["mode_count"] == 16
        and stock["cooling"]["node_counts"] == {"boot": 5, "post-fs-data": 2},
        "Описание вентилятора",
    )
    pal = stock["audio"]["pal"]["odm"]
    require(
        pal["pal_links_to_mixer"] == pal["pal_snd_names_excluding_none"] == 55
        and pal["config_params"]["fan_support"] == "true",
        "Связи PAL и вентилятора",
    )
    require(
        stock["audio"]["pal"]["odm_names_missing_in_mtp"] == {"tuna_mtp": 17, "tuna7_mtp": 17}
        and stock["audio"]["effects"]["odm"]["unresolved"]
        == [{"name": "libasphere.so", "referenced": True}],
        "Изменились результаты сравнения микшеров или эффектов",
    )
    if "native" in report:
        native = report["native"]
        require(
            set(native["policies"]) == {"tuna", "tuna_qssi", "odm", "generic"}
            and native["compiler_inputs"] == read_json("lineage.lock.json")["native_dependencies"]
            and sum(v["bluetooth_variants"] for v in native["selection"]) == 128,
            "Контрольная матрица",
        )
        for key, obj in native["policies"].items():
            check_legacy(obj, stock["audio"]["xml"][key])
        ext = native["adapter"]
        require(
            native["source_files_pinned"] == NATIVE_FILES
            and ext["va_contexts_match"]
            and ext["service_context"] == QTI_CONTEXT
            and ext["compiler_inputs"] == read_json("lineage.lock.json")["adapter_dependencies"]
            and ext["qti"]["roundtrips"] == 2
            and ext["qti"]["returned"] == 8
            and ext["qti"]["le"] == ext["qti"]["a2dp"] == ext["example"]["returned"] == 0,
            "Проверка аудиопараметров",
        )
        require(
            native["policies"]["odm"]["x_unknown"] == 28
            and native["policies"]["odm"]["convertible_groups"] == 0
            and native["policies"]["tuna"]["convertible_groups"] == 14,
            "Проверка громкости",
        )
        for part, count in (("vendor", 55), ("odm", 52)):
            projected = native["projection"][part]
            for kind in ("core", "all", "nodefault"):
                check_projection(projected[kind], stock["audio"]["primary"][part], kind)
            require(
                projected["all"]["posted_ports"] == count
                and projected["all"]["default"] == "speaker"
                and projected["all"]["used_aidl"] == 1
                and projected["nodefault"]["default"] == "none",
                "Проверка AIDL",
            )


def describe(data, reference):
    stock = data["stock"]
    summary = [
        f"{BUILD} · " + ("Сохранённые результаты" if reference else "Проверка локальных файлов"),
        "Телефон, драйверы и службы HAL не запускались.",
        f"Проверяемых входов C.58 — {stock['pinned_files']}. Описаний IModule — {len(stock['hal']['standard_audio_instances'])}.",
        "PAL · 55 из 55 имён в штатном микшере, 17 отсутствуют в каждом эталонном MTP.",
        "ODM · fan_support включён в таблице звука, управление из LineageOS не подтверждено.",
        "Эффекты · libasphere.so не найдена в обычных 64-битных каталогах soundfx.",
    ]
    if "native" in data:
        summary.extend(["", "XML                Входы  Выходы  По умолчанию   Группы AIDL"])
        for name, obj in data["native"]["policies"].items():
            summary.append(
                f"{name:<18} {obj['attached_in']:>4} {obj['attached_out']:>7}  {obj['default']:<14} {obj['convertible_groups']:>2}/14"
            )
        summary.extend(
            [
                "В ODM 28 кривых с категориями вне проверенной схемы AIDL.",
                "Модель primary через Android Parcel и APM",
            ]
        )
        for part, plans in data["native"]["projection"].items():
            obj = plans["all"]
            summary.append(
                f"  {part:<7} порты {obj['posted_ports']} · профили {obj['posted_profiles']} · маршруты {obj['routes']} · {obj['default']}"
            )
        summary.append(
            "XML и модель primary проверяются отдельно. Фактический ответ IConfig неизвестен."
        )
        summary.extend(
            [
                "Адаптер параметров · QTI сохранил 8 из 8 пар, пример AOSP — 0 из 8.",
                "Для перенастройки Bluetooth A2DP и LE оба вернули пустой набор.",
            ]
        )
    if "product" in data:
        p = data["product"]
        summary.extend(
            [
                "",
                f"PRODUCT_OUT · init {p['init_files']}, VINTF {p['vintf_files']}, совпадений служб {len(p['duplicates'])}.",
            ]
        )
        q = p["adapter"]
        summary.append(
            f"Расширение звука · {q['enable_property']} · служб QTI с интерфейсом {q['qti_service_with_interface']} · VA AOSP {q['va_aosp_property']}"
        )
        summary.extend("Дублирование · " + n for n in p["duplicates"])
        summary.extend("Проверить · " + n for n in p["review"])
    return "\n".join(summary)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Сверка звука и охлаждения PLE110 по локальным образам C.58. Без аргументов показывает сохранённый результат."
    )
    parser.add_argument("--stock", type=Path, help="Каталог с образами C.58 в формате EROFS")
    parser.add_argument("--sdk", type=Path, help="Android SDK 36 c Build Tools 36.0.0")
    parser.add_argument("--lineage", type=Path, help="Корень исходников LineageOS 23.2")
    parser.add_argument(
        "--native", action="store_true", help="Собрать и выполнить пробы на компьютере"
    )
    parser.add_argument(
        "--product-out", type=Path, help="Проверить три развёрнутых каталога целевой сборки"
    )
    parser.add_argument(
        "--work", type=Path, help="Родитель временной папки, без записи в исходные деревья"
    )
    parser.add_argument("--json", action="store_true", help="Машиночитаемые результаты")
    args = parser.parse_args(argv)
    if bool(args.sdk) != bool(args.stock):
        parser.error("--stock и --sdk указываются вместе")
    if args.native and not (args.stock and args.lineage):
        parser.error("--native требует --stock, --sdk и --lineage")
    if args.lineage and not args.native:
        parser.error("--lineage применяется только к --native")
    if args.work and not args.stock:
        parser.error("--work используется при --stock")
    try:
        if args.stock:
            inputs = [p.resolve() for p in (args.stock, args.sdk, args.lineage) if p]
            protected = [*inputs]
            if args.product_out:
                protected.append(args.product_out.resolve())
            workspace = (args.work or Path(tempfile.gettempdir())).resolve()
            require(
                not any(workspace.is_relative_to(p) for p in protected),
                "Временная папка внутри входного дерева",
            )
            result = fresh(inputs[0], inputs[1], inputs[2] if args.native else None, workspace)
        else:
            result = read_json("report.json")
        verify(result)
        if args.product_out:
            result["product"] = audit(args.product_out, result["stock"])
        if args.json:
            print(formatted(result), end="")
        else:
            print(describe(result, not args.stock))
        return 3 if result.get("product", {}).get("duplicates") else 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        ET.ParseError,
        subprocess.TimeoutExpired,
        zipfile.BadZipFile,
    ) as exc:
        print("Проверка остановлена · " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
