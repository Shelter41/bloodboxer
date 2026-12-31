#!/bin/sh
# Use the same guest and worker priority for each binary within a trial.
set -eu
if [ "$#" -ne 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER PREVIOUS_BLOODBOXER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
previous=$(realpath "$2")
mkdir -p "$3"
out=$(realpath "$3")
cd "$(dirname "$0")/.."
export BLOODBOXER_CPU=portable-avx2 BLOOD_THREADS=2 BLOODBOXER_PAUSE_CLOCK=freeze
unset BLOODBOXER_ONLINE_VCPUS BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK BLOODBOXER_MACHINE
unset BLOODBOXER_PEER BLOODBOXER_TSC_KHZ BLOODBOXER_VCPUS
./scripts/test-pause-clock.py
measure() {
    report=$1
    shift
    ./scripts/benchmark-smp.py --firecracker "$fc" --baseline "$previous" --baseline-pause-clock elapsed "$@" > "$out/$report.json"
}
measure load-8 --vcpus 8 --runs 24
measure load-2 --vcpus 2 --runs 7
measure trace-8 --vcpus 8 --runs 9 --guest-time
measure long-8 --vcpus 8 --runs 9 --guest-time --hold-ms 160
# Isolate the setting from other differences between builds.
previous=./bloodboxer
measure modes-8 --vcpus 8 --runs 12 --guest-time
