# SPDX-License-Identifier: Apache-2.0
"""Build a native, host-only probe with real Lineage definitions and Android SDK libraries."""

from __future__ import annotations

import io
import platform
import re
import shlex
import zipfile
from pathlib import Path

from audio import POLICIES, PRIMARY
from common import (
    HERE,
    aggregate_paths,
    checked_file,
    cmd,
    read_json,
    require,
    stamp,
    stamp_file,
    tool,
    verified_relative,
    verified_sdk,
)
from stock import ADAPTER, VA_ODM, VA_SYSTEM, contexts

CLANG = "prebuilts/clang/host/linux-x86/clang-r563880c"
SDK_IMAGE = "system-images/android-36/default/x86_64/system.img"
JDK = "prebuilts/jdk/jdk21/linux-x86/bin"
COMMONS = "prebuilts/sdk/tools/jetifier/jetifier-standalone/lib/commons-cli-1.3.1.jar"
SCHEMA = "hardware/interfaces/audio/aidl/default/config/audioPolicy/audio_policy_configuration.xsd"
QTI = "vendor/qcom/opensource/commonsys/audio/hal_adapter"
QTI_AIDL = "vendor/qcom/opensource/commonsys-intf/audio/hal_adapter/aidl_api/qti-audio-types-aidl/1"
PARSER = "frameworks/av/services/audioparameterparser"
CORE = "hardware/interfaces/audio/aidl/aidl_api/android.hardware.audio.core/"
VENDOR_PARAMETER = "android/hardware/audio/core/VendorParameter.aidl"
QP = "device/qcom/sepolicy/generic/private"
NATIVE_FILES = 197
AIDL_ROOTS = (
    "frameworks/av/media/libaudioclient/aidl",
    "frameworks/av/media/libshmem/aidl",
    "frameworks/av/media/aidl",
    "system/hardware/interfaces/media/aidl",
    "frameworks/native/libs/permission/aidl",
    "frameworks/native/libs/binder/aidl",
)
AP = "frameworks/av/services/audiopolicy"
APM = AP + "/common/managerdefinitions"
LOCAL_UNITS = (
    "frameworks/av/media/audioaidlconversion/AidlConversionCppNdk.cpp",
    "frameworks/av/media/libaudioclient/AidlConversion.cpp",
    APM + "/src/Serializer.cpp",
    APM + "/src/AudioPolicyConfig.cpp",
)
HEADERS = (
    "system/core/libutils/include",
    "system/core/libutils/binder/include",
    "system/core/libcutils/include",
    "system/libbase/include",
    "system/logging/liblog/include",
    "frameworks/native/libs/binder/include",
    "frameworks/native/libs/binder/ndk/include_cpp",
    "frameworks/native/libs/binder/ndk/include_platform",
    "frameworks/native/libs/binder/ndk/include_ndk",
    "external/fmtlib/include",
    "system/media/audio/include",
    AP + "/common/include",
    APM + "/include",
    "frameworks/av/media/audioaidlconversion/include",
    "system/media/audio_utils/include",
    "frameworks/av/media/libmediahelper/include",
    "frameworks/av/media/libaudiofoundation/include",
    "frameworks/av/media/liberror/include",
    "frameworks/av/media/libaudioclient/include",
    "frameworks/av/media/libaudioclient/aidl",
    "frameworks/av/media/libaudiohal/include",
    "external/libxml2/include",
    "hardware/libhardware/include",
    "system/core/libsystem/include",
    "frameworks/av/media/module/foundation/include",
    "frameworks/av/media/libshmem/include",
    AP + "/engine/config/include",
    "system/tools/xsdc/utils/include",
)
LIBRARIES = (
    "audiopolicycomponents",
    "utils",
    "cutils",
    "c++",
    "log",
    "c",
    "audioclient_aidl_conversion",
    "audiofoundation",
    "media_helper",
    "xml2",
    "base",
    "binder",
    "stagefright_foundation",
    "shmemcompat",
    ":av-types-aidl-cpp.so",
    ":shared-file-region-aidl-cpp.so",
    ":framework-permission-aidl-cpp.so",
    "audio_aidl_conversion_common_cpp",
    ":android.media.audio.common.types-V4-cpp.so",
    ":audioclient-types-aidl-cpp.so",
    ":audiopolicy-types-aidl-cpp.so",
)


