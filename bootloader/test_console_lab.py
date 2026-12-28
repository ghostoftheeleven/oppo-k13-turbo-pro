# SPDX-License-Identifier: GPL-2.0-only
"""Reconcile observations and exercise the control protocol without running QEMU."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bootloader.console_lab import inputs, run, virt

FASTBOOT = "reboot,fastboot"


def report(name):
    return json.loads((inputs.REPORTS / f"{name}.json").read_bytes())


class PublishedSeries(unittest.TestCase):
    def test_scope_and_components(self):
        data = report("intermediate-kernel")
        self.assertEqual(data["format"], "ple110-intermediate-kernel-1")
        for field in (
            "bootloader_executed",
            "device_accessed",
            "real_android_boot",
            "disk_attached",
        ):
            self.assertIs(data[field], False)
        for field in (
            "cause_of_return",
            "intermediate_kernel_on_phone",
            "bootloader_entry",
            "unlock_ability",
            "oppo_approval",
        ):
            self.assertIsNone(data[field])
        self.assertIs(data["reason_inputs_synthetic"], True)
        profiles = data["samples"]
        self.assertCountEqual(profiles, ["a28", "c58"])
        self.assertEqual(profiles["a28"]["cases"], profiles["c58"]["cases"])
        modules = {
            "a28": "2eea2276fa3190f16ddb5fd6983b60e640c89e915cdb05eeae7ab1e942dcc314",
            "c58": "0d0acd050aee5b44e03ebb2dfe84698f0a026ec7c5bb302b6ea8f0ebd70b7eb4",
        }
        for build, series in profiles.items():
            self.assertEqual(series["console_module_sha256"], modules[build])
            self.assertEqual(
                series["warnings"], {"permissive_audit": True, "btf_mismatch": build == "c58"}
            )
            for other in ("bootstat", "previous-console"):
                baseline = report(other)["samples"][build]
                for field in ("kernel_sha256", "system_files_sha256"):
                    self.assertEqual(series[field], baseline[field])

    def test_controls_for_each_route(self):
        starts = resets = cases = 0
        for build, sample in report("intermediate-kernel")["samples"].items():
            old = report("bootstat")["samples"][build]["cases"]
            paired = report("previous-console")["samples"][build]["cases"]
            self.assertCountEqual(sample["cases"], inputs.FIXTURES)
            for name, routes in sample["cases"].items():
                self.assertCountEqual(routes, ["direct", "paused_reset", "intermediate"])
                for route, row in routes.items():
                    with self.subTest(build=build, name=name, route=route):
                        extra = route == "intermediate"
                        self.assertEqual(row["guest_starts"], 3 if extra else 2)
                        self.assertEqual(row["qmp_resets"], 1 if route == "direct" else 2)
                        self.assertEqual(
                            row["previous_consoles"],
                            ["origin", "intermediate"] if extra else ["origin"],
                        )
                        self.assertIs(row["last_console_has_target"], not extra)
                        # The third boot has a nonempty console *without* the initial target.
                        # Compare it to the old no-console control, never to the first trace.
                        ref = old[name] if extra else paired[name]["bootstat"]
                        self.assertEqual({**row["input"], "console_target": ""}, ref["input"])
                        for k in ref.keys() - {"input"}:
                            self.assertEqual(row[k], ref[k])
                        starts += row["guest_starts"]
                        resets += row["qmp_resets"]
                        cases += 1
        self.assertEqual((cases, starts, resets), (30, 70, 50))

    def test_which_inputs_reproduce_all_three_fields(self):
        fields = ("ro_after_record", "sys_reason", "sys_last")
        for sample in report("intermediate-kernel")["samples"].values():
            matches = {
                (name, route, row["boot_reason_id"], row["system_boot_reason_id"])
                for name, routes in sample["cases"].items()
                for route, row in routes.items()
                if all(row[field] == FASTBOOT for field in fields)
            }
            self.assertEqual(
                matches,
                {
                    ("retained_file", "intermediate", 0, 196),
                    ("retained_property", "intermediate", 0, 196),
                    ("early_fastboot", "intermediate", 196, 196),
                },
            )
            self.assertEqual(
                sample["cases"]["history_only"]["intermediate"]["sys_reason"], "reboot"
            )
            self.assertEqual(
                sample["cases"]["updated_file"]["intermediate"]["sys_reason"], "bootloader"
            )


def synthetic_log():
    start = [
        b"Kernel command line: console=ttyAMA0 ple110_console_lab=1",
        run.FIRST,
        run.STORE,
        run.LOADED,
    ]
    return b"\r\n".join(
        [
            *start,
            b"K13LAB_ORIGIN",
            run.RESTART,
            *start,
            b"K13LAB_" + run.PRIOR,
            b"K13LAB_INTERMEDIATE",
            b"K13LAB_READY",
            *start,
            b"K13LAB_" + run.REPLACED,
            b"K13LAB_MEASURE",
            b"K13LAB_INPUT early= file=reboot,fastboot property=",
            b"K13LAB_SET raw= system=reboot,fastboot last=reboot,fastboot",
            b"K13LAB_END raw=reboot,fastboot system=reboot,fastboot last=reboot,fastboot",
            b"K13LAB_HISTORY reboot,fastboot|reboot,fastboot|reboot,fastboot|",
            b"K13LAB_CODES raw=0 system=196",
            run.POWER,
        ]
    )


class Parser(unittest.TestCase):
    def test_synthetic_sequence(self):
        row = run.inspect(synthetic_log(), 2, "retained_file", "intermediate")
        saved = report("intermediate-kernel")["samples"]["c58"]
        self.assertEqual(row, saved["cases"]["retained_file"]["intermediate"])

    def test_refuse_cross_boot_mixing_or_wrong_routes(self):
        log = synthetic_log()
        for bad in (
            log + log,
            log.replace(run.FIRST, b"", 1),
            log.replace(run.STORE, b"", 1),
            log.replace(run.RESTART, b"reboot: Restarting system"),
            log.replace(run.PRIOR, run.REPLACED),
            log.replace(run.REPLACED, run.PRIOR),
            log.replace(b"K13LAB_READY", b"K13LAB_READY\nK13LAB_MEASURE"),
            log.replace(b"K13LAB_MEASURE", b""),
            log.replace(b"K13LAB_CODES", b"K13LAB_CODES extra"),
            log.replace(run.POWER, b""),
            log.replace(b"K13LAB_END", b"K13LAB_END\nK13LAB_END"),
            log.replace(b"raw=0 system=196", b"raw=0 system=196 extra"),
            log.replace(b"reboot,fastboot|", b"reboot|", 1),
            log + b"Kernel panic",
            log + b"K13LAB_FAILURE",
        ):
            with self.assertRaises(ValueError):
                run.inspect(bad, 2, "retained_file", "intermediate")
        for args in (
            (1, "retained_file", "intermediate"),
            (2, "early_fastboot", "intermediate"),
            (2, "retained_file", "paused_reset"),
            (2, "other", "intermediate"),
        ):
            with self.assertRaises(ValueError):
                run.inspect(log, *args)

    def test_no_private_content_in_errors(self):
        private = b"FAKE_PRIVATE_VALUE"
        with self.assertRaises(ValueError) as err:
            run.inspect(
                synthetic_log().replace(b"file=reboot,fastboot", b"file=" + private),
                2,
                "retained_file",
                "intermediate",
            )
        self.assertNotIn(private.decode(), str(err.exception))
        with (
            patch.object(run, "compare", side_effect=OSError(private)),
            redirect_stderr(io.StringIO()) as errors,
            redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit) as halt,
        ):
            run.main(["--stock", "nowhere"])
        self.assertEqual(halt.exception.code, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertNotIn(private.decode(), errors.getvalue())


class Isolation(unittest.TestCase):
    def test_bounded_guest_options(self):
        path = Path("/tmp/fixture")
        for fixture in inputs.FIXTURES:
            args = virt.command(Path("/usr"), path, fixture)
            self.assertEqual(args[0], "bwrap")
            self.assertIn("--unshare-all", args)
            self.assertNotIn("--bind", args)
            self.assertNotIn("--share-net", args)
            self.assertEqual(
                args[args.index("/guest") - 2 : args.index("/guest")], ["--ro-bind", path]
            )
            self.assertEqual(args[args.index("-nic") + 1], "none")
            self.assertEqual(args[args.index("-qmp") + 1], "stdio")
            for unwanted in ("-drive", "-blockdev", "-device", "-usb", "adb", "fastboot"):
                self.assertNotIn(unwanted, args)
            boot = args[args.index("-append") + 1]
            self.assertEqual("androidboot.bootreason=" in boot, fixture == "early_fastboot")
        with patch("subprocess.Popen") as start, self.assertRaises(ValueError):
            virt.observe(path, path, "retained_file", "bad")
        start.assert_not_called()

    def test_reject_bad_inputs_before_qemu(self):
        with tempfile.TemporaryDirectory() as work, patch("subprocess.run") as exec_tool:
            tmp = Path(work)
            stock = tmp / "c58"
            stock.mkdir()
            (stock / "boot.img").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                inputs.prepare(stock, "c58", tmp)
            (tmp / "linked").symlink_to(stock)
            with self.assertRaises(ValueError):
                inputs.prepare(tmp / "linked", "c58", tmp)
            with self.assertRaises(ValueError):
                inputs.write_case(tmp, b"stub", "bogus")
            self.assertFalse((tmp / "init.cpio").exists())
            exec_tool.assert_not_called()

    def test_guest_requires_virtual_board_and_read_only_console(self):
        source = (inputs.HERE / "guest.sh").read_text()
        for guard in (
            "linux,dummy-virt",
            "ple110_console_lab=1",
            "K13_DISKLESS_GUEST",
            "qcom_dynamic_ramoops",
            "pstore ro,",
        ):
            self.assertLess(source.index(guard), source.index("exec /system/bin/reboot"))
        self.assertNotIn('> "$C"', source)
        self.assertNotIn("setprop ro.boot.", source)
        self.assertIn("pstore ro nodev noexec nosuid", (inputs.HERE / "guest.rc").read_text())


class QMP(unittest.TestCase):
    def monitor(self):
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=Mock(), stderr=Mock())
        return virt.Monitor(proc, Mock())

    def test_reset_requires_a_stopped_guest_on_both_sides(self):
        for first, last in ((True, False), (False, True), (False, False)):
            mon = self.monitor()
            mon.events = [
                {"event": "RESET", "data": {"reason": "host-qmp-system-reset", "guest": False}}
            ]
            with patch.object(
                mon, "request", side_effect=[{"running": first}, {}, {"running": last}]
            ) as cmd:
                if first or last:
                    self.assertRaises(ValueError, mon.reset_stopped)
                    self.assertEqual(mon.resets, 0)
                    if first:
                        self.assertEqual(cmd.call_count, 1)
                else:
                    mon.reset_stopped()
                    self.assertEqual(mon.resets, 1)

    def test_wrong_event_source_and_response_id(self):
        mon = self.monitor()
        for data in (
            {"guest": True, "reason": "host-qmp-system-reset"},
            {"guest": False, "reason": "guest-reset"},
            {},
        ):
            mon.events = [{"event": "RESET", "data": data}]
            self.assertRaises(ValueError, mon.event, "RESET", "host-qmp-system-reset")
        mon.messages = [{"return": {}, "id": 42}]
        self.assertRaises(ValueError, mon.request, "query-status")
        mon.deadline = 0
        self.assertRaises(ValueError, mon.wait, lambda: False)

    def test_events_are_separate_from_split_qmp_replies(self):
        mon = self.monitor()
        stdout = SimpleNamespace(fileobj=mon.proc.stdout, fd=1)
        stderr = SimpleNamespace(fileobj=mon.proc.stderr, fd=2)
        mon.io.select.side_effect = [[(stdout, 1)], [(stderr, 1), (stdout, 1)]]
        with patch.object(
            virt.os,
            "read",
            side_effect=[
                b'{"event":"STOP"}\r\n{"id":',
                b"K13LAB_READY\n",
                b'1,"return":{"running":false}}\r\n',
            ],
        ):
            self.assertEqual(mon.request("query-status"), {"running": False})
        mon.event("STOP")
        self.assertIn(virt.READY, mon.serial)


if __name__ == "__main__":
    unittest.main()
