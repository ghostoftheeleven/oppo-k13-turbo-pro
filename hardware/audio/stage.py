# SPDX-License-Identifier: Apache-2.0
"""Inspect extracted product directories. Never open devices, APKs or vendor executables."""

from __future__ import annotations

import re
from pathlib import Path

from audio import INCLUDE
from common import checked_file, require, xml
from stock import (
    ADAPTER,
    ENABLED,
    LIBNAME,
    PATH_VARIANTS,
    QTI,
    QTI_CLIENT,
    VA_ODM,
    VA_SYSTEM,
    contexts,
    pairs,
)

PARTITIONS = ("system", "system_ext", "product")
MARKERS = (
    "system/framework/framework-res.apk",
    "system/bin/audioserver",
    "system/lib64/libaudiohal@aidl.so",
    "system/lib64/libaudiopolicycomponents.so",
    "system/lib64/libaudiopolicyenginedefault.so",
    "system/lib64/libaudiopolicymanagerdefault.so",
)
COPIES = (
    "etc/resourcemanager.xml",
    "etc/mixer_paths.xml",
    "etc/fan_configs/fan_configs.xml",
    "etc/temperature_profile/sys_thermal_control_config.xml",
    "etc/acdbdata/acdb_cal.acdb",
    "etc/ThermalServiceConfig/sys_thermal_config.xml",
    "etc/init/init_fan_service.rc",
    "etc/init/vendor-oplus-hardware-misc-V1-service.rc",
    "etc/init/audiohalservice_qti.rc",
)
PROPS = (
    "ro.boot.product.vendor.sku",
    VA_ODM,
    LIBNAME,
    "ro.oplus.audio.odm.para",
    "ro.oplus.audio.thermal_control",
    "ro.oplus.audio.aidl_volume",
    "ro.oplus.audio.effect.type",
    "ro.audio.spatializer_type",
)
MISC_JAR = "system_ext/framework/vendor.oplus.hardware.misc-V1-java.jar"
QTI_PATH = "system_ext/bin/" + QTI
QTI_CONTEXT = "u:object_r:vendor_audioserver_service:s0"


def flag(values):
    states = set()
    for value in values:
        if value in ("true", "y", "yes", "on", "1"):
            states.add("true")
        elif value in ("false", "n", "no", "off", "0"):
            states.add("false")
        else:
            states.add("unknown")
    return "absent" if not states else "conflict" if len(states) > 1 else states.pop()


def service_info(raw):
    """Track only the requested AIDL descriptor, never arbitrary service names."""
    services = []
    interfaces = 0
    in_qti = False
    for line in raw.splitlines():
        parts = line.partition("#")[0].split()
        if not parts:
            continue
        if parts[0] in ("on", "service", "import"):
            in_qti = parts[:3] == ["service", QTI, "/" + QTI_PATH]
            if in_qti:
                services.append(False)
        if parts[:3] == ["interface", "aidl", ADAPTER]:
            interfaces += 1
            if in_qti:
                services[-1] = True
    return len(services), sum(services), interfaces


def scan_fragments(xml_bytes, declared):
    root = xml(xml_bytes)
    require(root.tag == "manifest", "Ожидался VINTF manifest")
    require(root.find(".//" + INCLUDE) is None, "VINTF с XInclude требует отдельной проверки")
    duplicates = set()
    for hal in root.findall("hal"):
        group = hal.findtext("name")
        require(group, "Нет имени HAL")
        names = [(n.text or "").split("::")[-1] for n in hal.findall("fqname")]
        for interface in hal.findall("interface"):
            names += [
                (interface.findtext("name", "") + "/" + (i.text or ""))
                for i in interface.findall("instance")
            ]
        duplicates.update(group + "." + name for name in names if group + "." + name in declared)
    return duplicates


