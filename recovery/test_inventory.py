#!/usr/bin/env python3
"""Synthetic boundary tests for the recovery inventory. No factory images are needed."""

from __future__ import annotations

import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inventory as inv


def cpio(entries, tail=b""):
    raw = bytearray()
    for name, mode, data in [*entries, ("TRAILER!!!", 0, b"")]:
        path = name.encode() + b"\0"
        fields = [0, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(path), 0]
        raw += b"070701" + b"".join(b"%08x" % f for f in fields) + path
        raw += bytes(-len(raw) % 4) + data
        raw += bytes(-len(raw) % 4)
    return io.BytesIO(bytes(raw) + tail)


def recovery(kernel=0, version=4, magic=inv.LZ4, size=200):
    raw = bytearray(4 * inv.PAGE)
    struct.pack_into("<8s4I", raw, 0, b"ANDROID!", kernel, size, 0, 1584)
    struct.pack_into("<I", raw, 40, version)
    raw[inv.PAGE : inv.PAGE + 4] = magic
    return io.BytesIO(raw), len(raw)


def pair(mount="/system", first="ext4", second="erofs", manager="wait,slotselect,logical,first_stage_mount"):
    return "".join(f"{mount[1:]} {mount} {fs} ro {manager}\n" for fs in (first, second)).encode()


class Header(unittest.TestCase):
    def test_valid(self):
        stream, size = recovery()
        self.assertEqual(inv.boot_header(stream, "recovery", size)["kernel_size"], 0)

    def test_rejected(self):
        for change in ({"kernel": 1}, {"version": 3}, {"magic": b"\x1f\x8b\0\0"}, {"size": 1 << 20}):
            with self.subTest(change), self.assertRaises(inv.InventoryError):
                stream, size = recovery(**change)
                inv.boot_header(stream, "recovery", size)


class Archive(unittest.TestCase):
    def test_selection(self):
        stats, files, text = inv.newc(
            cpio([("system/bin", 0o40755, b""), ("system/bin/recovery", 0o100755, b"elf"),
                  ("etc/recovery.fstab", 0o100644, b"x"), ("init", 0o120777, b"/system/bin/init")])
        )
        self.assertEqual((stats["files"], stats["symlinks"], stats["directories"]), (2, 1, 1))
        self.assertEqual(files["system/bin/recovery"], inv.fingerprint(b"elf"))
        self.assertEqual(text, {"etc/recovery.fstab": b"x"})

    def test_unsafe_names_and_repeats(self):
        for entries in ([("../x", 0o100644, b"")], [("/x", 0o100644, b"")], [("a//b", 0o100644, b"")],
                        [("x", 0o100644, b""), ("x", 0o100644, b"")], [("dev", 0o20600, b"")]):
            with self.subTest(entries[0][0]), self.assertRaises(inv.InventoryError):
                inv.newc(cpio(entries))

    def test_truncated_and_appended(self):
        good = cpio([("x", 0o100644, b"data")]).getvalue()
        for raw in (good[:-60], good[:120], good + b"070701", good + bytes(inv.PAGE)):
            with self.subTest(len(raw)), self.assertRaises(inv.InventoryError):
                inv.newc(io.BytesIO(raw))


