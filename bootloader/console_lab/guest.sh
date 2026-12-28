#!/system/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Loaded only from the disposable QEMU initramfs. Never run on a phone.
set -eu
T=/system/bin/toybox
$T grep -aq 'linux,dummy-virt' /sys/firmware/devicetree/base/compatible || exit 17
$T grep -qw 'ple110_console_lab=1' /proc/cmdline || exit 18
$T grep -qx 'K13_DISKLESS_GUEST' /console-lab-only || exit 19
exec >/dev/kmsg 2>&1
trap 'echo K13LAB_FAILURE' EXIT
$T grep -q '^qcom_dynamic_ramoops ' /proc/modules
$T grep -q ' /sys/fs/pstore pstore ro,' /proc/mounts
C=/sys/fs/pstore/console-ramoops-0
[ ! -e /sys/fs/pstore/console-ramoops ]
if [ ! -e "$C" ]; then
    echo K13LAB_ORIGIN
    exec /system/bin/reboot bootloader
fi

# Read the whole record, including data before the last 64 KiB. No writes to pstore.
[ -r "$C" ] && [ -s "$C" ] || exit 20
count() {
    $T grep -acF "$1" "$C" || [ "$?" = 1 ]
}
origin=$(count K13LAB_ORIGIN)
middle=$(count K13LAB_INTERMEDIATE)
restart=$(count 'reboot: Restarting system')
target=$(count "reboot: Restarting system with command 'bootloader'")
echo "K13LAB_PRIOR origin=$origin middle=$middle restart=$restart target=$target"
if [ "$origin" = 1 ]; then
    echo K13LAB_INTERMEDIATE
    # Identical on all routes. Only QMP decides whether another reset occurs here.
    echo K13LAB_READY
fi

# Make sure the saved record can be read repeatedly, then mark the start of
# measurement. The host rejects a reset that raced past this boundary.
prior=$($T sha256sum "$C")
[ "$prior" = "$($T sha256sum "$C")" ] || exit 21
echo K13LAB_MEASURE

# File, property and history are independent test inputs on this last boot only.
D=/data/misc/bootstat
F=/metadata/bootstat/persist.sys.boot.reason
[ ! -e "$F" ] && [ ! -e "$D/boot_reason" ] || exit 22
$T mkdir -p "$D" /metadata/bootstat
setprop persist.sys.boot.reason.history "$(printf 'reboot,fastboot,1700000300\nreboot,fastboot,1700000200\nreboot,fastboot,1700000100')"
history_values() {
    getprop persist.sys.boot.reason.history | $T sed 's/,[0-9][0-9]*$//' | $T tr '\n' '|'
}
[ "$(history_values)" = 'reboot,fastboot|reboot,fastboot|reboot,fastboot|' ] || exit 26
case "$($T cat /console-lab-case)" in
    retained_file|early_fastboot) printf %s reboot,fastboot > "$F" ;;
    retained_property) setprop persist.sys.boot.reason reboot,fastboot ;;
    updated_file)
        printf %s bootloader > "$F"
        setprop persist.sys.boot.reason reboot,fastboot ;;
    history_only) ;;
    *) exit 23 ;;
esac
early=$(getprop ro.boot.bootreason)
if [ -n "$early" ]; then setprop sys.boot.reason "$early"; fi
file=
if [ -f "$F" ]; then file=$($T cat "$F"); fi
echo "K13LAB_INPUT early=$early file=$file property=$(getprop persist.sys.boot.reason)"
show() {
    echo "K13LAB_$1 raw=$(getprop ro.boot.bootreason) system=$(getprop sys.boot.reason) last=$(getprop sys.boot.reason.last)"
}
export LD_LIBRARY_PATH=/system/lib64/bs-libs
/system/bin/bootstat --set_system_boot_reason
show SET
[ ! -e "$F" ] && [ -z "$(getprop persist.sys.boot.reason)" ] || exit 24
/system/bin/bootstat --record_boot_reason
show END
[ "$prior" = "$($T sha256sum "$C")" ] || exit 25
echo "K13LAB_HISTORY $(history_values)"
echo "K13LAB_CODES raw=$($T stat -c %Y "$D/boot_reason") system=$($T stat -c %Y "$D/system_boot_reason")"
exec /system/bin/reboot -p
