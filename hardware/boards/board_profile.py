# SPDX-License-Identifier: GPL-2.0-only
"""Pinned SM8735 source set, experimental build targets and selector policy."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_WORK = Path.home() / ".cache/ple110-boards"
DEFAULT_KERNEL = DEFAULT_WORK / "local"
PROJECT = 24067
REVISION = 0x10000
BOARD = (8, 0)
PMIC = (0, 0, 0, 0, 87, 0, 0, 76)
HARDWARE = {8: "EVB1", 16: "T0", 24: "EVT1", 25: "EVT2", 32: "DVT1", 33: "DVT2", 40: "PVT1"}
BASES = {655: "tuna", 681: "tuna7", 694: "tunap"}
SOC_MODELS = {655: "Tuna", 681: "Tuna 7", 694: "TunaP"}
SOURCES = {
    "modules": (
        "oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735",
        "59666025ecd41451b8567296a41c3720093a6e86",
    ),
    "oppo": ("oppo-source/android_kernel_oppo_sm8735", "7107cf3ad21ca6178bd717b18a08e7c2d742d951"),
    "companion": (
        "OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8735",
        "e5fee05277801071c26e473de773350ac3b7cc55",
    ),
}
TOOLS = {
    "aosp-dtc": (
        "https://android.googlesource.com/platform/external/dtc",
        "652c213df12d76d6c07ded688d634e2856eec73b",
    ),
    "aosp-ufdt": (
        "https://android.googlesource.com/platform/system/libufdt",
        "7327a003b2588845698b0993c454719a1f7005dc",
    ),
    "lineage-dtc": (
        "https://github.com/LineageOS/android_external_dtc.git",
        "2db1a8ae37702192cd061b8736600284548183b6",
    ),
}
DT = Path("kernel_platform/qcom/opensource/devicetree")
QCOM = Path("vendor/qcom/opensource")
DISPLAY = QCOM / "display-devicetree/display"
PANEL_FILES = [
    DISPLAY / f"dsi-panel-AA610-P-3-A0034-{tag}.dtsi" for tag in ("common-effect", "dsc-vid")
]
POWER = DT / "oplus/oplus_chg/knighth/oplus-chg-knighth-common.dtsi"
COMPONENTS = [
    QCOM / "mmrm-devicetree/tuna/tuna-mmrm.dts",
    QCOM / "video-devicetree/tuna-vidc.dts",
    QCOM / "camera-devicetree/tuna-camera.dts",
    QCOM / "mmrm-devicetree/tuna/tuna-mmrm-test.dts",
    QCOM / "synx-devicetree/synx/tuna-synx.dts",
    QCOM / "audio-devicetree/tuna-audio.dts",
    DISPLAY / "tuna-sde.dts",
    QCOM / "data-devicetree/tuna-ipa.dts",
    QCOM / "data-devicetree/tuna-smem-mailbox.dts",
    QCOM / "dsp-devicetree/tuna/tuna-dsp.dts",
    QCOM / "graphics-devicetree/gpu/tuna-gpu.dts",
    QCOM / "graphics-devicetree/gpu/tuna7-gpu.dts",
    QCOM / "eva-devicetree/tuna-eva.dts",
]
BOARD_PARTS = [
    DT / "oplus/knighth-24067-sun-overlay.dts",
    QCOM / "camera-devicetree/oplus/kh-camera-overlay-evb1.dts",
    QCOM / "eSE-devicetree/tuna-ese-mtp.dts",
    QCOM / "bt-devicetree/tuna-wcn7750-bt.dts",
    DISPLAY / "tuna-sde-display-mtp-overlay.dts",
    QCOM / "wlan/wlan-devicetree/tuna-mtp-wcn7750.dts",
    QCOM / "audio-devicetree/oplus/knighth-24067-audio-tuna-overlay.dts",
]
ROOTS = [DT / "qcom" / (name + ".dts") for name in BASES.values()]
BOARD_FILE = BOARD_PARTS[0].with_suffix(".dtbo").name
EXPECTED = {
    "tuna.dtb": "fba7da650705881dacaa4a4332484eeb55ec37314017bc6c01fd8c78cb01e268",
    "tuna7.dtb": "5f96daaee10052eb0b8140aac6ee129997e268c9aad5d67f4aea1df83d11dba0",
    "tunap.dtb": "0bb23d24530e4710e6906cf4f6f5beac5e8d82c4fbe6283e3d38e9fb9ad6ff69",
    BOARD_FILE: "0cc905de200388ccb0b04ef765566f54206f3781090b039a6e9e7c6eb3747e7c",
}
MERGED = {
    "tuna-aosp.dtb": "780cbb5550e642a3c8bdc212ed07528aca4bb9c186b843b0bbe88507e333b009",
    "tuna7-aosp.dtb": "a537324512623115d51ee8a9ef96bc330840bdd54adca7421904b9c7a84904d8",
    "tunap-aosp.dtb": "a9394e4280a45d8f415b07833ab0f560de27366d69fbf57365fca73156bc16d5",
    "tuna-ufdt.dtb": "fd8d81dcbe972280a726aa6ef01645d359ae19a170ff059391a771411deaaedd",
    "tuna7-ufdt.dtb": "99c553b80f45a9ada585f0fa7e82b773c3d0e8f5e900ae5a0b4d79105ca728c2",
    "tunap-ufdt.dtb": "b00b78de338fec36364918911bfc7b767f32f40a53fe560a015223f7e08ca628",
}
BASELINE = {
    "tuna-plain.dtb": "9fb022762b775e1ac9128d672c83e17f79a1d556c3ca3dbee29a2635154bc4aa",
    "tuna7-plain.dtb": "05d987de3db7719f79df747142d6e9b8a30488fb198dc7987d1e5b3b7475791b",
    "tunap-plain.dtb": "c02398f77ad7f51f31f2a1757257602039f701c21ec722e845bf910d6c8363fe",
}


def select(soc, revision, board, pmic, project, hardware):
    """Strict subset published for PLE110. Never infer ABL wildcard/fallback policy."""
    if (
        not isinstance(board, (tuple, list))
        or not isinstance(pmic, (tuple, list))
        or any(type(v) is not int for v in (soc, revision, project, hardware, *board, *pmic))
        or soc not in BASES
        or revision != REVISION
        or tuple(board) != BOARD
        or tuple(pmic) != PMIC
        or project != PROJECT
        or hardware not in HARDWARE
    ):
        raise ValueError("Комбинация вне проверенного профиля PLE110. Автовыбор отключён.")
    return {
        "project_id": project,
        "soc_id": soc,
        "soc_revision": revision,
        "board": list(board),
        "pmic": list(pmic),
        "hw_id": hardware,
        "hw_name": HARDWARE[hardware],
        "model": SOC_MODELS[soc],
        "apq": soc == 694,
        "dtb": BASES[soc] + ".dtb",
        "dtbo": BOARD_FILE,
    }


def matrix():
    return [select(s, REVISION, BOARD, PMIC, PROJECT, h) for s in BASES for h in HARDWARE]