class Tables(unittest.TestCase):
    def test_logical_pair(self):
        rows = inv.parse_fstab(pair())
        result = inv.logical_pair("/system", rows["/system"])
        self.assertTrue(result["slotselect"] and result["read_only"] and not result["avb"])

    def test_pair_must_match(self):
        different = pair().replace(b"logical,first_stage_mount\n", b"logical\n", 1)
        for data in (different, pair(first="erofs"), pair().replace(b"system /", b"vendor /")):
            with self.subTest(data), self.assertRaises(inv.InventoryError):
                inv.logical_pair("/system", inv.parse_fstab(data)["/system"])

    def test_rejected_rows(self):
        for data in (b"", b"# only\n", b"a /a ext4 ro\n", b"a /a ntfs ro wait\n", b"a a ext4 ro wait\n",
                     b"a /a ext4 ro,rw wait\n", b"a /a ext4 ro wait,wait\n", b"a /a ext4 ro wait,\n"):
            with self.subTest(data), self.assertRaises(inv.InventoryError):
                inv.parse_fstab(data)

    def test_raw_sources(self):
        rows = inv.parse_fstab(b"/dev/block/by-name/boot /boot emmc defaults slotselect,avb=vbmeta\n")
        profile = inv.fstab_profile(rows)
        self.assertEqual((profile["raw_slotselect"], profile["raw_avb"]), ({"/boot": True}, {"/boot": True}))
        for source in (b"/dev/block/by-name/recovery", b"/dev/block/sda1"):
            with self.subTest(source), self.assertRaises(inv.InventoryError):
                inv.fstab_profile(inv.parse_fstab(source + b" /boot emmc defaults defaults\n"))

    def test_cache_is_oem_reserve(self):
        row = b"/dev/block/by-name/%s /cache ext4 defaults wait\n"
        profile = inv.fstab_profile(inv.parse_fstab(row % b"oplusreserve2"))
        self.assertEqual(profile["reserve_aliases"], 1)
        with self.assertRaises(inv.InventoryError):
            inv.fstab_profile(inv.parse_fstab(row % b"cache"))


class Interfaces(unittest.TestCase):
    HAL = (b'<manifest version="1.0" type="device"><hal format="aidl"><name>p</name>'
           b"<fqname>I/default</fqname></hal></manifest>")

    def test_aidl(self):
        self.assertEqual(inv.aidl(self.HAL, "p", "I/default")["explicit_versions"], [])
        for data in (self.HAL.replace(b"aidl", b"hidl"), b"<!DOCTYPE x>" + self.HAL,
                     self.HAL.replace(b"I/default", b"I/other")):
            with self.subTest(data), self.assertRaises(inv.InventoryError):
                inv.aidl(data, "p", "I/default")

    def test_service_without_file(self):
        rc = b"service touchDaemon /system/bin/touchDaemon\nstart touchDaemon\n"
        found = inv.services(rc, {})["touchDaemon"]
        self.assertTrue(found["declared"] and found["start_reference"])
        self.assertFalse(found["regular_file_at_exact_path"])
        self.assertFalse(inv.services(b"", {})["touchDaemon"]["declared"])


class Inputs(unittest.TestCase):
    def test_wrong_images_and_links(self):
        with tempfile.TemporaryDirectory() as temp, inv.contextlib.ExitStack() as stack:
            image = Path(temp) / "recovery.img"
            image.write_bytes(b"x")
            with self.assertRaises(inv.InventoryError):
                inv.verify("c58", temp, stack)
            image.unlink()
            image.symlink_to("/dev/null")
            with self.assertRaises(inv.InventoryError):
                inv.verify("c58", temp, stack)


class Published(unittest.TestCase):
    def test_reports_match_pins_and_twrp_fstab(self):
        names = {"build", "schema", "partitions", "recovery_properties", "fstab", "interfaces", "modules", "scope"}
        table = HERE / "ple110/device/oppo/OP5E03L1/recovery.fstab"
        ours = inv.parse_fstab(table.read_bytes())
        for build, pins in inv.PINS.items():
            raw = (HERE / f"reports/inventory-{build}.json").read_text(encoding="utf-8")
            report = json.loads(raw)
            self.assertEqual(raw, inv.formatted(report))
            self.assertEqual((set(report), report["build"]), (names, build))
            self.assertEqual({p: (v["image_bytes"], v["image_sha256"])
                              for p, v in report["partitions"].items()}, pins)
            logical = report["fstab"]["recovery"]["logical"]
            self.assertEqual(set(ours), set(logical))
            for mount, rows in ours.items():
                (source, fs, flags, manager), = rows
                want = logical[mount]
                self.assertEqual((source, fs), (want["source"], "erofs"))
                self.assertIn("ro", flags)
                self.assertEqual(set(manager), {f for f in ("wait", "logical", "slotselect", "first_stage_mount")
                                                if want[f]})


if __name__ == "__main__":
    unittest.main()
