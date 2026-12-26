#!/usr/bin/env python3
"""Exercise the offline runner without Android tools or a phone."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check as c


def reference(kind, build):
    return json.loads((HERE / f"{kind}-{build}.json").read_bytes())


class OfflineChecks(unittest.TestCase):
    def test_reports_are_scoped(self):
        self.assertEqual(set(c.permissions.HASHES), set(c.inventory.PINS))
        self.assertEqual(set(c.services.JARS), set(c.inventory.PINS))
        self.assertEqual(set(c.inventory.PINS), {"a28", "c58"})
        for build in c.inventory.PINS:
            for name in ("inventory", "permissions", "services"):
                data = reference(name, build)
                c.compare(build, name, data)
                with self.assertRaises(c.inventory.InventoryError):
                    c.compare("a28" if build == "c58" else "c58", name, data)
                changed = copy.deepcopy(data)
                changed["oppo_approval"] = True
                with self.assertRaises(c.inventory.InventoryError):
                    c.compare(build, name, changed)

    def test_sources_are_fixed_and_disjoint(self):
        names = [Path(path).name for paths in c.INPUTS.values() for path in paths]
        self.assertCountEqual(names, [*c.permissions.FILES, "services.jar", "framework.jar"])
        self.assertEqual(set(c.INPUTS), {"system", "system_ext"})

    def test_missing_sdk_stops_before_extraction(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(c.inventory, "scan") as scan,
            patch.object(c, "extract") as extract,
        ):
            out, err = StringIO(), StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                code = c.main(["--stock", root, "--build", "a28", "--build-tools", root])
            self.assertEqual(code, 1)
            self.assertNotIn(root, err.getvalue())
            self.assertEqual(out.getvalue(), "")
            scan.assert_not_called()
            extract.assert_not_called()

    def test_cleanup_after_success_and_failure(self):
        for mismatch in (False, True):
            with self.subTest(mismatch=mismatch), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                seen = []

                def fake_extract(build, stock, tmp):
                    self.assertEqual(build, "a28")
                    self.assertEqual(stock, root)
                    self.assertEqual(tmp.stat().st_mode & 0o077, 0)
                    seen.append(tmp)
                    (tmp / "services.jar").write_bytes(b"synthetic")

                with (
                    patch.object(c.services, "verify_input"),
                    patch.object(c.permissions, "check_file"),
                    patch.object(c.inventory, "scan", return_value=reference("inventory", "a28")),
                    patch.object(c, "extract", side_effect=fake_extract),
                    patch.object(
                        c.permissions,
                        "scan",
                        return_value=reference("permissions", "c58" if mismatch else "a28"),
                    ),
                    patch.object(c.services, "scan", return_value=reference("services", "a28")) as scan,
                ):
                    if mismatch:
                        with self.assertRaises(c.inventory.InventoryError):
                            c.check("a28", root, root)
                        scan.assert_not_called()
                    else:
                        c.check("a28", root, root)
                        scan.assert_called_once_with(
                            "a28", seen[0] / "services.jar", root / "dexdump", seen[0] / "framework.jar"
                        )
                self.assertEqual(len(seen), 1)
                self.assertFalse(seen[0].exists())


if __name__ == "__main__":
    unittest.main()
