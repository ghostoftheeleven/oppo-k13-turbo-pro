#!/usr/bin/env python3
"""Offline tests for selecting the product and staging a private PLE110 tree."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import evidence
import stage

DATA = json.loads((HERE / "targets.json").read_text())
XML = b"""<compatibility-matrix version="9.0" type="framework">
<hal format="aidl"><name>test</name><version>1-3</version><interface>
<name>IExample</name><instance>first</instance><regex-instance>.*</regex-instance>
<instance>second</instance></interface></hal>
<hal format="aidl"><name>other</name><interface><name>IOther</name>
<instance>extra</instance></interface></hal>
</compatibility-matrix>"""


class Matrices(unittest.TestCase):
    def test_literal_only(self):
        data = stage.select_instances(XML, {"2": 2})
        root = ET.fromstring(data)
        self.assertEqual([n.text for n in root.findall(".//instance")], ["second"])
        self.assertEqual(len(root.findall("hal")), 1)
        self.assertEqual(root.findtext("hal/version"), "1-3")
        self.assertNotIn(b"regex-instance", data)
        self.assertEqual(stage.select_instances(XML, {"2": 2}), data)

    def test_wrong_instances(self):
        for selection in (
            {},
            {"0": 1},
            {"1": 0},
            {"2": 4},
            {"3": 2},
            {"4": 1},
            {"1": True},
            {"1": 1, "01": 1},
        ):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                stage.select_instances(XML, selection)

    def test_disallowed_inputs(self):
        for body in (
            b"<!DOCTYPE x>" + XML,
            XML.replace(b"aidl", b"hidl"),
            XML.replace(b"framework", b"device"),
        ):
            with self.assertRaises(ValueError):
                stage.select_instances(body, {"1": 1})

    def test_pinned_selection(self):
        lock = json.loads((HERE / "vintf/c58.json").read_text())
        matrices = lock["matrices"]
        self.assertEqual(len(matrices["device.xml"]["instances_1based"]), 134)
        self.assertEqual(list(matrices["audio_202504.xml"]["instances_1based"].values()), [2])
        for name, digest in lock["templates"].items():
            self.assertEqual(
                stage.sha(
                    stage.read(HERE / "vintf" / ("Android.bp.in" if name == "Android.bp" else name))
                ),
                digest,
            )

    def test_unknown_stock_fails_before_writing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for key in ("202504", "device"):
                (root / f"compatibility_matrix.{key}.xml").write_bytes(XML)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                stage.stage("lineage", root / "dest", root)
            self.assertFalse((root / "dest").exists())


class Tree(unittest.TestCase):
    def test_public_files_match_reports(self):
        lock = json.loads((HERE / "vintf/c58.json").read_text())
        fcm = {**lock["templates"], **{k: v["output_sha256"] for k, v in lock["matrices"].items()}}
        for variant, held in DATA["targets"].items():
            with patch.object(stage, "make_vintf", return_value={}):
                files = stage.contents(variant, None)
            all_hashes = stage.hashes(variant, files)["files"]
            all_hashes.update({"vintf/" + k: v for k, v in fcm.items()})
            self.assertEqual(all_hashes, held["files"])
            for name, body in files.items():
                if name.endswith(".xml"):
                    ET.fromstring(body)

    def test_no_overwrite_or_extra_files(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(stage, "make_vintf", return_value={"mock.xml": b"<mock/>"}),
        ):
            root = Path(d).resolve()
            out = root / "device"
            written = stage.stage("aosp", out, None)
            self.assertEqual(written, stage.stage("aosp", out, None, True))
            with self.assertRaises(ValueError):
                stage.stage("aosp", out, None)
            with self.assertRaises(ValueError):
                stage.stage("lineage", out, None, True)
            (out / "extra").write_text("x")
            with self.assertRaises(ValueError):
                stage.stage("aosp", out, None, True)

    def test_no_symlink_target(self):
        with tempfile.TemporaryDirectory() as d, patch.object(stage, "make_vintf", return_value={}):
            root = Path(d).resolve()
            (root / "link").symlink_to(root)
            with self.assertRaises(ValueError):
                stage.stage("lineage", root / "link" / "dest", None)
            self.assertFalse((root / "dest").exists())

    def log(self, variant, flavor):
        item = DATA["targets"][variant]["evaluated"][flavor]
        settings = item["values"].copy()
        settings.update(dict.fromkeys(evidence.PROPERTY_VARS, ""))
        settings["TARGET_RELEASE"] = ""
        settings.update(
            PRODUCT_PACKAGES=" ".join(item["selected_modules"]),
            PRODUCT_LOCALES="ru_RU en_US zh_CN",
            PRODUCT_SYSTEM_PROPERTIES="",
            PRODUCT_PRODUCT_PROPERTIES="ro.sf.lcd_density=560",
            PRODUCT_VENDOR_PROPERTIES="ro.zygote=zygote64",
            LINEAGE_VERSION=item["lineage_version"] or "",
        )
        prod, release = stage.VARIANTS[variant]
        code = "OP5E03L1" if variant == "lineage" else "-"
        return (
            f"CHECKED_TARGET {prod} {release} {flavor} {code}\n"
            + "".join(f"{k}='{v}'\n" for k, v in settings.items())
            + f"CHECKED_DUMPVARS {prod}-{release}-{flavor}\n"
        )

    def test_all_four_products(self):
        for variant in stage.VARIANTS:
            for flavor in stage.FLAVORS:
                result = evidence.validate(self.log(variant, flavor), variant, flavor)
                expected = DATA["targets"][variant]["evaluated"][flavor]
                self.assertEqual(result["target"], expected["target"])
                self.assertEqual(result["values"], expected["values"])

    def test_mixed_or_incomplete_log(self):
        good = self.log("lineage", "user")
        for bad in (
            good.replace("TARGET_RELEASE=''", "TARGET_RELEASE='bp2a'"),
            good.replace("TARGET_RELEASE=''\n", ""),
            good.split("CHECKED_DUMPVARS")[0],
            "CHECKED_TARGET k13_ple110 bp2a user -\n" + good,
            good + "CHECKED_TARGET k13_ple110 bp2a user -\n",
            "mv: bad test\n" + good,
        ):
            with self.assertRaises(ValueError):
                evidence.validate(bad, "lineage", "user")
        self.assertTrue(
            evidence.validate(
                good.replace("TARGET_RELEASE=''", "TARGET_RELEASE='bp4a'"), "lineage", "user"
            )
        )

    def test_only_known_aosp_fallback(self):
        for variant in ("aosp", "lineage"):
            log = self.log(variant, "user").replace(
                "ro.zygote=zygote64", "ro.zygote=zygote64 ro.zygote?=zygote32"
            )
            if variant == "aosp":
                self.assertTrue(evidence.validate(log, variant, "user"))
            else:
                with self.assertRaises(ValueError):
                    evidence.validate(log, variant, "user")
            for bad in (log.replace("ro.zygote=zygote64 ", ""), log.replace("ro.zygote?=", "ro.zygote=")):
                with self.assertRaises(ValueError):
                    evidence.validate(bad, variant, "user")

    def test_conflicting_zygote(self):
        good = self.log("lineage", "user")
        for key in evidence.PROPERTY_VARS:
            if key == "PRODUCT_VENDOR_PROPERTIES":
                continue
            with self.subTest(key=key), self.assertRaises(ValueError):
                evidence.validate(
                    good.replace(key + "='", key + "='ro.zygote?=zygote64_32 "), "lineage", "user"
                )

    def test_strict_product(self):
        original = self.log("lineage", "user")
        for before, after in (
            ("TARGET_2ND_ARCH=''", "TARGET_2ND_ARCH='arm'"),
            ("ro.zygote=zygote64", "ro.zygote=zygote64_32"),
            ("ro.sf.lcd_density=560", "ro.sf.lcd_density=480"),
            ("ple110_audio_matrix_202504", ""),
            ("BOARD_AVB_ENABLE='true'", "BOARD_AVB_ENABLE='false'"),
            ("CHECKED_TARGET", "error: broken\nCHECKED_TARGET"),
        ):
            with self.subTest(before=before):
                self.assertIn(before, original)
                with self.assertRaises(ValueError):
                    evidence.validate(original.replace(before, after), "lineage", "user")


if __name__ == "__main__":
    unittest.main()
