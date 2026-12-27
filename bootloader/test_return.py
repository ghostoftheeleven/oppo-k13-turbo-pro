"""Check the published QEMU observations without starting a guest or using USB."""

import json
import unittest
from pathlib import Path

REPORTS = Path(__file__).with_name("reports")
BUILDS = ("a28", "c58")
FASTBOOT = "reboot,fastboot"


def report(name):
    return json.loads((REPORTS / f"{name}.json").read_bytes())


class ReturnToAndroid(unittest.TestCase):
    def test_scope_and_kernels(self):
        baseline = report("bootstat")["samples"]
        for name in (
            "property",
            "reason-ram",
            "metadata-volume",
            "metadata-actions",
            "bootstat",
            "previous-console",
        ):
            with self.subTest(report=name):
                data = report(name)
                self.assertIs(data["device_accessed"], False)
                self.assertIs(data["bootloader_executed"], False)
                self.assertCountEqual(data["samples"], BUILDS)
                for tag, sample in data["samples"].items():
                    self.assertEqual(sample["kernel_sha256"], baseline[tag]["kernel_sha256"])

    def test_reboot_client(self):
        data = report("property")
        self.assertEqual(data["shell_uid"], 2000)
        self.assertIs(data["property_service_simulated"], True)
        self.assertIs(data["root_obtained_on_device"], False)
        for sample in data["samples"].values():
            self.assertEqual(
                sample["powerctl_values"], ["reboot,bootloader", FASTBOOT, "reboot,shell"]
            )
            self.assertEqual(sample["uid_0_powerctl_values"], sample["powerctl_values"])

    def test_recovery_targets(self):
        data = report("reason-ram")
        self.assertIs(data["persistence_after_reset_tested"], False)
        expected = {
            "recovery_replace": ("reboot,bootloader", "bootloader", "bootloader"),
            "ordinary_control": ("reboot,from_fastboot", "from_fastboot", "reboot,from_fastboot"),
            "userspace_control": (FASTBOOT, "recovery", FASTBOOT),
        }
        for tag, sample in data["samples"].items():
            self.assertCountEqual(sample["cases"], expected)
            for name, case in sample["cases"].items():
                with self.subTest(build=tag, case=name):
                    self.assertIs(case["sender_pid_matches_service"], True)
                    self.assertEqual(
                        case["sender_uids"],
                        {"real": 0, "effective": 0, "saved": 0, "filesystem": 0},
                    )
                    self.assertEqual(
                        (case["powerctl"], case["kernel_argument"], case["metadata_after_close"]),
                        expected[name],
                    )

    def test_metadata_mounts(self):
        for name in ("metadata-volume", "metadata-actions"):
            data = report(name)
            for flag in (
                "persistence_after_reset_tested",
                "physical_storage_attached",
                "full_oem_startup",
            ):
                self.assertIs(data[flag], False)
            self.assertEqual(
                data["volume"],
                {
                    "bytes": 67108864,
                    "filesystem": "f2fs",
                    "initial_reason": FASTBOOT,
                    "one_seed_for_all_guests": True,
                },
            )
            for tag, sample in data["samples"].items():
                for key, mounted in (("available_only", False), ("mounted_control", True)):
                    with self.subTest(report=name, build=tag, case=key):
                        case = sample["cases"][key]
                        self.assertIs(case["seed_verified_in_guest"], True)
                        self.assertIs(case["first_stage_skipped"], True)
                        self.assertIs(case["preconnected_by_test"], mounted)
                        self.assertEqual(case["f2fs_mounts_observed"], int(mounted))
                        self.assertIs(
                            case["raw_seed_matches_at_shutdown"], None if mounted else True
                        )
                        stop = case["shutdown"]
                        self.assertEqual(stop["kernel_argument"], "bootloader")
                        self.assertIs(stop["metadata_open_enoent"], not mounted)
                        self.assertEqual(
                            stop["metadata_after_close"], "bootloader" if mounted else None
                        )
                        if name == "metadata-actions":
                            self.assertIs(case["stock_actions"]["stock_lines_retained"], True)
                            self.assertIs(case["stock_actions"]["binder_services_complete"], False)

    def test_previous_console_against_same_inputs(self):
        data = report("previous-console")
        self.assertIs(data["real_android_boot"], False)
        self.assertIs(data["metadata_and_properties_synthetic"], True)
        self.assertIs(data["pstore_from_previous_guest_boot"], True)
        self.assertIsNone(data["cause_of_return"])
        self.assertEqual(data["samples"]["a28"]["cases"], data["samples"]["c58"]["cases"])
        baseline = report("bootstat")["samples"]
        retained = {
            "retained_file",
            "retained_property",
            "both_retained",
            "early_generic",
            "early_fastboot",
        }
        controls = {
            "ordinary_exit": ("from_fastboot", "reboot,from_fastboot", 1),
            "userspace": ("recovery", "recovery", 3),
        }
        for tag, sample in data["samples"].items():
            for key in ("system_files_sha256", "bootstat_rc_sha256"):
                self.assertEqual(sample[key], baseline[tag][key])
            self.assertEqual(len(baseline[tag]["cases"]), 13)
            self.assertCountEqual(
                sample["cases"], retained | {"updated_file", "history_only"} | set(controls)
            )
            for name, case in sample["cases"].items():
                with self.subTest(build=tag, case=name):
                    fixture = "retained_file" if name in controls else name
                    self.assertEqual(case["second_boot_fixture"], fixture)
                    before = baseline[tag]["cases"][fixture]
                    after = case["bootstat"]
                    self.assertEqual(before["input"], after["input"])
                    self.assertEqual(before["input"]["console_target"], "")
                    self.assertEqual(before["boot_reason_id"], after["boot_reason_id"])
                    if name in retained:
                        self.assertEqual(
                            (before["sys_reason"], before["system_boot_reason_id"]), (FASTBOOT, 196)
                        )
                    if name == "early_fastboot":
                        for key in ("early", "metadata"):
                            self.assertEqual(before["input"][key], FASTBOOT)
                        for record in (before, after):
                            self.assertEqual(record["ro_after_record"], FASTBOOT)
                            self.assertEqual(record["sys_last"], FASTBOOT)
                            self.assertEqual(record["boot_reason_id"], 196)
                    if name not in controls:
                        self.assertIn("kernel_bootloader", case["previous_console_last_64_kib"])
                    self.assertEqual(
                        after["sys_last"],
                        "bootloader" if name in {"updated_file", "history_only"} else FASTBOOT,
                    )
                    actual = (
                        case["kernel_argument"],
                        after["sys_reason"],
                        after["system_boot_reason_id"],
                    )
                    self.assertEqual(actual, controls.get(name, ("bootloader", "bootloader", 55)))


if __name__ == "__main__":
    unittest.main()
