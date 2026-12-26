#!/usr/bin/env python3
"""Read only selected static recovery metadata in two pinned PLE110 OTA builds."""

import argparse
import collections
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

# A/B OTA manifest: new_partition_info.size and .hash (SHA-256).
PINS = {
    "a28": {
        "recovery": (104857600, "d9ae59d2b0e1f57fa6f30f3bce022a46c3447abb21693edb8c4b94d7f34da2c1"),
        "vendor_boot": (100663296, "2cca69948e0fee01469fc2eba4bd2874ee900ea11f685f4837ec91bd6cfec0fe"),
        "vendor": (771457024, "b0c1444d5c8094e6acf1e321968d4921aa160e5ae2e6df4cc1e8d6019d600f60"),
    },
    "c58": {
        "recovery": (104857600, "1975a27acebce1bd7ae51f9f4c6c3c48b5ddd86a0957065e68017caa1e10494b"),
        "vendor_boot": (100663296, "56c2a171b7e705721e7772c3a8f8c17c4e9b6fe1ec13b300b80fd70ebafdaaa7"),
        "vendor": (767365120, "6052f90e7afa26d46bd98eeb1d037ce9552bc1ac975d1e4f6521a1356cfabef7"),
    },
}
REC_FSTAB = "etc/recovery.fstab"
SYS_FSTAB = "system/etc/recovery.fstab"
EARLY_FSTAB = "first_stage_ramdisk/fstab.qcom"
VENDOR_FSTAB = "/etc/fstab.qcom"
CHARGER_FSTAB = "/etc/charger_fw_fstab.qti"
MAIN_RC = "system/etc/init/hw/init.rc"
BOARD_RC = "init.recovery.qcom.rc"
PROP = "prop.default"
LOAD = "lib/modules/modules.load"
LOAD_REC = LOAD + ".recovery"
VINTF = "system/etc/vintf/manifest/"
HALS = {
    "boot": ("boot-service.qti.xml", "android.hardware.boot", "IBootControl/default"),
    "fastboot": ("android.hardware.fastboot-service.example.xml", "android.hardware.fastboot", "IFastboot/default"),
    "health": ("android.hardware.health-service.qti.xml", "android.hardware.health", "IHealth/default"),
    "touch": ("manifest_touch_aidl.xml", "vendor.oplus.hardware.touch", "IOplusTouch/default"),
}
TEXT = {REC_FSTAB, SYS_FSTAB, EARLY_FSTAB, MAIN_RC, BOARD_RC, PROP, LOAD, LOAD_REC}
TEXT.update(VINTF + f for f, _, _ in HALS.values())
SERVICES = ("recovery", "adbd", "fastbootd", "vendor.fastboot-default", "vendor.boot-qti",
            "vendor.health-recovery", "touchDaemon", "vendor.touch-aidl-1",
            "vendor.touch-aidl-2", "snapuserd")
MIB = 1024 * 1024
MAX_CPIO = 160 * MIB
MAX_TEXT = 512 * 1024
PAGE = 4096
LZ4 = b"\x02\x21\x4c\x18"


class InventoryError(ValueError):
    """Fixed diagnostics only. Do not copy image contents to errors."""


def need(test, message):
    if not test:
        raise InventoryError(message)