def sdk_runtime(sdk, work):
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Нужен Linux x86_64")
    lock = read_json("sdk.lock.json")
    require(
        lock["schema"] == "ple110.hw.sdk36.v1" and len(lock["libraries"]) == 107, "Ведомость SDK"
    )
    image = sdk / SDK_IMAGE
    require(
        "?" not in str(image)
        and image.is_file()
        and stamp_file(image)["sha256"] == lock["image_sha256"],
        "Требуется исходный SDK 36 default x86_64 rev 2",
    )
    disk = str(image) + "?offset=" + str(lock["ext4_offset"])
    debugfs = tool("debugfs")

    def extract(src, name):
        return cmd([debugfs, "-R", "cat /" + verified_relative(name), src], work)

    for name in ("runtime", "i18n"):
        raw = extract(disk, "system/apex/com.android." + name + ".apex")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            item = z.getinfo("apex_payload.img")
            require(item.file_size < 48 << 20, "Размер APEX")
            payload = z.read(item)
        require(stamp(payload) == lock["images"][name], "SHA-256 · APEX " + name)
        (work / (name + ".img")).write_bytes(payload)
    system = work / "system"
    for path, meta in lock["libraries"].items():
        require(
            path == "bin/linker64" or re.fullmatch(r"lib64/[a-zA-Z0-9._+@-]+\.so", path), "Файл SDK"
        )
        if path == "bin/linker64":
            raw = extract(work / "runtime.img", path)
        elif path in ("lib64/libc.so", "lib64/libm.so", "lib64/libdl.so", "lib64/libdl_android.so"):
            raw = extract(work / "runtime.img", "lib64/bionic/" + Path(path).name)
        elif path in ("lib64/libandroidicu.so", "lib64/libicui18n.so", "lib64/libicuuc.so"):
            raw = extract(work / "i18n.img", path)
        else:
            raw = extract(disk, "system/" + path)
        require(stamp(raw) == meta, "SHA-256 SDK · " + path)
        out = system / path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        if path.startswith("bin/"):
            out.chmod(0o700)
    return system


def verified_lineage(los):
    lock = read_json("lineage.lock.json")
    require(
        lock["schema"] == "ple110.hw.lineage.v1" and len(lock["files"]) == NATIVE_FILES,
        "Ведомость LineageOS",
    )
    for path, meta in lock["files"].items():
        actual = los / verified_relative(path)
        require(
            actual.resolve().is_relative_to(los)
            and actual.is_file()
            and stamp_file(actual) == meta,
            "Нужна зафиксированная версия LineageOS · " + path,
        )
    return lock


def generate(sdk, los, work, lock):
    """Build xsdc in a private directory. No repo sync, edits, daemon or Soong changes."""
    (work / "xsd").mkdir()
    for profile, file in (
        ("seven", "7.0/config"),
        ("seven_one", "7.1/config"),
        ("aidl", "aidl/default/config/audioPolicy"),
    ):
        path = los / "hardware/interfaces/audio" / file / "audio_policy_configuration.xsd"
        (work / "xsd" / (profile + ".xsd")).write_bytes(checked_file(path))
    jdk = los / JDK
    cli = los / COMMONS
    require(":" not in str(cli), "Путь JDK содержит разделитель classpath")
    java = [los / n for n in lock["java"] if n in lock["files"]]
    require(len(java) == 39, "Источники xsdc")
    cmd(
        [
            jdk / "javac",
            "-J-XX:ActiveProcessorCount=2",
            "-J-Xmx512m",
            "-encoding",
            "UTF-8",
            "-cp",
            cli,
            "-d",
            "classes",
            *java,
        ],
        work,
    )
    cmd(
        [
            jdk / "java",
            "-XX:ActiveProcessorCount=2",
            "-Xmx512m",
            "-cp",
            str(cli) + ":classes",
            "com.android.xsdc.Main",
            los / SCHEMA,
            "-c",
            "-p",
            "android.audio.policy.configuration",
            "-o",
            "schema",
        ],
        work,
    )
    aidl = verified_sdk(sdk, "aidl")
    sources = [los / n for n in lock["aidl"] if n in lock["files"]]
    require(len(sources) == 85, "Источники AIDL")
    args = [
        aidl,
        "--lang=cpp",
        "--min_sdk_version=36",
        "-h",
        "aidl",
        "-o",
        "generated",
        *("-I" + str(los / r) for r in AIDL_ROOTS),
    ]
    for stable in (True, False):
        files = [p for p in sources if (b"@VintfStability" in checked_file(p)) == stable]
        cmd([*args, *(["--structured", "--stability=vintf"] if stable else []), *files], work)
    core = los / CORE / "2"
    qti = los / QTI_AIDL
    av = los / "frameworks/av/media/aidl"
    require(
        checked_file(core / VENDOR_PARAMETER) == checked_file(los / CORE / "3" / VENDOR_PARAMETER),
        "Разные версии VendorParameter",
    )
    args = [
        aidl,
        "--lang=ndk",
        "--min_sdk_version=36",
        "-h",
        "ndk/headers",
        "-o",
        "ndk/cpp",
        *("-I" + str(r) for r in (core, av, qti)),
    ]
    cmd(
        [
            *args,
            "--structured",
            "--stability=vintf",
            core / VENDOR_PARAMETER,
            qti / "qti/audio/core/VString.aidl",
        ],
        work,
    )
    cmd([*args, av / "android/media/audio/IHalAdapterVendorExtension.aidl"], work)


