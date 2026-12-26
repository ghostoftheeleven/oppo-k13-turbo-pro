#!/usr/bin/env python3
"""Offline inventory of factory VINTF and APEX declarations on two pinned PLE110 builds."""

from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

# Uncompressed partition sizes and new_partition_info.hash from the A/B payloads.
PINS = {
    "a28": {
        "odm": (1595097088, "f66c6080397922a24ecb6ed275c7f4ecbbb2d455acf871392d68d3fdb035d253"),
        "product": (8118272, "55676b165e0e6d6e8708536946ec215742caa72e1ecfbdbe26fd3a60bf62a7fc"),
        "system": (827908096, "11cca5fa8cb0fba617fc7e9f3bd50bbc0eddb4f05902dbe5338e57f79bc609ef"),
        "system_ext": (
            916635648,
            "4662dde2a447bbd272e9298db68adc3a77ac65d87fafd4cbd115e155ffdc3bad",
        ),
        "vendor": (771457024, "b0c1444d5c8094e6acf1e321968d4921aa160e5ae2e6df4cc1e8d6019d600f60"),
    },
    "c58": {
        "odm": (1684762624, "23f0bfc8a4f599eaefb9fc1c43a7a376c8832df9221e26b3ebfa94a541c13235"),
        "product": (9207808, "6d0dd2202d0e5c42aad058e809caa2832ea762afbc3dafb8fa8723252b51ca04"),
        "system": (1001066496, "0858a6457e1b1ef4b42bfbbf0bc7c61a3d9597e2e2826bdcd226dc753076be58"),
        "system_ext": (
            895275008,
            "aedebaecfbaa856118b92d377de0176062700f95991473153a77c7076d953f96",
        ),
        "vendor": (767365120, "6052f90e7afa26d46bd98eeb1d037ce9552bc1ac975d1e4f6521a1356cfabef7"),
    },
}
# SHA-256 of the entire XML and module inventories. The C.58 indexes were
# independently checked against an earlier factory extraction.
INDEXES = {
    "a28": (
        "a1001b069ab7eba8d868786a933c3df991aef58ec697c16f73c4b647ec4e171b",
        "cf1b57d9b6b7a641290a169dda4dbe36881b81821c2c76634c3407d27a0fc9d2",
    ),
    "c58": (
        "21dc6fdf38097de57cdb9219a38def82c46805f2c16ba6a9f5d80a81a0616234",
        "4304d33ed57d4b213d22a93de915abb632368800220da397f116b29eab339553",
    ),
}
PARTS = ("system", "system_ext", "product", "vendor", "odm")
SKUS = ("kera", "sun", "tuna")
RADIOS = ("dsds", "ssss")
LINKS = {
    "odm/etc/vintf/manifest/network_manifest.xml": "//proc/oplusManifest/network_manifest",
    **{f"odm/etc/vintf/network_manifest_{s}.xml": f"telephony_manifest_{s}.xml" for s in RADIOS},
}
PACKAGE = "android.hardware.oemlock"
LIMIT_XML = 2 << 20
LIMIT_APEX = 196 << 20
SEGMENT = re.compile(r"[A-Za-z0-9_][a-zA-Z0-9.@_+-]{0,210}")
UMAX = 1 << 64


class InventoryError(ValueError):
    """Only fixed diagnostics, never bytes or tool output."""


