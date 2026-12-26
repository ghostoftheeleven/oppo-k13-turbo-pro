# SPDX-License-Identifier: Apache-2.0
"""Parse the narrowly selected XMLs as metadata and verify their graph invariants."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import PurePosixPath

from common import require, verified_relative, xml

N = "audio_policy_configuration.xml"
POLICIES = {
    "generic": "vendor/etc/" + N,
    "tuna": "vendor/etc/audio/sku_tuna/" + N,
    "tuna_qssi": "vendor/etc/audio/sku_tuna_qssi/" + N,
    "odm": "odm/etc/audio/" + N,
}
PRIMARY = {part: part + "/etc/audio/audio_module_config_primary.xml" for part in ("vendor", "odm")}
EFFECTS = {
    "tuna": "vendor/etc/audio/sku_tuna/audio_effects_config.xml",
    "odm": "odm/etc/audio_effects_config.xml",
}
AUDIO_PATHS = {*POLICIES.values(), *PRIMARY.values(), *EFFECTS.values()}
INCLUDE = "{http://www.w3.org/2001/XInclude}include"
COMMON_CATEGORIES = {
    "DEVICE_CATEGORY_" + v for v in ("HEADSET", "SPEAKER", "EARPIECE", "EXT_MEDIA", "HEARING_AID")
}


def expand(data, name, ancestors=()):
    """Bounded XML includes from verified bytes only. No host paths or URL loader."""
    require(
        name in data and name not in ancestors and len(ancestors) < 3,
        "Неизвестный или циклический XInclude",
    )
    root = xml(data[name])
    require(
        not any("{http://www.w3.org/XML/1998/namespace}base" in x.attrib for x in root.iter()),
        "xml:base",
    )
    refs = {name}
    for node in list(root.iter()):
        for index, child in enumerate(list(node)):
            if child.tag != INCLUDE:
                continue
            require(set(child.attrib) == {"href"}, "Форма XInclude")
            href = child.get("href")
            target = (
                href[1:] if href.startswith("/") else (PurePosixPath(name).parent / href).as_posix()
            )
            require(
                verified_relative(target) in data and target.endswith(".xml"), "Источник XInclude"
            )
            found, subfiles = expand(data, target, ancestors + (name,))
            refs.update(subfiles)
            node[index] = found
    return root, refs


def indexed(nodes, key):
    items = list(nodes)
    values = {n.get(key): n for n in items}
    require(len(values) == len(items) and all(values), "Пустое или повторное имя · " + key)
    return values


def graph(module):
    devices = indexed(module.findall("devicePorts/devicePort"), "tagName")
    mixes = indexed(module.findall("mixPorts/mixPort"), "name")
    require(not (devices.keys() & mixes.keys()), "Совпадение имени микшера и устройства")
    ports = {**devices, **mixes}
    active = set()
    links = set()
    for route in module.findall("routes/route"):
        sink = route.get("sink")
        require(sink in ports and ports[sink].get("role") == "sink", "Неизвестный выход маршрута")
        active.add(sink)
        for source in (s.strip() for s in route.get("sources", "").split(",")):
            require(
                source in ports and ports[source].get("role") == "source",
                "Неизвестный вход маршрута",
            )
            links.add((source, sink))
            active.add(source)
    return {
        "devices": len(devices),
        "mixes": len(mixes),
        "routes": len(module.findall("routes/route")),
        "links": len(links),
        "unused_ports": len(ports.keys() - active),
    }


def policy(data, path):
    root, refs = expand(data, path)
    require(
        root.tag == "audioPolicyConfiguration" and root.get("version") == "7.0", "Схема политики"
    )
    modules = indexed(root.findall("modules/module"), "name")
    totals = Counter()
    for item in modules.values():
        totals.update(graph(item))
    curves = root.findall("volumes/volume")
    references = indexed(root.findall("volumes/reference"), "name")
    by_category = Counter()
    streams = set()
    npoints = 0
    for curve in curves:
        stream, category = curve.get("stream"), curve.get("deviceCategory")
        require(stream and category, "Поток или категория отсутствует")
        streams.add(stream)
        by_category[category] += 1
        ref = curve.get("ref")
        require(ref is None or ref in references, "Неизвестная ссылка на кривую")
        points = (references[ref] if ref is not None else curve).findall("point")
        require(points, "Нет точек на кривой")
        for p in points:
            fields = re.fullmatch(r"\s*(\d+)\s*,\s*(-?\d+)\s*", p.text or "")
            require(fields and 0 <= int(fields[1]) <= 100, "Индекс громкости вне диапазона")
        npoints += len(points)
    extra = {k: v for k, v in by_category.items() if k not in COMMON_CATEGORIES}
    return {
        "file": path,
        "includes": len(refs) - 1,
        "modules": list(modules),
        "graph": dict(totals),
        "has_primary": "primary" in modules,
        "volume": {
            "streams": len(streams),
            "curves": len(curves),
            "refs": len(references),
            "resolved_points": npoints,
            "categories": len(by_category),
            "outside_standard": extra,
        },
    }, refs


def primary(data):
    root = xml(data)
    require(root.tag == "modules" and len(root.findall("module")) == 1, "Нужен один primary")
    module = root.find("module")
    require(module.get("name") == "default", "Неизвестный модуль")
    summary = graph(module)
    devices = indexed(module.findall("devicePorts/devicePort"), "tagName")
    mixes = indexed(module.findall("mixPorts/mixPort"), "name")
    attached = {k: x for k, x in devices.items() if x.get("attached") == "true"}
    outputs = [k for k, x in attached.items() if x.get("role") == "sink"]
    defaults = [k for k in outputs if attached[k].get("defaultDevice") == "true"]
    require(defaults == ["speaker"] and summary["unused_ports"] == 0, "Неполный граф primary")
    for p in devices.values():
        require(
            bool(p.get("connection")) != (p.get("attached") == "true"),
            "Подключаемый порт объявлен встроенным",
        )
    require(
        [k for k, x in mixes.items() if "PRIMARY" in x.get("flags", "").split()]
        == ["low_latency_out"],
        "Флаг PRIMARY",
    )
    require(
        all(v in devices for v in ("speaker", "earpiece", "built_in_mic", "built_in_back_mic")),
        "Основной порт",
    )
    profiles = {}
    for name in (
        "speaker",
        "earpiece",
        "low_latency_out",
        "primary_in",
        "deep_buffer_out",
        "record_4ch_aec",
        "spatializer",
    ):
        port = ({**mixes, **devices}).get(name)
        if port is None:
            continue
        profiles[name] = [
            {
                "pcm": s.get("pcmType"),
                "channels": s.get("channelLayouts", "").split(),
                "rate_hz": [int(v) for v in s.get("samplingRates", "").split()],
            }
            for s in port.findall("profile")
        ]
    pcm24 = profiles["low_latency_out"][0]["pcm"]
    return (
        {
            **summary,
            "profiles": len(list(module.iter("profile"))),
            "attached_in": len(attached) - len(outputs),
            "attached_out": len(outputs),
            "default": defaults[0],
            "examples": profiles,
            "primary_pcm_equals_speaker": pcm24 == profiles["speaker"][0]["pcm"],
        },
        devices,
        mixes,
    )


def pal(data, sku):
    prefix, suffix = (
        ("odm/etc/", ".xml") if sku == "odm" else ("vendor/etc/audio/sku_tuna/", "_" + sku + ".xml")
    )
    mixer = xml(data[prefix + "mixer_paths" + suffix])
    manager = xml(data[prefix + "resourcemanager" + suffix])
    require(
        mixer.tag == "mixer" and manager.tag == "resource_manager_info", "Ожидались PAL и mixer"
    )
    routes = indexed(mixer.findall("path"), "name")
    references = {
        key: [dest.get("name") for dest in node.findall(".//path")] for key, node in routes.items()
    }
    active = set()
    done = set()

    def visit(here):
        require(here in routes and here not in active, "Неизвестная или циклическая ссылка микшера")
        if here in done:
            return
        active.add(here)
        for dest in references[here]:
            visit(dest)
        active.remove(here)
        done.add(here)

    for name in routes:
        visit(name)
    names = {(n.text or "").strip() for n in manager.iter("snd_device_name")}
    declared = names - {"none"}
    settings = {i.get("key"): i.get("value") for i in manager.findall("config_params/param")}
    fields = (
        "fan_support",
        "oplus_4ch_aec_enable",
        "speaker_auto_calibration",
        "speaker_swap_channel_support",
        "oplus_check_speaker",
    )
    return (
        {
            "mixer_paths": len(routes),
            "path_refs": sum(map(len, references.values())),
            "controls": len(list(mixer.iter("ctl"))),
            "pal_snd_names_excluding_none": len(declared),
            "pal_links_to_mixer": len(declared & routes.keys()),
            "none_placeholder": "none" in names,
            "rotation_entries": len(manager.findall("smartpa_rotation_cmd_mapping/*")),
            "speaker_protection_enabled": manager.findtext(".//speaker_protection_enabled"),
            "config_params": {k: settings.get(k) for k in fields},
        },
        declared,
        routes,
    )


def effects(data, locations):
    root = xml(data)
    libraries = indexed(root.findall("{*}libraries/{*}library"), "name")
    references = {n.get("library") for n in root.iter() if n.get("library")}
    require(references.issubset(libraries), "Неизвестная библиотека эффекта")
    counts = Counter()
    missing = []
    for key, node in libraries.items():
        name = node.get("path", "")
        require(re.fullmatch(r"lib[A-Za-z0-9_.+-]+\.so", name), "Имя библиотеки эффекта")
        part = next((k for k, l in locations.items() if name in l), None)
        if part is None:
            missing.append({"name": name, "referenced": key in references})
        else:
            counts[part] += 1
    return {
        "libraries": len(libraries),
        "files_by_partition": dict(counts),
        "unresolved": missing,
        "direct_effects": len(root.findall("{*}effects/{*}effect")),
        "proxies": len(root.findall("{*}effects/{*}effectProxy")),
    }


def inspect_audio(data, locations):
    result = {}
    bound = set(AUDIO_PATHS)
    policies = {}
    for label, path in POLICIES.items():
        policies[label], files = policy(data, path)
        bound.update(files)
    result["xml"] = policies
    result["tuna_and_qssi_identical"] = data[POLICIES["tuna"]] == data[POLICIES["tuna_qssi"]]
    result["primary"] = {}
    ports = {}
    for part, path in PRIMARY.items():
        meta, devices, mixes = primary(data[path])
        result["primary"][part] = meta
        ports[part] = [set(devices), set(mixes)]
    result["primary_only"] = {
        a: {key: sorted(ports[a][i] - ports[b][i]) for i, key in enumerate(("devices", "mixes"))}
        for a, b in (("vendor", "odm"), ("odm", "vendor"))
    }
    profiles = {n: pal(data, n) for n in ("tuna_mtp", "tuna7_mtp", "odm")}
    result["pal"] = {k: v[0] for k, v in profiles.items()}
    result["pal"]["odm_names_missing_in_mtp"] = {
        k: len(profiles["odm"][1] - profiles[k][2].keys()) for k in ("tuna_mtp", "tuna7_mtp")
    }
    result["effects"] = {n: effects(data[path], locations) for n, path in EFFECTS.items()}
    result["microphone_characteristics"] = len(
        list(xml(data["vendor/etc/microphone_characteristics.xml"]).iter("MicrophoneInfo"))
    )
    return result, sorted(bound)
