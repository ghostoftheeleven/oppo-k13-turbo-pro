# SPDX-License-Identifier: GPL-2.0-only
"""Compare saved consoles after one reset, two stopped resets or an intervening kernel."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bootloader.console_lab import inputs, virt
from bootloader.oemlock.inventory import InventoryError, need

FIRST = b"init: init first stage started!"
STORE = b"pstore: Registered ramoops"
LOADED = b"Loaded 1 modules from /lib/modules"
RESTART = b"reboot: Restarting system with command 'bootloader'"
POWER = b"reboot: Power down"
PRIOR = b"PRIOR origin=1 middle=0 restart=1 target=1"
REPLACED = b"PRIOR origin=0 middle=1 restart=0 target=0"
VALUE = rb"(bootloader|reboot|reboot,fastboot)"
PROPS = rb" raw=(|bootloader|reboot|reboot,fastboot) system=" + VALUE + b" last=" + VALUE


def marks(boot):
    return re.findall(rb"K13LAB_([^\r\n]+)", boot)


def inspect(log, resets, fixture, route):
    """Keep only enumerated observations. The previous reports supply inputs, never outputs."""
    need(fixture in inputs.FIXTURES and route in inputs.ROUTES, "Неизвестный опыт")
    extra = route == "intermediate"
    need(resets == (1 if route == "direct" else 2), "Неверное число сбросов")
    prefix, *boots = log.split(b"Kernel command line: ")
    need(not marks(prefix) and len(boots) == 2 + extra, "Другая последовательность загрузок")
    for bad in (
        b"Kernel panic",
        b"Unknown symbol",
        b"module verification failed",
        b"K13LAB_FAILURE",
    ):
        need(bad not in log, "Ошибка гостевой системы")
    for boot in boots:
        args = boot.partition(b"\n")[0].split()
        early = [a for a in args if a.startswith(b"androidboot.bootreason=")]
        expected = (
            [b"androidboot.bootreason=reboot,fastboot"] if fixture == "early_fastboot" else []
        )
        need(b"ple110_console_lab=1" in args and early == expected, "Непредвиденные параметры ядра")
        need(
            boot.count(FIRST) == 1 and b"K13LAB_" in boot,
            "Нет первого этапа init или отметки опыта",
        )
        need(boot.count(STORE) == boot.count(LOADED) == 1, "Не подтверждена регистрация консоли")
        need(
            boot.index(FIRST) < boot.index(STORE) < boot.index(LOADED) < boot.index(b"K13LAB_"),
            "Порядок загрузки",
        )
    need(
        marks(boots[0]) == [b"ORIGIN"]
        and log.count(b"reboot: Restarting system") == 1
        and boots[0].find(RESTART) > boots[0].index(b"K13LAB_ORIGIN"),
        "Не подтверждена исходная цель",
    )
    second = [PRIOR, b"INTERMEDIATE", b"READY"]
    if extra:
        need(marks(boots[1]) == second, "Неоднозначный промежуточный старт")
    rows = marks(boots[-1])
    start = ([REPLACED] if extra else second) + [b"MEASURE"]
    need(len(rows) == len(start) + 5 and rows[: len(start)] == start, "Неверная запись pstore")
    need(
        log.count(POWER) == 1
        and b"K13LAB_CODES" in boots[-1]
        and boots[-1].find(POWER) > boots[-1].index(b"K13LAB_CODES"),
        "Нет штатного завершения",
    )
    raw, first, final, history, codes = rows[-5:]
    params = re.fullmatch(
        rb"INPUT early=(|reboot,fastboot) file=(|bootloader|reboot,fastboot) property=(|reboot,fastboot)",
        raw,
    )
    before = re.fullmatch(b"SET" + PROPS, first)
    after = re.fullmatch(b"END" + PROPS, final)
    pair = re.fullmatch(rb"CODES raw=([0-9]{1,3}) system=([0-9]{1,3})", codes)
    need(params and before and after and pair, "Неполный протокол bootstat")
    need(before[1] == params[1] and before.groups()[1:] == after.groups()[1:], "Изменились причины")
    recorded = history.removeprefix(b"HISTORY ").removesuffix(b"|").split(b"|")
    need(
        history.startswith(b"HISTORY ")
        and recorded == [after[2], b"reboot,fastboot", b"reboot,fastboot"],
        "Изменилась история",
    )
    return {
        "guest_starts": len(boots),
        "qmp_resets": resets,
        "previous_consoles": [
            "origin" if marks(boot)[0] == PRIOR else "intermediate" for boot in boots[1:]
        ],
        "last_console_has_target": b"target=1" in rows[0],
        "input": dict(
            zip(("early", "metadata", "persistent"), (v.decode() for v in params.groups()))
        ),
        "ro_after_set": before[1].decode(),
        "ro_after_record": after[1].decode(),
        "sys_reason": after[2].decode(),
        "sys_last": after[3].decode(),
        "history": [value.decode() for value in recorded],
        "boot_reason_id": int(pair[1]),
        "system_boot_reason_id": int(pair[2]),
    }


def sample(stock, prefix, build):
    with tempfile.TemporaryDirectory(prefix="ple110-") as work:
        temp = Path(work)
        base, data = inputs.prepare(stock / build, build, temp)
        virt.board(prefix, temp)
        cases = {}
        refs = json.loads((inputs.REPORTS / "bootstat.json").read_bytes())["samples"][build]
        warnings = {"btf_mismatch": False, "permissive_audit": False}
        for fixture in inputs.FIXTURES:
            # One immutable set of kernel, command line, ramdisk and DT per triplet.
            inputs.write_case(temp, base, fixture)
            runs = {}
            for route in inputs.ROUTES:
                serial, resets = virt.observe(prefix, temp, fixture, route)
                warnings["btf_mismatch"] |= b"BTF mismatch detected" in serial
                warnings["permissive_audit"] |= b"permissive=1" in serial
                runs[route] = inspect(serial, resets, fixture, route)
                need(
                    {**runs[route]["input"], "console_target": ""}
                    == refs["cases"][fixture]["input"],
                    "Набор входов отличается от контрольной серии",
                )
                print(build, fixture, route, runs[route]["sys_reason"], file=sys.stderr, flush=True)
            cases[fixture] = runs
        return {**data, "warnings": warnings, "cases": cases}


def compare(stock, prefix):
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {b: pool.submit(sample, stock, prefix, b) for b in ("a28", "c58")}
        samples = {b: task.result() for b, task in tasks.items()}
    return {
        "format": "ple110-intermediate-kernel-1",
        "device_accessed": False,
        "bootloader_executed": False,
        "real_android_boot": False,
        "disk_attached": False,
        "reason_inputs_synthetic": True,
        "cause_of_return": None,
        "intermediate_kernel_on_phone": None,
        "bootloader_entry": None,
        "unlock_ability": None,
        "oppo_approval": None,
        "samples": samples,
    }


def main(argv=None):
    cli = argparse.ArgumentParser(
        description="Сравнить два и три запуска Linux на QEMU virt без телефона.",
        allow_abbrev=False,
    )
    cli.add_argument("--stock", type=Path, required=True, help="Каталог с образами в a28/ и c58/")
    cli.add_argument(
        "--qemu-prefix",
        type=Path,
        default=Path("/usr"),
        help="Каталог с bin/qemu-system-aarch64 и lib/ (по умолчанию /usr)",
    )
    args = cli.parse_args(argv)
    try:
        report = compare(args.stock, args.qemu_prefix)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as err:
        # Never pass guest output, private paths or the host environment to the report.
        msg = str(err) if isinstance(err, InventoryError) else type(err).__name__
        cli.exit(1, f"Опыт не завершён: {msg}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    os.umask(0o077)
    main()
