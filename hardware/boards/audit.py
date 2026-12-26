# SPDX-License-Identifier: GPL-2.0-only
"""Post-link checks for project 24067. These are static invariants, not a boot test."""

from __future__ import annotations

import struct
from collections import Counter

import board_profile as p
from fdt import cells, require, strings

MEM = "/reserved-memory"
LOG = MEM + "/botloader_mem@0x81CE4000"  # upstream spelling
UEFI = MEM + "/uefi_log_region@81ce4000"
ALIAS = (0x81CE4000, 0x10000)


def available(props):
    return props.get("status", b"okay\0") in (b"ok\0", b"okay\0")


def overlaps(regions):
    """All overlapping pairs, including nested ranges and equal addresses."""
    out = []
    regions = sorted(regions)
    for i, (start, size, path) in enumerate(regions):
        require(size > 0 and start + size <= 1 << 64, "invalid physical range " + path)
        for start2, size2, path2 in regions[i + 1 :]:
            if start + size <= start2:
                break
            out.append(((start, size, path), (start2, size2, path2)))
    return out


def memory(t):
    ns = t.nodes
    require(
        not t.reservations and t.nums("/memory", "reg") == [0] * 4, "unexpected DRAM placeholder"
    )
    require(
        t.nums(MEM, "#address-cells") == [2]
        and t.nums(MEM, "#size-cells") == [2]
        and ns[MEM].get("ranges") == b"",
        "reserved-memory cells",
    )
    fixed = []
    dynamic = {}
    for path, props in ns.items():
        if not path.startswith(MEM + "/") or path.count("/") != 2:
            continue
        require(available(props), "disabled reservation " + path)
        require(not ("no-map" in props and "reusable" in props), "conflicting memory flags")
        require(("reg" in props) != ("size" in props), "ambiguous memory request " + path)
        if "reg" in props:
            data = props["reg"]
            require(data and len(data) % 16 == 0, "bad reg " + path)
            fixed.extend((a, l, path) for a, l in struct.iter_unpack(">QQ", data))
        else:
            size = props["size"]
            align = props.get("alignment", bytes(8))
            require(
                len(size) == len(align) == 8 and int.from_bytes(size, "big") > 0,
                "bad size or alignment",
            )
            align = int.from_bytes(align, "big")
            require(not align & (align - 1), "invalid alignment " + path)
            dynamic[path] = (int.from_bytes(size, "big"), align)
    require(
        overlaps(fixed) == [((*ALIAS, LOG), (*ALIAS, UEFI))],
        "unexpected reserved-memory overlap or missing log alias",
    )
    require("no-map" not in ns[LOG] and "no-map" in ns[UEFI], "log flags changed")
    refs = t.handles()
    require(
        refs[t.nums("/soc/bootloader_log", "linux,contiguous-region")[0]] == LOG, "log consumer"
    )
    require(
        (0xF7C00000, 0x4C00000, MEM + "/oem_vm_region@f7c00000") in fixed
        and (0xFC800000, 0x2B00000, MEM + "/splash_region") in fixed,
        "VM/splash boundary changed",
    )
    regions = [refs[ref] for props in ns.values() for ref in cells(props.get("memory-region", b""))]
    area = Counter(name.split("/")[1] for name in regions)
    require(area == {"reserved-memory": 36, "soc": 23}, "memory-region coverage")
    require((len(fixed), len(dynamic)) == (47, 12), "reservation count")
    unique = sum(size for _, size, node in fixed if node != LOG)
    unmapped = sum(size for _, size, node in fixed if "no-map" in ns[node])
    return {
        "dram_is_placeholder": True,
        "static_entries": len(fixed),
        "unique_fixed_bytes": unique,
        "no_map_bytes": unmapped,
        "requests": len(dynamic),
        "requested_bytes": sum(size for size, _ in dynamic.values()),
        "alias": {"nodes": [LOG, UEFI], "physical_start": hex(ALIAS[0]), "bytes": ALIAS[1]},
        "references": dict(sorted(area.items())),
    }


def regulator_graph(t):
    refs = t.handles()
    nodes = t.nodes
    ranges = 0
    edges = 0
    off = []
    for path, props in nodes.items():
        if all("regulator-" + key + "-microvolt" in props for key in ("min", "max")):
            (lo,) = t.nums(path, "regulator-min-microvolt")
            (hi,) = t.nums(path, "regulator-max-microvolt")
            require(lo <= hi, "invalid voltage interval " + path)
            ranges += 1
        for name, value in props.items():
            if name.endswith("-supply"):
                links = cells(value)
                require(
                    len(links) == 1 and links[0] in refs,
                    "unresolved supply at " + path + ":" + name,
                )
                target = refs[links[0]]
                edges += 1
                if not available(nodes[target]):
                    off.append(
                        {
                            "from": path,
                            "field": name,
                            "to": target,
                            "source_status_enabled": available(props),
                        }
                    )
    count = sum("regulator-name" in props for props in nodes.values())
    require((count, ranges, edges, len(off)) == (115, 88, 218, 5), "changed regulator graph")
    return {
        "named_regulators": count,
        "voltage_pairs": ranges,
        "resolved_supplies": edges,
        "target_disabled": sorted(off, key=lambda row: row["from"]),
    }