def need(test, message):
    if not test:
        raise InventoryError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def index_digest(table):
    data = json.dumps(table, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return digest(data.encode("ascii"))


def checksum(stream):
    stream.seek(0)
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    stream.seek(0)
    return h.hexdigest()


def signature(stream):
    stat_info = os.fstat(stream.fileno())
    return stat_info.st_size, stat_info.st_mtime_ns, stat_info.st_ctime_ns


def regular(path, size, sha, stack):
    need(path.is_file() and not path.is_symlink(), "Нужны обычные файлы .img без ссылок")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    stream = stack.enter_context(os.fdopen(fd, "rb"))
    s = os.fstat(fd)
    need(stat.S_ISREG(s.st_mode) and s.st_size == size, "Не совпали тип или размер " + path.name)
    stamp = signature(stream)
    need(checksum(stream) == sha and signature(stream) == stamp, "Не совпал SHA-256 " + path.name)
    return stream


def listing(data, erofs):
    lines = data.decode("utf-8").splitlines()
    if erofs:
        headers = [i for i, line in enumerate(lines) if line.split() == ["NID", "TYPE", "FILENAME"]]
        need(len(headers) == 1, "Неизвестный формат dump.erofs --ls")
        lines = lines[headers[0] + 1 :]
    result = {}
    for line in lines:
        if not line.strip():
            continue
        if erofs:
            item = re.fullmatch(r"\s*[0-9]+\s+([0-9]+)\s+([^/]+)", line)
            need(item, "Неизвестная запись каталога EROFS")
            name = item[2]
            kind = {"1": "file", "2": "dir", "7": "link"}.get(item[1], "other")
        else:
            fields = line.split("/")
            need(
                len(fields) >= 8 and not fields[0] and fields[1].isdigit(),
                "Неизвестный формат debugfs",
            )
            if fields[1] == "0":
                continue
            name = fields[5]
            kind = {"10": "file", "04": "dir", "12": "link"}.get(fields[2][:2], "other")
        need(name and name not in result, "Повтор или пустое имя в каталоге")
        result[name] = kind
    need(result.get(".") == result.get("..") == "dir", "Неполный каталог")
    del result["."], result[".."]
    return result


class Filesystem:
    """Pass the already verified file descriptor to a read-only host program."""

    def __init__(self, stream, tools, temp):
        self.stream, self.tools, self.temp = stream, tools, temp
        stream.seek(1024)
        head = stream.read(60)
        if head[:4] == b"\xe2\xe1\xf5\xe0":
            self.kind = "erofs"
        elif head[56:58] == b"\x53\xef":
            self.kind = "ext4"
        else:
            raise InventoryError("Неизвестный тип файловой системы")

    def copy(self, path, output, limit, directory=False):
        need(
            path == "/"
            or (path.startswith("/") and all(SEGMENT.fullmatch(n) for n in path[1:].split("/"))),
            "Недопустимый путь VINTF",
        )
        fd = self.stream.fileno()
        image = f"/proc/self/fd/{fd}"
        if self.kind == "erofs":
            cmd = [
                self.tools["dump.erofs"],
                "--ls" if directory else "--cat",
                "--path=" + path,
                image,
            ]
        else:
            cmd = [self.tools["debugfs"], "-R", ("ls -p " if directory else "cat ") + path, image]
        env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH") if k in os.environ}
        env.update(HOME=str(self.temp), TMPDIR=str(self.temp), LC_ALL="C")
        result = subprocess.run(
            cmd,
            pass_fds=(fd,),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.PIPE,
            timeout=100,
            check=False,
            env=env,
        )
        errors = result.stderr.splitlines()
        if self.kind == "ext4" and errors and errors[0].startswith(b"debugfs "):
            errors.pop(0)
        need(
            result.returncode == 0 and not errors and 0 < output.tell() <= limit,
            "Ошибка чтения VINTF через " + self.kind,
        )
        output.seek(0)

    def read(self, path, directory=False):
        with tempfile.TemporaryFile(dir=self.temp) as out:
            self.copy(path, out, LIMIT_XML, directory)
            return out.read()

    def ls(self, path):
        return listing(self.read(path, True), self.kind == "erofs")


def varint(raw, offset):
    number = 0
    for bit in range(0, 70, 7):
        need(offset < len(raw), "Усечённый APEX manifest")
        byte = raw[offset]
        offset += 1
        number |= (byte & 127) << bit
        if byte < 128:
            need(number < UMAX, "Переполнение числа APEX")
            return number, offset
    raise InventoryError("Неверное число в APEX manifest")


def module_id(data):
    """Only decode name and versionCode. Ignore the rest of the protobuf by wire type."""
    offset = 0
    ident = {}
    while offset < len(data):
        tag, offset = varint(data, offset)
        number, wire = divmod(tag, 8)
        need(0 < number < 1 << 29 and wire in (0, 1, 2, 5), "Неизвестная запись APEX manifest")
        if wire == 0:
            value, offset = varint(data, offset)
        else:
            if wire == 2:
                size, offset = varint(data, offset)
            else:
                size = 8 if wire == 1 else 4
            need(offset + size <= len(data), "Усечённое поле APEX manifest")
            value = data[offset : offset + size]
            offset += size
        if number in (1, 2):
            need(number not in ident and wire == (2 if number == 1 else 0), "Повтор поля APEX")
            ident[number] = value
    name = ident.get(1, b"").decode("ascii")
    need(SEGMENT.fullmatch(name) and 2 in ident, "Нет имени или версии APEX")
    return name, ident[2]


def member(z, key, stream, limit):
    rows = [item for item in z.infolist() if item.filename == key]
    need(
        len(rows) == 1 and not rows[0].flag_bits & 1 and 0 < rows[0].file_size <= limit,
        "Проверьте состав ZIP и размер APEX",
    )
    with z.open(rows[0]) as src:
        shutil.copyfileobj(src, stream, length=1024 * 1024)
    need(stream.tell() == rows[0].file_size, "Неполный APEX")
    stream.seek(0)


def unpack(blob, payload, compressed, temp):
    with zipfile.ZipFile(blob) as z:
        info = io.BytesIO()
        member(z, "apex_manifest.pb", info, 1 << 20)
        module = module_id(info.read())
        if compressed:
            with tempfile.TemporaryFile(dir=temp) as nested:
                member(z, "original_apex", nested, LIMIT_APEX)
                need(unpack(nested, payload, False, temp) == module, "APEX и CAPEX расходятся")
        else:
            member(z, "apex_payload.img", payload, LIMIT_APEX)
        return module


def text(node, tag):
    return node.findtext(tag, "").strip()


def level(node, attr):
    value = node.get(attr)
    need(value is None or re.fullmatch(r"[0-9]{1,6}", value), "Неизвестный уровень VINTF")
    return int(value) if value else None


def hal_hit(hal):
    """Count one HAL record, even when two syntaxes mention the same instance."""
    fmt = hal.get("format", "hidl")
    need(fmt in ("aidl", "hidl"), "Неизвестный формат OEM Lock")
    versions = sorted({(x.text or "").strip() for x in hal.findall("version")})
    need(
        all(re.fullmatch(r"[0-9]{1,5}(?:[.-][0-9]{1,5}){0,3}", v) for v in versions),
        "Версия HAL вне ожидаемого формата",
    )
    legacy = any(
        text(item, "name") == "IOemLock"
        and any((x.text or "").strip() == "default" for x in item.findall("instance"))
        for item in hal.findall("interface")
    )
    exact = (
        r"(?:android\.hardware\.oemlock\.)?IOemLock/default"
        if fmt == "aidl"
        else r"(?:android\.hardware\.oemlock)?@[0-9]+\.[0-9]+::IOemLock/default"
    )
    fqname = any(re.fullmatch(exact, (n.text or "").strip()) for n in hal.findall("fqname"))
    return {
        "format": fmt,
        "versions": versions,
        "literal_default": legacy or fqname,
        "override": hal.get("override") == "true",
        "regex_instance": any(n.findall("regex-instance") for n in hal.findall("interface")),
    }


def xml_info(data):
    need(
        0 < len(data) <= LIMIT_XML
        and b"\0" not in data
        and not re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.IGNORECASE),
        "Неподдерживаемый XML VINTF",
    )
    data.decode("utf-8-sig")
    root = ET.fromstring(data)
    need(
        root.tag in ("manifest", "compatibility-matrix") and root.get("type") in ("device", "framework"),
        "Неизвестный XML VINTF",
    )
    need(root.find(".//{http://www.w3.org/2001/XInclude}include") is None, "XInclude в VINTF")
    hits = [hal_hit(h) for h in root.findall("hal") if text(h, "name") == PACKAGE]
    return {
        "kind": root.tag,
        "type": root.get("type"),
        "level": level(root, "level"),
        "target_level": level(root, "target-level"),
        "sha256": digest(data),
        "hits": hits,
    }


