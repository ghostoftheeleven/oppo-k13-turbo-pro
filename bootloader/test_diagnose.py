#!/usr/bin/env python3
"""Exercise the PLE110 diagnostic without any device or installed platform tools."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import diagnose as d

PRIVATE = "FICTIONAL_TEST_DEVICE"
DEVICE = PRIVATE + "    fastboot usb:1-3.2\n"
PREFIX = ("fastboot", "-s", "usb:1-3.2")


def inputs(build="c58", **overrides):
    b = d.PHONE["builds"][build]
    props = dict(
        zip(
            d.PROPS,
            [
                "PLE110",
                "OP5E03L1",
                b["ota"],
                b["display"],
                b["android"],
                b["security_patch"],
                "1",
                "locked",
                "green",
                "enforcing",
                "",
                str(b["vbmeta_bytes"]),
                b["vbmeta_sha256"],
            ],
        )
    )
    assert overrides.keys() <= props.keys()
    props.update(overrides)
    return "".join(v + "\r\n" for v in props.values())


class Android(unittest.TestCase):
    def test_switch_and_approval_unknown(self):
        for profile in ("a28", "c58"):
            info = d.adb_status(inputs(profile))
            self.assertEqual(info["build"], profile)
            self.assertEqual(info["vbmeta_reference"], "match")
            self.assertEqual(info["lock"], "locked")
            for name in ("unlock_ability", "oppo_approval", "oem_support_property", "switch_position"):
                self.assertEqual(info[name], "unknown")

    def test_no_inference_from_enabled_support(self):
        info = d.adb_status(inputs(**{"ro.oem_unlock_supported": "1"}))
        self.assertEqual(info["oem_support_property"], "1")
        self.assertEqual(info["lock"], "locked")
        self.assertEqual(info["unlock_ability"], "unknown")

    def test_status(self):
        for left, right, value in (
            ("0", "unlocked", "unlocked"),
            ("0", "locked", "conflict"),
            ("1", "unlocked", "conflict"),
            ("1", "", "unknown"),
            ("", "locked", "unknown"),
            ("2", "locked", "unknown"),
        ):
            self.assertEqual(d.current_lock(left, right), value)

    def test_unknown_firmware(self):
        for key in (
            "ro.build.version.release",
            "ro.build.display.id",
            "ro.build.version.ota",
            "ro.build.version.security_patch",
        ):
            info = d.adb_status(inputs(**{key: PRIVATE}))
            self.assertEqual(info["build"], "unknown")
            self.assertEqual(info["vbmeta_reference"], "unknown")
            self.assertNotIn(PRIVATE, json.dumps(info))

    def test_mismatched_vbmeta(self):
        for key, value, expected in (
            ("ro.boot.vbmeta.size", "16", "different"),
            ("ro.boot.vbmeta.digest", "a" * 64, "different"),
            ("ro.boot.vbmeta.digest", "", "unknown"),
        ):
            info = d.adb_status(inputs(**{key: value}))
            self.assertEqual(info["vbmeta_reference"], expected)
            self.assertEqual(info["oppo_approval"], "unknown")

    def test_other_devices(self):
        for raw in (
            inputs(**{"ro.product.model": "CPH2731"}),
            inputs(**{"ro.product.device": "OP5EE7L1"}),
            inputs() + "extra\n",
            inputs()[:-90],
            "partial\n",
        ):
            with self.assertRaises(d.Problem):
                d.adb_status(raw)

    def test_one_usb_query_only(self):
        fake = subprocess.CompletedProcess([], 0, inputs().encode(), PRIVATE.encode())
        with patch("subprocess.run", return_value=fake) as call, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(d.main(["--adb", "--json"]), 0)
        args = call.call_args.args[0]
        self.assertEqual(call.call_count, 1)
        self.assertEqual(args[:3], ("adb", "-d", "shell"))
        self.assertEqual(len(args), 4)
        self.assertEqual(len(d.PROPS), 13)
        for cmd in args[3].split(" && "):
            self.assertRegex(cmd, r"^getprop ro\.[a-z_.]+$")
            self.assertNotIn("serial", cmd)
        self.assertNotIn(PRIVATE, output.getvalue())

    def test_demo_never_calls_external_tool(self):
        with patch("subprocess.run") as call, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(d.main(["--demo", "--json"]), 0)
        call.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["mode"], "demo")

    def test_c58_usb_summary_matches_offline_replay(self):
        # Compare the complete public JSON shape, without keeping any raw device output.
        summary = Path(__file__).with_name("reports") / "adb-c58.json"
        with (
            patch.object(d, "execute", return_value=inputs("c58")) as fake,
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(d.main(["--adb", "--json"]), 0)
        fake.assert_called_once_with(d.ADB)
        self.assertEqual(out.getvalue(), summary.read_text(encoding="utf-8"))
        info = json.loads(out.getvalue())
        self.assertEqual(info["mode"], "adb")
        for field in ("switch_position", "oem_support_property", "unlock_ability", "oppo_approval"):
            self.assertEqual(info[field], "unknown")

    def test_extra_args_are_never_echoed(self):
        for args in (["--adb", "-s", PRIVATE], ["--demo", "--serial=" + PRIVATE], ["--ad"]):
            with (
                patch("subprocess.run") as call,
                redirect_stderr(io.StringIO()) as err,
                self.assertRaises(SystemExit) as failure,
            ):
                d.main(args)
            self.assertEqual(failure.exception.code, 2)
            call.assert_not_called()
            self.assertNotIn(PRIVATE, err.getvalue())

    def test_private_errors(self):
        for failure in (
            subprocess.TimeoutExpired([PRIVATE], 1),
            OSError(PRIVATE),
            subprocess.CompletedProcess([], 1, b"", PRIVATE.encode()),
            subprocess.CompletedProcess([], 0, b"\xff", b""),
            subprocess.CompletedProcess([], 0, b"X" * 8193, b""),
        ):
            with patch("subprocess.run", side_effect=[failure]), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(d.main(["--adb"]), 2)
            self.assertNotIn(PRIVATE, err.getvalue())


class Bootloader(unittest.TestCase):
    def probe(self, answers):
        attempts = []

        def run(args):
            attempts.append(args)
            return answers[len(attempts) - 1]

        info = d.fastboot_status(run)
        self.assertNotIn(PRIVATE, json.dumps(info) + repr(attempts))
        self.assertEqual(info["oppo_approval"], "unknown")
        self.assertEqual(info["lock"], "unknown")
        return info, attempts

    def test_fastbootd_stops_early(self):
        for reply, transport in (
            ("is-userspace: yes", "fastbootd"),
            ("unsupported", "unknown"),
            ("is-userspace: no\nis-userspace: yes", "unknown"),
        ):
            result, calls = self.probe([DEVICE, reply])
            self.assertEqual(result["transport"], transport)
            self.assertEqual(calls, [("fastboot", "devices", "-l"), PREFIX + ("getvar", "is-userspace")])

    def test_explicit_fastbootd_listing_cannot_identify_bootloader(self):
        for label in ("fastbootd", "FastbootD"):
            listing = f"{PRIVATE}\t{label} usb:1-3.2\r\n"
            for reply, expected in (
                ("is-userspace: yes\r\nFinished. Total time: 0.001s\r\n", "fastbootd"),
                ("is-userspace: no", "unknown"),
                ("is-userspace: yes\nis-userspace: no", "unknown"),
                ("unsupported", "unknown"),
                ("", "unknown"),
            ):
                with self.subTest(label=label, reply=reply):
                    result, calls = self.probe([listing, reply])
                    self.assertEqual(result["transport"], expected)
                    self.assertEqual(result["model"], "unknown")
                    self.assertEqual(result["unlock_ability"], "unknown")
                    self.assertNotIn(PRIVATE, d.render(result))
                    self.assertEqual(
                        calls, [("fastboot", "devices", "-l"), PREFIX + ("getvar", "is-userspace")]
                    )

    def test_fastbootd_requires_one_exact_local_listing(self):
        for text in (
            DEVICE + DEVICE.replace("fastboot ", "fastbootd "),
            PRIVATE + " fastbootd tcp:example",
            PRIVATE + " fastbootdd usb:1-3.2",
            PRIVATE + " fastbootd usb:1-3.2 extra",
            PRIVATE + " fastbootd usb:1-3.0",
            PRIVATE + " fastbootd",
        ):
            with self.subTest(text=text), self.assertRaises(d.Problem):
                self.probe([text])

    def test_no_known_phone(self):
        for devices in (
            "",
            DEVICE + DEVICE,
            PRIVATE + " fastboot tcp:example",
            PRIVATE + " fastboot",
            "????????????  no permissions",
        ):
            with self.assertRaises(d.Problem):
                self.probe([devices])
        with self.assertRaises(d.Problem):
            self.probe([DEVICE, "is-userspace: no", "product: sun"])

    def test_only_queries_status(self):
        for value in ("1", "0", "2", "yes"):
            lines = (
                f"(bootloader) get_unlock_ability: {value}\nOKAY [ 0.001s]\nFinished. Total time: 0.001s\n"
            )
            info, calls = self.probe([DEVICE, "is-userspace: no", "product: OP5E03L1", lines])
            self.assertEqual(info["unlock_ability"], value if value in {"0", "1"} else "unknown")
            self.assertEqual(
                calls,
                [
                    ("fastboot", "devices", "-l"),
                    PREFIX + ("getvar", "is-userspace"),
                    PREFIX + ("getvar", "product"),
                    PREFIX + ("flashing", "get_unlock_ability"),
                ],
            )

    def test_ambiguity(self):
        for reply in (
            "OKAY",
            "1",
            "(bootloader) ignored 1",
            "get_unlock_ability: 1\nget_unlock_ability: 0",
        ):
            info, _ = self.probe([DEVICE, "is-userspace: no", "product: PLE110", reply])
            self.assertEqual(info["unlock_ability"], "unknown")

    def test_unsupported_or_mixed_reports(self):
        for extra in ("is-userspace: yes (fastbootd)", "(bootloader) unsupported", "timeout", "READY"):
            info, calls = self.probe([DEVICE, "is-userspace: no\n" + extra])
            self.assertEqual(info["transport"], "unknown")
            self.assertEqual(len(calls), 2)
        for extra in ("get_unlock_ability: 0 (denied)", "unsupported", "unimplemented", "aborted"):
            info, _ = self.probe(
                [DEVICE, "is-userspace: no", "product: PLE110", "get_unlock_ability: 1\n" + extra]
            )
            self.assertEqual(info["unlock_ability"], "unknown")

    def test_only_usb_topology_is_reused(self):
        for suffix in (
            PRIVATE,
            "1-3:" + PRIVATE,
            "1-3.2:" + PRIVATE,
            "1-3." + PRIVATE,
            "1-3.0",
            "2-",
            "1-3.9.",
        ):
            with self.subTest(suffix=suffix), self.assertRaises(d.Problem):
                self.probe([PRIVATE + " fastboot usb:" + suffix])

    def test_fastboot_stderr(self):
        fake = subprocess.CompletedProcess([], 0, b"", b"(bootloader) get_unlock_ability: 1\n")
        with patch("subprocess.run", return_value=fake):
            self.assertIn("get_unlock_ability", d.execute(PREFIX + ("flashing", "get_unlock_ability")))
        fake.stderr += b"FAILED\n"
        with patch("subprocess.run", return_value=fake), self.assertRaises(d.Problem):
            d.execute(PREFIX + ("flashing", "get_unlock_ability"))


if __name__ == "__main__":
    unittest.main()
