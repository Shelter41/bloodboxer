#!/bin/sh
# Run each workload in isolation. Keep Firecracker in every comparison,
# even when an older Bloodboxer binary is supplied for regression checks.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY [PREVIOUS_BLOODBOXER]"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
previous=
if [ "$#" = 3 ]; then previous=$(realpath "$3"); fi
mkdir -p "$2"
out=$(realpath "$2")
cd "$(dirname "$0")/.."
kernel=build/vmlinux-mini
test -x "$fc" && test -x ./bloodboxer && test -f "$kernel" || {
    echo "Expected a prepared fixture, Firecracker and the mini kernel" >&2
    exit 1
}
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU
unset BLOODBOXER_TAP BLOODBOXER_THP
set --
if [ -n "$previous" ]; then
    ./scripts/test-snapshot.py --kernel "$kernel" --runs 2 --disk \
        --restore-with "$previous" > "$out/disk-new.json"
    ./scripts/test-snapshot.py --kernel "$kernel" --runs 2 --disk \
        --binary "$previous" --restore-with ./bloodboxer > "$out/disk-old.json"
    set -- --previous "$previous" --time-previous
fi
./scripts/benchmark-snapshot.py --kernel "$kernel" --firecracker "$fc" \
    --runs 12 "$@" > "$out/snapshot.json"
if [ -n "$previous" ]; then set -- --baseline "$previous"; fi
./scripts/benchmark-commands.py --kernel "$kernel" --firecracker "$fc" \
    --worker --transport vsock --disk --thp --boots 4 --count 100 \
    --raw "$out/raw-commands.json" "$@" > "$out/vmlinux-mini-worker.json"
./scripts/benchmark-boot.py --bloodboxer ./bloodboxer --firecracker "$fc" \
    --kernel "$kernel" --initramfs init.cpio --cmdline tests/minimal-cmdline \
    --thp --runs 12 "$@" > "$out/boot.json"