def fingerprint(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def stamp(stream):
    info = os.fstat(stream.fileno())
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verify(build, directory, stack):
    need(build in PINS, "Неизвестный комплект")
    streams, stamps = {}, {}
    for part, (size, sha) in PINS[build].items():
        path = Path(directory) / (part + ".img")
        need(path.is_file() and not path.is_symlink(), "Нужны обычные образы без ссылок")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        stream = stack.enter_context(os.fdopen(fd, "rb"))
        streams[part] = stream
        stamps[part] = stamp(stream)
        need(stat.S_ISREG(os.fstat(fd).st_mode) and stamps[part][0] == size, "Ошибка размера " + part)
        hash_obj = hashlib.sha256()
        for block in iter(lambda: stream.read(MIB), b""):
            hash_obj.update(block)
        need(hash_obj.hexdigest() == sha and stamp(stream) == stamps[part], "Не совпал SHA-256 " + part)
        stream.seek(0)
    return streams, stamps


def aligned(n, unit=PAGE):
    return ((n + unit - 1) // unit) * unit


def exact(stream, size):
    data = stream.read(size)
    need(len(data) == size, "Неполные данные")
    return data


def boot_header(stream, part, image_size):
    """Strictly the observed layouts. No guessing when there are extra fragments."""
    stream.seek(0)
    h = exact(stream, PAGE)
    if part == "recovery":
        kernel, size, _, header_size = struct.unpack_from("<4I", h, 8)
        version = struct.unpack_from("<I", h, 40)[0]
        need(h[:8] == b"ANDROID!" and version == 4 and header_size == 1584 and kernel == 0,
            "Ожидался отдельный recovery v4 без ядра")
        details = {"kernel_size": kernel}
    else:
        version, page, _, _, size = struct.unpack_from("<5I", h, 8)
        header_size, dtb = struct.unpack_from("<2I", h, 2096)
        total, count, entry, config = struct.unpack_from("<4I", h, 2112)
        need(part == "vendor_boot" and h[:8] == b"VNDRBOOT" and version == 4
             and header_size == 2128 and page == PAGE and dtb > 0, "Ожидался vendor_boot v4")
        table = PAGE + aligned(size) + aligned(dtb)
        need(total == entry == 108 and count == 1
             and table + aligned(total) + aligned(config) <= image_size, "Неверная таблица vendor_boot")
        stream.seek(table)
        length, offset, kind = struct.unpack("<3I", exact(stream, 12))
        need((length, offset, kind) == (size, 0, 1), "Ожидался один фрагмент PLATFORM")
        details = {"dtb_size": dtb, "bootconfig_size": config, "ramdisk_fragments": count,
                   "fragment_type": "platform", "ramdisk_table_size": total}
    need(4 < size <= 64 * MIB and PAGE + aligned(size) <= image_size, "Недопустимый размер ramdisk")
    stream.seek(PAGE)
    need(exact(stream, 4) == LZ4, "Ожидался LZ4 legacy")
    return {"header_version": version, "header_size": header_size, "page_size": PAGE,
            "ramdisk_size": size, "ramdisk_format": "lz4-legacy", **details}


def host_read(program, args, output, limit, temp, *, data=None, descriptors=()):
    """Bound even the temporary output before parsing. No shell, no mounted volumes."""
    def bound_output():
        _, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
        soft = min(hard, limit) if hard != resource.RLIM_INFINITY else limit
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))

    env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH") if k in os.environ}
    env.update(HOME=str(temp), TMPDIR=str(temp), LC_ALL="C")
    result = subprocess.run(
        [program, *args], input=data, stdin=subprocess.DEVNULL if data is None else None,
        stdout=output, stderr=subprocess.DEVNULL, env=env, pass_fds=descriptors,
        preexec_fn=bound_output, timeout=60, check=False,
    )
    need(result.returncode == 0 and 0 < output.tell() < limit, "Ошибка хостовой утилиты чтения")
    output.seek(0)


def vendor_file(stream, path, tool, temp):
    need(path in (VENDOR_FSTAB, CHARGER_FSTAB), "Неизвестная выборка vendor")
    fd = stream.fileno()
    with tempfile.TemporaryFile(dir=temp) as out:
        host_read(tool, ["--cat", "--path=" + path, f"/proc/self/fd/{fd}"],
                  out, MAX_TEXT, temp, descriptors=(fd,))
        return out.read()

def newc(stream):
    """Scan one newc archive in place. Names are dictionary keys, never host paths."""
    size = stream.seek(0, os.SEEK_END)
    need(0 < size <= MAX_CPIO, "Неожиданный размер cpio")
    stream.seek(0)
    files, text, seen = {}, {}, set()
    counts = collections.Counter()
    while True:
        raw = exact(stream, 110)
        need(re.fullmatch(rb"070701[0-9a-fA-F]{104}", raw), "Неверный заголовок newc")
        fields = [int(raw[i:i + 8], 16) for i in range(6, 110, 8)]
        mode, length, namesize = fields[1], fields[6], fields[11]
        need(1 < namesize <= 512 and fields[12] == 0, "Неверные поля newc")
        name = exact(stream, namesize)
        need(name.endswith(b"\0") and b"\0" not in name[:-1], "Неверное имя cpio")
        path = name[:-1].decode("utf-8")
        need("\\" not in path and all(p not in ("", ".", "..") for p in path.split("/")),
             "Недопустимый путь cpio")
        start = aligned(stream.tell(), 4)
        after = aligned(start + length, 4)
        need(after <= size, "Выход за конец cpio")
        if path == "TRAILER!!!":
            need(length == 0 and size - after < PAGE, "Неверный конец архива")
            stream.seek(after)
            need(not any(stream.read()), "За первым архивом обнаружены данные")
            break
        need(path not in seen and len(seen) < 4096, "Повтор или избыток записей cpio")
        seen.add(path)
        if stat.S_ISREG(mode):
            counts["files"] += 1
            if path in TEXT or path.startswith("system/bin/"):
                need(length <= (MAX_TEXT if path in TEXT else 16 * MIB), "Слишком большой файл")
                stream.seek(start)
                data = exact(stream, length)
                if path in TEXT:
                    text[path] = data
                else:
                    files[path] = fingerprint(data)
            else:
                files[path] = None
        elif stat.S_ISLNK(mode):
            counts["symlinks"] += 1  # Do not dereference or copy link targets.
        else:
            need(stat.S_ISDIR(mode) and length == 0, "Неожиданный тип записи cpio")
            counts["directories"] += 1
        stream.seek(after)
    return {"bytes": size, "entries": len(seen), **counts}, files, text