def build(los, system, work):
    """Two executables. Volumes, XSdc and the selector always use Lineage sources."""
    compiler = los / CLANG
    bionic = los / "bionic/libc"
    bionic_inc = [
        bionic / q for q in ("include", "kernel/uapi/asm-x86", "kernel/uapi", "kernel/android/uapi")
    ]
    cpp_inc = [
        compiler / "android_libc++/platform/x86_64/include/c++/v1",
        compiler / "include/c++/v1",
        *(los / r for r in HEADERS),
    ]
    shared = ["--target=x86_64-linux-android36", "-nostdlib"]
    flags = [
        "-nostdlibinc",
        "-fno-exceptions",
        "-fno-rtti",
        "-O2",
        "-ffunction-sections",
        "-fdata-sections",
        "-fvisibility=hidden",
        "-ftrivial-auto-var-init=zero",
        "-DANDROID",
    ]
    deps = set()

    def compile_unit(path, extra=()):
        c = path.suffix == ".c"
        settings = (
            ["-fPIE"]
            if c
            else [
                "-fPIC",
                "-fvisibility-inlines-hidden",
                "-std=c++20",
                "-nostdinc++",
                "-DENABLE_CAP_AIDL_HYBRID_MODE",
                "-Iaidl",
                "-Ischema/include",
                "-Wno-deprecated-declarations",
                "-Wno-c++11-narrowing",
            ]
        )
        includes = bionic_inc if c else cpp_inc + bionic_inc
        name = path.stem + ".o"
        cmd(
            [
                compiler / "bin" / ("clang" if c else "clang++"),
                *shared,
                *flags,
                *settings,
                *extra,
                *(v for p in includes for v in ("-isystem", p)),
                "-MD",
                "-MF",
                "unit.d",
                "-c",
                path,
                "-o",
                name,
            ],
            work,
            timeout=180,
        )
        listing = (work / "unit.d").read_text().replace("\\\n", " ")
        for dep in shlex.split(listing.split(":", 1)[1]):
            p = Path(dep)
            if p.is_relative_to(los):
                deps.add(p.resolve())
        return name

    objects = [
        compile_unit(bionic / "arch-common/bionic/crtbegin.c"),
        compile_unit(HERE / "probe.cpp"),
        compile_unit(HERE / "paths.cpp"),
        compile_unit(HERE / "volumes.cpp"),
        compile_unit(HERE / "schema.cpp"),
        compile_unit(los / AP / "engine/config/src/EngineConfig.cpp"),
        *(
            compile_unit(work / "schema" / ("android_audio_policy_configuration" + suffix + ".cpp"))
            for suffix in ("", "_enums")
        ),
    ]
    units = [compile_unit(los / name) for name in LOCAL_UNITS]

    def link(label, files, libs):
        output = system / "bin" / label
        cmd(
            [
                compiler / "bin/clang++",
                *shared,
                "-pie",
                "-Wl,--allow-shlib-undefined,--threads=2,--gc-sections",
                "-L" + str(system / "lib64"),
                "-Wl,-dynamic-linker,/system/bin/linker64",
                "-fuse-ld=lld",
                "-o",
                output,
                *files,
                *("-l" + name for name in libs),
            ],
            work,
        )
        output.chmod(0o700)

    link("sdk", objects, LIBRARIES)
    link("lineage", [*objects, *units], LIBRARIES)
    first = aggregate_paths(los, deps)
    deps.clear()
    ndk = work / "ndk/cpp"
    extra = (
        "-Indk/headers",
        "-DBACKEND_NDK",
        "-I" + str(los / QTI / "include"),
        "-I" + str(los / PARSER),
    )
    sources = (
        ndk / "android/hardware/audio/core/VendorParameter.cpp",
        ndk / "qti/audio/core/VString.cpp",
        ndk / "android/media/audio/IHalAdapterVendorExtension.cpp",
        los / QTI / "HalAdapterVendorExtension.cpp",
        los / PARSER / "ParameterParser.cpp",
        HERE / "adapter.cpp",
    )
    qti_objects = [compile_unit(src, extra) for src in sources]
    link(
        "adapter",
        [objects[0], *qti_objects],
        ("media_helper", "utils", "binder_ndk", "base", "c++", "c", "log"),
    )
    return first, aggregate_paths(los, deps)


