#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify Gitiles archive contents using Git's published tree ID.

Gitiles assigns variable mtimes to tar members. Compare Git paths, executable
bits, symlink destinations and file contents, not timestamps in the tarball.
"""

import hashlib
import os
import stat
import sys


def object_id(kind, data):
    header = kind + b" %d\0" % len(data)
    return hashlib.sha1(header + data).digest()


def tree(path):
    entries = []
    with os.scandir(path) as items:
        for item in items:
            name, key = item.name, item.name
            info = item.stat(follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                mode = b"120000"
                oid = object_id(b"blob", os.readlink(item.path))
            elif stat.S_ISDIR(info.st_mode):
                mode = b"40000"
                key += b"/"
                oid = tree(item.path)
            elif stat.S_ISREG(info.st_mode):
                mode = b"100755" if info.st_mode & 0o111 else b"100644"
                digest = hashlib.sha1(b"blob %d\0" % info.st_size)
                with open(item.path, "rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        digest.update(chunk)
                oid = digest.digest()
            else:
                raise ValueError(f"Unexpected special file {item.path!r}")
            entries.append((key, mode + b" " + name + b"\0" + oid))
    return object_id(b"tree", b"".join(row for _, row in sorted(entries)))


if __name__ == "__main__":
    actual = tree(os.fsencode(sys.argv[1])).hex()
    if actual != sys.argv[2]:
        raise SystemExit(f"Unexpected Git tree {actual}")
    print(f"Verified Git tree {actual}")
