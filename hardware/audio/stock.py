# SPDX-License-Identifier: Apache-2.0
"""Metadata-only checks. OEM APK access is limited to three pinned Android manifests."""

from __future__ import annotations

import re
from collections import Counter

from audio import inspect_audio
from common import (
    cmd,
    read_json,
    require,
    stamp,
    tool,
    verified_relative,
    verified_sdk,
    xml,
)

BUILD = "PLE110_16.0.10.600(CN01)"
FAN = "my_product/etc/fan_configs/fan_configs.xml"
AUDIO_SERVICE = "vendor/etc/init/audiohalservice_qti.rc"
MISC_SERVICE = "odm/etc/init/vendor-oplus-hardware-misc-V1-service.rc"
PREFIX = "/sys/class/leds/fan/"
PINNED_FILES = 73
ADAPTER = "android.media.audio.IHalAdapterVendorExtension/default"
ENABLED = "ro.audio.ihaladaptervendorextension_enabled"
LIBNAME = "ro.audio.ihaladaptervendorextension_libname"
VA_SYSTEM = "ro.vendor.qti.va_aosp.support"
VA_ODM = "ro.vendor.qti.va_odm.support"
QTI = "qtiaudiohalvendorextn"
QTI_CLIENT = (
    "system_ext/lib64/libaudiohalvendorextn.so",
    "system_ext/lib64/qti-audio-types-aidl-V1-ndk.so",
)
PATH_VARIANTS = (
    "audio_policy_configuration.xml",
    "audio_policy_configuration_bluetooth_legacy_hal.xml",
    "audio_policy_configuration_le_offload_disabled.xml",
    "audio_policy_configuration_a2dp_offload_disabled.xml",
    "audio_effects_config.xml",
    "audio_module_config_primary.xml",
    "audio_policy_engine_configuration.xml",
)
SEARCH_DIRS = (
    "odm/etc",
    "vendor/etc/audio/sku_tuna",
    "vendor/etc/audio/sku_tuna_qssi",
    "vendor/etc/audio",
    "vendor/etc",
    "system/etc",
)


class Stock:
    def __init__(self, root, work):
        self.root = root
        self.work = work
        self.dump = tool("dump.erofs")
        self.directory_cache = {}

    def run(self, request, path):
        part, name = verified_relative(path).split("/", 1)
        require(
            part in {"vendor", "odm", "system", "system_ext", "my_product", "my_manifest"},
            "Неизвестный раздел",
        )
        image = self.root / (part + ".img")
        require(image.is_file(), "Нет образа " + image.name)
        prefix = "/system/" if part == "system" else "/"
        return cmd([self.dump, request, "--path=" + prefix + name, image], self.work)

    def contents(self):
        manifest = read_json("c58.lock.json")
        require(
            manifest["schema"] == "ple110.hw.c58.v1" and len(manifest["files"]) == PINNED_FILES,
            "Ведомость C.58",
        )
        result = {}
        for path, meta in manifest["files"].items():
            data = self.run("--cat", path)
            require(stamp(data) == meta, "Не совпадает с C.58 · " + path)
            result[path] = data
        return result

    def files(self, directory):
        if directory not in self.directory_cache:
            listing = self.run("--ls", directory).decode()
            values = {
                name for name in re.findall(r"^\s*\d+\s+\d+\s+([^\s/]+)\s*$", listing, re.MULTILINE)
            }
            require("." in values and ".." in values, "Не удалось проверить " + directory)
            self.directory_cache[directory] = values - {".", ".."}
        return self.directory_cache[directory]

    def exists(self, path):
        base, name = verified_relative(path).rsplit("/", 1)
        return name in self.files(base)

    def effect_paths(self):
        result = {}
        for part in ("odm", "vendor", "system"):
            lib = part + "/lib64"
            result[part] = self.files(lib + "/soundfx") if "soundfx" in self.files(lib) else set()
        return result


