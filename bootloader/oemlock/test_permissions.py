#!/usr/bin/env python3
"""Synthetic aapt2 fragments. No device, APKs or Android SDK required."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import permissions as p

PACKAGE = "com.android.settings"


def manifest(package=PACKAGE):
    return f'  E: manifest (line=1)\n    A: package="{package}"\n'


def permission(name="OEM_UNLOCK_STATE", tag="uses-permission", bits=None):
    data = f'    E: {tag} (line=2)\n      A: http://schemas.android.com/apk/res/android:name(0x01010003)="android.permission.{name}"\n'
    if bits is not None:
        data += f"      A: http://schemas.android.com/apk/res/android:protectionLevel(0x01010009)=0x{bits:08x}\n"
    return data


def expected_apps(build):
    out = {}
    for package, count in p.EXPECTED_COUNTS[build].items():
        declarations = p.TRACKED.copy() if package == "android" else {}
        requested = ["MANAGE_USER_OEM_UNLOCK_STATE", "OEM_UNLOCK_STATE"] if package == PACKAGE else []
        data = manifest(package)
        for name, bits in declarations.items():
            data += permission(name, "permission", bits)
        for name in requested:
            data += permission(name)
        data += permission("UNRELATED") * (count - len(requested))
        out[package] = p.tree(data, package)
    return out


class PermissionChecks(unittest.TestCase):
    def test_definitions_and_requests(self):
        data = (
            manifest()
            + permission("MANAGE_USER_OEM_UNLOCK_STATE", "permission", 18)
            + permission("UNRELATED")
            + permission()
        )
        self.assertEqual(
            p.tree(data, PACKAGE),
            {
                "uses_permission_entries": 2,
                "requested": ["OEM_UNLOCK_STATE"],
                "declared_levels": {"MANAGE_USER_OEM_UNLOCK_STATE": 18},
            },
        )

    def test_scoped_requests(self):
        for tag in ("uses-permission", "uses-permission-sdk-23", "uses-permission-sdk-m"):
            with self.subTest(tag=tag):
                data = (
                    manifest()
                    + permission("READ_OEM_UNLOCK_STATE", tag)
                    + permission("OTHER").replace("android.permission.OTHER", "org.test.OEM_UNLOCK_STATE")
                )
                result = p.tree(data, PACKAGE)
                self.assertEqual(result["requested"], ["READ_OEM_UNLOCK_STATE"])
                self.assertEqual(result["uses_permission_entries"], 2)

    def test_rejects_malformed_data(self):
        good = manifest() + permission()
        invalid = [
            "",
            manifest(),
            permission(),
            manifest("org.wrong") + permission(),
            good + manifest(),
            good + "    E: \n",
            good + permission(),
            good + permission(tag="uses-permission-sdk-x"),
            good + permission("OTHER").replace("android:name", "other"),
            good + permission(tag="permission"),
            good + permission(tag="permission", bits=2) * 2,
            good + permission(tag="permission", bits=2).replace("0x00000002", "unknown"),
        ]
        for index, raw in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(ValueError):
                p.tree(raw, PACKAGE)

    def test_constraints_on_all_packages(self):
        original = expected_apps("a28")
        for name in p.FILES.values():
            for field in ("uses_permission_entries", "requested", "declared_levels"):
                data = copy.deepcopy(original)
                data[name][field] = {
                    "uses_permission_entries": -1,
                    "requested": ["READ_OEM_UNLOCK_STATE"],
                    "declared_levels": {"READ_OEM_UNLOCK_STATE": 2},
                }[field]
                with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                    p.summarize("a28", data)
        with self.assertRaises(ValueError):
            p.summarize("c58", original)
        with self.assertRaises(ValueError):
            p.summarize("a28", {})

    def test_published_reports(self):
        for build in p.HASHES:
            report = json.loads((HERE / f"permissions-{build}.json").read_text())
            self.assertEqual(report, p.summarize(build, expected_apps(build)))
            self.assertFalse(report["tested_on_phone"])
            self.assertIsNone(report["oppo_approval"])
            self.assertIsNone(report["runtime_grants"])
            for digest in [*report["inputs_sha256"].values(), report["aapt2_sha256"]]:
                self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_tool_and_inputs_are_verified_before_use(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run:
            d = Path(tmp)
            tool = d / "aapt2"
            tool.write_bytes(b"test")
            digest = hashlib.sha256(b"test").hexdigest()
            p.check_file(tool, digest)
            with self.assertRaises(ValueError):
                p.scan("a28", d, tool)
            copy_path = d / "framework-res.apk"
            copy_path.write_bytes(b"wrong")
            with patch.object(p, "AAPT", digest), self.assertRaises(ValueError):
                p.scan("c58", d, tool)
            alias = d / "link"
            alias.symlink_to(tool)
            with self.assertRaises(ValueError):
                p.check_file(alias, digest)
            tool.write_bytes(b"")
            with self.assertRaises(ValueError):
                p.check_file(tool, hashlib.sha256(b"").hexdigest())
            run.assert_not_called()

    def test_cli_failure_suppresses_private_input_paths(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        log = StringIO()
        output = StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                sys,
                "argv",
                ["permissions.py", "--build", "a28", "--apks", tmp, "--aapt2", tmp + "/notfound"],
            ),
            redirect_stderr(log),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as error,
        ):
            p.main()
        self.assertEqual(error.exception.code, 1)
        self.assertNotIn(tmp, log.getvalue())
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
