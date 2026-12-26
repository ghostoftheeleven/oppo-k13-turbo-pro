#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline recipe tests for a clean source checkout. Python 3.10+ standard library."""

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import ack_symbols
import port
import tree
import verify

HERE = Path(__file__).resolve().parent
PINS = dict(line.split("=", 1) for line in (HERE / "pins.sh").read_text().splitlines()
            if line and not line.startswith("#"))
REPORT = json.loads((HERE / "port.json").read_text())


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Pins(unittest.TestCase):
    def test_bases(self):
        for name, prefix in (("google", "ACK"), ("oppo", "OPPO"), ("realme", "REALME")):
            pair = PINS[prefix + "_REV"], PINS[prefix + "_TREE"]
            self.assertEqual(port.REV[name], pair)
            self.assertEqual(REPORT["bases"][name], list(pair))
            self.assertTrue(PINS[prefix + "_URL"].startswith("https://"))
            for oid in pair:
                self.assertRegex(oid, "^[0-9a-f]{40}$")
        self.assertEqual(REPORT["conflicts"], port.EXPECTED_CONFLICTS)
        self.assertEqual(sha((HERE / "port.json").read_bytes()), PINS["PORT_SHA"])
        self.assertEqual(sha((HERE / "libbpf-host-const.patch").read_bytes()), PINS["HOST_PATCH"])

    def test_sources(self):
        records = REPORT["sources"]
        self.assertEqual(sorted(records), (HERE / "paths.txt").read_text().splitlines())
        self.assertEqual(len(records), 30)
        self.assertEqual(sum(row["ack_blob"] is None for row in records.values()), 15)
        self.assertEqual(set(REPORT["ple110_cpufreq"]), {"drivers/cpufreq/cpufreq.c", "include/linux/cpufreq.h"})
        for record in list(records.values()) + list(REPORT["ple110_cpufreq"].values()):
            self.assertRegex(record["merged_sha256"], "^[0-9a-f]{64}$")
        for src, count in [("oppo", 17), ("realme", 30)]:
            ids = {r[src+"_blob"] for r in records.values()} - {None}
            if src == "oppo":
                ids.update(r["oppo"] for r in REPORT["ple110_cpufreq"].values())
            self.assertEqual(len(ids), count)
            self.assertEqual(sha(("\n".join(sorted(ids)) + "\n").encode()), PINS[src.upper()+"_FILES"])

    def test_packages(self):
        rows = (HERE / "ack-sysroot.sha256").read_text().splitlines()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertRegex(row, r"^[0-9a-f]{64}  aarch64-linux-gnu-[a-z0-9._-]+\.pkg\.tar\.zst$")

    def test_profiles(self):
        for pin in ("C58_CONFIG", "CUSTOM_CONFIG", "ORDER_SHA", "EXPORTS_SHA", "ACK_KMI", "ACK_PROTECTED"):
            self.assertRegex(PINS[pin], "^[0-9a-f]{64}$")
        self.assertNotEqual(PINS["C58_CONFIG"], PINS["CUSTOM_CONFIG"])
        flags = re.findall(r" -e ([A-Z0-9_]+)", (HERE / "inside.sh").read_text())
        self.assertEqual(flags, ["TRIM_UNUSED_KSYMS", "CRYPTO_LZ4HC", "TCP_CONG_WESTWOOD",
                                 "JOYSTICK_XPAD_FF", "NTFS3_FS"])


class Logic(unittest.TestCase):
    def test_tree_modes_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = os.fsencode(root)
            self.assertEqual(tree.tree(key).hex(), "4b825dc642cb6eb9a060e54bf8d69288fbee4904")
            file = root / "one"
            file.write_bytes(b"test\n")
            file.chmod(0o644)
            initial = tree.tree(key)
            file.chmod(0o755)
            self.assertNotEqual(initial, tree.tree(key))
            file.chmod(0o644)
            (root / "link").symlink_to("one")
            self.assertNotEqual(initial, tree.tree(key))

    def test_fork_merge(self):
        # Exercise the pinned conflict policy without requiring Git or kernel code.
        marker = b"<<<<<<< ACK\n" + port.PUT_HOOKS + b"||||||| OPPO\n=======\n"
        feature = b"\thmbird_free(tsk);\n"
        result = SimpleNamespace(stdout=marker + feature + b">>>>>>> REALME\n", returncode=1)
        with mock.patch.object(port.subprocess, "run", return_value=result):
            self.assertEqual(port.merge("kernel/fork.c", b"", b"", b""), port.PUT_HOOKS + feature)
            result.stdout = result.stdout.replace(b"tsk", b"unexpected")
            with self.assertRaises(ValueError):
                port.merge("kernel/fork.c", b"", b"", b"")

    def test_kmi_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ["android/abi_gki_aarch64_" + str(i) for i in range(32)]
            (root / "android").mkdir()
            (root / "BUILD.bazel").write_text('name = "aarch64_additional_kmi_symbol_lists",\n'
                                               + json.dumps(names) + ",")
            for name in names:
                (root / name).write_text("[abi_symbol_list]\n# blank\nsingle\n")
            base = root / "android/abi_gki_aarch64"
            base.write_text("base\nsingle\n")
            self.assertEqual(ack_symbols.collect(root, 2)[1], {"base", "single"})
            with self.assertRaises(ValueError):
                ack_symbols.collect(root)
            base.write_text("not a valid symbol\n")
            with self.assertRaises(ValueError):
                ack_symbols.collect(root, 2)

    def test_module_framing(self):
        data = b"elf" + b"cms" + struct.pack(">8sI", b"\x00\x00\x02", 3) + verify.TRAILER
        self.assertEqual(verify.split_cms(data), (b"elf", b"cms"))
        for altered in (data[:-1], data[3:], data.replace(b"\x02", b"\x01")):
            with self.assertRaises(ValueError):
                verify.split_cms(altered)


if __name__ == "__main__":
    unittest.main()