def pairs(raw):
    return re.findall(r"(?m)^[ \t]*([a-zA-Z0-9._-]+)=([^\r\n]*)", raw.decode())


def entries(raw):
    return dict(pairs(raw))


def contexts(raw, tags):
    values = {}
    for line in raw.decode().splitlines():
        parts = line.partition("#")[0].split()
        if not parts or parts[0] not in tags:
            continue
        require(
            len(parts) >= 2
            and parts[0] not in values
            and re.fullmatch("u:object_r:[a-zA-Z0-9_]+:s0", parts[1]),
            "Неизвестный контекст",
        )
        values[parts[0]] = " ".join(parts[1:])
    return values


def settings(data, stock):
    wanted = (
        VA_SYSTEM,
        VA_ODM,
        ENABLED,
        LIBNAME,
        "ro.oplus.audio.odm.para",
        "ro.audio.monitorRotation",
        "ro.bluetooth.leaudio_offload.supported",
        "ro.bluetooth.a2dp_offload.supported",
    )
    selected = {}
    for path, raw in data.items():
        if not path.endswith("/build.prop"):
            continue
        found = {}
        for key, value in pairs(raw):
            if key in wanted:
                found.setdefault(key, []).append(value)
        if found:
            selected[path] = found
    prefix = "system_ext/etc/selinux/system_ext_"
    va = contexts(data[prefix + "property_contexts"], {VA_SYSTEM, VA_ODM})
    parser = contexts(data[prefix + "service_contexts"], {ADAPTER})
    require(len(va) == 2 and len(parser) == 1, "Нет меток аудиокомпонентов")
    rc = data["system/etc/init/audioserver.rc"].decode()
    return {
        "declarations": selected,
        "va_contexts": va,
        "adapter_context": parser[ADAPTER],
        "adapter_files": {
            path: stock.exists(path)
            for path in (*QTI_CLIENT, "system_ext/bin/" + QTI, "system_ext/etc/init/" + QTI + ".rc")
        },
        "parser_references_in_audioserver_rc": len(
            re.findall(
                r"(?m)^[ \t]*(?:onrestart[ \t]+)?(?:start|stop|restart)[ \t]+audio_parameter_parser_service\s*$",
                rc,
            )
        ),
    }


def services(data, stock):
    table = {}
    for path, body in sorted(data.items()):
        if "/etc/vintf/manifest/" not in path:
            continue
        for hal in xml(body).findall("hal"):
            group = hal.findtext("name")
            version = hal.findtext("version")
            names = [v.text for v in hal.findall("fqname")]
            names.extend(
                v.findtext("name") + "/" + i.text
                for v in hal.findall("interface")
                for i in v.findall("instance")
            )
            for name in names:
                fq = group + "." + name
                require(fq not in table, "Повторное объявление HAL")
                table[fq] = {
                    "partition": path.split("/")[0],
                    "version": int(version) if version else None,
                    "format": hal.get("format"),
                }
    core = {
        name.split("/", 1)[1]
        for name in table
        if name.startswith("android.hardware.audio.core.IModule/")
    }
    require(
        core == {"default", "r_submix", "usb", "bluetooth", "virtual", "binaural_record"},
        "Неожиданные AIDL модули",
    )
    init = {}
    for name in (
        MISC_SERVICE,
        AUDIO_SERVICE,
        "vendor/etc/init/android.hardware.thermal-service.qti.rc",
        "vendor/etc/init/init_thermal-engine-v2.rc",
    ):
        text = data[name].decode()
        match = re.search(r"^service\s+(\S+)\s+(/\S+)", text, re.MULTILINE)
        require(match and stock.exists(match[2][1:]), "Нет исполняемого файла службы · " + name)
        init[match[1]] = {
            "partition": name.split("/")[0],
            "executable": match[2],
            "class": re.search(r"^\s*class\s+(\S+)", text, re.MULTILINE)[1],
        }
    manifest = xml(data["vendor/etc/vintf/manifest_tuna.xml"])
    require(
        manifest.get("type") == "device" and manifest.get("target-level") == "202404",
        "Уровень VINTF",
    )
    require(
        not set(table).intersection(
            (h.findtext("name", "") + "." + n.text)
            for h in manifest.findall("hal")
            for n in h.findall("fqname")
        ),
        "Повтор статической декларации",
    )
    qcv = data["vendor/bin/init.qti.qcv.sh"].decode()
    ids = re.search(
        r"(?m)^elif ([^\r\n]+)then[ \t]*\n[ \t]*setprop ro\.vendor\.qti\.soc_name tuna\s*$", qcv
    )
    require(ids is not None, "Не найден выбор Tuna в QCV")
    supported = [int(v) for v in re.findall(r'\$soc_id" -eq ([0-9]+)', ids[1])]
    require(supported == [655, 681, 694], "Изменились варианты Tuna")
    odm = ("odm/etc/vintf", "odm/etc")
    return {
        "declarations": table,
        "init": init,
        "standard_audio_instances": sorted(core),
        "sku_selection": {
            "vendor_sku": "tuna",
            "source": "stock-qcv-soc-id",
            "soc_ids_for_tuna": supported,
            "vendor_target_level": manifest.get("target-level"),
            "vendor_manifest": "vendor/etc/vintf/manifest_tuna.xml",
            "odm_main_files": {
                name: sum(
                    bool(re.fullmatch(r"manifest(?:_.+)?\.xml", n)) for n in stock.files(name)
                )
                for name in odm
            },
        },
    }


