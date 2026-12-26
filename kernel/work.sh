# SPDX-License-Identifier: GPL-2.0-only
# Called by fetch.sh and build.sh. Only private generated files live in OUT.
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
source "$here/pins.sh"
out=$(realpath -m -- "${K13_OUT:-$here/../out/kernel}")
if [[ $out == / || $out == "$here" || $out == "$here/"* || $here == "$out/"* ]]; then
    echo "Choose a separate work directory using K13_OUT." >&2
    exit 2
fi
mkdir -p "$out"
if [[ ! -f $out/.ple110-output && -n $(ls -A "$out") ]]; then
    echo "Use an empty K13_OUT directory or a previous PLE110 build." >&2
    exit 2
fi
touch "$out/.ple110-output"
exec 9>"$out/build.lock"
flock -n 9 || { echo "Another build is using this output directory." >&2; exit 1; }
printf '*\n' > "$out/.gitignore"
mkdir -p "$out/tmp"
export LC_ALL=C TMPDIR="$out/tmp" GIT_TERMINAL_PROMPT=0 PYTHONDONTWRITEBYTECODE=1
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1
cd "$out"
