#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Only called inside bubblewrap by build.sh.
set -euo pipefail
umask 077
[[ $PWD == /work && -d /recipe && -d /upstream && -d /tools ]] || exit 1
source /recipe/pins.sh
stage=$1
profile=$2
jobs=$3
version=-android15-8-gc4127a25dcf3-k13ple110
if [[ $profile == custom ]]; then version+=-plus; fi
release="6.6.118$version-4k"

# Verify every source before executing Kbuild.
python3 -B /recipe/tree.py tree "$PORT_TREE"
python3 -B /recipe/tree.py "/tools/$CLANG_DIR" "$CLANG_TREE"
python3 -B /recipe/tree.py /tools/arm64 "$SYSROOT_TREE"
[[ $(readlink /tools/ack/lib64) == "../$CLANG_DIR/lib" ]]
echo "$PAHOLE_SHA256  /tools/ack/pahole" | sha256sum --check
echo "$PORT_SHA  /recipe/port.json" | sha256sum --check
python3 -B /recipe/port.py /upstream/oppo /upstream/realme /upstream/ack tree --check > tmp/port.json
cmp /recipe/port.json tmp/port.json
echo "$ACK_PROTECTED  tree/android/abi_gki_protected_exports_aarch64" | sha256sum --check
export PATH="/tools/$CLANG_DIR/bin:$PATH"
export ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=k13 KBUILD_BUILD_HOST=ple110-lab KBUILD_BUILD_VERSION=1
export KCFLAGS=-D__ANDROID_COMMON_KERNEL__
if [[ -f /usr/lib/openssl-3/pkgconfig/libcrypto.pc ]]; then
    export PKG_CONFIG_PATH=/usr/lib/openssl-3/pkgconfig
fi
SOURCE_DATE_EPOCH=$(git -C /upstream/ack show --no-patch --format='%ct' "$ACK_REV")
KBUILD_BUILD_TIMESTAMP=$(date -u -d "@$SOURCE_DATE_EPOCH" '+%a %b %d %T UTC %Y')
export SOURCE_DATE_EPOCH KBUILD_BUILD_TIMESTAMP
toolroot=/tools/arm64/usr
km() {
    make -C /work/tree O=/work/out -j"$jobs" LOCALVERSION="" PAHOLE=/tools/ack/pahole \
        USERCFLAGS="--sysroot=$toolroot/aarch64-linux-gnu --gcc-toolchain=$toolroot" \
        USERLDFLAGS="-fuse-ld=lld" "$@"
}

if [[ $stage != check ]]; then
    python3 -B /recipe/ack_symbols.py tree out/abi_symbollist.raw "$ACK_KMI"
    printf '%s\n' "$version" > out/localversion-ple110
    km gki_defconfig
    tree/scripts/config --file out/.config -e TRIM_UNUSED_KSYMS --set-str UNUSED_KSYMS_WHITELIST abi_symbollist.raw
    km olddefconfig
    echo "$C58_CONFIG  out/.config" | sha256sum --check
    if [[ $profile == custom ]]; then
        tree/scripts/config --file out/.config -e CRYPTO_LZ4HC -e TCP_CONG_WESTWOOD \
            -e JOYSTICK_XPAD_FF -e NTFS3_FS
        km olddefconfig
    fi
fi
echo "$ACK_KMI  out/abi_symbollist.raw" | sha256sum --check
config=$C58_CONFIG
if [[ $profile == custom ]]; then config=$CUSTOM_CONFIG; fi
echo "$config  out/.config" | sha256sum --check
if [[ $stage == config ]]; then
    echo "PLE110 $profile configuration verified: $config"
    exit 0
fi
if [[ $stage == build ]]; then
    km Image modules
    km INSTALL_MOD_PATH=/work/stage INSTALL_MOD_STRIP=1 modules_install
fi
grep -qxF "$release" out/include/config/kernel.release
tree/scripts/extract-ikconfig out/arch/arm64/boot/Image > tmp/config
echo "$config  tmp/config" | sha256sum --check
cmp tmp/config out/.config
cmp tree/android/abi_gki_protected_exports_aarch64 out/include/config/abi_gki_protected_exports
echo "$ORDER_SHA  out/modules.order" | sha256sum --check
sort -k2,2 out/Module.symvers > tmp/exports
echo "$EXPORTS_SHA  tmp/exports" | sha256sum --check
python3 -B /recipe/verify.py out stage "$release"
sha256sum out/arch/arm64/boot/Image