def native_fields(output):
    fields = {}
    for token in output.split():
        result = re.fullmatch(r"([a-z_][a-z_0-9]*)=([A-Za-z0-9_,./-]+)", token)
        require(result and result[1] not in fields, "Ошибка формата native")
        val = result[2]
        fields[result[1]] = int(val) if re.fullmatch("-?[0-9]+", val) else val
    return fields


def check_legacy(obj, census):
    require(obj["status"] == 0 and obj["used_xml"] == obj["xsdc"] == 1, "Разбор XML")
    observed = (obj["xsd_seven"], obj["xsd_seven_one"], obj["xsd_aidl"])
    expected = (
        ("category,mix_flags", "category", "category,profile_name")
        if census["file"] == POLICIES["odm"]
        else ("ok", "ok", "profile_name")
    )
    require(observed == expected, "Изменился результат проверки схем XSD")
    require(
        obj["modules"].split(",") == census["modules"]
        and obj["x_modules"] == len(census["modules"]),
        "Модули APM, XSdc и графа различаются",
    )
    for k in ("routes", "devices", "mixes"):
        require(obj[k] == obj["x_" + k] == census["graph"][k], "Отличается граф · " + k)
    vol = census["volume"]
    require(
        obj["curves"] == vol["curves"]
        and obj["refs"] == vol["refs"]
        and obj["engine_groups"] == obj["legacy_groups"] == vol["streams"]
        and obj["points"] == vol["resolved_points"],
        "Профиль громкости",
    )
    unknown = sum(vol["outside_standard"].values())
    require(
        obj["x_unknown"] == obj["legacy_unknown"] == unknown
        and obj["legacy_known"] + unknown == vol["curves"],
        "Категории устройств",
    )
    require(
        obj["converted"] == int(not unknown)
        and obj["convertible_groups"] == (0 if unknown else vol["streams"]),
        "Преобразование движком",
    )


def check_projection(obj, meta, kind):
    require(
        obj["parcel"] == obj["used_aidl"] == 1
        and obj["rejected"] == 0
        and obj["modules"] == "primary",
        "Не прошёл Parcelable или APM перешёл на запасную конфигурацию",
    )
    require(obj["default"] == ("none" if kind == "nodefault" else "speaker"), "Выход по умолчанию")
    keys = ("devices", "mixes", "routes", "attached_in", "attached_out")
    expected = tuple(meta[k] for k in keys) if kind == "all" else (4, 2, 3, 2, 2)
    require(
        tuple(obj[k] for k in keys) == expected
        and obj["posted_ports"] == sum(expected[:2])
        and obj["posted_profiles"] == (meta["profiles"] if kind == "all" else 10)
        and obj["posted_routes"] == expected[2],
        "Потери при преобразовании AIDL",
    )


def check_adapter(rows):
    result = {}
    for row in rows:
        # QTI prints delimiter offsets for synthetic input. Do not retain these.
        if re.fullmatch("foundPos: [0-9]+", row):
            continue
        fields = native_fields(row)
        name = fields.pop("adapter")
        require(name in ("qti", "example") and name not in result, "Неизвестный адаптер")
        expected = {
            "scopes": 2,
            "pairs": 8,
            "returned": 8 if name == "qti" else 0,
            "roundtrips": 2 if name == "qti" else 0,
            "a2dp": 0,
            "le": 0,
        }
        require(fields == expected, "Изменилось преобразование параметров · " + name)
        result[name] = fields
    require(len(result) == 2, "Не хватает результата NDK")
    return result


