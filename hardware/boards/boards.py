#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""PLE110 development DTB/DTBO generator. No device, update or partition operations."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import board_profile as p
import boot_index
import compiler
import host_tools
import inputs
import panels
import validation
from fdt import read_limited, require

SCHEMA = "ple110.dts.validation.v1"
RUN = re.compile(r"run-[a-z0-9_]{8,32}\Z")


def private_path(path):
    absolute = path.expanduser().absolute()
    resolved = absolute.resolve()
    require(
        all(part.casefold() != "dist" for part in (*absolute.parts, *resolved.parts)),
        "Каталог dist зарезервирован для публикации. Выберите приватную папку.",
    )
    require(
        resolved != Path(resolved.anchor) and not absolute.is_symlink(), "Нужен отдельный каталог."
    )
    return resolved


def prepare_workspace(path):
    work = private_path(path)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(work.is_dir(), "Нет рабочего каталога")
    return work


def source_id():
    return compiler.digest((p.HERE / "inputs.lock.json").read_bytes())


def latest(work):
    name = read_limited(inputs.check_subpath(work, "latest"), 128).decode("ascii").strip()
    require(RUN.fullmatch(name), "Некорректный номер сборки. Повторите build.")
    root = inputs.check_subpath(work, "build")
    run = inputs.check_subpath(root, name)
    require(run.is_dir(), "Сборка не найдена")
    for part in ("out", "check", "report.json"):
        inputs.check_subpath(run, part)
    return run


def mark_ready(work, run):
    require(RUN.fullmatch(run.name), "Некорректная рабочая папка")
    target = inputs.check_subpath(work, "latest")
    if target.exists():
        require(
            RUN.fullmatch(read_limited(target, 128).decode("ascii").strip()),
            "Файл latest уже занят",
        )
    with tempfile.NamedTemporaryFile(dir=work, mode="w", delete=False, encoding="ascii") as file:
        file.write(run.name + "\n")
    os.replace(file.name, target)


def build(work, clang):
    lock = inputs.manifest()
    base = inputs.check_subpath(work, "build")
    base.mkdir(exist_ok=True, mode=0o700)
    run = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    print("Приватная сборка ·", run, flush=True)
    roots = inputs.snapshot(lock, work, run / "input")
    host_tools.build(roots, run / "tools")
    print("Сборка трёх DTB, одного DTBO и исходного варианта для сравнения", flush=True)
    driver = compiler.Compiler(roots, run / "tools", run / "obj", clang)
    recipe = driver.compile_all(run / "out", baseline=True)
    require(driver.deps == lock["units"], "Изменился список зависимостей Clang")
    validation.apply_android(run)
    report = {
        "schema": SCHEMA,
        "experimental": True,
        "tested_on_phone": False,
        "source_lock_sha256": source_id(),
        "inventory": inputs.license_counts(lock),
        **recipe,
        **validation.review(run),
    }
    (run / "report.json").write_text(validation.stringify(report), encoding="utf-8")
    mark_ready(work, run)
    return report


def verify(work, reference=None):
    lock = inputs.manifest()
    run = latest(work)
    report = json.loads(read_limited(run / "report.json", 1 << 20))
    require(
        report["schema"] == SCHEMA
        and report["experimental"] is True
        and report["tested_on_phone"] is False,
        "Неверный формат отчёта",
    )
    require(
        report["source_lock_sha256"] == source_id()
        and report["inventory"] == inputs.license_counts(lock),
        "Изменился набор исходников. Повторите build.",
    )
    inputs.snapshot(lock, work)
    info = validation.review(run)
    require(
        all(report.get(key) == value for key, value in info.items()),
        "Отчёт расходится с результатами, повторите build",
    )
    if reference is not None:
        report["comparison"] = validation.compare_reference(run / "out", reference)
    return run, report


def export(run, target):
    """Create one new private directory. Never replace files or emit merged trees."""
    out = private_path(target)
    require(
        out.parent.is_dir() and not out.exists(), "Нужен новый каталог в уже существующей папке"
    )
    files = {
        name: validation.checked_bytes(run / "out" / name, digest)
        for name, digest in p.EXPECTED.items()
    }
    out.mkdir(mode=0o700)
    created = []
    try:
        for name, raw in files.items():
            path = out / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created.append(path)
            with os.fdopen(fd, "wb") as file:
                file.write(raw)
            validation.checked_bytes(path, p.EXPECTED[name])
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        out.rmdir()
        raise
    return out


def check_export(folder):
    """Independent check for a private product source folder; no build cache needed."""
    folder = private_path(folder)
    require(
        folder.is_dir() and {item.name for item in folder.iterdir()} == set(p.EXPECTED),
        "Ожидаются только три базы и одно наложение в отдельной папке",
    )
    for name, sha in p.EXPECTED.items():
        validation.checked_bytes(folder / name, sha)


def summary(report):
    print("PLE110 · экспериментальная сборка для разработки")
    for name, info in report["local_files"].items():
        print(name, "·", info["bytes"], "байт ·", info["sha256"])
    warnings = sum(
        group["warnings"]
        for name, group in report["dtc"].items()
        if not name.startswith("original-")
    )
    print(f"3 × 2 проверок Android · 55 исправлений свойств · предупреждений dtc {warnings}")
    print("Физический запуск не проверялся. Не публикуйте собранные файлы без проверки лицензий.")
    if "comparison" in report:
        print("C.58 · четыре файла совпали побайтно при прямом сравнении")