def ramdisk(stream, part, partition, tool, temp):
    partition.update(boot_header(stream, part, partition["image_bytes"]))
    stream.seek(PAGE)
    with tempfile.TemporaryFile(dir=temp) as out:
        host_read(tool, ["-d", "-q", "-c"], out, MAX_CPIO, temp,
                  data=exact(stream, partition["ramdisk_size"]))
        stats, files, text = newc(out)
    partition["cpio"] = stats
    required = {EARLY_FSTAB, LOAD, LOAD_REC}
    need(set(text) == (required if part == "vendor_boot" else TEXT - required),
        "Не совпала выборка обычных файлов ramdisk")
    return files, text


LOGICAL = ("/system", "/system_ext", "/product", "/vendor", "/odm", "/vendor_dlkm", "/system_dlkm")
RAW = ("/boot", "/init_boot", "/vendor_boot", "/dtbo", "/recovery", "/misc")
BY_NAME = "/dev/block/by-name/"
BOOTDEVICE = "/dev/block/bootdevice/by-name/"
STORAGE = {
    "/metadata": (BY_NAME + "metadata", "f2fs"),
    "/data": (BOOTDEVICE + "userdata", "f2fs"),
    "/cache": (BY_NAME + "oplusreserve2", "ext4"),
    "/external_sd": ("/dev/block/mmcblk1p1", "vfat"),
    "/usb_otg": ("/dev/block/sdg1", "vfat"),
}


def options(raw):
    result = {}
    for pair in raw.split(","):
        flag, _, value = pair.partition("=")
        need(flag and flag not in result, "Повтор или пустой параметр fstab")
        result[flag] = value
    need(not ("ro" in result and "rw" in result), "Конфликт ro и rw")
    return result


def words(data):
    for line in data.decode("utf-8").splitlines():
        fields = line.split("#", 1)[0].split()
        if fields:
            yield fields


def parse_fstab(data):
    rows = collections.defaultdict(list)
    for fields in words(data):
        need(len(fields) == 5, "Неверная запись fstab")
        src, mount, fs, flags, manager = fields
        need(fs in {"ext4", "erofs", "f2fs", "emmc", "vfat", "none"} and mount.startswith("/"),
             "Неожиданный тип или точка монтирования")
        rows[mount].append((src, fs, options(flags), options(manager)))
    need(rows, "Пустая fstab")
    return rows


def logical_pair(mount, records):
    result = []
    for src, fs, flags, manager in records:
        need(src == mount[1:], "Неожиданный источник логического раздела")
        result.append({"source": src, "read_only": "ro" in flags,
                       **{flag: flag in manager for flag in (
                           "wait", "logical", "slotselect", "first_stage_mount", "avb", "avb_keys")}})
    filesystems = [r[1] for r in records]
    need(filesystems == ["ext4", "erofs"] and result[0] == result[1],
         "Не совпали проверяемые признаки пары ext4 и erofs")
    return {"filesystems": filesystems, **result[0]}


def storage_entry(mount, entry):
    source, fs, flags, manager = entry
    need((source, fs) == STORAGE[mount], "Неизвестный источник данных")
    info = {"source": source, "filesystem": fs, "slotselect": "slotselect" in manager,
            "first_stage_mount": "first_stage_mount" in manager}
    if mount == "/data":
        fbe = re.split(r"[:+]", manager.get("fileencryption", ""))
        meta = re.split(r"[:+]", manager.get("metadata_encryption", ""))
        info.update(latemount="latemount" in manager, inlinecrypt="inlinecrypt" in flags,
                    file_encryption_v2="v2" in fbe, metadata_encryption="metadata_encryption" in manager,
                    wrappedkey_v0_both="wrappedkey_v0" in fbe and "wrappedkey_v0" in meta,
                    checkpoint_fs=manager.get("checkpoint") == "fs")
    return info


