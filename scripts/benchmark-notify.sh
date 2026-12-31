#!/bin/sh
# One executable, three notification paths. Rotate with the reference and
# optionally the last release. Keep tracing separate from latency samples.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY [PREVIOUS_BLOODBOXER]"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
if [ "$#" = 3 ]; then
    rounds=5
    set -- --baseline "$(realpath "$3")"
else
    rounds=4
    set --
fi
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU BLOOD_THREADS=2
unset BLOODBOXER_TAP BLOODBOXER_THP BLOODBOXER_VSOCK
compare() {
    ./scripts/benchmark-commands.py --kernel build/vmlinux-mini --disk --thp \
        --transport vsock --worker --compare-notify --firecracker "$fc" "$@"
}
./scripts/test-wakeups.py --compare-notify --kernel build/vmlinux-mini --firecracker "$fc"
compare "$@" --boots 1 --count 10 --wrap-test > "$out/wrap.json"
compare "$@" --boots "$rounds" --count 80 --raw "$out/raw-warm.json" > "$out/warm.json"
compare "$@" --boots "$rounds" --count 30 --idle-ms 5 --raw "$out/raw-spaced.json" > "$out/spaced.json"
compare "$@" --boots 3 --count 10 --trace-pings 256 > "$out/trace.json"
