# SPDX-License-Identifier: GPL-2.0-only
"""Compile pinned implementations separately. No kernel tree, make or Android SDK."""

from __future__ import annotations

from compiler import command


def build(roots, out):
    out.mkdir(mode=0o700)
    dtc = roots["aosp-dtc"]
    ufdt = roots["aosp-ufdt"]
    append = roots["lineage-dtc"]
    log = out / "compile.log"
    (out / "version_gen.h").write_text(
        '#define DTC_VERSION "DTC 1.7.0-k13-android16"\n', encoding="ascii"
    )
    parser = out / "dtc-parser.c"
    lexer = out / "dtc-lexer.lex.c"
    command(["bison", "-d", "-o", parser, dtc / "dtc-parser.y"], log)
    command(["flex", "-o", lexer, dtc / "dtc-lexer.l"], log)
    cc = ["cc", "-std=gnu17", "-Os"]
    for root in (dtc, append):
        lib = root / "libfdt"
        command(
            [
                *cc,
                "-fPIC",
                "-shared",
                "-I",
                lib,
                *sorted(lib.glob("*.c")),
                "-o",
                out / (root.name + ".so"),
            ],
            log,
        )

    def binary(root, name, *args):
        command(
            [
                *cc,
                "-DNO_YAML",
                "-I",
                out,
                "-I",
                root,
                "-I",
                root / "libfdt",
                *args,
                "-L",
                out,
                "-l:" + root.name + ".so",
                "-Wl,-rpath,$ORIGIN",
                "-o",
                out / name,
            ],
            log,
        )

    files = "checks data dtc flattree fstree livetree srcpos treesource util"
    binary(dtc, "dtc", parser, lexer, *(dtc / (n + ".c") for n in files.split()))
    binary(dtc, "fdtput", dtc / "fdtput.c", dtc / "util.c")
    binary(dtc, "fdtoverlay", dtc / "fdtoverlay.c", dtc / "util.c")
    binary(append, "append", append / "fdtoverlay.c", append / "util.c")
    binary(append, "combine", append / "fdtoverlaymerge.c", append / "util.c")
    binary(
        dtc,
        "ufdt",
        "-I",
        ufdt / "include",
        "-I",
        ufdt / "sysdeps/include",
        *sorted(ufdt.glob("*.c")),
        ufdt / "sysdeps/libufdt_sysdeps_posix.c",
        ufdt / "tests/src/ufdt_overlay_test_app.c",
        ufdt / "tests/src/util.c",
    )
    command([out / "dtc", "--version"], log)
