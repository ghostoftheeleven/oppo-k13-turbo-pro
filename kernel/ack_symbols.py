#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reproduce the published ACK aarch64 KMI list from its pinned BUILD.bazel."""

import hashlib
import json
from pathlib import Path
import re
import sys

def collect(root, count=9294):
    build = (root / "BUILD.bazel").read_text()
    stanza = build.split('name = "aarch64_additional_kmi_symbol_lists"', 1)[1].split("],", 1)[0]
    paths = ["android/abi_gki_aarch64", *re.findall(r'"([^"]+)"', stanza)]
    symbols = set()
    for path in paths:
        if not re.fullmatch(r"android/abi_gki_aarch64(?:_[a-z0-9_]+)?", path):
            raise ValueError(f"Unexpected KMI list {path}")
        for line in (root / path).read_text().splitlines():
            item = line.strip()
            if not item or item.startswith(("#", "[")):
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_$.]+", item):
                raise ValueError(f"Unexpected KMI entry in {path}")
            symbols.add(item)
    if len(paths) != 33 or len(symbols) != count:
        raise ValueError("Unexpected KMI lists in ACK tree")
    return paths, symbols


def main(tree, output, expected):
    paths, symbols = collect(Path(tree))
    data = ("\n".join(sorted(symbols)) + "\n").encode()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise ValueError("Unexpected ACK symbol list")
    if not Path(output).is_file() or Path(output).read_bytes() != data:
        Path(output).write_bytes(data)
    print(json.dumps({"lists": len(paths), "unique_symbols": len(symbols), "sha256": actual}))


if __name__ == "__main__":
    main(*sys.argv[1:])
