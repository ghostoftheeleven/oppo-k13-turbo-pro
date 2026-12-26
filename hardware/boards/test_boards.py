# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests. Set PLE110_TEST_WORK for integration tests of a built directory."""

from __future__ import annotations

import copy
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import audit
import board_profile as p
import boards
import boot_index
import compiler
import fdt
import inputs
import overlay
import panels
import validation

U = overlay.u32


def tree(nodes):
    return fdt.Tree(overlay._encode(nodes))


def synthetic():
    root = {k: U(*v) for k, v in overlay.SELECTORS.items()}
    return {
        "/": root,
        "/fragment@0": {"target": U(0xFFFFFFFF)},
        "/fragment@0/__overlay__": {},
        "/fragment@0/__overlay__/lamp": {"phandle": U(1), "link": U(1)},
        "/__symbols__": {"lamp": b"/fragment@0/__overlay__/lamp\0"},
        "/__fixups__": {"external": b"/fragment@0:target:0\0"},
        "/__local_fixups__": {},
        "/__local_fixups__/fragment@0": {},
        "/__local_fixups__/fragment@0/__overlay__": {},
        "/__local_fixups__/fragment@0/__overlay__/lamp": {"link": U(0)},
    }


class TestFormat(unittest.TestCase):
    def test_array_checks(self):
        self.assertEqual(fdt.cells(U(4, 5)), [4, 5])
        self.assertRaises(ValueError, fdt.cells, b"123")
        self.assertRaises(ValueError, fdt.strings, b"x")
        self.assertRaises(ValueError, overlay.tuple_set, [1, 2, 3], 2)

    def test_input_bounds(self):
        data = overlay._encode({"/": {"name": b"user\0"}})
        self.assertEqual(fdt.Tree(data).text("/", "name"), ["user"])
        for wrong in (
            b"",
            data[:38],
            data[:-1],
            data + b"\0",
            bytes(4) + data[4:],
            data[:8] + U(0x80000000) + data[12:],
            data[:56] + U(34) + data[60:],
        ):
            self.assertRaises(ValueError, fdt.Tree, wrong)

    def test_table(self):
        d = overlay._encode({"/": {"oplus,project-id": U(24067)}})
        head = U(fdt.DTBO_MAGIC, len(d) + 64, 32, 32, 1, 32, 4096, 0)
        item = U(len(d), 64, *([0] * 6))
        self.assertEqual(fdt.entries(head + item + d), (4096, [([0] * 6, d)]))
        for data in (
            head + item + d[1:],
            head[:28] + U(1) + item + d,
            head + item[:4] + U(63) + item[8:] + d,
            head + U(len(d) - 1) + item[4:] + d,
        ):
            self.assertRaises(ValueError, fdt.entries, data)

    def test_duplicate_handle(self):
        bad = tree({"/": {}, "/a": {"phandle": U(2)}, "/b": {"phandle": U(2)}})
        self.assertRaises(ValueError, bad.handles)

    def test_fixup_consistency(self):
        good = synthetic()
        one = tree(good)
        base = tree(
            {"/": {}, "/device": {"phandle": U(3)}, "/__symbols__": {"external": b"/device\0"}}
        )
        self.assertEqual(overlay.validate(one, base)["local_sites"], 1)
        self.assertEqual(fdt.Tree(overlay.build([one])).nodes, good)
        base.nodes["/__symbols__"] = {}
        self.assertRaises(ValueError, overlay.validate, one, base)
        for key, value in (
            ("external", b"/fragment@0:target:4\0"),
            ("external", b"/fragment@0:target:0\0/fragment@0:target:0\0"),
        ):
            bad = copy.deepcopy(good)
            bad["/__fixups__"][key] = value
            self.assertRaises(ValueError, overlay.validate, tree(bad))
        bad = copy.deepcopy(good)
        bad["/fragment@0/__overlay__/lamp"]["link"] = U(7)
        self.assertRaises(ValueError, overlay.validate, tree(bad))

    def test_no_cross_project(self):
        bad = synthetic()
        bad["/"]["oplus,project-id"] = U(24295)
        self.assertRaises(ValueError, overlay.build, [tree(bad)])
        self.assertRaises(ValueError, overlay.build, [tree(synthetic()), tree(bad)])
        self.assertRaises(ValueError, overlay.build, [tree(synthetic()), tree(synthetic())])


