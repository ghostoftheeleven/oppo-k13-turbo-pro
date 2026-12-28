"""Offline tests for the two C.58 checksum tables and their limited scope."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_c58 as c58


class CompareC58(unittest.TestCase):
    def test_published_tables(self):
        result = c58.verify()
        self.assertEqual(len(result["equal"]), 52)
        self.assertEqual(result["only_rollback"], ["my_company", "my_preload"])
        self.assertEqual(result["only_catalog"], [])
        self.assertEqual(result["different"], [])
        for part in ("abl", "uefi", "boot", "recovery", "init_boot", "vendor_boot", "dtbo"):
            self.assertIn(part, result["equal"])

    def test_catalog_match_does_not_extend_avb(self):
        data = json.loads((c58.REPORTS / "avb.json").read_bytes())
        self.assertFalse(data["real_device_inspected"])
        self.assertIsNone(data["oem_unlock_allowed"])
        checked = data["samples"]["c58"]["sources_sha256"]
        self.assertEqual(len(checked), 15)
        self.assertNotIn("abl", checked)
        self.assertNotIn("uefi", checked)
        self.assertTrue(set(checked) <= set(c58.verify()["equal"]))

    def test_distinguish_missing_from_different(self):
        result = c58.compare({"a": 1, "b": 2, "c": 2}, {"b": 3, "c": 2, "d": 1})
        self.assertEqual(
            result,
            {"equal": ["c"], "different": ["b"], "only_catalog": ["a"], "only_rollback": ["d"]},
        )

    def test_no_ambiguous_names_or_hash_prefixes(self):
        digest = b"1" * 64
        line = digest + b"  abl.img\n"
        self.assertEqual(c58.parse(line), {"abl": digest.decode()})
        for bad in (
            b"",
            line + line,
            line[1:],
            line[:-1],
            line.replace(b"  ", b" "),
            line.replace(b"abl", b"../abl"),
            line.replace(b"abl", b"boot") + line,
            line.replace(b"1", b"Z"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                c58.parse(bad)


if __name__ == "__main__":
    unittest.main()
