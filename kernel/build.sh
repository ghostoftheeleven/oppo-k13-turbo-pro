#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
case "${1:-}/${2:-}" in
    config/base|config/custom|build/base|build/custom|check/base|check/custom) ;;
    *) echo 'Usage: kernel/build.sh {config|build|check} {base|custom}' >&2; exit 2 ;;
esac
jobs=${JOBS:-3}
[[ $# == 2 && $jobs =~ ^[1-6]$ ]] || { echo 'Use two arguments and JOBS=1 to 6.' >&2; exit 2; }
source "$(dirname -- "$0")/work.sh"
[[ -d tree/kernel/sched/hmbird && -d tools/arm64 && -d src/ack/.git ]] ||
    { echo 'Run kernel/fetch.sh first.' >&2; exit 1; }
bc=$(type -P bc) || { echo 'Install bc or add it to PATH.' >&2; exit 1; }
cpus=$(python3 -B -c 'import os,sys; print(",".join(map(str,sorted(os.sched_getaffinity(0))[-int(sys.argv[1]):])))' "$jobs")
area=$out/$2
mkdir -p "$area"/{home,tmp,logs,out,stage}
mounts=()
for path in /usr /bin /sbin /lib /lib64 /etc; do
    [[ ! -d $path ]] || mounts+=(--ro-bind "$path" "$path")
done
nice -n 15 taskset -c "$cpus" bwrap --die-with-parent --unshare-all \
    "${mounts[@]}" --proc /proc --dev /dev --tmpfs /tmp \
    --bind "$area" /work --ro-bind "$out/tree" /work/tree \
    --ro-bind "$out/src" /upstream --ro-bind "$out/tools" /tools \
    --ro-bind "$bc" /host/bin/bc --ro-bind "$here" /recipe \
    --chdir /work --clearenv \
    --setenv PATH /host/bin:/usr/bin:/bin:/usr/sbin:/sbin --setenv LC_ALL C \
    --setenv TMPDIR /work/tmp --setenv HOME /work/home --setenv TZ UTC \
    --setenv GIT_NO_LAZY_FETCH 1 --setenv GIT_NO_REPLACE_OBJECTS 1 \
    --setenv PYTHONDONTWRITEBYTECODE 1 \
    /bin/bash /recipe/inside.sh "$1" "$2" "$jobs" 2>&1 | tee "$area/logs/$1.log"
