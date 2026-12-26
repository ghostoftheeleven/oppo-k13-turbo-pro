# SPDX-License-Identifier: GPL-2.0-only
"""Build one PLE110 DTBO from independent OPPO/Qualcomm overlay fragments.

These inputs use only external fragment targets. This is intentionally not
a general overlay merger. Reject cross-overlay dependencies and local targets
rather than resolve them in an unintended order. Never inspect an OEM blob
during assembly.
"""

from __future__ import annotations

import re
import struct
from collections import defaultdict

from fdt import FDT_MAGIC, Tree, cells, require, strings

LOCAL = "/__local_fixups__"
GLOBAL = "/__fixups__"
SYMS = "/__symbols__"
ROOT_HEADERS = {LOCAL, GLOBAL, SYMS}
FRAGMENT = re.compile(r"/fragment@([0-9]+)(/.*)?\Z")
# Root lists are membership tests. Preserve Qualcomm/OPPO enumeration order
# for a reproducible local result, irrespective of Python set ordering.
SELECTORS = {
    "qcom,msm-id": [694, 65536, 681, 65536, 655, 65536],
    "qcom,board-id": [8, 0],
    "qcom,pmic-id-size": [8],
    "qcom,pmic-id": [0, 0, 0, 0, 87, 0, 0, 76],
    "oplus,project-id": [24067],
    "oplus,hw-id": [40, 24, 8, 33, 16, 25, 32],
}


def u32(*vals):
    return struct.pack(f">{len(vals)}I", *vals)


def tuple_set(seq, width):
    require(len(seq) % width == 0, "bad selector width")
    return {tuple(seq[n : n + width]) for n in range(0, len(seq), width)}


def guard_selectors(tree, primary):
    got = tree.selectors()
    if primary:
        require(got.keys() == SELECTORS.keys(), "incomplete primary board selectors")
    else:
        require(got.keys() & {"oplus,project-id", "qcom,msm-id"}, "unqualified add-on")
    for key, row in got.items():
        width = {"qcom,board-id": 2, "qcom,msm-id": 2, "qcom,pmic-id": 8}.get(key, 1)
        source = tuple_set(row, width)
        required = tuple_set(SELECTORS[key], width)
        if primary:
            require(
                source == required and len(row) == len(SELECTORS[key]),
                "wrong PLE110 selector " + key,
            )
        else:
            require(required <= source, "incompatible PLE110 add-on " + key)


def _local_refs(tree):
    for node, props in tree.nodes.items():
        if node.startswith(LOCAL + "/"):
            path = node[len(LOCAL) :]
            require(path in tree.nodes, "missing local reference site " + path)
            for name, offsets in props.items():
                require(name in tree.nodes[path], "bad local reference field " + path + ":" + name)
                for pos in cells(offsets):
                    yield path, name, pos


def _foreign_refs(tree):
    for label, raw in tree.nodes.get(GLOBAL, {}).items():
        for site in strings(raw):
            path, name, position = site.rsplit(":", 2)
            require(position.isascii() and position.isdecimal(), "bad reference position")
            yield label, path, name, int(position)


def _site(tree, node, key, pos, seen):
    props = tree.nodes.get(node, {})
    require(
        key in props and pos % 4 == 0 and pos + 4 <= len(props[key]),
        "bad fixup: " + node + ":" + key,
    )
    require((node, key, pos) not in seen, "duplicate fixup: " + node + ":" + key)
    seen.add((node, key, pos))
    return struct.unpack_from(">I", props[key], pos)[0]


def validate(tree, base=None):
    """Check every reference explicitly listed by dtc and every fragment target."""
    require(not tree.reservations and tree.boot_cpu == 0, "unsupported overlay header")
    handles = tree.handles()
    labelled = set(tree.labels())
    for label, path in tree.labels().items():
        require(path in tree.nodes, "missing overlay symbol " + label)
    require(
        not labelled.intersection(tree.nodes.get(GLOBAL, {})), "local label used as an external"
    )
    roots = [p for p in tree.nodes if p != "/" and p.count("/") == 1 and p not in ROOT_HEADERS]
    require(
        roots == [f"/fragment@{i}" for i in range(len(roots))] and roots,
        "non-contiguous fragment order",
    )
    targets = set()
    seen = set()
    local = 0
    for path, key, pos in _local_refs(tree):
        require(_site(tree, path, key, pos, seen) in handles, "unknown local handle " + path)
        local += 1
    external = 0
    resolved = set()
    if base:
        resolved = {
            label
            for label, path in base.labels().items()
            if path in base.nodes and "phandle" in base.nodes[path]
        }
    for label, path, key, pos in _foreign_refs(tree):
        require(
            _site(tree, path, key, pos, seen) == 0xFFFFFFFF,
            "unexpected external placeholder " + path,
        )
        if base:
            require(label in resolved, "external label not found in base " + label)
        if key == "target" and pos == 0:
            targets.add(path)
        external += 1
    require(targets == set(roots), "missing external fragment target")
    for root in roots:
        require(
            tree.nodes[root] == {"target": u32(0xFFFFFFFF)} and root + "/__overlay__" in tree.nodes,
            "non-independent fragment " + root,
        )
    return {
        "fragments": len(roots),
        "local_sites": local,
        "external_sites": external,
        "external_labels": len(tree.nodes.get(GLOBAL, {})),
    }


