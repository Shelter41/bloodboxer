#!/bin/sh
# The historical Python implementation is used only as a measurement control.
set -eu
if [ "$#" != 2 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
cd "$(dirname "$0")/.."
test -x "$fc" && test -x ./bloodboxer && test -f build/vmlinux-mini && test -x ./python-baseline.py || {
    echo "Expected Firecracker, a prepared milestone fixture and the minimal kernel" >&2
    exit 1
}
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU
unset BLOODBOXER_THP BLOODBOXER_TAP
./scripts/test-snapshot.py --kernel build/vmlinux-mini --runs 30 \
    --baseline-api ./python-baseline.py > "$out/paired.json"
./scripts/benchmark-restore.py --kernel build/vmlinux-mini --firecracker "$fc" --runs 30 \
    > "$out/firecracker.json"
./scripts/test-snapshot.py --kernel build/vmlinux-mini --measure-api --disk --runs 12 \
    > "$out/disk.json"
./scripts/test-snapshot.py --kernel build/vmlinux-mini --runs 30 --settle-ms 100 \
    --baseline-api ./python-baseline.py > "$out/settled.json"
