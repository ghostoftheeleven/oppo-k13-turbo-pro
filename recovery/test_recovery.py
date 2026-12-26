#!/usr/bin/env python3
"""Boundary tests with synthetic in-memory images only."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inspect_images as image

P = image.PAGE


def boot(with_kernel=False):
    raw = bytearray(3 * P)
    struct.pack_into(
        "<8s4I", raw, 0, b"ANDROID!", 64 if with_kernel else 0, 0 if with_kernel else 200, 0, 1584
    )
    struct.pack_into("<I", raw, 40, 4)
    if with_kernel:
        raw[P + 56 : P + 60] = b"ARM\x64"
    else:
        raw[P : P + 4] = image.LZ4
    raw[2 * P : 2 * P + 4] = b"AVB0"
    struct.pack_into(">4sIIQQQ", raw, len(raw) - 64, b"AVBf", 1, 0, 2 * P, 2 * P, 512)
    return raw


def inspect(raw, name):
    return image.inspect(raw, name, {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})


class Layout(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(inspect(boot(True), "boot")["kernel_size"], 64)
        for name in ("init_boot", "recovery"):
            self.assertEqual(inspect(boot(), name)["ramdisk_size"], 200)

    def test_wrong_role_or_hash(self):
        raw = boot()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            image.inspect(raw, "recovery", {"size": len(raw), "sha256": "0" * 64})
        with self.assertRaises(ValueError):
            inspect(raw, "boot")
        with self.assertRaises(ValueError):
            inspect(boot(True), "recovery")

    def test_rejects_corrupt_header_and_footer(self):
        for offset, value in (
            (0, 0),
            (12, 0xFFFFFFFF),
            (20, 1580),
            (40, 3),
            (1580, 8192),
            (P, 1),
            (P * 2, 0),
        ):
            with self.subTest(offset=offset):
                raw = boot()
                struct.pack_into("<I", raw, offset, value)
                with self.assertRaises(ValueError):
                    inspect(raw, "recovery")
        for offset in (-64, -60, -56, -52, -44, -36):
            raw = boot()
            raw[offset] ^= 128
            with self.assertRaises(ValueError):
                inspect(raw, "recovery")

    def test_dtb_lengths(self):
        raw = bytearray(P)
        struct.pack_into(">8I", raw, 0, 0xD7B7AB1E, 176, 32, 32, 2, 32, P, 0)
        for i in (0, 1):
            struct.pack_into(">II", raw, 32 + 32 * i, 40, 96 + 40 * i)
            struct.pack_into(">II", raw, 96 + 40 * i, 0xD00DFEED, 40)
        self.assertEqual(image.dtbo(raw, 176)["dtbo_count"], 2)
        for i in (16, 36, 68, 96, 140):
            other = bytearray(raw)
            other[i] ^= 1
            with self.assertRaises(ValueError):
                image.dtbo(other, 176)

    def test_vendor_ramdisk(self):
        raw = bytearray(5 * P)
        struct.pack_into("<8s5I", raw, 0, b"VNDRBOOT", 4, P, 0, 0, 10)
        struct.pack_into("<II", raw, 2096, 2128, 40)
        struct.pack_into("<4I", raw, 2112, 108, 1, 108, 200)
        raw[P : P + 4] = image.LZ4
        struct.pack_into(">II", raw, 2 * P, 0xD00DFEED, 40)
        struct.pack_into("<III", raw, 3 * P, 10, 0, 1)
        self.assertEqual(image.vendor(raw, len(raw))["dtb_count"], 1)
        for i in (12, 2096, 2100, 2112, 2116, 2120, P, 2 * P, 3 * P + 4, 3 * P + 8):
            other = bytearray(raw)
            other[i] ^= 1
            with self.assertRaises(ValueError):
                image.vendor(other, len(raw))

    def test_refuses_non_regular_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            local = root / "input"
            local.write_bytes(boot(True))
            (root / "boot.img").symlink_to(local)
            with self.assertRaisesRegex(ValueError, "обычный файл"):
                image.analyze(root, "c58")

    def test_no_private_path_in_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve() / "private-serial"
            root.mkdir()
            with self.assertRaises(ValueError) as error:
                image.analyze(root, "c58")
            self.assertNotIn("private-serial", str(error.exception))
            self.assertIn("boot.img", str(error.exception))

    def test_reference_reports(self):
        self.assertEqual(set(image.PROFILES), {"a28", "c58"})
        for key, profile in image.PROFILES.items():
            report = json.loads((HERE / "reports" / f"{key}.json").read_bytes())
            self.assertEqual(report["ota"], profile["ota"])
            self.assertEqual(report["matched_sha256"], list(image.NAMES))
            self.assertEqual(set(profile["images"]), set(image.NAMES))
            self.assertFalse(report["device_tested"])
            self.assertFalse(report["signature_verification_performed"])
            self.assertEqual(profile["images"]["recovery"]["size"], 100 * 1024 * 1024)
            self.assertEqual(report["images"]["recovery"]["kernel_size"], 0)
            self.assertEqual(report["images"]["dtbo"]["dtbo_count"], 2)
            self.assertEqual(report["images"]["vendor_boot"]["dtb_count"], 13)
            self.assertEqual(profile["reference_wipe"], key == "c58")


if __name__ == "__main__":
    unittest.main()