def power(t):
    result = regulator_graph(t)
    lab = t.labels()
    steps = {}
    for mode in ("flash", "torch"):
        vals = [
            t.nums(lab["pmxr2230_" + mode + str(index)], "qcom,ires-ua")[0] for index in range(4)
        ]
        require(vals == [5000, 5000, 12500, 12500], "unexpected PMXR2230 step: " + mode)
        steps[mode] = vals
    result["led_step_ua"] = steps
    gauge = "/soc/oplus,mms_gauge"
    require(
        t.nodes[gauge]["oplus,fcl_support"] == b""
        and t.nums(gauge, "oplus,fcl_index") == [1]
        and t.nums(gauge, "oplus,vb_offset") == [0],
        "gauge profile",
    )
    require(
        t.nodes["/soc/oplus,smart_charge"]["oplus,smart_chg_soh_support"] == b""
        and t.nodes["/soc/oplus,plc_charge"]["oplus,plc_support_timeout"] == b"",
        "SOH or PLC flags",
    )
    protocols = t.nums("/soc/oplus,cpa", "oplus,protocol_list")
    require(
        protocols == [4, 80, 3, 80, 2, 33, 1, 18, 5, 18],
        "wrong charging protocols, check project ID",
    )
    result["cpa_protocol_numbers"] = protocols
    return result


def thermal(t):
    zones = {
        path: props
        for path, props in t.nodes.items()
        if path.startswith("/soc/thermal-zones/") and path.count("/") == 3
    }
    trips = Counter()
    for path, props in t.nodes.items():
        if "/trips/" in path and "temperature" in props:
            require(
                path.split("/trips/")[0] in zones and len(props["temperature"]) == 4,
                "thermal trip structure",
            )
            trips[strings(props["type"])[0]] += 1
    require(
        trips == {"passive": 189, "hot": 54, "critical": 16} and len(zones) == 87,
        "thermal zone or trip count",
    )
    return {
        "zones": len(zones),
        "disabled_zones": sum(not available(v) for v in zones.values()),
        "trips_including_disabled_zones": dict(sorted(trips.items())),
    }


def peripherals(t, soc):
    ns = t.nodes
    lab = t.labels()
    refs = t.handles()
    fan = "/soc/pwm_fan"
    require(available(ns[fan]) and t.text(fan, "compatible") == ["oplus,pwm-fan"], "missing fan")
    require(
        t.nums(fan, "pwms") == [t.nums(lab["pmxr2230_pwm_2"], "phandle")[0], 0, 40000], "fan PWM"
    )
    require(
        t.nums(fan, "fg-irq-gpio") == [t.nums(lab["tlmm"], "phandle")[0], 145, 8200]
        and t.nums(fan, "reg-en-gpio") == [t.nums(lab["pm8550ve_f_gpios"], "phandle")[0], 5, 0],
        "fan GPIO",
    )
    variants = []
    for idx, steps in enumerate(([20, 35, 50, 75, 85, 90], [20, 50, 60, 70, 90, 100])):
        child = fan + "/fan,device_id" + str(idx)
        require(
            t.nums(child, "duty-config") == steps
            and t.nums(child, "pulses-per-revolution") == [idx + 2],
            "fan variant " + str(idx),
        )
        variants.append({"variant": idx, "pulses": idx + 2, "duty_pct": steps})
    (rgb,) = [
        path for path, props in ns.items() if props.get("compatible") == b"awinic,aw210xx_led\0"
    ]
    require(
        available(ns[rgb])
        and t.nums(rgb, "reg") == [32]
        and t.nums(rgb, "led_groups_num") == [2]
        and all(rgb + "/aw210xx," + color in ns for color in ("red", "green", "blue")),
        "AW210xx channel map",
    )
    for path, name in (("/soc/bt_tuna", "qcom,wcn7750-bt"), ("/soc/qcom,wcn7750", "qcom,wcn7750")):
        require(available(ns[path]) and t.text(path, "compatible") == [name], "WCN7750 profile")
    require(t.text("/soc/qcom,mmrm-test", "status") == ["disable"], "mmrm-test status changed")
    display = refs[t.nums("/soc/qcom,dsi-display-primary", "qcom,dsi-default-panel")[0]]
    require(display.endswith("/qcom,mdss_dsi_nt37801_wqhd_plus_cmd"), "primary display fallback")
    panels = sorted(k for k in lab if k.startswith(("dsi_panel_AA610", "dsi_panel_AC274")))
    require(len(panels) == 4 and all(lab[k] in ns for k in panels), "Oplus panel descriptions")
    mailbox = "/soc/smem_mailbox" in ns
    ipa = "/soc/qcom,ipa@3e00000" in ns
    require((mailbox, ipa) == (soc == 655, soc != 694), "incorrect SoC components")
    return {
        "pwm_period_ns": 40000,
        "fan": variants,
        "rgb_groups": 2,
        "bluetooth_wlan": "WCN7750",
        "panel_fallback": display.split("/")[-1],
        "panel_candidates": panels,
        "mmrm_test_status": "disable",
        "smem_mailbox": mailbox,
        "ipa": ipa,
    }


def audit(t, soc):
    require(
        t.text("/", "model") == ["Qualcomm Technologies, Inc. " + p.SOC_MODELS[soc] + " SoC"],
        "wrong model",
    )
    return {
        "memory": memory(t),
        "power": power(t),
        "thermal": thermal(t),
        "peripherals": peripherals(t, soc),
    }
