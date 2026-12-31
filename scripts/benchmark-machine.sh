#!/bin/sh
# Compare the same vsock workload and kernel arguments on both machines.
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
set --
if [ -n "$previous" ]; then set -- --baseline "$previous"; fi
compare() {
    ./scripts/benchmark-commands.py --kernel "$kernel" --firecracker "$fc" \
        --disk --thp --transport vsock --worker --compare-machine "$@"
}
./scripts/test-wakeups.py --compare-machine --kernel "$kernel" --firecracker "$fc"
compare "$@" --boots 1 --count 10 --wrap-test > "$out/wrap.json"
compare "$@" --boots 4 --count 10 --trace-pings 256 > "$out/trace.json"
compare "$@" --boots 12 --count 60 --raw "$out/raw-warm.json" > "$out/warm.json"
compare "$@" --boots 4 --count 30 --idle-ms 5 --raw "$out/raw-spaced.json" > "$out/spaced.json"
set --
if [ -n "$previous" ]; then set -- --previous "$previous" --time-previous; fi
./scripts/benchmark-snapshot.py --kernel "$kernel" --firecracker "$fc" \
    --runs 12 "$@" > "$out/snapshot.json"
