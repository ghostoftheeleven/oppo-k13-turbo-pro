"""Check the lab recovery header and selected ramdisk entries without extracting paths."""

import argparse
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import inventory


def check(image, lz4):
    size = image.stat().st_size
    inventory.need(size == 104857600, "Unexpected recovery partition size")
    with image.open("rb") as stream:
        header = inventory.boot_header(stream, "recovery", size)
        stream.seek(inventory.PAGE)
        packed = inventory.exact(stream, header["ramdisk_size"])
    archive = subprocess.run([lz4, "-dc"], input=packed, capture_output=True, check=True).stdout

    def cpio(*args):
        return subprocess.run(
            ["cpio", "--quiet", *args], input=archive, stdout=subprocess.PIPE, check=True
        ).stdout

    names = cpio("-t").decode().splitlines()
    fstab = "system/etc/recovery.fstab"
    binary = "system/bin/recovery"
    for name in ("init", binary, "system/bin/linker64", "twres/languages/ru.xml", fstab):
        inventory.need(names.count(name) == 1, f"Expected one {name}")
    inventory.need(not any(name.endswith(".ko") for name in names), "Unexpected kernel module")
    expected = HERE / "device/oppo/OP5E03L1/recovery.fstab"
    inventory.need(cpio("-i", "--to-stdout", fstab) == expected.read_bytes(), "Unexpected fstab")
    elf = cpio("-i", "--to-stdout", binary)
    inventory.need(elf.startswith(b"\x7fELF\x02\x01") and struct.unpack_from("<H", elf, 18)[0] == 183,
                   "Expected AArch64 recovery")
    print(f"OK: v4, no kernel, LZ4 legacy, {len(names)} entries, AArch64, ru, fstab")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("lz4", type=Path)
    args = parser.parse_args()
    check(args.image, args.lz4)