class TestSelection(unittest.TestCase):
    def test_first_tuna_reference(self):
        data = boot_index.reference()
        row = boot_index.identify(data, 10, 0)
        self.assertEqual(row["dtb"]["file"], "tuna.dtb")
        self.assertEqual(row["dtb"]["offset"], 23825700)
        self.assertEqual(row["dtbo"]["offset"], 96)
        self.assertEqual(row["dtbo"]["file"], p.BOARD_FILE)
        self.assertIsNone(row["hardware_revision"])
        self.assertFalse(row["verified_live_fdt"])
        self.assertFalse(row["verified_custom_boot"])
        self.assertFalse(data["vendor_boot"]["bootconfig_lists_indices"])

    def test_other_indices(self):
        data = boot_index.reference()
        for i, code in enumerate(p.BASES, 10):
            self.assertEqual(boot_index.identify(data, i, 0)["soc_selector"], code)
        for bad in ((-1, 0), (0, 0), (9, 0), (10, 1), (10, -1), (10, 2), (13, 0)):
            self.assertRaises(ValueError, boot_index.identify, data, *bad)
        for text in ("", "-1", "00", "10\n", "0,1", "1,0", " 0", "10 ", "٠", "0xa", "1234"):
            self.assertRaises(ValueError, boot_index.index_number, text)
        self.assertEqual(boot_index.index_number("10"), 10)

    def test_order_mismatch(self):
        data = boot_index.reference()
        data["vendor_boot"]["entries"][10]["msm"][0] = 681
        self.assertRaises(ValueError, boot_index.identify, data, 10, 0)
        data = boot_index.reference()
        data["dtbo"]["entries"][0]["selectors"]["oplus,project-id"] = [24295]
        self.assertRaises(ValueError, boot_index.identify, data, 10, 0)

    def test_raw_vendor_geometry(self):
        base = overlay._encode({"/": {"qcom,msm-id": U(655, 65536), "qcom,board-id": U(0, 0)}})
        data = bytearray(4096 * 4 + 32)
        struct.pack_into("<8sIIIII", data, 0, b"VNDRBOOT", 4, 4096, 0, 0, 1)
        struct.pack_into("<IIQIIII", data, 2096, 2128, len(base) * 2, 0, 108, 1, 108, 32)
        data[8192 : 8192 + len(base) * 2] = base * 2
        data[-32:] = b"androidboot.dtb_idx=0".ljust(32)
        result = boot_index.vendor_dtbs(data)
        self.assertEqual(result["entries"][1]["offset"], 8192 + len(base))
        self.assertTrue(result["bootconfig_lists_indices"])
        for item in (data[:500], data[:-1], data[1:]):
            self.assertRaises(ValueError, boot_index.vendor_dtbs, item)
        for offset in (8, 12, 24, 2096, 2100, 2112, 2116, 2120, 8192, 8196):
            broken = bytearray(data)
            struct.pack_into("<I", broken, offset, 0)
            self.assertRaises(ValueError, boot_index.vendor_dtbs, broken)

    @unittest.skipUnless(
        os.environ.get("PLE110_STOCK"), "Для сверки целых образов задайте PLE110_STOCK"
    )
    def test_whole_images(self):
        self.assertEqual(
            boot_index.reference(Path(os.environ["PLE110_STOCK"])), boot_index.reference()
        )


