#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Merge the public OPlus HMBIRD delta into a pinned ACK checkout.

No binary patches or factory inputs. Read the 30 enumerated source files
and two OPPO cpufreq interfaces. Reject unexpected upstream deltas or hooks.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REV = {
    "oppo": ("cc63dd097ae85111512148b55c31d5d429cb57f5", "34f1edab4e3f8e0eaa2145d3ef09fa65fed3e36c"),
    "realme": ("f7b4b7bbea5fff74c53416b47fd7e6c2bf6ee273", "693a25c3c53fb0101857309a319c84b241dd6803"),
    "google": ("c4127a25dcf3c8923daffa62632816f6acf0e135", "f850cba53726565ac26288133debf5b3fee8b7ba"),
}
EXPECTED_CONFLICTS = {
    "kernel/Kconfig.preempt": 1, "kernel/sched/sched.h": 1, "kernel/fork.c": 1,
    "kernel/sched/core.c": 8,
}
CONFLICT = re.compile(rb"^<<<<<<< ACK\n(.*?)^\|{7} OPPO\n(.*?)^=======\n(.*?)^>>>>>>> REALME\n", re.M | re.S)
PUT_HOOKS = b"\n\ttrace_android_vh_put_task(tsk);\n\tput_dmabuf_info(tsk->dmabuf_info);\n"
PICK = b"\tfor_each_active_class(class) {\n\t\tp = class->pick_next_task(rq);\n"
PICK_HOOK = b"\t\ttrace_android_vh_chk_task(&p, rq);\n"


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def lists(repo, key):
    rev, tree = REV[key]
    require(git(repo, "rev-parse", rev+"^{tree}").decode().strip() == tree, "Changed " + key + " tree")
    result = {}
    for line in git(repo, "ls-tree", "-r", rev).decode().splitlines():
        fields, path = line.split("\t", 1)
        result[path] = fields.split()[2]
    return result


def blob(repo, digest):
    data = git(repo, "cat-file", "blob", digest)
    require(0 < len(data) < 1024 * 1024 and b"\0" not in data, "Unexpected source size or type")
    return data


def merge(name, google, oppo, realme):
    with tempfile.TemporaryDirectory() as work:
        paths = [Path(work)/n for n in ("ack", "oppo", "realme")]
        for path, data in zip(paths, (google, oppo, realme)):
            path.write_bytes(data)
        merged = subprocess.run(["git", "merge-file", "-p", "--diff3", "-L", "ACK",
                                 "-L", "OPPO", "-L", "REALME", *paths], stdout=subprocess.PIPE)

    def resolution(match):
        new, old, feature = match.groups()
        require(not old.strip(), "Unexpected removed lines in " + name)
        if name == "kernel/fork.c":
            require(new == PUT_HOOKS and b"hmbird_free(tsk);" in feature, "Changed fork hooks")
            # Notify existing consumers before the scheduler storage is released.
            return new + feature
        require(not new.strip() and feature.strip(), "Changed conflict in " + name)
        return feature

    content, resolved = CONFLICT.subn(resolution, merged.stdout)
    require(merged.returncode == resolved == EXPECTED_CONFLICTS.get(name, 0), "Conflict count " + name)
    require(b"<<<<<<<" not in content and b">>>>>>>" not in content, "Unresolved merge " + name)
    if name == "kernel/sched/core.c":
        require(content.count(PICK) == 1 and content.count(PICK_HOOK) == google.count(PICK_HOOK),
                "ACK pick hook mismatch")
        # ACK .118 added the task check after the class pick. Preserve it in
        # the additional HMBIRD class traversal as well as in the ACK path.
        content = content.replace(PICK, PICK + PICK_HOOK)
    return content


def cpufreq(oppo, google, tree, check):
    """Keep the PLE110 governor declarations visible to built-in code.

    Both OPlus trees carry these declarations. Keep the .118 implementations
    and their visibility to modules unchanged. No new EXPORT_SYMBOL.
    """
    result = {}
    for name in ("drivers/cpufreq/cpufreq.c", "include/linux/cpufreq.h"):
        ids = {}
        ids["oppo"] = git(oppo, "rev-parse", REV["oppo"][0]+":"+name).decode().strip()
        ids["ack"] = git(google, "rev-parse", REV["google"][0]+":"+name).decode().strip()
        base = blob(google, ids["ack"])
        ref = blob(oppo, ids["oppo"])
        new = base
        if name.endswith(".c"):
            for func in (b"show", b"store"):
                declaration = b"ssize_t " + func + b"_scaling_governor("
                require(ref.count(b"\n"+declaration) == base.count(b"static "+declaration) == 1,
                        "Unexpected governor declaration")
                new = new.replace(b"static "+declaration, declaration)
        else:
            mark = b"struct cpufreq_cpuinfo {"
            start = ref.index(b"ssize_t store_scaling_governor(")
            prototypes = ref[start:ref.index(mark)]
            require(prototypes.count(b";") == 2 and b"ssize_t show_scaling_governor(" in prototypes
                    and base.count(mark) == 1, "Unexpected governor header")
            new = new.replace(mark, prototypes+mark)
        path = tree/name
        require(path.resolve().is_relative_to(tree.resolve()), "Unexpected target")
        require(path.read_bytes() == (new if check else base), "Changed governor code " + name)
        if not check:
            path.write_bytes(new)
        result[name] = {**ids, "merged_sha256": sha256(new).hexdigest()}
    return result


def port(oppo, realme, google, tree, check=False):
    a, b, c = lists(oppo,"oppo"), lists(realme,"realme"), lists(google,"google")
    require(a["COPYING"] == b["COPYING"] == c["COPYING"], "Different source tree license")
    changes = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    require(len(changes) == 30 and changes == (HERE/"paths.txt").read_text().splitlines(),
            "Unexpected OPlus file list")
    files = {}
    output = {}
    for name in changes:
        dest = tree/name
        require(dest.resolve().is_relative_to(tree.resolve()), "Unexpected target")
        donor = blob(realme, b[name])
        if name in a:
            before = blob(google, c[name])
            after = merge(name, before, blob(oppo, a[name]), donor)
            if not check:
                require(dest.read_bytes() == before, "Target is not clean: " + name)
        else:
            # One extern-only declaration header has the tree license, no per-file SPDX.
            declarations = (name == "include/linux/sched/hmbird_proc_val.h" and
                            b[name] == "e59708b16ea3f6536c9f1934e83d3c20cf9b76bd")
            require(name not in c and "hmbird" in name and
                    (declarations or b"SPDX-License-Identifier: GPL-2.0" in donor[:300]),
                    "Unexpected new source or license: " + name)
            if not check:
                require(not dest.exists(), "Existing target " + name)
            after = donor
        if check:
            require(dest.read_bytes() == after, "Changed merged file " + name)
        output[dest] = after
        files[name] = {"oppo_blob": a.get(name), "realme_blob": b[name], "ack_blob": c.get(name),
                       "merged_sha256": sha256(after).hexdigest()}
    if not check:
        for path, data in output.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return {"bases": REV, "conflicts": EXPECTED_CONFLICTS, "sources": files,
            "ple110_cpufreq": cpufreq(oppo, google, tree, check)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("oppo", "realme", "google", "tree"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    print(json.dumps(port(**vars(args)), indent=2))
