#!/bin/sh
# The regular pinned kernel supports SMP. The mini kernel does not.
set -eu
if [ "$#" -ne 2 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE
for n in 1 2 4 8; do
    echo "Testing $n vCPUs"
    ./scripts/benchmark-smp.py --firecracker "$fc" --vcpus "$n" --runs 3 > "$out/load-$n.json"
    ./scripts/benchmark-commands.py --firecracker "$fc" --vcpus "$n" --transport vsock \
        --disk --thp --worker --boots 3 --count 40 --raw "$out/raw-$n.json" > "$out/commands-$n.json"
done
./scripts/test-wakeups.py --firecracker "$fc" --vcpus 4 --compare-notify --compare-machine
./scripts/test-snapshot.py --disk --vcpus 4 --memory-mib 4096 --runs 3 --measure-api > "$out/disk-4.json"
# At full host occupancy, repeat the small sample separately to expose
# scheduler variance rather than merging it into the size comparison.
./scripts/benchmark-smp.py --firecracker "$fc" --vcpus 8 --runs 9 > "$out/repeat-load-8.json"
./scripts/benchmark-commands.py --firecracker "$fc" --vcpus 8 --transport vsock \
    --disk --thp --worker --boots 9 --count 40 --raw "$out/repeat-raw-8.json" > "$out/repeat-commands-8.json"