class Factory:
    def __init__(self):
        self.xml = {}
        self.links = {}
        self.apex = {}

    def visit(self, fs, path, key, depth=0):
        need(depth <= 3, "Слишком глубокий каталог VINTF")
        for name, kind in sorted(fs.ls(path).items()):
            need(SEGMENT.fullmatch(name), "Некорректное имя VINTF")
            full, relative = path + "/" + name, key + "/" + name
            if kind == "dir":
                self.visit(fs, full, relative, depth + 1)
                continue
            need(
                name.endswith(".xml")
                and kind in ("file", "link")
                and relative not in self.xml
                and relative not in self.links,
                "Недопустимый вход VINTF",
            )
            raw = fs.read(full)
            if kind == "link":
                need(
                    fs.kind == "erofs" and LINKS.get(relative) == raw.decode("ascii"),
                    "Непредусмотренная ссылка VINTF",
                )
                self.links[relative] = LINKS[relative]
            else:
                self.xml[relative] = xml_info(raw)

    def partition(self, fs, part):
        prefix = "/system" if part == "system" else ""
        names = fs.ls(prefix or "/")
        need(
            "manifest.xml" not in names and "compatibility_matrix.xml" not in names,
            "Обнаружена прежняя структура VINTF",
        )
        self.vintf(fs, prefix, part, names)
        if "apex" not in names:
            return
        need(names["apex"] == "dir", "Каталог APEX недоступен")
        for name, kind in sorted(fs.ls(prefix + "/apex").items()):
            need(kind == "file" and name.endswith((".apex", ".capex")), "Нестандартный APEX")
            compressed = name.endswith(".capex")
            with (
                tempfile.TemporaryFile(dir=fs.temp) as raw,
                tempfile.TemporaryFile(dir=fs.temp) as payload,
            ):
                fs.copy(prefix + "/apex/" + name, raw, LIMIT_APEX)
                hashed = checksum(raw)
                module, version = unpack(raw, payload, compressed, fs.temp)
                need(module not in self.apex, "Повтор модуля APEX")
                nested = Filesystem(payload, fs.tools, fs.temp)
                self.vintf(nested, "", "apex/" + module, nested.ls("/"))
                self.apex[module] = {
                    "part": part,
                    "version": version,
                    "sha256": hashed,
                    "compressed": compressed,
                    "filesystem": nested.kind,
                }

    def vintf(self, fs, prefix, key, names):
        if "etc" not in names:
            return
        need(names["etc"] == "dir", "Неподдерживаемый etc")
        entries = fs.ls(prefix + "/etc")
        if key == "odm":
            need(
                not any(re.fullmatch(r"manifest(?:_[a-zA-Z0-9]+)?\.xml", n) for n in entries),
                "Старая схема манифеста ODM",
            )
        if "vintf" in entries:
            need(entries["vintf"] == "dir", "Неподдерживаемый каталог VINTF")
            self.visit(fs, prefix + "/etc/vintf", key + "/etc/vintf")