class TestProfile(unittest.TestCase):
    def test_display_modes(self):
        row = panels.observation("1280x2800@119.88")
        self.assertEqual(row["candidate_labels"], ["AC274_P_3_A0026"])
        self.assertTrue(row["in_published_ple110_set"])
        self.assertFalse(panels.observation("1280x2800@30")["in_published_ple110_set"])
        self.assertFalse(panels.observation("1280x2800@165")["candidate_labels"])
        self.assertEqual(len(panels.observation("1272x2772@165")["candidate_labels"]), 2)
        self.assertFalse(panels.observation("1080x2362@60")["candidate_labels"])
        for mode in ("1280x2800@NaN", "bad", "1280x2800@120Hz", "1280x2800@+120", "1x2@3"):
            self.assertRaises(ValueError, panels.observation, mode)

    def test_matrix(self):
        rows = p.matrix()
        self.assertEqual(len(rows), 21)
        self.assertEqual({row["hw_id"] for row in rows}, {8, 16, 24, 25, 32, 33, 40})
        self.assertEqual({row["dtb"] for row in rows if row["apq"]}, {"tunap.dtb"})
        self.assertEqual({row["project_id"] for row in rows}, {24067})
        self.assertEqual(len({(r["dtb"], r["hw_name"]) for r in rows}), 21)

    def test_rejects_unknown_variants(self):
        good = [655, 65536, [8, 0], [0, 0, 0, 0, 87, 0, 0, 76], 24067, 40]
        self.assertEqual(p.select(*good)["hw_name"], "PVT1")
        for idx, value in (
            (0, 618),
            (0, 639),
            (0, 655.0),
            (1, 0),
            (1, 65537),
            (2, [0, 0]),
            (3, [0] * 8),
            (3, None),
            (4, 24295),
            (5, 0),
            (5, 9),
            (5, 41),
        ):
            array = good.copy()
            array[idx] = value
            self.assertRaises(ValueError, p.select, *array)

    def test_memory_intersections(self):
        self.assertFalse(audit.overlaps([(0, 16, "a"), (16, 8, "b")]))
        self.assertEqual(len(audit.overlaps([(0, 16, "a"), (0, 3, "b"), (4, 5, "c")])), 2)
        self.assertRaises(ValueError, audit.overlaps, [(1 << 64, 2, "overflow")])
        self.assertRaises(ValueError, audit.overlaps, [(100, 0, "zero")])

    def test_manifest(self):
        lock = inputs.manifest()
        self.assertEqual(len(lock["files"]), 264)
        self.assertEqual(len(lock["units"]), 28)
        counts = inputs.license_counts(lock)
        self.assertEqual(counts["bases"]["files"], 101)
        self.assertEqual(counts["dts_used"]["files"], 194)
        self.assertEqual(len(counts["needs_manual_review"]), 27)
        for name, meta in lock["files"].items():
            if name.startswith("local/"):
                inputs.checked((p.HERE / name[6:]).read_bytes(), name, meta)
        self.assertRaises(
            ValueError, inputs.checked, b"wrong", "file", {"sha256": "0" * 64, "bytes": 5}
        )

    def test_patch_anchor(self):
        text = "oplus,sub_btb_curr_limit;\noplus,quick_mode_gain_support;\noplus,plc_strategy-data = <&buck_simple_strategy>;\n"
        self.assertEqual(compiler.patched_power(text).count("#include"), 3)
        self.assertRaises(ValueError, compiler.patched_power, text + text)
        self.assertRaises(ValueError, compiler.patched_power, "")


class TestIsolation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "out").mkdir()
        raw = b"fixture"
        (self.root / "out/test.dtb").write_bytes(raw)
        ctx = patch.dict(p.EXPECTED, {"test.dtb": compiler.digest(raw)}, clear=True)
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_export(self):
        dest = boards.export(self.root, self.root / "private")
        self.assertEqual([p.name for p in dest.iterdir()], ["test.dtb"])
        self.assertEqual(dest.stat().st_mode & 0o777, 0o700)
        self.assertEqual((dest / "test.dtb").stat().st_mode & 0o777, 0o600)
        self.assertRaises(ValueError, boards.export, self.root, dest)
        boards.check_export(dest)
        (dest / "extra.dtb").write_bytes(b"x")
        self.assertRaises(ValueError, boards.check_export, dest)

    def test_never_dist(self):
        dist = self.root / "dist"
        dist.mkdir()
        (self.root / "alias").symlink_to(dist)
        for target in (
            dist / "bad",
            self.root / "alias" / "bad",
            dist / ".." / "bad",
            self.root / "DIST" / "bad",
        ):
            self.assertRaises(ValueError, boards.private_path, target)
        self.assertRaises(ValueError, boards.export, self.root, self.root / "alias" / "bad")
        self.assertEqual(list(dist.iterdir()), [])

    def test_corrupt_artifact(self):
        (self.root / "out/test.dtb").write_bytes(b"fail")
        self.assertRaises(ValueError, boards.export, self.root, self.root / "dest")
        self.assertFalse((self.root / "dest").exists())

    def test_no_directory_escape(self):
        (self.root / "latest").write_text("../../dev\n")
        self.assertRaises(ValueError, boards.latest, self.root)
        (self.root / "cache").symlink_to(self.root.parent)
        self.assertRaises(ValueError, inputs.check_subpath, self.root, "cache")

    def test_offline(self):
        with (
            patch("inputs.download_dts", side_effect=AssertionError),
            patch("inputs.download_tools", side_effect=AssertionError),
        ):
            self.assertRaises(ValueError, inputs.prepare, inputs.manifest(), self.root, None, True)