def audit(folder: Path, stock):
    folder = folder.resolve()

    def safe(path):
        require(path.resolve().is_relative_to(folder), "Ссылка выходит за границы PRODUCT_OUT")
        return path

    for part in PARTITIONS:
        require(safe(folder / part).is_dir(), "Нет каталога PRODUCT_OUT/" + part)

    def exists(path):
        return safe(folder / path).is_file()

    conflicts = set()
    warnings = set()
    scans = {"init_files": 0, "vintf_files": 0}
    markers = {name: exists(name) for name in MARKERS}
    booleans = {VA_SYSTEM: [], ENABLED: []}
    extension_files = {key: exists(key) for key in (QTI_PATH, *QTI_CLIENT)}
    rc_count = rc_match = interface_count = 0
    labels = {}
    if not any(markers.values()):
        raise ValueError("Нет маркеров системной сборки")
    if not all(markers.values()):
        warnings.add("incomplete-framework-markers")
    declarations = stock["hal"]["declarations"]
    init_names = set(stock["hal"]["init"]) | {"fan_control_turn_on", "fan_control_turn_off"}
    for part in PARTITIONS:
        root = folder / part
        for path in COPIES:
            if exists(part + "/" + path):
                warnings.add(part + "/" + path)
        for directory in ("etc", "etc/audio", "etc/audio/sku_tuna", "etc/audio/sku_tuna_qssi"):
            for name in PATH_VARIANTS:
                rel = f"{part}/{directory}/{name}"
                if exists(rel):
                    warnings.add(rel)
        for path in ("build.prop", "etc/build.prop"):
            p = safe(root / path)
            if not p.is_file():
                continue
            for key, value in pairs(checked_file(p, 4 << 20)):
                if key in PROPS:
                    warnings.add(part + "." + key)
                elif key in booleans:
                    booleans[key].append(value)
        for kind, names in (("property", (VA_SYSTEM, VA_ODM)), ("service", (ADAPTER,))):
            prefix = "plat" if part == "system" else part
            path = safe(root / "etc/selinux" / (prefix + "_" + kind + "_contexts"))
            if not path.is_file():
                continue
            for key, value in contexts(checked_file(path), names).items():
                if key in labels:
                    warnings.add("repeated-label." + key)
                labels[key] = value
        manifest = safe(root / "etc/vintf/manifest.xml")
        fragments = sorted(safe(root / "etc/vintf/manifest").glob("*.xml"))
        if manifest.is_file():
            fragments.append(manifest)
        services = sorted(safe(root / "etc/init").glob("*.rc"))
        require(len(fragments) + len(services) <= 2048, "Слишком много деклараций компонентов")
        for path in fragments:
            scans["vintf_files"] += 1
            for key in scan_fragments(checked_file(safe(path), 2 << 20), declarations):
                conflicts.add("vintf " + part + " " + key)
        for path in services:
            raw = checked_file(safe(path), 2 << 20).decode()
            count, matched, interfaces = service_info(raw)
            rc_count += count
            rc_match += matched
            interface_count += interfaces
            scans["init_files"] += 1
            for name in re.findall(r"(?m)^\s*service\s+(\S+)\s+", raw):
                if name in init_names:
                    conflicts.add("init " + part + " " + name)
            for name in re.findall(r"(?m)^\s*interface\s+aidl\s+(\S+)", raw):
                if name in declarations:
                    conflicts.add("init-aidl " + part + " " + name)
            if re.search(r"(?m)^\s*[^#\s].*/sys/(?:class/leds/fan|devices/.*pwm_fan)", raw):
                warnings.add(part + ".init.fan-path")
    if not exists(MISC_JAR):
        warnings.add("stock-misc-java-client-absent")
    if rc_count > 1:
        conflicts.add("init " + QTI)
    if interface_count > 1:
        conflicts.add("init-aidl " + ADAPTER)
    va = flag(booleans[VA_SYSTEM])
    enabled = flag(booleans[ENABLED])
    va_matches = all(
        labels.get(k) == v for k, v in stock["audio"]["settings"]["va_contexts"].items()
    )
    context_matches = labels.get(ADAPTER) == QTI_CONTEXT
    if va != "true":
        warnings.add("va-aosp-selection-differs-or-missing")
    if not va_matches:
        warnings.add("va-contexts-not-confirmed")
    if enabled == "true" and not (
        all(extension_files.values()) and rc_match == 1 and context_matches
    ):
        warnings.add("audio-adapter-enabled-provider-unconfirmed")
    if enabled in ("unknown", "conflict"):
        warnings.add("audio-adapter-flag-ambiguous")
    if rc_count and enabled != "true":
        warnings.add("audio-adapter-present-flag-not-enabled")
    if rc_count and not context_matches:
        warnings.add("audio-adapter-service-context-differs-or-missing")
    extension = {
        "qti_files": extension_files,
        "qti_services": rc_count,
        "qti_service_with_interface": rc_match,
        "interface_declarations": interface_count,
        "qti_service_label_matches": context_matches,
        "enable_property": enabled,
        "va_aosp_property": va,
        "va_contexts_match": va_matches,
    }
    return {
        "inspected_partitions": list(PARTITIONS),
        "markers": markers,
        **scans,
        "adapter": extension,
        "duplicates": sorted(conflicts),
        "review": sorted(warnings),
    }