def arguments(argv):
    parser = argparse.ArgumentParser(
        description="PLE110 · генератор описаний плат для разработки Linux / Android"
    )
    parser.add_argument(
        "--work", type=Path, default=p.DEFAULT_WORK, help="Приватная рабочая папка без dist"
    )
    commands = parser.add_subparsers(dest="operation", required=True)
    prep = commands.add_parser(
        "prepare", help="Подготовить исходники. Только эта команда может обращаться к сети"
    )
    prep.add_argument("--offline", action="store_true", help="Запретить загрузку")
    prep.add_argument(
        "--sources",
        type=Path,
        default=p.DEFAULT_KERNEL / "src",
        help="Локальные репозитории, имена из inputs.lock.json",
    )
    make = commands.add_parser(
        "build", help="Собрать и проверить без сети, заводские файлы не нужны"
    )
    make.add_argument("--clang", default="clang", help="Исполняемый файл Clang для препроцессора")
    test = commands.add_parser("verify", help="Проверить последнюю успешную сборку")
    test.add_argument(
        "--reference",
        type=Path,
        help="Дополнительно прочитать собственные vendor_dt10…12.dtb и dtbo.img C.58",
    )
    test.add_argument("--json", action="store_true", help="Полный отчёт в stdout")
    dst = commands.add_parser(
        "export", help="Сохранить три базы и одно наложение в новую приватную папку"
    )
    dst.add_argument("--out", type=Path, required=True)
    saved = commands.add_parser("check-export", help="Проверить папку проекта без доступа к кэшу")
    saved.add_argument("--dir", type=Path, required=True)
    show = commands.add_parser("matrix", help="Показать 21 допустимое сочетание идентификаторов")
    boot = commands.add_parser(
        "identify", help="Сопоставить два индекса Android со штатным порядком C.58"
    )
    boot.add_argument("--dtb-index", required=True, help="ro.boot.dtb_idx, десятичное значение")
    boot.add_argument("--dtbo-index", required=True, help="ro.boot.dtbo_idx, одна запись")
    boot.add_argument("--stock", type=Path, help="Сверить полные vendor_boot.img и dtbo.img C.58")
    boot.add_argument("--json", action="store_true")
    display = commands.add_parser(
        "panels", help="Проверить таблицы DFPS и сравнить с явно указанными режимами"
    )
    display.add_argument(
        "--mode",
        action="append",
        default=[],
        help="Например 1280x2800@119.88. Флаг можно повторить",
    )
    display.add_argument("--json", action="store_true")
    one = commands.add_parser("select", help="Сопоставить явные значения с профилем C.58")
    for name in ("soc", "hw", "project", "revision", "board", "pmic"):
        width = {"board": 2, "pmic": 8}.get(name)
        one.add_argument("--" + name, required=True, type=lambda value: int(value, 0), nargs=width)
    for sub in (show, one):
        sub.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    if args.operation == "identify":
        dtb = boot_index.index_number(args.dtb_index)
        dtbo = boot_index.index_number(args.dtbo_index)
        row = boot_index.identify(boot_index.reference(args.stock), dtb, dtbo)
        row["checked_images"] = args.stock is not None
        if args.json:
            print(validation.stringify(row), end="")
        else:
            boot_index.describe(row)
        return
    if args.operation == "check-export":
        check_export(args.dir)
        print("Четыре файла PLE110 совпадают с контрольными SHA-256 C.58")
        return
    if args.operation in ("matrix", "select"):
        rows = (
            p.matrix()
            if args.operation == "matrix"
            else [p.select(args.soc, args.revision, args.board, args.pmic, args.project, args.hw)]
        )
        if args.json:
            print(validation.stringify(rows if args.operation == "matrix" else rows[0]), end="")
        else:
            print("Проект 24067 · ревизия 0x10000 · плата 8 0 · PMIC 0 0 0 0 87 0 0 76")
            for row in rows:
                print(
                    f"{row['soc_id']} · {row['model']}{' APQ' if row['apq'] else ''} · HW {row['hw_id']} {row['hw_name']} · {row['dtb']} + {row['dtbo']}"
                )
            print("Матрица описаний. Не определяет вариант установленного оборудования.")
        return
    os.umask(0o077)
    work = prepare_workspace(args.work)
    if args.operation == "prepare":
        result = inputs.prepare(inputs.manifest(), work, args.sources, args.offline)
        print(f"Проверено {sum(result.values())} файлов, загружено {result.get('fetched', 0)}.")
    elif args.operation == "build":
        summary(build(work, args.clang))
    elif args.operation == "verify":
        _, report = verify(work, args.reference)
        if args.json:
            print(validation.stringify(report), end="")
        else:
            summary(report)
    elif args.operation == "export":
        run, _ = verify(work)
        out = export(run, args.out)
        print("Сохранены только 3 DTB и 1 DTBO ·", out)
        print(
            "Экспериментальные описания для локальной разработки. Запуск на устройстве не проверен."
        )
    elif args.operation == "panels":
        modes = [panels.observation(text) for text in args.mode]
        _, report = verify(work)
        data = {
            "video_panels": report["video_panels"],
            "observations": modes,
            "detected_panel": None,
        }
        if args.json:
            print(validation.stringify(data), end="")
        else:
            panels.present(data)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f"Ошибка · {exc}", file=sys.stderr)
        sys.exit(2)