def fstab_profile(rows):
    filesystems = collections.Counter(fs for group in rows.values() for _, fs, _, _ in group)
    raw, avb, names, storage = {}, {}, {}, {}
    for mount in RAW:
        if mount in rows:
            need(len(rows[mount]) == 1, "Повтор блочного устройства")
            src, fs, _, manager = rows[mount][0]
            prefix = src.rpartition("/")[0] + "/"
            need(fs == "emmc" and prefix in (BOOTDEVICE, BY_NAME)
                 and src == prefix + mount[1:], "Неожиданный источник emmc")
            raw[mount] = "slotselect" in manager
            avb[mount] = "avb" in manager
            names.setdefault(prefix, []).append(mount)
    for mount in STORAGE:
        if mount in rows:
            need(len(rows[mount]) == 1, "Повтор точки монтирования")
            storage[mount] = storage_entry(mount, rows[mount][0])
    logical = {m: logical_pair(m, rows[m]) for m in LOGICAL if m in rows}
    return {
        "active_rows": sum(filesystems.values()), "filesystems": dict(filesystems),
        "logical": logical, "raw_slotselect": raw, "raw_avb": avb,
        "raw_by_prefix": names, "storage": storage,
        "vm_mounts": [m for m in ("/product/vm-system", "/mnt/product/vm-persist") if m in rows],
        "reserve_aliases": sum(src.split("/")[-1] == "oplusreserve2"
                               for group in rows.values() for src, *_ in group),
    }


def fstab_summary(rec, early, vendor, charger):
    need(rec[REC_FSTAB] == rec[SYS_FSTAB] and early[EARLY_FSTAB] == vendor,
         "Пары fstab не совпадают побайтно")
    charging = parse_fstab(charger)
    need(list(charging) == ["/vendor/firmware_mnt"]
         and len(charging["/vendor/firmware_mnt"]) == 1
         and charging["/vendor/firmware_mnt"][0][1] == "vfat", "Неверная таблица зарядного режима")
    result = {
        "duplicates_match": True,
        "files": {name: fingerprint(data) for name, data in {
            "recovery_etc": rec[REC_FSTAB], "recovery_system_etc": rec[SYS_FSTAB],
            "first_stage": early[EARLY_FSTAB], "vendor_etc": vendor,
            "charger": charger,
        }.items()},
        "charger_rows": 1,
    }
    for key, data in (("recovery", rec[REC_FSTAB]), ("first_stage", vendor)):
        profile = fstab_profile(parse_fstab(data))
        required = LOGICAL[:5] if key == "recovery" else LOGICAL
        need(set(profile["logical"]) == set(required) and {"/metadata", "/data"} <= set(profile["storage"]),
             "Неполная карта разделов")
        result[key] = profile
    return result

PROPS = {
    "ro.product.cpu.abi": "arm64-v8a",
    "ro.product.first_api_level": "35",
    "ro.board.platform": "sun",
    "ro.build.ab_update": "true",
    "ro.virtual_ab.enabled": "true",
    "ro.virtual_ab.compression.enabled": "true",
}


def recovery_properties(data):
    props = {}
    for fields in words(data):
        key, _, value = fields[0].partition("=")
        if key in PROPS:
            need(len(fields) == 1 and key not in props and value == PROPS[key],
                 "Неожиданное значение штатного свойства recovery")
            props[key] = value
    need(props == PROPS, "Неполная выборка свойств recovery")
    return props


def aidl(data, package, interface):
    need(b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper(),
         "DTD не ожидается в манифесте")
    root = ET.fromstring(data)
    need(root.tag == "manifest" and root.get("type") == "device" and len(root.findall("hal")) == 1,
         "Ожидался один HAL в манифесте устройства")
    hal = root.find("hal")
    need(hal.get("format") == "aidl" and hal.findtext("name") == package
         and [v.text for v in hal.findall("fqname")] == [interface], "Неизвестная запись HAL")
    versions = [v.text or "" for v in hal.findall("version")]
    need(all(re.fullmatch(r"[1-9][0-9]?", v) for v in versions), "Неверная версия AIDL")
    return {"package": package, "interface": interface,
            "explicit_versions": [int(v) for v in versions], **fingerprint(data)}


