# SPDX-License-Identifier: GPL-2.0-only
"""Drive only a new, diskless, isolated QEMU virt process over inherited pipes."""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
from pathlib import Path

from bootloader.console_lab.inputs import FIXTURES, HERE, ROUTES
from bootloader.oemlock.inventory import need

MIB = 1 << 20
READY = b"K13LAB_READY"


def command(prefix, temp, fixture=None):
    """Only the empty-machine DT dump has a writable host directory."""
    need(fixture is None or fixture in FIXTURES, "Неизвестный набор входов")
    # fmt: off
    box = [
        "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
        "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--ro-bind", Path("/lib").resolve(), "/lib",
        "--ro-bind", Path("/lib64").resolve(), "/lib64",
        "--ro-bind", (prefix / "bin/qemu-system-aarch64").resolve(), "/qemu/bin/qemu-system-aarch64",
        "--ro-bind", (prefix / "lib").resolve(), "/qemu/lib", "--setenv", "LD_LIBRARY_PATH", "/qemu/lib",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--chdir", "/tmp",
    ]
    machine = "virt,gic-version=3"
    if fixture is None:
        box.extend(["--bind", temp, "/out"])
        machine += ",dumpdtb=/out/base.dtb"
    else:
        box.extend(["--ro-bind", temp, "/guest"])
    args = [
        "--", "/qemu/bin/qemu-system-aarch64", "-machine", machine, "-cpu", "max",
        "-accel", "tcg,thread=single", "-m", "1024", "-smp", "2",
        "-no-user-config", "-nodefaults", "-nic", "none", "-display", "none", "-monitor", "none",
    ]
    if fixture is not None:
        boot = (
            "console=ttyAMA0 earlycon=pl011,0x9000000 rdinit=/init panic=-1 "
            "ple110_console_lab=1 loglevel=8 printk.devkmsg=on androidboot.slot_suffix=_b "
            "androidboot.dynamic_partitions=true androidboot.vbmeta.device_state=locked "
            "androidboot.flash.locked=1"
        )
        if fixture == "early_fastboot":
            boot += " androidboot.bootreason=reboot,fastboot"
        args.extend([
            "-kernel", "/guest/Image", "-dtb", "/guest/virt.dtb", "-initrd", "/guest/init.cpio",
            "-append", boot, "-serial", "file:/dev/stderr", "-S", "-qmp", "stdio",
            "-action", "reboot=shutdown,shutdown=pause",
        ])
    # fmt: on
    return box + args


def board(prefix, temp):
    out = temp / "dt"
    out.mkdir()
    for args in (
        command(prefix, out),
        ["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", out / "console.dtbo", HERE / "virt.dts"],
        ["fdtoverlay", "-i", out / "base.dtb", "-o", temp / "virt.dtb", out / "console.dtbo"],
    ):
        subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30)


class Monitor:
    """Consume both pipes concurrently. Never save a guest log or echo an arbitrary QMP error."""

    def __init__(self, process, selector):
        self.proc = process
        self.io = selector
        self.io.register(process.stdout, selectors.EVENT_READ)
        self.io.register(process.stderr, selectors.EVENT_READ)
        self.deadline = time.monotonic() + 150
        self.serial = bytearray()
        self.buffer = bytearray()
        self.events = []
        self.messages = []
        self.sequence = 0
        self.resets = 0

    def wait(self, ready):
        while not ready():
            remaining = self.deadline - time.monotonic()
            need(remaining > 0, "Истекло время ожидания виртуальной платы")
            available = self.io.select(remaining)
            need(available, "Истекло время ожидания виртуальной платы")
            for key, _ in available:
                data = os.read(key.fd, 65536)
                need(data, "QEMU прервал передачу данных")
                if key.fileobj is self.proc.stderr:
                    self.serial.extend(data)
                    need(len(self.serial) <= 4 * MIB, "Переполнение консоли")
                    need(
                        b"K13LAB_FAILURE" not in self.serial and b"Kernel panic" not in self.serial,
                        "Ошибка в гостевой системе",
                    )
                    continue
                self.buffer.extend(data)
                need(len(self.buffer) <= MIB, "Слишком длинное сообщение QMP")
                while b"\n" in self.buffer:
                    row, _, self.buffer = self.buffer.partition(b"\n")
                    packet = json.loads(row)
                    need(isinstance(packet, dict) and "error" not in packet, "Ошибка QMP")
                    if "event" in packet:
                        self.events.append(packet)
                    else:
                        self.messages.append(packet)
                    need(len(self.events) + len(self.messages) < 64, "Избыток сообщений QMP")

    def request(self, name, **args):
        self.sequence += 1
        packet = {"execute": name, "arguments": args, "id": self.sequence}
        self.proc.stdin.write(json.dumps(packet).encode("ascii") + b"\n")
        self.proc.stdin.flush()
        self.wait(lambda: self.messages)
        reply = self.messages.pop(0)
        need(reply.get("id") == self.sequence and "return" in reply, "Ответ на другую команду QMP")
        return reply["return"]

    def event(self, expected, reason=None):
        self.wait(lambda: self.events)
        packet = self.events.pop(0)
        need(packet["event"] == expected, "Нарушен порядок событий QMP: ожидалось " + expected)
        if reason:
            data = packet.get("data")
            need(
                isinstance(data, dict)
                and data.get("guest") is reason.startswith("guest-")
                and data.get("reason") == reason,
                "Другая причина остановки виртуальной платы",
            )

    def reset_stopped(self):
        status = self.request("query-status")
        need(isinstance(status, dict) and status.get("running") is False, "Плата ещё работает")
        self.request("system_reset")
        self.event("RESET", "host-qmp-system-reset")
        status = self.request("query-status")
        need(
            isinstance(status, dict) and status.get("running") is False,
            "Неожиданный запуск после сброса",
        )
        self.resets += 1

    def resume(self):
        self.request("cont")
        self.event("RESUME")

    def execute(self, route):
        need(route in ROUTES, "Неизвестная последовательность")
        self.wait(lambda: self.messages)
        need("QMP" in self.messages.pop(0), "Нет приветствия QMP")
        self.request("qmp_capabilities")
        self.resume()
        # Pause on the first guest restart so no guest CPU can race the second reset.
        self.event("SHUTDOWN", "guest-reset")
        self.event("STOP")
        self.request("set-action", reboot="reset")
        self.reset_stopped()
        if route == "paused_reset":
            self.reset_stopped()
        self.resume()
        self.wait(lambda: READY in self.serial or self.events)
        need(READY in self.serial and not self.events, "Нет подтверждения промежуточного старта")
        self.request("stop")
        self.event("STOP")
        need(b"K13LAB_MEASURE" not in self.serial, "Опоздание остановки QMP")
        if route == "intermediate":
            self.reset_stopped()
        self.resume()
        self.event("SHUTDOWN", "guest-shutdown")
        self.event("STOP")
        self.wait(lambda: b"reboot: Power down" in self.serial)
        need(not self.events and not self.messages, "Лишние события в конце опыта")
        self.request("quit")
        return bytes(self.serial), self.resets


def observe(prefix, temp, fixture, route):
    need(route in ROUTES, "Неизвестная последовательность")
    with (
        subprocess.Popen(
            command(prefix, temp, fixture),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc,
        selectors.DefaultSelector() as selector,
    ):
        try:
            data = Monitor(proc, selector).execute(route)
            need(proc.wait(timeout=10) == 0, "QEMU завершился с ошибкой")
            return data
        finally:
            if proc.poll() is None:
                proc.kill()