def counts(table):
    kinds = collections.Counter(v["kind"] for v in table.values())
    return {"manifest": kinds["manifest"], "matrix": kinds["compatibility-matrix"]}


def digest_xml(table):
    return index_digest({name: row["sha256"] for name, row in table.items()})


def mentions(records, kind):
    hits = []
    for key, row in sorted(records.items()):
        if row["kind"] == kind:
            for hit in row["hits"]:
                hits.append(
                    {
                        "xml": key,
                        "sha256": row["sha256"],
                        "type": row["type"],
                        "level": row["level"],
                        **hit,
                    }
                )
    return {
        "package_xml": len({v["xml"] for v in hits}),
        "hal_records": len(hits),
        "literal_default_records": {
            fmt: sum(v["format"] == fmt and v["literal_default"] for v in hits) for fmt in ("aidl", "hidl")
        },
        "evidence": hits,
    }


def selection(xml, sku, radio):
    """Inventory a declared file set only. No activation or HAL merge is simulated."""
    need(sku in SKUS and radio in RADIOS, "Неизвестный профиль")
    selected = {}
    for key, row in xml.items():
        relative = key.split("/etc/vintf/", 1)[1]
        if (
            key.startswith("vendor/")
            and relative.startswith("manifest_")
            and relative != "manifest_" + sku + ".xml"
        ):
            continue
        if (
            key.startswith("odm/")
            and relative.startswith("telephony_manifest_")
            and relative != "telephony_manifest_" + radio + ".xml"
        ):
            continue
        if relative.count("/") > 1:
            continue
        selected[key] = row
    return {
        **counts(selected),
        "xml_index_sha256": digest_xml(selected),
        "default_in_manifest": mentions(selected, "manifest")["literal_default_records"],
    }