@unittest.skipUnless(
    os.environ.get("PLE110_TEST_WORK"), "set PLE110_TEST_WORK to a generated workspace"
)
class TestBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(os.environ["PLE110_TEST_WORK"]).resolve()
        cls.run_dir, cls.report = boards.verify(cls.work)
        cls.board = fdt.Tree.read(cls.run_dir / "out" / p.BOARD_FILE)

    def test_all_boards(self):
        self.assertEqual(
            self.report["changes_from_unpatched"]["actions"], {"add": 14, "change": 41}
        )
        for soc, name in p.BASES.items():
            target = self.report["applied"][name]
            self.assertEqual(target["soc_id"], soc)
            self.assertEqual(
                target["references"],
                {
                    "fragments": 163,
                    "local_sites": 394,
                    "external_sites": 663,
                    "external_labels": 157,
                },
            )
            self.assertEqual(target["checks"]["power"]["resolved_supplies"], 218)
            self.assertEqual(target["checks"]["memory"]["unique_fixed_bytes"], 721260544)

    def test_remove_reference(self):
        base = fdt.Tree.read(self.run_dir / "out/tuna7.dtb")
        del base.nodes["/__symbols__"][next(iter(self.board.nodes[overlay.GLOBAL]))]
        self.assertRaises(ValueError, overlay.validate, self.board, base)

    def test_panel_arrays(self):
        t = fdt.Tree.read(self.run_dir / "check/tuna-aosp.dtb")
        panels_map = panels.inventory(t)
        self.assertEqual(len(panels_map), 3)
        self.assertEqual(
            [k for k, v in panels_map.items() if v["matches_ple110_geometry"]], ["AC274_P_3_A0026"]
        )
        self.assertFalse(panels_map["AA610_P_7_A0034"]["initial_equals_dfps_120"])
        ac = t.labels()["dsi_panel_AC274_P_3_A0026_dsc_vid"]
        t.nodes[ac]["qcom,dsi-dfps-vfp-list"] = U(84, 1036)
        self.assertRaises(ValueError, panels.inventory, t)

    def test_unwanted_overrides(self):
        for callback, path, name, value in (
            (audit.memory, audit.LOG, "reg", U(0, 0x81CE4001, 0, 0x10000)),
            (audit.power, "/soc/oplus,cpa", "oplus,protocol_list", U(3, 80)),
            (audit.regulator_graph, "/soc/oplus,cpa", "test-supply", U(0xFFFFFFFF)),
        ):
            t = fdt.Tree.read(self.run_dir / "check/tuna-aosp.dtb")
            t.nodes[path][name] = value
            self.assertRaises(ValueError, callback, t)
        a = fdt.Tree.read(self.run_dir / "check/tuna-aosp.dtb")
        b = fdt.Tree.read(self.run_dir / "check/tuna-ufdt.dtb")
        b.nodes["/soc/pwm_fan"]["pwms"] = U(0, 0, 40000)
        self.assertRaises(ValueError, validation.same_payload, a, b)

    def test_privacy(self):
        with tempfile.TemporaryDirectory() as name:
            destination = boards.export(self.run_dir, Path(name) / "local")
            self.assertEqual({f.name for f in destination.iterdir()}, set(p.EXPECTED))
        self.assertNotIn(str(self.work), validation.stringify(self.report))

    @unittest.skipUnless(
        os.environ.get("PLE110_REFERENCE"), "set PLE110_REFERENCE for optional C.58 comparison"
    )
    def test_reference(self):
        ext = validation.compare_reference(
            self.run_dir / "out", Path(os.environ["PLE110_REFERENCE"])
        )
        self.assertEqual(ext["exact_files"], 4)


if __name__ == "__main__":
    unittest.main()
