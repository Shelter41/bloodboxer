#!/bin/sh
# Extra coverage for non-power-of-two CPU counts and the version 1 boundary.
set -eu
out=
if [ "${1:-}" = --record ] && [ "$#" -ge 3 ]; then
    mkdir -p "$2"
    out=$(realpath "$2")
    shift 2
fi
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || [ "$1" = --help ]; then
    echo "Usage: $0 [--record DIRECTORY] FIRECRACKER [PREVIOUS_BLOODBOXER]"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
previous=
if [ "$#" = 2 ]; then previous=$(realpath "$2"); fi
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE BLOODBOXER_VCPUS
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
set -- --runs 1
if [ -n "$out" ]; then
    set -- --runs 3
    if [ -n "$previous" ]; then set -- "$@" --baseline "$previous"; fi
fi
for count in 1 2 3 4 5 6 7 8; do
    ./scripts/benchmark-smp.py --firecracker "$fc" --vcpus "$count" "$@" > "$tmp/load.json"
    if [ -n "$out" ]; then cp "$tmp/load.json" "$out/load-$count.json"; fi
    echo "Verified progress before and after restore with $count vCPUs"
done
BLOODBOXER_VCPUS=8 timeout 15 ./bloodboxer linux vmlinux init.cpio "$(cat tests/smp-cmdline)" > "$tmp/boot"
grep 'smpboot: Max logical packages: 1$\|smpboot: Max logical packages: 1[^0-9]' "$tmp/boot"
grep 'smpboot: Total of 8 processors activated' "$tmp/boot"
grep 'Bloodboxer: init reached userspace' "$tmp/boot"
grep 'Restarting system' "$tmp/boot"
if BLOODBOXER_VCPUS=2 timeout 10 ./bloodboxer linux vmlinux init.cpio "$(cat tests/cmdline)" > "$tmp/invalid" 2>&1; then
    echo "Unexpected ACPI-disabled boot" >&2
    exit 1
fi
grep -q 'could not prepare Linux boot memory' "$tmp/invalid"
if [ -n "$previous" ]; then
    ./scripts/test-snapshot.py --binary "$previous" --restore-with ./bloodboxer --runs 1 > "$tmp/old.json"
    ./scripts/test-snapshot.py --restore-with "$previous" --runs 1 > "$tmp/new.json"
    echo "Single-vCPU snapshots restored in both directions"
fi
