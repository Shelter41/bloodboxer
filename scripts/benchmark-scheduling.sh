#!/bin/sh
# Rotate three binaries on one idle x86-64 KVM host. Keep each workload separate.
set -eu
if [ "$#" -ne 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER PREVIOUS_SMP_BLOODBOXER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
previous=$(realpath "$2")
mkdir -p "$3"
out=$(realpath "$3")
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE BLOODBOXER_VCPUS
for n in 4 8; do
    echo "Testing serial and disk-backed vsock on $n vCPUs"
    ./scripts/benchmark-commands.py --firecracker "$fc" --baseline "$previous" --vcpus "$n" \
        --transport serial --worker --boots 6 --count 40 --raw "$out/raw-serial-$n.json" > "$out/serial-$n.json"
    ./scripts/benchmark-commands.py --firecracker "$fc" --baseline "$previous" --vcpus "$n" \
        --transport vsock --disk --thp --worker --boots 6 --count 40 --raw "$out/raw-vsock-$n.json" > "$out/vsock-$n.json"
    echo "Testing pause and restore on $n busy vCPUs"
    runs=6
    if [ "$n" = 8 ]; then runs=12; fi
    ./scripts/benchmark-smp.py --firecracker "$fc" --baseline "$previous" --vcpus "$n" \
        --runs "$runs" --schedstat > "$out/load-$n.json"
done
./scripts/benchmark-smp.py --firecracker "$fc" --baseline "$previous" --vcpus 8 \
    --runs 9 --hold-ms 5 --schedstat > "$out/short-8.json"
# Use the same guest image in this pair. Only the worker priority changes.
for mode in normal background; do
    set --
    if [ "$mode" = background ]; then set -- --background-load; fi
    ./scripts/benchmark-smp.py --firecracker "$fc" --baseline "$previous" --vcpus 8 \
        --runs 9 --schedstat "$@" > "$out/$mode-8.json"
done
./scripts/benchmark-smp.py --firecracker "$fc" --baseline "$previous" --vcpus 8 \
    --runs 9 --settle-ms 5 --schedstat > "$out/settle-8.json"