def manifest_meta(data, work, sdk):
    aapt = verified_sdk(sdk, "aapt2")
    result = {}
    for name, raw in data.items():
        if not name.endswith(".apk"):
            continue
        tmp = work / "manifest.apk"
        handle = tmp.open("xb")
        try:
            with handle as f:
                f.write(raw)
            text = cmd(
                [aapt, "dump", "xmltree", tmp, "--file", "AndroidManifest.xml"], work
            ).decode()
        finally:
            tmp.unlink(missing_ok=True)
        package = re.search(r'\bA: package="([^"]+)"', text)[1]
        version = re.search(r':versionName\(0x[0-9a-f]+\)="([^"]+)"', text)[1]
        vercode = re.search(r":versionCode\(0x[0-9a-f]+\)=(\d+)", text)[1]
        names = set(re.findall(r':name\(0x[0-9a-f]+\)="([^"]+)"', text))
        tracked = (
            "android.permission.SUBSCRIBE_TO_KEYGUARD_LOCKED_STATE",
            "android.permission.STATUS_BAR",
            "android.permission.DEVICE_POWER",
            "com.oplus.permission.ACCESS_DEVICE_LIGHTS",
            "android.permission.MODIFY_AUDIO_SETTINGS",
            "com.oplus.devicesettings.permission.FAN_SETTINGS",
        )
        details = {
            "version": version,
            "version_code": int(vercode),
            "partition": name.split("/")[0],
            "system_shared_uid": bool(
                re.search(r':sharedUserId\(0x[0-9a-f]+\)="android.uid.system"', text)
            ),
            "related_names_in_manifest": sorted(set(tracked) & names),
        }
        if package == "com.oplus.devicesettings":
            details["fan_components"] = [
                k
                for k in (
                    "FanTileService",
                    "FanAndBreathingLightActivity",
                    "FanSoundEffectActivity",
                    "FanRecoveryService",
                    "FanNotificationService",
                    "OplusFanInlineViewService",
                )
                if package + "." + k in names
            ]
        elif package == "com.oplus.exsystemservice":
            details["optional_misc_v1"] = bool(
                re.search(
                    r'E: uses-library[^\n]*\n[^\n]*="vendor\.oplus\.hardware\.misc-V1"[^\n]*\n[^\n]*:required\([^)]+\)=false',
                    text,
                )
            )
            grants = xml(data["system_ext/etc/permissions/privapp-permissions-oplus-common.xml"])
            details["selected_privapp_entries"] = sorted(
                {
                    p.get("name")
                    for node in grants.findall("privapp-permissions")
                    if node.get("package") == package
                    for p in node.findall("permission")
                    if p.get("name") in tracked
                }
            )
        elif package == "com.oplus.audio.effectcenter":
            details["declared_audiox_service"] = package + ".service.AudioxService" in names
        result[package] = details
    require(
        set(result)
        == {
            "com.oplus.devicesettings",
            "com.oplus.audio.effectcenter",
            "com.oplus.exsystemservice",
        },
        "Обязательные манифесты",
    )
    return result


