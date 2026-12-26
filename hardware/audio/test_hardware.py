# SPDX-License-Identifier: Apache-2.0
"""Offline tests. No SDK, firmware files, device or third-party packages required."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import audio
import check
import common
import native
import stage
import stock


class Reference(unittest.TestCase):
    def setUp(self):
        self.data = common.read_json("report.json")
        self.base = self.data["stock"]
        self.host = self.data["native"]

    def test_published_results(self):
        check.verify(self.data)
        self.assertEqual(self.data["schema"], "ple110.hardware.v1")
        self.assertEqual(self.base["build"], "PLE110_16.0.10.600(CN01)")
        self.assertNotIn(Path.home().as_posix().rstrip("/") + "/", common.formatted(self.data))
        self.assertNotIn("<manifest", common.formatted(self.data))

    def test_no_device_or_host_command_for_saved_results(self):
        with patch("subprocess.run", side_effect=AssertionError):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                self.assertEqual(check.main(["--json"]), 0)
            self.assertEqual(json.loads(stream.getvalue()), self.data)

    def test_argument_guards(self):
        for args in (
            ["--native"],
            ["--sdk", "."],
            ["--lineage", "."],
            ["--work", "."],
            ["--stock", "."],
        ):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                check.main(args)
            self.assertEqual(e.exception.code, 2)

    def test_workspace_must_be_separate(self):
        with tempfile.TemporaryDirectory() as name, contextlib.redirect_stderr(io.StringIO()):
            target = Path(name) / "should-not-exist"
            self.assertEqual(check.main(["--stock", name, "--sdk", name, "--work", str(target)]), 2)
            self.assertFalse(target.exists())

    def test_product_out_is_also_protected(self):
        with tempfile.TemporaryDirectory() as name, contextlib.redirect_stderr(io.StringIO()):
            root = Path(name)
            product = root / "product-out"
            product.mkdir()
            alias = root / "link"
            alias.symlink_to(product)
            args = [
                "--stock", str(root / "stock"),
                "--sdk", str(root / "sdk"),
                "--product-out", str(product),
            ]
            with patch.object(check, "fresh", side_effect=AssertionError):
                for target in (product, product / "temp", alias / "temp"):
                    self.assertEqual(check.main([*args, "--work", str(target)]), 2)
                with patch("tempfile.gettempdir", return_value=str(product)):
                    self.assertEqual(check.main(args), 2)
            self.assertEqual(list(product.iterdir()), [])

    def test_locks(self):
        for fname, group, n in (
            ("c58", "files", stock.PINNED_FILES),
            ("lineage", "files", native.NATIVE_FILES),
            ("sdk", "libraries", 107),
        ):
            lock = common.read_json(fname + ".lock.json")
            self.assertEqual(len(lock[group]), n)
            for path, fields in lock[group].items():
                self.assertEqual(common.verified_relative(path), path)
                self.assertGreater(fields["bytes"], 0)
                self.assertRegex(fields["sha256"], "^[a-f0-9]{64}$")
        lock = common.read_json("lineage.lock.json")
        self.assertEqual(len(lock["aidl"]), 85)
        self.assertEqual(len(lock["java"]), 39)
        self.assertEqual(
            lock["files"][native.CORE + "2/" + native.VENDOR_PARAMETER],
            lock["files"][native.CORE + "3/" + native.VENDOR_PARAMETER],
        )
        for path in lock["aidl"] + lock["java"]:
            self.assertIn(path, lock["files"])
        for repo, ref in lock["repositories"].items():
            self.assertEqual(common.verified_relative(repo), repo)
            self.assertRegex(ref["commit"], "^[a-f0-9]{40}$")
            self.assertRegex(
                ref["url"], r"^https://(github\.com/LineageOS/|android\.googlesource\.com/)"
            )

    def test_sku_and_qti_prop(self):
        selection = self.base["hal"]["sku_selection"]
        self.assertEqual(selection["soc_ids_for_tuna"], [655, 681, 694])
        self.assertFalse(any(selection["odm_main_files"].values()))
        self.assertEqual(
            self.base["audio"]["settings"]["declarations"]["system/build.prop"][stock.VA_SYSTEM],
            ["1", "1"],
        )
        self.assertEqual(
            self.base["hal"]["declarations"]["android.hardware.audio.core.IConfig/default"][
                "version"
            ],
            2,
        )
        self.assertEqual(
            self.base["hal"]["declarations"]["vendor.oplus.hardware.misc.IOplusMisc/default"][
                "version"
            ],
            1,
        )

    def test_missing_and_historical_metrics(self):
        fan = self.base["cooling"]
        self.assertEqual(fan["node_counts"], {"boot": 5, "post-fs-data": 2})
        self.assertEqual(fan["selected_levels"]["FullSpeed"], [5])
        self.assertEqual(fan["selected_levels"]["RiderModeWithHBM"], [6])
        self.assertFalse(self.base["thermal"]["mentions_fan_in_three_odm_files"])
        self.assertEqual(self.base["thermal"]["gear_entries"], 1206)

    def test_legacy_and_projected_are_different(self):
        self.assertEqual(self.host["policies"]["tuna"]["default"], "stub")
        self.assertEqual(self.host["policies"]["tuna_qssi"]["default"], "stub")
        self.assertEqual(self.host["policies"]["odm"]["default"], "none")
        self.assertEqual(self.host["projection"]["odm"]["all"]["default"], "speaker")
        self.assertEqual(self.host["projection"]["vendor"]["all"]["posted_ports"], 55)
        self.assertEqual(self.host["projection"]["odm"]["all"]["posted_ports"], 52)
        self.assertEqual(self.host["policies"]["odm"]["legacy_unknown"], 28)

    def test_non_numeric_success_cannot_mask_loss(self):
        bad = self.host["projection"]["odm"]["all"]
        for key in (
            "posted_ports",
            "posted_profiles",
            "posted_routes",
            "used_aidl",
            "parcel",
            "rejected",
        ):
            fake = {**bad, key: bad[key] + 1}
            self.assertRaises(
                ValueError,
                native.check_projection,
                fake,
                self.base["audio"]["primary"]["odm"],
                "all",
            )

    def test_missed_categories_or_schema_changes(self):
        entry = self.host["policies"]["odm"]
        for key in (
            "legacy_unknown",
            "x_unknown",
            "converted",
            "xsd_aidl",
            "xsd_seven_one",
            "convertible_groups",
        ):
            fake = {**entry, key: 1 if entry[key] != 1 else 0}
            self.assertRaises(
                ValueError, native.check_legacy, fake, self.base["audio"]["xml"]["odm"]
            )

    def test_synthetic_adapter_outputs(self):
        rows = [
            "foundPos: 7",
            "adapter=qti scopes=2 pairs=8 returned=8 roundtrips=2 a2dp=0 le=0",
            "adapter=example scopes=2 pairs=8 returned=0 roundtrips=0 a2dp=0 le=0",
        ]
        self.assertEqual(native.check_adapter(rows)["qti"], self.host["adapter"]["qti"])
        for bad in (
            rows[:2],
            rows + [rows[1]],
            rows + [rows[2]],
            [rows[1].replace("a2dp=0", "a2dp=1"), rows[2]],
        ):
            self.assertRaises(ValueError, native.check_adapter, bad)

    def test_native_parser(self):
        self.assertEqual(
            native.native_fields("id=2 data=a,b title=/a/b"),
            {"id": 2, "data": "a,b", "title": "/a/b"},
        )
        for value in ("id=2 id=3", "=value", "name", "k=;", "2port=data", "a=b=c"):
            self.assertRaises(ValueError, native.native_fields, value)


class Parsing(unittest.TestCase):
    def test_no_entities_or_non_utf8(self):
        for unsafe in (
            b"<!DOCTYPE x><x/>",
            b'<!ENTITY a "123"><x/>',
            "<x/>".encode("utf-16"),
            b"\xff<x/>",
            b"",
        ):
            self.assertRaises(ValueError, common.xml, unsafe)
        self.assertEqual(common.xml(b"\xef\xbb\xbf<x/>").tag, "x")

    def test_paths(self):
        for name in (
            "/a",
            "../../a",
            "a/b/../c",
            "a/./b",
            "a///c",
            "",
            r"a\b",
            "a?c",
            "a\nc",
            "a b",
            "a:1",
            "~user",
        ):
            self.assertRaises(ValueError, common.verified_relative, name)

    def test_xinclude_allowed_and_bounded(self):
        head = b'<r xmlns:i="http://www.w3.org/2001/XInclude"><i:include href="b.xml"/></r>'
        db = {"dir/a.xml": head, "dir/b.xml": b"<child/>"}
        root, refs = audio.expand(db, "dir/a.xml")
        self.assertEqual(root[0].tag, "child")
        self.assertEqual(refs, set(db))
        for bad in (
            b"a.xml",
            b"../b.xml",
            b"x.xml",
            b"http://127.0.0.1/a",
            b'b.xml" parse="text',
            b'b.xml" xml:base="/outside/',
        ):
            db["dir/a.xml"] = head.replace(b"b.xml", bad)
            self.assertRaises(ValueError, audio.expand, db, "dir/a.xml")

    def test_graph(self):
        raw = b"""<module><mixPorts><mixPort name="m" role="source"/></mixPorts>
        <devicePorts><devicePort tagName="d" role="sink"/></devicePorts>
        <routes><route sink="d" sources="m"/></routes></module>"""
        self.assertEqual(
            audio.graph(common.xml(raw)),
            {"devices": 1, "mixes": 1, "routes": 1, "links": 1, "unused_ports": 0},
        )
        for bad in (
            raw.replace(b'tagName="d"', b'tagName="m"'),
            raw.replace(b'sink="d"', b'sink="x"'),
            raw.replace(b'sources="m"', b'sources="x"'),
            raw.replace(b'role="source"', b'role="sink"'),
        ):
            self.assertRaises(ValueError, audio.graph, common.xml(bad))

    def test_policy_volume(self):
        raw = b"""<audioPolicyConfiguration version="7.0"><modules><module name="test"/></modules>
        <volumes><reference name="r"><point>1,-30</point></reference>
        <volume stream="MUSIC" deviceCategory="DEVICE_CATEGORY_A2DP" ref="r"/></volumes>
        </audioPolicyConfiguration>"""
        data = audio.policy({"a": raw}, "a")[0]["volume"]
        self.assertEqual(data["outside_standard"], {"DEVICE_CATEGORY_A2DP": 1})
        for bad in (
            raw.replace(b'ref="r"', b'ref="x"'),
            raw.replace(b"1,-30", b"101,-30"),
            raw.replace(b"1,-30", b"bad"),
        ):
            self.assertRaises(ValueError, audio.policy, {"a": bad}, "a")

    def test_mixer_path_cycle(self):
        db = {
            "odm/etc/mixer_paths.xml": b'<mixer><path name="p"><path name="p"/></path></mixer>',
            "odm/etc/resourcemanager.xml": b"<resource_manager_info/>",
        }
        self.assertRaises(ValueError, audio.pal, db, "odm")
        db["odm/etc/mixer_paths.xml"] = b'<mixer><path name="p"><path name="q"/></path></mixer>'
        self.assertRaises(ValueError, audio.pal, db, "odm")

    def test_effect_paths(self):
        raw = b"""<audio_effects_conf><libraries><library name="x" path="libtest.so"/></libraries>
           <effects><effect name="z" library="x"/></effects></audio_effects_conf>"""
        result = audio.effects(raw, {"odm": {"libtest.so"}, "vendor": {"libtest.so"}})
        self.assertEqual(result["files_by_partition"], {"odm": 1})
        self.assertEqual(
            audio.effects(raw, {})["unresolved"], [{"name": "libtest.so", "referenced": True}]
        )
        self.assertRaises(ValueError, audio.effects, raw.replace(b"libtest", b"/libtest"), {})
        self.assertRaises(
            ValueError, audio.effects, raw.replace(b'library="x"', b'library="notfound"'), {}
        )

    def test_separate_contexts(self):
        raw = b"prop u:object_r:test:s0 exact bool\n"
        self.assertEqual(stock.contexts(raw, {"prop"}), {"prop": "u:object_r:test:s0 exact bool"})
        self.assertRaises(ValueError, stock.contexts, raw + raw, {"prop"})

    def test_file_bound(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "input"
            path.write_bytes(b"012345")
            self.assertRaises(ValueError, common.checked_file, path, 5)
            self.assertEqual(common.checked_file(path, 6), b"012345")

    def test_fail_before_erofs_in_wrong_partition(self):
        with (
            patch("stock.tool", return_value=Path("placeholder")),
            patch("stock.cmd", side_effect=AssertionError),
        ):
            s = stock.Stock(Path.cwd(), None)
            self.assertRaises(ValueError, s.run, "--cat", "unknown/private")


class Staged(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name) / "product-out"
        for name in stage.PARTITIONS:
            (self.root / name).mkdir(parents=True)
        for marker in stage.MARKERS:
            self.put(marker)
        self.stock = common.read_json("report.json")["stock"]

    def put(self, rel, value=""):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        return path

    def audit(self):
        return stage.audit(self.root, self.stock)

    def test_clean_product(self):
        result = self.audit()
        self.assertEqual(result["duplicates"], [])
        self.assertEqual(result["adapter"]["enable_property"], "absent")
        self.assertIn("stock-misc-java-client-absent", result["review"])

    def test_only_selected_strings(self):
        self.put("system/etc/build.prop", "unrelated.whatever=sentinel\n")
        self.put("product/etc/init/test.rc", "service sentinel /system/bin/sentinel\n")
        self.put(
            "system_ext/etc/vintf/manifest/other.xml",
            "<manifest><hal><name>other.sentinel</name></hal></manifest>",
        )
        self.assertNotIn("sentinel", common.formatted(self.audit()))

    def test_flag_without_service(self):
        self.put("system_ext/etc/build.prop", stock.ENABLED + "=true\n")
        self.assertIn("audio-adapter-enabled-provider-unconfirmed", self.audit()["review"])

    def test_duplicate_definition(self):
        self.put("system_ext/etc/init/test.rc", "service vendor.audio-hal-aidl /system/bin/fake\n")
        self.put(
            "product/etc/init/test.rc",
            "  interface aidl android.hardware.thermal.IThermal/default\n",
        )
        self.put(
            "system/etc/vintf/manifest/test.xml",
            """<manifest>
          <hal><name>android.hardware.audio.core</name><fqname>IModule/default</fqname></hal>
          <hal><name>vendor.oplus.hardware.misc</name><interface>
          <name>IOplusMisc</name><instance>default</instance></interface></hal></manifest>""",
        )
        result = self.audit()
        self.assertEqual(len(result["duplicates"]), 4)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(["--product-out", str(self.root)]), 3)

    def test_matching_service(self):
        name = stock.QTI
        rc = f"service {name} /{stage.QTI_PATH}\n  interface aidl {stock.ADAPTER}\n"
        self.put("system_ext/etc/build.prop", stock.ENABLED + "=true\n")
        self.put("system/build.prop", stock.VA_SYSTEM + "=1\n")
        for path in (*stock.QTI_CLIENT, stage.QTI_PATH):
            self.put(path)
        root = "system_ext/etc/selinux/system_ext_"
        labels = self.stock["audio"]["settings"]["va_contexts"]
        self.put(root + "property_contexts", "".join(k + " " + v + "\n" for k, v in labels.items()))
        self.put(root + "service_contexts", stock.ADAPTER + " " + stage.QTI_CONTEXT + "\n")
        self.put("system_ext/etc/init/audio.rc", rc)
        result = self.audit()
        self.assertTrue(result["adapter"]["qti_service_label_matches"])
        self.assertEqual(result["review"], ["stock-misc-java-client-absent"])
        self.put("system/etc/init/repeated.rc", rc)
        self.assertEqual(len(self.audit()["duplicates"]), 2)

    def test_broken_symlink_outside_tree(self):
        (self.root / "system/build.prop").symlink_to(self.root.parent / "external")
        self.assertRaises(ValueError, self.audit)

    def test_switched_flags(self):
        self.assertEqual(stage.flag(["true", "1"]), "true")
        self.assertEqual(stage.flag(["false", "1"]), "conflict")
        self.assertEqual(stage.flag(["?"]), "unknown")
        self.assertEqual(stage.flag([]), "absent")

    def test_no_misassigned_interface(self):
        rc = f"service {stock.QTI} /{stage.QTI_PATH}\n  class hal\nservice other /system/bin/other\n  interface aidl {stock.ADAPTER}\n"
        self.assertEqual(stage.service_info(rc), (1, 0, 1))

    def test_copies_and_paths(self):
        self.put("product/etc/resourcemanager.xml")
        self.put("system_ext/etc/audio/sku_tuna/audio_policy_configuration.xml")
        self.put("product/etc/init/test.rc", "on boot\n  wait /sys/class/leds/fan/state\n")
        review = self.audit()["review"]
        for key in (
            "product/etc/resourcemanager.xml",
            "system_ext/etc/audio/sku_tuna/audio_policy_configuration.xml",
            "product.init.fan-path",
        ):
            self.assertIn(key, review)

    def test_bad_layout(self):
        self.assertRaises(ValueError, stage.audit, self.root.parent, self.stock)
        for name in stage.MARKERS:
            (self.root / name).unlink()
        self.assertRaises(ValueError, self.audit)


if __name__ == "__main__":
    unittest.main()
