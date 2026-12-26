#!/usr/bin/env python3
"""Artificial service fragments only. No SDK, OEM files, ADB or network needed."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import services as s


def artificial_choice():
    rows = []
    for index, label in enumerate(("VendorLockAidl", "VendorLockHidl")):
        prefix = "Ltest/" + label + ";"
        rows.extend(
            [
                f"invoke-static {{}}, {prefix}.getOemLockHalService:()Ltest/Interface;",
                "move-result-object v4",
                f"if-eqz v4, {(index + 1) * 6:04x}",
                f"new-instance v0, {prefix}",
                f"invoke-direct {{v0, v3}}, {prefix}.<init>:(Ltest/Ctx;)V",
                "return-object v0",
            ]
        )
    rows.extend(
        [
            "new-instance v0, Ltest/PersistentDataBlockLock;",
            "invoke-direct {v0, v3}, Ltest/PersistentDataBlockLock;.<init>:(Ltest/Ctx;)V",
            "return-object v0",
        ]
    )
    return [f"{i:04x}: {row}" for i, row in enumerate(rows)]


def signals():
    methods = {name: list(values) for name, values in s.METHODS.items()}
    methods[s.CHOOSER] = artificial_choice()
    return methods


class ServiceChecks(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(
            s.verify_choice(artificial_choice()),
            ["VendorLockAidl", "VendorLockHidl", "PersistentDataBlockLock"],
        )

    def test_rejects_mismatched_branch_and_fallback(self):
        for old, new in (
            ("if-eqz v4, 0006", "if-eqz v4, 0007"),
            ("if-eqz v4, 0006", "if-nez v4, 0006"),
            ("v4, 000c", "v4, 001f"),
            ("invoke-direct {v0,", "invoke-direct {v3,"),
            ("return-object v0", "return-object v2"),
            ("if-eqz v4", "if-eqz v2"),
            ("VendorLockAidl", "VendorLockHidl"),
            ("PersistentDataBlockLock", "Unrelated"),
            ("0005: return-object", "0003: return-object"),
        ):
            with self.subTest(rule=old), self.assertRaises(ValueError):
                s.verify_choice([row.replace(old, new) for row in artificial_choice()])

    def test_no_permission_inference(self):
        report = s.summarize(signals(), "a28")
        self.assertFalse(report["tested_on_phone"])
        for field in ("implementation_at_runtime", "oppo_approval", "user_setting", "bootloader_ability"):
            self.assertIsNone(report[field])
        self.assertTrue(report["framework_check_calls_persistent_state_sync"])

    def test_unexpected_calls(self):
        for name in s.METHODS:
            with self.subTest(method=name), self.assertRaises(ValueError):
                data = signals()
                data[name] = data[name][1:]
                s.summarize(data, "c58")
        data = signals()
        data["OemLockService.onStart"].reverse()
        with self.assertRaises(ValueError):
            s.summarize(data, "a28")

    def test_missing_method(self):
        with self.assertRaises(ValueError):
            s.summarize({}, "a28")

    def test_extract_only_expected_names(self):
        fragment = "  Class descriptor  : 'Ltest/OemLockService;'\n      name          : 'onStart'\n00: 0 |0000: nop // comment\n"
        self.assertEqual(s.parse(fragment), {"OemLockService.onStart": ["0000: nop"]})
        self.assertEqual(s.parse(fragment.replace("onStart", "unknown")), {})
        with self.assertRaises(ValueError):
            s.parse(fragment * 2)
        with self.assertRaises(ValueError):
            s.parse(fragment.replace("|0000:", "|not-an-offset:"))

    def test_rejects_unrecognized_inputs_before_tool(self):
        with tempfile.TemporaryDirectory() as directory, patch("subprocess.Popen") as call:
            bad = Path(directory) / "bad.jar"
            bad.write_bytes(b"test")
            alias = Path(directory) / "link"
            alias.symlink_to(bad)
            with self.assertRaises(ValueError):
                s.scan("a28", bad, bad, bad)
            with self.assertRaises(ValueError):
                s.read_methods(bad, bad)
            with self.assertRaises(ValueError):
                s.verify_input(alias, "")
            call.assert_not_called()

    def test_guard_names_and_permissions(self):
        prefix = "IOemLockService$Stub."
        init = prefix + "<clinit>"
        methods = {init: ['"android.permission.' + p + '"' for p in s.COMMON]}
        for name, permissions in s.GUARDS.items():
            guard = prefix + name + "_enforcePermission"
            if permissions == s.COMMON:
                field = "IOemLockService$Stub;.PERMISSIONS_" + name + ":"
                methods[init].append("sput-object " + field)
                methods[guard] = ["sget-object " + field, "PermissionEnforcer;.enforcePermissionAnyOf:"]
            else:
                methods[guard] = [
                    '"android.permission.' + permissions[0] + '"',
                    "PermissionEnforcer;.enforcePermission:",
                ]
        expected = s.stub_guards(methods)
        self.assertEqual(set(expected), set(s.GUARDS))
        self.assertEqual(
            expected["isOemUnlockAllowedByUser"]["permissions"], ["MANAGE_USER_OEM_UNLOCK_STATE"]
        )
        self.assertEqual(expected["isDeviceOemUnlocked"]["guard"], "enforcePermissionAnyOf")
        for key, rows in methods.items():
            for i in range(len(rows)):
                modified = {**methods, key: [*rows[:i], *rows[i + 1 :]]}
                with self.subTest(method=key, row=i), self.assertRaises(ValueError):
                    s.stub_guards(modified)
        for build in s.JARS:
            report = json.loads((HERE / f"services-{build}.json").read_bytes())
            self.assertEqual(report["interface_guards"], expected)
            self.assertEqual(report["framework_sha256"], s.INTERFACES[build])

    def test_both_pinned_reports(self):
        hashes = []
        for build in s.JARS:
            doc = json.loads((HERE / f"services-{build}.json").read_text())
            self.assertEqual(doc["services_sha256"], s.JARS[build])
            self.assertEqual(doc["sdk_dexdump_sha256"], s.SDK)
            self.assertEqual(doc["build"], build)
            self.assertEqual(set(doc["methods_sha256"]), set(s.METHODS) | {s.CHOOSER})
            self.assertEqual(doc["selection_order"], s.verify_choice(artificial_choice()))
            for k in ("implementation_at_runtime", "oppo_approval", "user_setting", "bootloader_ability"):
                self.assertIsNone(doc[k])
            for digest in doc["methods_sha256"].values():
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
            hashes.append(doc["methods_sha256"])
        self.assertEqual(
            [k for k, v in hashes[0].items() if hashes[1][k] != v], ["SystemServer.startOtherServices"]
        )


if __name__ == "__main__":
    unittest.main()