def _path(path, start):
    found = FRAGMENT.fullmatch(path)
    require(found, "unexpected overlay node " + path)
    return f"/fragment@{int(found[1]) + start}" + (found[2] or "")


def _assemble_parts(parts):
    require(parts, "missing overlay inputs")
    mapped = {"/": dict(parts[0].nodes["/"])}
    for key, values in SELECTORS.items():
        mapped["/"][key] = u32(*values)
    local = {LOCAL: {}}
    labels = {}
    references = defaultdict(bytes)
    offset = first = 0
    for index, tree in enumerate(parts):
        guard_selectors(tree, index == 0)
        count = validate(tree)["fragments"]
        # Each techpack starts with its own phandle namespace. Move only
        # actual definitions and explicitly recorded local references.
        handles = tree.handles()
        require(not (labels.keys() & tree.labels().keys()), "overlapping symbol sets")
        for node, props in tree.nodes.items():
            if node == "/" or node in ROOT_HEADERS:
                continue
            if node.startswith(LOCAL + "/"):
                local[LOCAL + _path(node[len(LOCAL) :], first)] = dict(props)
                continue
            path = _path(node, first)
            require(path not in mapped, "fragment collision")
            dst = mapped[path] = dict(props)
            require("linux,phandle" not in props, "legacy phandle unsupported")
            if "phandle" in props:
                dst["phandle"] = u32(cells(props["phandle"])[0] + offset)
        for node, key, pos in _local_refs(tree):
            dst = mapped[_path(node, first)]
            old = struct.unpack_from(">I", dst[key], pos)[0]
            dst[key] = dst[key][:pos] + u32(old + offset) + dst[key][pos + 4 :]
        for label, path in tree.labels().items():
            labels[label] = _path(path, first).encode("ascii") + b"\0"
        for label, path, key, pos in _foreign_refs(tree):
            references[label] += f"{_path(path, first)}:{key}:{pos}".encode("ascii") + b"\0"
        first += count
        offset += max(handles, default=0)
    mapped[SYMS] = labels
    mapped[GLOBAL] = dict(references)
    mapped.update(local)
    return mapped


def _encode(nodes):
    """Write only our constrained FDT v17 layout with an empty reserve map."""
    table = {}
    tags = bytearray()
    names = bytearray()
    seen = set()
    children = defaultdict(list)
    for path in nodes:
        if path != "/":
            children[path.rsplit("/", 1)[0] or "/"].append(path)

    def padded(blob):
        tags.extend(blob)
        tags.extend(b"\0" * (-len(blob) % 4))

    def emit(path):
        seen.add(path)
        tags.extend(u32(1))
        padded(path.rsplit("/", 1)[1].encode("ascii") + b"\0")
        for key, val in nodes[path].items():
            if key not in table:
                table[key] = len(names)
                names.extend(key.encode("ascii") + b"\0")
            tags.extend(u32(3, len(val), table[key]))
            padded(val)
        for child in children[path]:
            emit(child)
        tags.extend(u32(2))

    emit("/")
    tags.extend(u32(9))
    require(seen == nodes.keys(), "output contains orphans")
    header = u32(
        FDT_MAGIC,
        56 + len(tags) + len(names),
        56,
        56 + len(tags),
        40,
        17,
        16,
        0,
        len(names),
        len(tags),
    )
    return header + bytes(16) + tags + names


def build(parts):
    nodes = _assemble_parts(parts)
    data = _encode(nodes)
    check = Tree(data)
    require(check.nodes == nodes, "DTBO serializer changed a property")
    validate(check)
    return data
