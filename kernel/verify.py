#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read local ARM64 build outputs and verify every module with this Image's own certificate."""

from pathlib import Path
import ssl
import struct
import subprocess
import sys
import tempfile

TRAILER = b"~Module signature appended~\n"


def require(value, message):
    if not value:
        raise ValueError(message)


def split_cms(data):
    pos = len(data) - len(TRAILER) - 12
    require(pos > 0 and data.endswith(TRAILER), "Missing module signature")
    tag, size = struct.unpack_from(">8sI", data, pos)
    require(tag == b"\0\0\x02\0\0\0\0\0" and 0 < size < pos, "Invalid module signature descriptor")
    return data[:pos-size], data[pos-size:pos]


def kmi(out):
    allowed = (out / "abi_symbollist.raw").read_bytes().splitlines()
    exports = {}
    for row in (out / "Module.symvers").read_bytes().splitlines():
        _, symbol, source, _, _ = row.split(b"\t")
        require(symbol not in exports, "Duplicate export")
        exports[symbol] = source
    require(len(set(allowed)) == 9294 and set(allowed) <= exports.keys(), "Missing KMI symbol")
    require(len(exports) == 9450 and list(exports.values()).count(b"vmlinux") == 9098,
            "Unexpected export counts")


def verify(out, stage, release):
    kmi(out)
    image = (out / "arch/arm64/boot/Image").read_bytes()
    require(image[56:60] == b"ARMd" and b"Linux version " + release.encode() + b" " in image,
            "Unexpected ARM64 kernel or Linux release")
    cert = (out / "certs/signing_key.x509").read_bytes()
    require(len(cert) > 256 and image.count(cert) == 1, "Signing certificate missing from Image")
    release_dir = stage / "lib/modules" / release / "kernel"
    expected = {Path(name).with_suffix(".ko") for name in (out / "modules.order").read_text().splitlines()}
    actual = {f.relative_to(release_dir) for f in release_dir.rglob("*.ko") if f.is_file() and not f.is_symlink()}
    require(len(actual) == 96 and actual == expected, "Unexpected installed module names")
    magic = b"vermagic=" + release.encode() + b" SMP preempt mod_unload modversions aarch64\0"
    with tempfile.TemporaryDirectory() as tmp:
        pem, body = Path(tmp) / "issuer.pem", Path(tmp) / "module"
        pem.write_text(ssl.DER_cert_to_PEM_cert(cert))
        for name in sorted(actual):
            data, signature = split_cms((release_dir / name).read_bytes())
            require(data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\xb7\0" and magic in data,
                    f"Unexpected architecture or module release for {name}")
            body.write_bytes(data)
            proc = subprocess.run(
                ["openssl", "cms", "-verify", "-inform", "DER", "-binary", "-content", body,
                 "-nointern", "-CAfile", pem, "-certfile", pem, "-no-CApath", "-no-CAstore"],
                input=signature, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
            require(proc.returncode == 0, f"Failed CMS verification for {name}: {proc.stderr.decode()}")
    print(f"Verified {release}, 96 signed modules, 9294 listed symbols and 9450 exports")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
