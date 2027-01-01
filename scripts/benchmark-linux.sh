#!/bin/sh
# Compare a Linux boundary change to both its predecessor and Firecracker.
set -eu
if [ "$#" -ne 4 ] || [ "$1" = --help ]; then
    echo "Usage: $0 CANDIDATE PREVIOUS FIRECRACKER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
candidate=$(realpath "$1")
previous=$(realpath "$2")
reference=$(realpath "$3")
mkdir -p "$4"
out=$(realpath "$4")
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_TAP BLOODBOXER_MEMORY_POOL BLOODBOXER_THP BLOODBOXER_VCPUS BLOODBOXER_ONLINE_VCPUS BLOODBOXER_MACHINE BLOODBOXER_VSOCK
./scripts/test-kvm.sh --binary "$candidate"
set -- --kernel build/vmlinux-mini --bloodboxer "$candidate" --baseline "$previous" --firecracker "$reference" --thp
./scripts/benchmark-boot.py "$@" --initramfs init.cpio --cmdline tests/minimal-cmdline --runs 12 > "$out/boot.json"
./scripts/benchmark-commands.py "$@" --transport vsock --worker --boots 4 --count 100 --raw "$out/raw.json" > "$out/commands.json"
