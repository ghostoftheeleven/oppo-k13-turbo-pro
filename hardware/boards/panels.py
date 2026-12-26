# SPDX-License-Identifier: GPL-2.0-only
"""A read-only inventory of the three video panels, deliberately not a modesetter."""

from __future__ import annotations

import re
from decimal import Decimal

from fdt import require

VIDEO = {
    "AC274_P_3_A0026": (1280, 2800, 72, 157, 3001, [120, 90, 60, 30]),
    "AA610_P_3_A0034": (1272, 2772, 71, 157, 3515, [120, 144, 165, 90, 60, 30]),
    "AA610_P_7_A0034": (1272, 2772, 72, 157, 3001, [165, 144, 120, 90, 60, 30]),
}
# A match does not identify a supplier or establish the device's current mode.
PORCHES = ("hfp", "hbp", "hpw", "vfp", "vbp", "vpw")
SPEC = (1280, 2800, (60, 90, 120))


def inventory(t):
    labels = t.labels()
    result = {}
    for ident, expected in VIDEO.items():
        node = labels["dsi_panel_" + ident + "_dsc_vid"]
        props = t.nodes[node]
        timing = node + "/qcom,mdss-dsi-display-timings/timing@0"

        def value(name, node=node):
            (number,) = t.nums(node, name)
            return number

        def clock(name, timing=timing):
            (number,) = t.nums(timing, "qcom,mdss-" + name)
            return number

        require(
            t.text(node, "qcom,mdss-dsi-panel-type") == ["dsi_video_mode"]
            and t.text(node, "qcom,mdss-dsi-pan-fps-update")
            == ["dfps_immediate_porch_mode_both_hv_porch"]
            and "qcom,mdss-dsi-pan-enable-dynamic-fps" in props,
            "unsupported DFPS schema",
        )
        x, y = clock("dsi-panel-width"), clock("dsi-panel-height")
        mm = [
            value("qcom,mdss-pan-physical-" + axis + "-dimension") for axis in ("width", "height")
        ]
        rates = t.nums(node, "qcom,dsi-supported-dfps-list")
        normal = value("oplus,dsi-bl-normal-max-level")
        require(
            (x, y, *mm, normal, rates) == expected,
            "unexpected panel geometry or DFPS order " + ident,
        )
        require(
            normal == value("oplus,dsi-brightness-normal-max-level"),
            "unexpected brightness profile",
        )
        require(
            t.text(node, "qcom,mdss-dsi-bl-pmic-control-type") == ["bl_ctrl_dcs"]
            and t.text(node, "qcom,bl-update-flag") == ["delay_until_first_frame"]
            and "qcom,mdss-dsi-bl-inverted-dbv" in props,
            "unexpected DCS backlight",
        )
        levels = [value("qcom,mdss-dsi-bl-" + name + "-level") for name in ("min", "max")]
        require(
            levels == [1, 4094] and value("qcom,mdss-brightness-max-level") == 4094,
            "unexpected DCS levels",
        )
        require(
            all(f"qcom,mdss-dsi-lane-{i}-state" in props for i in range(4)), "missing data lane"
        )
        slices = [clock("dsc-slice-" + axis) for axis in ("width", "height")]
        require(
            t.text(timing, "qcom,compression-mode") == ["dsc"]
            and clock("dsc-version") == 0x12
            and clock("dsc-slice-per-pkt") == 2
            and slices[0] * 2 == x
            and y % slices[1] == 0,
            "DSC slice mismatch",
        )
        parameters = {name: t.nums(node, "qcom,dsi-dfps-" + name + "-list") for name in PORCHES}
        require(
            all(len(values) == len(rates) for values in parameters.values()), "DFPS porch length"
        )
        rows = [
            {"hz": rate, **{name: parameters[name][i] for name in PORCHES}}
            for i, rate in enumerate(rates)
        ]
        prefix = "dsi-"
        base = [
            clock(prefix + axis + "-" + part)
            for axis in ("h", "v")
            for part in ("front-porch", "back-porch", "pulse-width")
        ]
        nominal = clock("dsi-panel-framerate")
        rate_index = rates.index(nominal)
        same = base == [parameters[n][rate_index] for n in PORCHES]
        require(nominal == 120 and same == (ident != "AA610_P_7_A0034"), "nominal timing mismatch")
        result[ident] = {
            "pixels": [x, y],
            "size_mm": mm,
            "lanes": 4,
            "dsc": {
                "version": "1.2",
                "slice_pixels": slices,
                "bpc": clock("dsc-bit-per-component"),
                "bpp": clock("dsc-bit-per-pixel"),
            },
            "timing_hz": nominal,
            "panel_clockrate": clock("dsi-panel-clockrate"),
            "initial_porches": dict(zip(PORCHES, base)),
            "dfps": rows,
            "initial_equals_dfps_120": same,
            "dcs_levels": levels,
            "normal_max": normal,
            "matches_ple110_geometry": (x, y) == SPEC[:2],
        }
    return result


def observation(text):
    """Parse an explicit public mode. Do not read device names, logs or serial numbers."""
    match = re.fullmatch(
        r"([1-9][0-9]{1,4})x([1-9][0-9]{1,4})@([1-9][0-9]{0,2}(?:\.[0-9]{1,6})?)", text
    )
    require(match, "Режим должен иметь вид 1280x2800@120 или 1280x2800@119.88")
    x, y, hz = int(match[1]), int(match[2]), Decimal(match[3])
    # Fractional refresh rates exist (e.g. 120 / 1.001). Keep the original.
    within = lambda rate: abs(hz - rate) <= Decimal("0.2")
    fits = [
        key
        for key, (w, h, _, _, _, rates) in VIDEO.items()
        if (w, h) == (x, y) and any(map(within, rates))
    ]
    return {
        "mode": text,
        "candidate_labels": fits,
        "in_published_ple110_set": (x, y) == SPEC[:2] and any(map(within, SPEC[2])),
    }


def present(result):
    print("Кандидаты в общем дереве C.58 · работающий дисплей не определён")
    for name, row in result["video_panels"].items():
        size = "×".join(map(str, row["pixels"]))
        mm = "×".join(map(str, row["size_mm"]))
        rates = "/".join(str(group["hz"]) for group in row["dfps"])
        print(
            f"{name} · {size} · {mm} мм · DFPS {rates} Гц · DCS {row['dcs_levels'][0]}–{row['dcs_levels'][1]}"
        )
    print("Данные OPPO для PLE110 · 1280×2800 · 60/90/120 Гц. Значения DCS не выражены в нитах.")
    for mode in result.get("observations", []):
        candidates = ", ".join(mode["candidate_labels"]) or "нет соответствия"
        spec = (
            "в спецификации" if mode["in_published_ple110_set"] else "вне опубликованного перечня"
        )
        print(mode["mode"], "·", candidates, "·", spec)
