#!/bin/sh
# Hardware regression suite. Run only on a disposable KVM host. Network
# peers and scratch filesystems live inside private namespaces.
set -eu
if [ "$#" != 2 ] || [ "$1" = --help ]; then
    echo "Usage: $0 PREVIOUS_BLOODBOXER FIRECRACKER"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
previous=$(realpath "$1")
fc=$(realpath "$2")
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_MEMORY_POOL BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE BLOODBOXER_VCPUS
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
./scripts/test-kvm.sh --binary ./bloodboxer
./test-slot-retry
./scripts/test-writer-space.sh
./scripts/test-net.sh
TEST_API=1 ./scripts/test-net.sh
./scripts/test-live-api.py --disk --firecracker "$fc"
./scripts/test-wakeups.py --firecracker "$fc" --compare-notify --compare-machine
./scripts/test-wakeups.py --firecracker "$fc" --vcpus 8
./scripts/test-smp.sh "$fc" "$previous"
./scripts/test-smp-compat.py --firecracker "$fc"
./scripts/test-pause-clock.py
./scripts/test-dirty.py
./scripts/test-dirty.py --disk
./scripts/test-disk.sh --file
./scripts/run-on-xfs.sh ./scripts/test-cow.py ./bloodboxer --require-reflink
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk reflink --counts 2 --rounds 1 --firecracker "$fc"
./scripts/test-autoscale.py --check
./scripts/test-memory-pool.py
./scripts/test-hotplug-snapshot.py --check
./scripts/benchmark-reservation.py --check
for profile in portable-v1 portable-v2 portable-avx2; do
    ./scripts/test-portable.py save "$tmp/$profile" --profile "$profile" --vcpus 2
    ./scripts/test-portable.py restore "$tmp/$profile"
done
