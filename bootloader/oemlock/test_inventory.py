"""Synthetic tests of the inventory. No dump.erofs, Android files or device needed."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import inventory as inv
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import inventory as inv


def record(body="", root="manifest", kind="device"):
    return inv.xml_info(f'<{root} type="{kind}">{body}</{root}>'.encode())


def hal(body="", fmt="aidl", root="manifest", package=inv.PACKAGE):
    return record(f'<hal format="{fmt}"><name>{package}</name>{body}</hal>', root)


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, value in files.items():
            z.writestr(name, value)
    return stream.getvalue()


def proto(name=b"test.apex"):
    return b"\x0a" + bytes([len(name)]) + name + b"\x10\x81\x01"


def synthetic():
    example = inv.Factory()
    example.links.update(inv.LINKS)
    example.xml = {f"vendor/etc/vintf/manifest_{sku}.xml": record() for sku in inv.SKUS}
    for radio in inv.RADIOS:
        example.xml[f"odm/etc/vintf/telephony_manifest_{radio}.xml"] = record()
    return example


class XmlTests(unittest.TestCase):
    def test_matrix_only_is_never_a_service(self):
        item = hal(
            "<interface><name>IOemLock</name><instance>default</instance></interface>",
            root="compatibility-matrix",
        )
        xml = {"abc": item}
        self.assertEqual(inv.mentions(xml, "manifest")["hal_records"], 0)
        self.assertEqual(
            inv.mentions(xml, "compatibility-matrix")["literal_default_records"],
            {"aidl": 1, "hidl": 0},
        )

    def test_legacy_and_full(self):
        for fmt, name in (
            ("aidl", "IOemLock/default"),
            ("aidl", inv.PACKAGE + ".IOemLock/default"),
            ("hidl", "@1.0::IOemLock/default"),
            ("hidl", inv.PACKAGE + "@1.0::IOemLock/default"),
        ):
            with self.subTest(fmt=fmt, name=name):
                row = hal(f"<fqname>{name}</fqname>", fmt)
                self.assertTrue(row["hits"][0]["literal_default"])
                self.assertEqual(row["hits"][0]["format"], fmt)

    def test_each_hal_counted_once(self):
        item = hal(
            "<version>1.0</version><fqname>@1.0::IOemLock/default</fqname>"
            "<interface><name>IOemLock</name><instance>default</instance></interface>",
            "hidl",
        )
        self.assertEqual(len(item["hits"]), 1)
        self.assertEqual(item["hits"][0]["versions"], ["1.0"])

    def test_not_just_a_substring(self):
        item = record(
            "<!-- android.hardware.oemlock --><hal><name>vendor.android.hardware.oemlock</name></hal>"
        )
        self.assertFalse(item["hits"])
        for text in (
            "<fqname>IOemLock/default2</fqname>",
            "<fqname>@1.0::IOemLock/default</fqname>",
            "<interface><name>Other</name><instance>default</instance></interface>",
            "<interface><name>IOemLock</name><regex-instance>.*</regex-instance></interface>",
        ):
            self.assertFalse(hal(text)["hits"][0]["literal_default"])

    def test_override_does_not_invent_an_instance(self):
        hit = record('<hal override="true"><name>android.hardware.oemlock</name></hal>')["hits"][0]
        self.assertTrue(hit["override"])
        self.assertFalse(hit["literal_default"])

    def test_unsupported_xml(self):
        for data in (
            b"",
            b"<x/>",
            b"<manifest/>",
            b'<!DOCTYPE manifest><manifest type="device"/>',
            b'<manifest type="framework"><xi:include xmlns:xi="http://www.w3.org/2001/XInclude"/></manifest>',
            b'<manifest type="device">\0</manifest>',
        ):
            with self.assertRaises(ValueError):
                inv.xml_info(data)

    def test_unknown_format(self):
        with self.assertRaises(ValueError):
            hal("", "unknown")


class ImageReaders(unittest.TestCase):
    def test_erofs(self):
        listing = b"header\nNID TYPE FILENAME\n 4 2 .\n 2 2 ..\n 5 1 file\n 7 7 link\n"
        self.assertEqual(inv.listing(listing, True), {"file": "file", "link": "link"})
        with self.assertRaises(ValueError):
            inv.listing(listing + b" 6 1 file\n", True)

    def test_ext4(self):
        data = b"/2/040755/0/0/.//\n/2/040755/0/0/..//\n/5/100644/0/0/data/12/\n"
        self.assertEqual(inv.listing(data, False), {"data": "file"})

    def test_short_or_missing_reader_output(self):
        for raw in (b"", b"NID TYPE FILENAME\n", b"NID TYPE FILENAME\n1 2 .\n"):
            with self.assertRaises(ValueError):
                inv.listing(raw, True)

    def test_only_read_commands(self):
        for signature, program, arg in (
            (b"\xe2\xe1\xf5\xe0", "dump.erofs", "--cat"),
            (bytes(56) + b"\x53\xef", "debugfs", "-R"),
        ):
            with tempfile.TemporaryFile() as img, tempfile.TemporaryFile() as out:
                img.write(bytes(1024) + signature)
                img.flush()
                fs = inv.Filesystem(img, {program: program}, Path("."))

                def reply(cmd, **kwargs):
                    kwargs["stdout"].write(b"ok")
                    return subprocess.CompletedProcess(cmd, 0, stderr=b"")

                with patch.object(inv.subprocess, "run", side_effect=reply) as action:
                    fs.copy("/etc/vintf/manifest.xml", out, 20)
                    argv = action.call_args.args[0]
                    self.assertEqual(argv[:2], [program, arg])
                    self.assertNotIn("-w", argv)
                    if program == "debugfs":
                        self.assertEqual(argv[2], "cat /etc/vintf/manifest.xml")
                    self.assertTrue(argv[-1].startswith("/proc/self/fd/"))
                    self.assertEqual(out.read(), b"ok")

    def test_reader_errors_do_not_become_empty_directories(self):
        with tempfile.TemporaryFile() as img, tempfile.TemporaryFile() as out:
            img.write(bytes(1080) + b"\x53\xef")
            img.flush()
            fs = inv.Filesystem(img, {"debugfs": "debugfs"}, Path("."))

            def error(cmd, **kwargs):
                kwargs["stdout"].write(b"partial")
                return subprocess.CompletedProcess(cmd, 0, stderr=b"debugfs 1.47\nreader error\n")

            with (
                patch.object(inv.subprocess, "run", side_effect=error),
                self.assertRaises(ValueError),
            ):
                fs.copy("/etc/vintf", out, 1024, True)

    def test_bad_path_never_reaches_a_reader(self):
        with tempfile.TemporaryFile() as img:
            img.write(bytes(1024) + b"\xe2\xe1\xf5\xe0")
            img.flush()
            fs = inv.Filesystem(img, {}, Path("."))
            for path in ("relative", "/etc//x", "/a/../b", "/a b", "/x\nb"):
                with self.assertRaises(ValueError):
                    fs.copy(path, None, 10)

    def test_known_link_is_only_recorded(self):
        calls = []

        class Fake:
            kind = "erofs"

            def ls(self, path):
                return {"network_manifest.xml": "link"}

            def read(self, path):
                calls.append(path)
                return b"//proc/oplusManifest/network_manifest"

        f = inv.Factory()
        f.visit(Fake(), "/etc/vintf/manifest", "odm/etc/vintf/manifest")
        self.assertEqual(calls, ["/etc/vintf/manifest/network_manifest.xml"])
        self.assertEqual(len(f.links), 1)
        self.assertFalse(f.xml)

    def test_unexpected_link_rejected(self):
        class Fake:
            kind = "erofs"

            def ls(self, path):
                return {"network_manifest.xml": "link"}

            def read(self, path):
                return b"/etc/other"

        with self.assertRaises(ValueError):
            inv.Factory().visit(Fake(), "/etc/vintf/manifest", "odm/etc/vintf/manifest")


class ApexReaders(unittest.TestCase):
    def test_apex_and_compressed_apex(self):
        raw = archive(
            {"apex_manifest.pb": proto(), "apex_payload.img": b"payload", "unrelated": b"ignored"}
        )
        outer = archive({"apex_manifest.pb": proto(), "original_apex": raw})
        for blob, compressed in ((raw, False), (outer, True)):
            payload = io.BytesIO()
            self.assertEqual(inv.unpack(io.BytesIO(blob), payload, compressed, None), ("test.apex", 129))
            self.assertEqual(payload.read(), b"payload")

    def test_capex_identity_mismatch(self):
        raw = archive({"apex_manifest.pb": proto(), "apex_payload.img": b"payload"})
        nested = archive({"apex_manifest.pb": proto(b"other"), "original_apex": raw})
        with self.assertRaises(ValueError):
            inv.unpack(io.BytesIO(nested), io.BytesIO(), True, None)

    def test_member_limits(self):
        stream = io.BytesIO(archive({"item": b"1234"}))
        with zipfile.ZipFile(stream) as z:
            for name, size in (("absent", 100), ("item", 3)):
                with self.assertRaises(ValueError):
                    inv.member(z, name, io.BytesIO(), size)

    def test_duplicated_apex_member(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive, self.assertWarns(UserWarning):
            archive.writestr("apex_payload.img", b"1")
            archive.writestr("apex_payload.img", b"2")
        stream.seek(0)
        with zipfile.ZipFile(stream) as z, self.assertRaises(ValueError):
            inv.member(z, "apex_payload.img", io.BytesIO(), 4096)

    def test_invalid_module(self):
        for blob in (
            b"",
            b"\x0a",
            b"\x80" * 12,
            proto(b"../bad"),
            proto() + proto(),
            b"\x10\x05",
            b"\x0a\x02a",
        ):
            with self.assertRaises(ValueError):
                inv.module_id(blob)


class SummaryTests(unittest.TestCase):
    def test_sku_and_radio_are_separate(self):
        data = synthetic()
        target = hal("<fqname>IOemLock/default</fqname>")
        data.xml["vendor/etc/vintf/manifest_tuna.xml"] = target
        data.xml["odm/etc/vintf/telephony_manifest_ssss.xml"] = target
        data.xml["vendor/etc/vintf/manifest/child/unused.xml"] = target
        rows = inv.summary("c58", data)
        self.assertEqual(rows["manifest"]["hal_records"], 3)
        self.assertEqual(rows["xml"]["nested_below_fragments"], 1)
        for sku in inv.SKUS:
            for radio in inv.RADIOS:
                combo = rows["vendor_skus"][sku]["profiles"][radio]
                self.assertEqual(combo["manifest"], 2)
                self.assertEqual(
                    combo["default_in_manifest"]["aidl"], int(sku == "tuna") + int(radio == "ssss")
                )

    def test_all_modules_and_matrix_counted_separately(self):
        data = synthetic()
        for module in ("x", "y"):
            data.apex[module] = {
                "part": "vendor",
                "filesystem": "ext4",
                "compressed": False,
                "sha256": "0" * 64,
            }
        data.xml["apex/x/etc/vintf/first.xml"] = hal("<fqname>IOemLock/default</fqname>")
        data.xml["system/etc/vintf/m.xml"] = hal("", root="compatibility-matrix")
        result = inv.summary("c58", data)
        self.assertEqual(result["apex"]["modules"], 2)
        self.assertEqual(result["apex"]["modules_with_vintf"], 1)
        self.assertEqual(result["manifest"]["hal_records"], 1)
        self.assertEqual(result["matrix"]["hal_records"], 1)
        self.assertTrue(all(not flag for key, flag in result["scope"].items() if key != "factory_only"))

    def test_missing_radio_link_and_sku(self):
        for variant in ("link", "sku"):
            data = synthetic()
            if variant == "link":
                data.links.clear()
            else:
                del data.xml["vendor/etc/vintf/manifest_kera.xml"]
            with self.assertRaises(ValueError):
                inv.summary("a28", data)

    def test_only_hash_matched_partitions(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            path = root / "system.img"
            path.write_bytes(b"abc")
            self.assertEqual(inv.regular(path, 3, inv.digest(b"abc"), stack).read(), b"abc")
            link = root / "alias.img"
            link.symlink_to(path)
            for item, size, hashed in (
                (path, 4, inv.digest(b"abc")),
                (path, 3, inv.digest(b"bad")),
                (link, 3, inv.digest(b"abc")),
            ):
                with self.assertRaises(ValueError):
                    inv.regular(item, size, hashed, stack)

    def test_refuse_before_reader(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(inv, "Filesystem") as reader:
            (Path(tmp) / "system.img").write_bytes(b"no")
            with self.assertRaises(ValueError):
                inv.scan("a28", Path(tmp))
            reader.assert_not_called()

    def test_all_hashes_before_any_image_reader(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(inv, "Filesystem") as reader:
            root = Path(tmp)
            for part in inv.PARTS:
                (root / (part + ".img")).write_bytes(b"abc" if part != "odm" else b"xyz")
            expected = {p: (3, inv.digest(b"abc")) for p in inv.PARTS}
            with (
                patch.dict(inv.PINS, {"c58": expected}),
                self.assertRaisesRegex(ValueError, "SHA-256"),
            ):
                inv.scan("c58", root)
            reader.assert_not_called()

    def test_no_paths_on_failure(self):
        out, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(inv, "scan", side_effect=ValueError("private")),
            contextlib.redirect_stderr(errors),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(inv.main(["--build", "c58", "--stock", "secret"]), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertNotIn("private", errors.getvalue())
        self.assertNotIn("secret", errors.getvalue())

    def test_partial_indexes_never_report_success(self):
        data = synthetic()
        data.apex["empty.apex"] = {"sha256": inv.digest(b"example")}
        expected = (inv.digest_xml(data.xml), inv.module_index(data.apex))
        inv.check_index(data, expected)
        data.apex.clear()
        with self.assertRaises(ValueError):
            inv.check_index(data, expected)
        data.apex["empty.apex"] = {"sha256": inv.digest(b"example")}
        del data.xml["vendor/etc/vintf/manifest_sun.xml"]
        with self.assertRaises(ValueError):
            inv.check_index(data, expected)

    def test_archive_compatible_index(self):
        records = {"b": {"sha256": "z"}, "a": {"sha256": "y"}}
        self.assertEqual(inv.digest_xml(records), inv.digest(b'{"a":"y","b":"z"}'))
        self.assertEqual(inv.module_index(records), inv.digest_xml(records))
        self.assertEqual(json.loads(inv.formatted(records)), records)


if __name__ == "__main__":
    unittest.main()