def services(data, files):
    routes, starts = {}, set()
    for fields in words(data):
        if fields[0] == "service" and len(fields) >= 3 and fields[1] in SERVICES:
            name, path = fields[1:3]
            need(name not in routes and path.startswith("/system/bin/"), "Неожиданный путь службы")
            routes[name] = path[1:]
        elif fields[0] == "start" and len(fields) == 2:
            starts.add(fields[1])
    return {
        name: {
            "declared": name in routes,
            "start_reference": name in starts,
            "regular_file_at_exact_path": routes.get(name) in files,
            "file": files.get(routes.get(name)),
        } for name in SERVICES
    }


def interface_summary(text, files):
    init = text[MAIN_RC]
    return {
        "device_aidl": {label: aidl(text[VINTF + f], package, name)
                        for label, (f, package, name) in HALS.items()},
        "init_rc": fingerprint(init),
        "board_init_rc": fingerprint(text[BOARD_RC]),
        "prop_default": fingerprint(text[PROP]),
        "services": services(init, files),
        "update_engine_sideload": files.get("system/bin/update_engine_sideload"),
    }


def modules(files, text):
    installed = {p.removeprefix("lib/modules/") for p in files
                 if p.startswith("lib/modules/") and p.endswith(".ko")}
    groups, sets = {}, {}
    for key, path in (("normal", LOAD), ("recovery", LOAD_REC)):
        rows = list(words(text[path]))
        need(rows and all(len(r) == 1 and re.fullmatch(r"[-a-zA-Z0-9_.]+\.ko", r[0]) for r in rows),
             "Неверный список модулей")
        names = {r[0] for r in rows}
        sets[key] = names
        groups[key] = {**fingerprint(text[path]), "entries": len(rows),
                       "unique": len(names), "missing_files": len(names - installed)}
    selected = ("msm_drm", "oplus_bsp_synaptics_tcm2", "oplus_hbp_core",
                "oplus_bsp_tp_hbp_syna_s3910", "oplus_bsp_tp_hbp_goodix_gt99x6")
    present = {name: name + ".ko" in (sets["recovery"] & installed) for name in selected}
    return {
        "regular_ko_in_vendor_boot": len(installed), **groups,
        "recovery_only_names": len(sets["recovery"] - sets["normal"]),
        "in_recovery_list_and_archive": present,
    }


def scan(build, stock):
    """Only parse matching local images. No ADB, extraction onto host paths or shell."""
    with contextlib.ExitStack() as stack:
        streams, stamps = verify(build, stock, stack)
        lz4, dump = shutil.which("lz4"), shutil.which("dump.erofs")
        need(lz4 and dump, "Нужны lz4 и dump.erofs")
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ple110-"))).resolve()
        parts = {p: {"image_bytes": s, "image_sha256": h} for p, (s, h) in PINS[build].items()}
        stream = streams["vendor"]
        stream.seek(1024)
        need(exact(stream, 4) == b"\xe2\xe1\xf5\xe0", "Ожидалась EROFS в vendor")
        parts["vendor"]["filesystem"] = "erofs"
        vendor = vendor_file(stream, VENDOR_FSTAB, dump, temp)
        charger = vendor_file(stream, CHARGER_FSTAB, dump, temp)
        images = {p: ramdisk(streams[p], p, parts[p], lz4, temp) for p in ("recovery", "vendor_boot")}
        files, rec = images["recovery"]
        ko, early = images["vendor_boot"]
        need(all(stamp(f) == stamps[p] for p, f in streams.items()), "Образ изменился во время проверки")
        return {
            "schema": "ple110.recovery.inventory.v1", "build": build,
            "partitions": parts,
            "recovery_properties": recovery_properties(rec[PROP]),
            "fstab": fstab_summary(rec, early, vendor, charger),
            "interfaces": interface_summary(rec, files),
            "modules": modules(ko, early),
            "scope": {
                "factory_images_only": True, "c30p01_verified": False,
                "gpt_or_runtime_paths_verified": False, "active_slot_observed": False,
                "mounts_or_decryption_tested": False, "avb_status_determined": False,
                "drivers_or_services_run": False, "hardware_tested": False,
                "bootloader_state_inferred": False,
            },
        }


def formatted(report):
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv=None):
    cli = argparse.ArgumentParser(description="Сверить заводские метаданные recovery PLE110")
    cli.add_argument("--build", required=True, choices=tuple(PINS))
    cli.add_argument("--stock", required=True, type=Path, help="Каталог с recovery.img, vendor_boot.img, vendor.img")
    args = cli.parse_args(argv)
    try:
        report = scan(args.build, args.stock)
    except InventoryError as exc:
        print("Проверка остановлена · " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError, RuntimeError) as exc:
        print("Проверка остановлена · " + type(exc).__name__, file=sys.stderr)
        return 2
    print(formatted(report), end="")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
