#!/bin/sh
# x86-64 KVM host, prepared fixture. The snapshot comparison keeps paused guests.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY [PREVIOUS_BLOODBOXER]"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
previous=
if [ "$#" = 3 ]; then previous=$(realpath "$3"); fi
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE
kernel=build/vmlinux-mini
for mib in 256 1024 2048 4096 8192 16384; do
    echo "Testing $mib MiB"
    ./scripts/benchmark-boot.py --kernel "$kernel" --firecracker "$fc" --bloodboxer ./bloodboxer \
        --initramfs init.cpio --cmdline tests/cmdline --runs 5 --memory-mib "$mib" > "$out/boot-$mib.json"
    ./scripts/benchmark-commands.py --kernel "$kernel" --firecracker "$fc" --disk --thp \
        --transport vsock --worker --boots 5 --count 40 --memory-mib "$mib" \
        --raw "$out/raw-$mib.json" > "$out/commands-$mib.json"
done

# Exercise every delivery mode, including a 1 MiB high slot
# and a partial bootstrap page table on real hardware.
for mib in 1025 3072 3073 16384; do
    ./scripts/test-wakeups.py --kernel "$kernel" --firecracker "$fc" --memory-mib "$mib" --compare-notify
done
./scripts/test-snapshot.py --kernel "$kernel" --runs 3 --disk --memory-mib 4096 --measure-api > "$out/disk-4096.json"
./scripts/test-snapshot.py --kernel "$kernel" --runs 3 --memory-mib 16384 --measure-api > "$out/restore-16384.json"
set --
if [ -n "$previous" ]; then set -- --previous "$previous"; fi
./scripts/benchmark-snapshot.py --kernel "$kernel" --firecracker "$fc" --runs 3 "$@" > "$out/snapshot-256.json"
./scripts/benchmark-snapshot.py --kernel "$kernel" --firecracker "$fc" --runs 3 --memory-mib 4096 > "$out/snapshot-4096.json"
./scripts/benchmark-snapshot.py --kernel "$kernel" --firecracker "$fc" --runs 3 --memory-mib 16384 --first-only > "$out/snapshot-16384.json"
