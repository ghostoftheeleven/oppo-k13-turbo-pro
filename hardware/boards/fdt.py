# SPDX-License-Identifier: GPL-2.0-only
"""Small, bounded read-only FDT v17 and Android DT table v0 reader.

This module never generates properties from a reference image. Comparisons
include raw bytes; phandle relocation is an explicit, additional operation.
"""

from __future__ import annotations

import struct
from pathlib import Path

FDT_MAGIC = 0xD00DFEED
DTBO_MAGIC = 0xD7B7AB1E
MAX_FDT = 16 << 20
MAX_TABLE = 64 << 20


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cells(raw):
    require(len(raw) % 4 == 0, "unaligned cell vector")
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


def strings(raw):
    require(raw and raw[-1] == 0, "unterminated string list")
    return raw[:-1].decode("ascii").split("\0")


def read_limited(file, maximum):
    f = Path(file)
    require(f.is_file() and 0 < f.stat().st_size <= maximum, f"bad file size: {file}")
    data = f.read_bytes()
    require(len(data) <= maximum, f"too large: {file}")
    return data


def entries(image):
    require(32 <= len(image) <= MAX_TABLE, "invalid DTBO table length")
    magic, size, header, width, count, offset, page, version = struct.unpack_from(">8I", image)
    require(
        magic == DTBO_MAGIC and header == 32 and width == 32 and version == 0,
        "expected Android DTBO table v0",
    )
    require(
        1 <= count <= 128 and header <= offset and offset + count * width <= size <= len(image),
        "bad DTBO geometry",
    )
    meta = []
    prev = offset + count * width
    for i in range(count):
        length, start, *selector = struct.unpack_from(">8I", image, offset + i * width)
        require(
            prev <= start and 40 <= length <= MAX_FDT and start + length <= size,
            "bad DTBO entry bounds",
        )
        raw = image[start : start + length]
        require(
            struct.unpack_from(">II", raw) == (FDT_MAGIC, length), "bad FDT length in DTBO table"
        )
        meta.append((selector, raw))
        prev = start + length
    return page, meta


class Tree:
    """Keep property bytes and node order for direct comparison."""

    @classmethod
    def read(cls, path):
        return cls(read_limited(path, MAX_FDT))

    def __init__(self, data):
        require(40 <= len(data) <= MAX_FDT, "bad FDT length")
        magic, size, dt, st, rv, v, last, self.boot_cpu, ns, nd = struct.unpack_from(">10I", data)
        require(
            magic == FDT_MAGIC and size == len(data) and (v, last) == (17, 16), "expected FDT v17"
        )
        require(
            40 <= rv
            and rv % 8 == 0
            and rv + 16 <= dt
            and dt % 4 == 0
            and dt + nd <= st
            and st + ns <= size,
            "bad FDT geometry",
        )
        self.reservations = []
        while True:
            require(rv + 16 <= dt, "bad reservation list")
            reg = struct.unpack_from(">QQ", data, rv)
            rv += 16
            if reg == (0, 0):
                break
            self.reservations.append(reg)

        self.nodes = {}
        stack = []
        limit = dt + nd
        while dt + 4 <= limit:
            (token,) = struct.unpack_from(">I", data, dt)
            dt += 4
            if token == 1:
                stop = data.find(b"\0", dt, limit)
                require(dt <= stop < dt + 512, "bad node name")
                name = data[dt:stop].decode("ascii")
                require(
                    len(stack) < 128 and "/" not in name and bool(stack) == bool(name),
                    "bad node nesting",
                )
                node = stack[-1].rstrip("/") + "/" + name if stack else "/"
                require(node not in self.nodes, "duplicate node " + node)
                stack.append(node)
                self.nodes[node] = {}
                dt = (stop + 4) & ~3
            elif token == 2:
                require(stack, "unexpected end of node")
                stack.pop()
            elif token == 3:
                require(stack and dt + 8 <= limit, "truncated property")
                n, offset = struct.unpack_from(">II", data, dt)
                dt += 8
                require(dt + n <= limit and offset < ns, "bad property bounds")
                stop = data.find(b"\0", st + offset, st + ns)
                require(st + offset < stop < st + offset + 512, "bad property name")
                name = data[st + offset : stop].decode("ascii")
                props = self.nodes[stack[-1]]
                require(name not in props, "duplicate property " + stack[-1] + ":" + name)
                props[name] = data[dt : dt + n]
                dt = (dt + n + 3) & ~3
            elif token == 4:
                continue
            elif token == 9:
                require(not stack and self.nodes and dt == limit, "bad FDT end")
                break
            else:
                raise ValueError(f"unknown FDT token {token}")
        else:
            raise ValueError("missing FDT end")

    def nums(self, path, name):
        return cells(self.nodes[path][name])

    def text(self, path, name):
        return strings(self.nodes[path][name])

    def labels(self):
        return {k: strings(v)[0] for k, v in self.nodes.get("/__symbols__", {}).items()}

    def handles(self):
        out = {}
        for node, props in self.nodes.items():
            if "phandle" not in props or node.startswith("/__"):
                continue
            (value,) = cells(props["phandle"])
            require(
                0 < value < 0xFFFFFFFF and value not in out, f"invalid phandle {value} at {node}"
            )
            out[value] = node
        return out

    def selectors(self):
        root = self.nodes["/"]
        return {
            k: cells(root[k])
            for k in (
                "qcom,msm-id",
                "qcom,board-id",
                "qcom,pmic-id-size",
                "qcom,pmic-id",
                "oplus,project-id",
                "oplus,hw-id",
            )
            if k in root
        }

    def stats(self):
        return {
            "nodes": len(self.nodes),
            "fields": sum(map(len, self.nodes.values())),
            "labels": len(self.labels()),
            "handles": len(self.handles()),
        }