def fan(data):
    conf = xml(data[FAN])
    modes = {}
    for s in conf.findall("scene"):
        strategy = s.find("strategy")
        require(strategy is not None, "Конфигурация вентилятора")
        key = s.get("name") or strategy.get("name")
        require(key and key not in modes, "Повторный сценарий")
        speeds = [int(v.text) for v in strategy.findall("speed_level")]
        require(speeds and min(speeds) >= 0 and max(speeds) <= 6, "Неизвестные уровни")
        modes[key] = sorted(set(speeds))
    misc = data[MISC_SERVICE].decode()
    nodes = {}
    stage = None
    for line in misc.splitlines():
        words = line.split()
        if words[:1] == ["on"]:
            stage = " ".join(words[1:])
        if (
            words[:2] == ["chown", "system"]
            and words[2:3] == ["system"]
            and words[-1].startswith(PREFIX)
        ):
            nodes[words[-1][len(PREFIX) :]] = stage
    cil = data["vendor/etc/selinux/vendor_sepolicy.cil"].decode()
    readers = re.findall(
        r"^\(allow (\S+) oplus_fan_sysfs \(file \(([^)]+)\)\)\)", cil, re.MULTILINE
    )
    owners = Counter(nodes.values())
    contexts = data["vendor/etc/selinux/vendor_file_contexts"].decode()
    generic = data["vendor/etc/init/init_fan_service.rc"].decode()
    return {
        "config_version": conf.get("version"),
        "mode_count": len(modes),
        "selected_levels": {
            k: modes[k]
            for k in ("NoiseReduction", "NoiseReductionInGame", "FullSpeed", "RiderModeWithHBM")
        },
        "misc_declared": "interface aidl vendor.oplus.hardware.misc.IOplusMisc/default" in misc,
        "misc_fan_node_phases": nodes,
        "node_counts": dict(owners),
        "sysfs_context_entries": len(
            re.findall(r"(?m)^/sys/.*\s+u:object_r:oplus_fan_sysfs:s0\s*$", contexts)
        ),
        "explicit_cil_readers": sorted(k for k, v in readers if "read" in v.split()),
        "qti_services": len(re.findall(r"(?m)^service ", generic)),
        "qti_disabled": len(re.findall(r"(?m)^\s*disabled\s*$", generic)),
        "qti_oneshot": len(re.findall(r"(?m)^\s*oneshot\s*$", generic)),
        "qti_mentions_led_fan": PREFIX in generic,
    }


def thermal(data):
    high = xml(data["odm/etc/temperature_profile/sys_high_temp_protect_OPPO_24067.xml"])
    thermal = xml(data["odm/etc/temperature_profile/sys_thermal_control_config.xml"])
    metrics = xml(data["odm/etc/ThermalServiceConfig/sys_thermal_config.xml"])
    policy = thermal.find("thermalPolicyConfigItem")
    match = re.fullmatch(
        r"/sys/class/thermal/thermal_zone([0-9]+)/temp", metrics.findtext("thermal_heat_path", "")
    )
    require(match and policy is not None, "Изменились описания температур")
    return {
        "odm_protection_profile_project": 24067,
        "protection_version": high.findtext("version"),
        "control_version": thermal.findtext("version"),
        "control_sections": [v.tag for v in policy],
        "gear_entries": sum(1 for _ in thermal.iter("gear_config")),
        "metrics_version": metrics.findtext("version"),
        "metrics_zone_index_literal": int(match[1]),
        "mentions_fan_in_three_odm_files": any(
            "fan" in str([n.tag, n.text, n.attrib]).lower()
            for doc in (high, thermal, metrics)
            for n in doc.iter()
        ),
        "vendor_engine_non_comment_lines": sum(
            bool(v.strip()) and not v.lstrip().startswith("#")
            for v in data["vendor/etc/thermal-engine.conf"].decode().splitlines()
        ),
    }