def probe(system, work, data, audio):
    for name, raw in data.items():
        p = work / "input" / verified_relative(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
    prefix = [
        tool("bwrap"),
        "--die-with-parent",
        "--unshare-all",
        "--ro-bind",
        system,
        "/system",
        "--ro-bind",
        work / "input/vendor",
        "/vendor",
        "--ro-bind",
        work / "input/odm",
        "/odm",
        "--ro-bind",
        work / "xsd",
        "/schema",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--clearenv",
        "--setenv",
        "PATH",
        "/system/bin",
        "--setenv",
        "LD_LIBRARY_PATH",
        "/system/lib64",
        "--setenv",
        "ANDROID_ROOT",
        "/system",
        "--setenv",
        "ANDROID_DATA",
        "/tmp",
        "--chdir",
        "/tmp",
    ]

    def run(label, *args):
        return cmd([*prefix, "/system/bin/" + label, *args], work, timeout=20).decode().splitlines()

    def paired(*args):
        sdk = run("sdk", *args)
        require(
            len(sdk) == 1 and sdk == run("lineage", *args), "AOSP и LOS расходятся · " + args[1]
        )
        return native_fields(sdk[0])

    result = {"policies": {}, "projection": {}, "selection": []}
    result["adapter"] = check_adapter(run("adapter"))
    for key, path in POLICIES.items():
        obj = paired("xml", "/" + path)
        check_legacy(obj, audio["xml"][key])
        require(
            obj["default"]
            == {"generic": "speaker", "tuna": "stub", "tuna_qssi": "stub", "odm": "none"}[key],
            "Выход XML · " + key,
        )
        result["policies"][key] = obj
    for part, path in PRIMARY.items():
        result["projection"][part] = {}
        for kind in ("core", "all", "nodefault"):
            obj = paired("aidl", "/" + path, kind)
            check_projection(obj, audio["primary"][part], kind)
            result["projection"][part][kind] = obj
    for idx in range(4):
        rows = run("lineage", "paths", str(idx))
        require(len(rows) == 32 and len(set(rows)) == 1, "Различие при выборе Bluetooth")
        paths = native_fields(rows[0])
        expected = "generic" if not idx & 1 else ("tuna" if idx == 1 else "tuna_qssi")
        require(
            paths
            == {
                "policy": "/" + POLICIES[expected],
                "primary": "/" + PRIMARY["vendor"] if idx & 2 else "-",
                "effects": "/odm/etc/audio_effects_config.xml",
            },
            "Изменился порядок поиска",
        )
        result["selection"].append(
            {
                "sku": "tuna" if idx & 1 else "",
                "va_aosp": bool(idx & 2),
                "bluetooth_variants": len(rows),
                **paths,
            }
        )
    return result


def native_check(los, sdk, work, data, audio):
    lock = verified_lineage(los)
    system = sdk_runtime(sdk, work)
    generate(sdk, los, work, lock)
    stamp, adapter = build(los, system, work)
    require(stamp == lock["native_dependencies"], "Набор заголовков C/C++ изменился")
    require(adapter == lock["adapter_dependencies"], "Набор заголовков адаптера изменился")
    result = probe(system, work, data, audio)
    result["compiler_inputs"] = stamp
    policy = los / QP
    va = contexts(checked_file(policy / "property_contexts"), {VA_SYSTEM, VA_ODM})
    require(va == audio["settings"]["va_contexts"], "Метки VA отличаются от C.58")
    result["adapter"]["compiler_inputs"] = adapter
    result["adapter"]["va_contexts_match"] = True
    result["adapter"]["service_context"] = contexts(
        checked_file(policy / "service_contexts"), {ADAPTER}
    )[ADAPTER]
    result["adapter"]["ndk_sources"] = 3
    result["source_files_pinned"] = len(lock["files"])
    result["sdk_files"] = len(read_json("sdk.lock.json")["libraries"])
    result["aidl_sources"] = len(lock["aidl"])
    result["xsdc_sources"] = len(lock["java"])
    return result