def summary(build, factory):
    xml, apex = factory.xml, factory.apex
    need(factory.links == LINKS, "Несовпадение набора ссылок ODM")
    catalog = {
        name.split("/etc/vintf/")[1]
        for name in xml
        if name.startswith("vendor/etc/vintf/manifest") and name.count("/") == 3
    }
    need(catalog == {f"manifest_{sku}.xml" for sku in SKUS}, "Изменился набор SKU")
    odm_bases = {name for name in xml if re.fullmatch(r"odm/etc/vintf/manifest(?:_[^/]+)?\.xml", name)}
    need(
        not odm_bases and all(f"odm/etc/vintf/telephony_manifest_{s}.xml" in xml for s in RADIOS),
        "Изменились манифесты ODM",
    )
    sku_rows = {}
    for sku in SKUS:
        main = xml[f"vendor/etc/vintf/manifest_{sku}.xml"]
        need(main["kind"] == "manifest" and main["type"] == "device", "Неизвестный основной манифест")
        sku_rows[sku] = {
            "target_level": main["target_level"],
            "main_sha256": main["sha256"],
            "profiles": {radio: selection(xml, sku, radio) for radio in RADIOS},
        }
    partitions = {}
    for part in PARTS:
        files = {k: v for k, v in xml.items() if k.startswith(part + "/")}
        apices = {k: v for k, v in apex.items() if v["part"] == part}
        nested = {k: v for k, v in xml.items() if k.startswith("apex/") and k.split("/")[1] in apices}
        size, hashed = PINS[build][part]
        partitions[part] = {
            "image_bytes": size,
            "image_sha256": hashed,
            "vintf": counts(files),
            "apex_modules": len(apices),
            "apex_vintf": counts(nested),
        }
    manifests = {k: v for k, v in xml.items() if k.startswith("apex/")}
    return {
        "schema": "ple110.oemlock.vintf.v1",
        "build": build,
        "partitions": partitions,
        "xml": {
            "total": len(xml),
            **counts(xml),
            "xml_index_sha256": digest_xml(xml),
            "nested_below_fragments": sum(k.split("/etc/vintf/")[1].count("/") > 1 for k in xml),
        },
        "apex": {
            "modules": len(apex),
            "capex": sum(v["compressed"] for v in apex.values()),
            "payload_filesystems": dict(collections.Counter(v["filesystem"] for v in apex.values())),
            "modules_with_vintf": len({k.split("/")[1] for k in manifests}),
            "vintf": counts(manifests),
            "module_index_sha256": module_index(apex),
        },
        "vendor_skus": sku_rows,
        "odm_manifest_23": False,
        "links": factory.links,
        "package": PACKAGE,
        "interface": "IOemLock/default",
        "manifest": mentions(xml, "manifest"),
        "matrix": mentions(xml, "compatibility-matrix"),
        "scope": {
            "factory_only": True,
            "sku_or_sim_observed": False,
            "live_proc_link_read": False,
            "apex_activation_checked": False,
            "compatibility_checked": False,
            "binder_or_service_checked": False,
            "oem_permission_inferred": False,
            "bootloader_state_inferred": False,
            "c30p01_verified": False,
        },
    }


def module_index(apex):
    return index_digest({name: data["sha256"] for name, data in apex.items()})


def check_index(factory, expected):
    """Prevent incomplete reader output from looking like a valid negative result."""
    observed = (digest_xml(factory.xml), module_index(factory.apex))
    need(observed == expected, "Не совпала полная выборка XML или APEX. Проверьте версии утилит")


def scan(build, stock):
    """Return a bounded summary from five matching local partition images."""
    need(build in PINS, "Неизвестная версия")
    stock = Path(stock).resolve()
    with contextlib.ExitStack() as stack:
        # Keep the verified descriptors open. Never execute code from a partition.
        files = {part: regular(stock / (part + ".img"), *PINS[build][part], stack) for part in PARTS}
        stamps = {part: signature(stream) for part, stream in files.items()}
        tools = {name: shutil.which(name) for name in ("dump.erofs", "debugfs")}
        need(all(tools.values()), "Нужны dump.erofs и debugfs")
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ple110-vintf-"))).resolve()
        factory = Factory()
        for part, stream in files.items():
            factory.partition(Filesystem(stream, tools, temp), part)
        need(
            all(signature(stream) == stamps[part] for part, stream in files.items()),
            "Образ изменился во время проверки",
        )
        check_index(factory, INDEXES[build])
        return summary(build, factory)


def formatted(report):
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def main(argv=None):
    cli = argparse.ArgumentParser(description="Проверить только штатные XML VINTF и APEX для PLE110")
    cli.add_argument("--build", required=True, choices=tuple(PINS))
    cli.add_argument("--stock", required=True, type=Path, help="Каталог с пятью исходными разделами .img")
    args = cli.parse_args(argv)
    try:
        report = scan(args.build, args.stock)
    except InventoryError as exc:
        print("Проверка остановлена · " + str(exc), file=sys.stderr)
        return 2
    except (
        OSError,
        EOFError,
        ValueError,
        ET.ParseError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as exc:
        print("Проверка остановлена · " + type(exc).__name__, file=sys.stderr)
        return 2
    print(formatted(report), end="")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
