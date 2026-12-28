#!/bin/sh
set -eu
cd "$(dirname "$0")"
original_path=$PATH
compiler=$(command -v blood || printf '%s' "$HOME/.blood/bin/blood")
if ! test -x "$compiler"; then
    echo '需要 Blood 0.0.25：https://blood-lang.org/' >&2
    exit 1
fi
# Match distro Clang to the system linker, not an unrelated /usr/local LLVM.
if test -x /usr/bin/clang && test -z "${BLOOD_CC:-}"; then
    export PATH=/usr/bin:/bin
fi
mkdir -p ../dist
if test "${1:-}" = test; then
    "$compiler" check
    "$compiler" lint
    "$compiler" test
fi
"$compiler" build --release -o ../dist/gpuctl
ln -sfn gpuctl ../dist/gpuctl-blood

if test "${1:-}" = test; then
    export PATH="$original_path"
    python3 ../tests/agents.py
    python3 ../tests/blood.py
fi