def inspect_stock(folder, work, sdk):
    stock = Stock(folder, work)
    data = stock.contents()
    model = entries(data["my_manifest/build.prop"]).get("ro.build.display.id.show")
    require(model == BUILD, "Нужна заводская база C.58")
    audio, bound = inspect_audio(data, stock.effect_paths())
    for directory in SEARCH_DIRS:
        files = stock.files(directory)
        for option in PATH_VARIANTS:
            path = directory + "/" + option
            require((option in files) == (path in bound), "Неполный поиск аудио · " + path)
    hal = services(data, stock)
    links = {}
    for key in (
        "system_ext/etc/permissions/audiosphere.xml",
        "system_ext/etc/permissions/vendor-oplus-hardware-misc.xml",
        "odm/etc/permissions/vendor-oplus-hardware-misc-V1.xml",
    ):
        lib = xml(data[key]).find("library")
        dest = lib.get("file").removeprefix("/system/").lstrip("/")
        require(stock.exists(dest), "Не найдена библиотека Java")
        links.setdefault(lib.get("name"), []).append(key.split("/")[0])
    markers = (
        "odm/etc/acdbdata/acdb_cal.acdb",
        "vendor/lib64/libagm.so",
        "vendor/lib64/libar-pal.so",
        *QTI_CLIENT,
        "system_ext/lib64/libgameaudioeffects.so",
        "vendor/bin/fan_service",
    )
    audio["parameter_file_version"] = (
        data["odm/etc/acdbdata/Audio_Parameter_Version.txt"].decode().strip()
    )
    audio["vendor_feature_xml"] = sorted(
        next(xml(raw).iter("feature")).get("name")
        for key, raw in data.items()
        if key.startswith("vendor/etc/permissions/android.hardware.audio.")
    )
    audio["oplus_features_count"] = len(
        {
            v.get("name")
            for key, raw in data.items()
            if key.startswith("my_product/etc/permissions/")
            for v in xml(raw).iter("oplus-feature")
            if "audio" in v.get("name", "")
        }
    )
    prop = entries(data["my_product/build.prop"])
    audio["selected_my_product_props"] = {
        k: prop[k]
        for k in (
            "ro.oplus.audio.odm.para",
            "ro.oplus.audio.thermal_control",
            "ro.oplus.audio.4ch.aec.record",
            "ro.oplus.audio.aidl_volume",
            "ro.oplus.audio.effect.type",
            "ro.audio.spatializer_type",
        )
    }
    audio["settings"] = settings(data, stock)
    audio["vendor_sets_sku_from_soc_name"] = bool(
        re.search(
            rb"(?m)^\s*setprop ro\.boot\.product\.vendor\.sku \$\{ro\.vendor\.qti\.soc_name\}",
            data["vendor/etc/init/init.qti.qcv.rc"],
        )
    )
    result = {
        "build": model,
        "pinned_files": len(data),
        "hal": hal,
        "audio": audio,
        "cooling": fan(data),
        "thermal": thermal(data),
        "public_manifest_metadata": manifest_meta(data, work, sdk),
        "jar_declaration_partitions": links,
        "file_markers": {n: stock.exists(n) for n in markers},
    }
    return result, {p: data[p] for p in bound}
