#!/bin/sh
# Run sequentially in a prepared KVM fixture. Keep each workload's
# timings and per-binary hashes so regressions are visible independently.
set -eu
if [ "$#" != 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 PREVIOUS_BLOODBOXER FIRECRACKER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
previous=$(realpath "$1")
fc=$(realpath "$2")
mkdir -p "$3"
out=$(realpath "$3")
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_MEMORY_POOL BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE BLOODBOXER_VCPUS
set -- --baseline "$previous" --firecracker "$fc"
./scripts/benchmark-boot.py "$@" --bloodboxer ./bloodboxer --kernel vmlinux --initramfs exit.cpio \
    --cmdline tests/minimal-cmdline --runs 9 --pio > "$out/exits.json"
for n in 1 2 8; do
    ./scripts/benchmark-smp.py "$@" --vcpus "$n" --runs 9 > "$out/load-$n.json"
    ./scripts/benchmark-commands.py "$@" --vcpus "$n" --kernel build/vmlinux-mini --transport vsock \
        --thp --worker --boots 4 --count 100 --raw "$out/raw-$n.json" > "$out/commands-$n.json"
done
./scripts/benchmark-lifecycle.sh "$fc" "$out" "$previous"
# A fully occupied eight-thread host is sensitive to scheduler jitter.
# Report the longer replication separately from the original sample.
./scripts/benchmark-smp.py "$@" --vcpus 8 --runs 21 > "$out/load-8-repeat.json"
./scripts/summarize-rewrite.py "$out"
