#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Prepare the pinned source and tool trees. No system package installation.
set -euo pipefail
case "$*" in
    '') offline=no ;;
    --offline) offline=yes; export GIT_ALLOW_PROTOCOL=file ;;
    *) echo "Usage: kernel/fetch.sh [--offline]" >&2; exit 2 ;;
esac
source "$(dirname -- "$0")/work.sh"
mkdir -p cache src tools
temp=$(mktemp -d "$TMPDIR/prepare.XXXXXXXX")
trap 'rm -rf -- "$temp"' EXIT
network() {
    [[ $offline == no ]] || { echo "Missing input in offline mode: $1" >&2; exit 1; }
}
checksum() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check
}
fetch() {
    nice -n 15 git -C "$repo" -c http.version=HTTP/1.1 -c pack.threads=2 -c index.threads=2 \
        fetch --no-tags --no-recurse-submodules --depth=1 "$@"
}
checkout() {
    local repo=src/$1 url=$2 rev=$3 tree=$4
    if [[ ! -d $repo/.git ]]; then
        network "$repo"
        git init -q "$repo"
        git -C "$repo" remote add origin "$url"
    fi
    [[ $(git -C "$repo" remote get-url origin) == "$url" ]]
    if ! git -C "$repo" cat-file -e "$rev^{tree}" 2>/dev/null; then
        network "$rev"
        if [[ $1 == ack ]]; then
            fetch origin "refs/tags/$ACK_REF"
        else
            fetch --filter=blob:none origin "$rev"
        fi
    fi
    [[ $(git -C "$repo" rev-parse "$rev^{tree}") == "$tree" ]]
    if [[ $1 == ack ]]; then return; fi
    # Do not download the other OPPO or realme kernel files.
    mapfile -t names < "$here/paths.txt"
    if [[ $1 == oppo ]]; then names+=(drivers/cpufreq/cpufreq.c include/linux/cpufreq.h); fi
    git -C "$repo" ls-tree -r "$rev" -- "${names[@]}" | awk '{print $3}' | sort -u > "$temp/ids"
    checksum "$5" "$temp/ids"
    git -C "$repo" cat-file --batch-check < "$temp/ids" > "$temp/have"
    if grep -q ' missing$' "$temp/have"; then
        network "$repo blobs"
        fetch --filter=blob:none --no-write-fetch-head --stdin origin < "$temp/ids"
    fi
    [[ $(git -C "$repo" cat-file --batch-check < "$temp/ids" | grep -c ' blob ') == "$6" ]]
}
checkout ack "$ACK_URL" "$ACK_REV" "$ACK_TREE"
checkout oppo "$OPPO_URL" "$OPPO_REV" "$OPPO_TREE" "$OPPO_FILES" 17
checkout realme "$REALME_URL" "$REALME_REV" "$REALME_TREE" "$REALME_FILES" 30
checksum "$HOST_PATCH" "$here/libbpf-host-const.patch"
checksum "$PORT_SHA" "$here/port.json"
port() {
    nice -n 15 python3 -B "$here/port.py" src/oppo src/realme src/ack "$@" > "$temp/report.json"
    cmp "$here/port.json" "$temp/report.json"
}
verify_tree() {
    nice -n 15 python3 -B "$here/tree.py" "$@"
}
if [[ ! -e tree ]]; then
    mkdir "$temp/source"
    nice -n 15 git -C src/ack archive "$ACK_REV" | nice -n 15 tar -C "$temp/source" -xf -
    patch --batch --backup --suffix=.orig --fuzz=0 -p1 -d "$temp/source" < "$here/libbpf-host-const.patch"
    port "$temp/source"
    mv "$temp/source" tree
fi
port tree --check
verify_tree tree "$PORT_TREE"

download() {
    curl --proto '=https' --fail --location --show-error --retry 2 --connect-timeout 20 "$@"
}
if [[ ! -d tools/$CLANG_DIR ]]; then
    archive=cache/$CLANG_DIR.tar.gz
    candidate=$archive
    if [[ ! -f $archive ]]; then
        network "$archive"
        base=https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86
        candidate="$temp/clang.tar.gz"
        download "$base/+archive/$CLANG_REV/$CLANG_DIR.tar.gz" -o "$candidate"
    fi
    mkdir "$temp/clang"
    if ! nice -n 15 bsdtar --no-same-owner -xzf "$candidate" -C "$temp/clang" ||
       ! verify_tree "$temp/clang" "$CLANG_TREE"; then
        if [[ $candidate == "$archive" ]]; then
            echo "Invalid cached Clang. Move $archive aside before retrying online." >&2
        else
            echo 'Downloaded Clang failed verification. Cache unchanged.' >&2
        fi
        exit 1
    fi
    [[ $candidate == "$archive" ]] || mv "$candidate" "$archive"
    mv "$temp/clang" "tools/$CLANG_DIR"
else
    verify_tree "tools/$CLANG_DIR" "$CLANG_TREE"
fi

if [[ ! -f tools/ack/pahole ]]; then
    if [[ ! -e cache/pahole ]]; then
        network pahole
        base=https://android.googlesource.com/kernel/prebuilts/build-tools
        download "$base/+/$PAHOLE_REV/linux-x86/bin/pahole?format=TEXT" | base64 -d > cache/pahole.part
        checksum "$PAHOLE_SHA256" cache/pahole.part
        mv cache/pahole.part cache/pahole
    fi
    checksum "$PAHOLE_SHA256" cache/pahole
    mkdir -p tools/ack
    install -m 700 cache/pahole tools/ack/pahole
fi
checksum "$PAHOLE_SHA256" tools/ack/pahole
[[ -L tools/ack/lib64 ]] || ln -s "../$CLANG_DIR/lib" tools/ack/lib64
[[ $(readlink tools/ack/lib64) == "../$CLANG_DIR/lib" && -f tools/ack/lib64/libc++.so ]]

if [[ ! -d tools/arm64 ]]; then
    mkdir "$temp/arm64"
    while read -r digest file; do
        parts=(usr)
        case "$file" in
            aarch64-linux-gnu-linux-api-headers-*) package=aarch64-linux-gnu-linux-api-headers ;;
            aarch64-linux-gnu-glibc-*) package=aarch64-linux-gnu-glibc ;;
            aarch64-linux-gnu-gcc-*) package=aarch64-linux-gnu-gcc; parts=(usr/lib/gcc usr/aarch64-linux-gnu/lib) ;;
            *) echo "Unexpected package $file" >&2; exit 1 ;;
        esac
        archive=cache/$file
        if [[ ! -f $archive ]]; then
            network "$archive"
            download -o "$archive.part" "https://geo.mirror.pkgbuild.com/extra/os/x86_64/$file" ||
                download -o "$archive.part" "https://archive.archlinux.org/packages/a/$package/$file"
            checksum "$digest" "$archive.part"
            mv "$archive.part" "$archive"
        fi
        checksum "$digest" "$archive"
        nice -n 15 bsdtar -xf "$archive" -C "$temp/arm64" "${parts[@]}"
    done < "$here/ack-sysroot.sha256"
    mv "$temp/arm64" tools/arm64
fi
verify_tree tools/arm64 "$SYSROOT_TREE"
echo "Ready for kernel/build.sh config base or custom."
