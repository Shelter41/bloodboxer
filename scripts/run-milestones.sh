#!/bin/sh
# Run on a dedicated x86-64 KVM host, keeping timed runs sequential.
set -eu
if [ "$#" != 2 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
cd "$(dirname "$0")/.."
test -x "$fc" && test -x ./bloodboxer && test -f build/vmlinux-mini || {
    echo "Expected a prepared fixture, Firecracker and the mini kernel" >&2
    exit 1
}
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU
unset BLOODBOXER_TAP BLOODBOXER_THP
./scripts/check-reference.py "$fc"
./scripts/check-reference.py ./bloodboxer
./scripts/test-api.py ./bloodboxer
./scripts/test-live-api.py --disk --firecracker "$fc" > "$out/live-api.json"
./scripts/test-net.sh
KERNEL=build/vmlinux-mini ./scripts/test-net.sh
TEST_API=1 KERNEL=build/vmlinux-mini ./scripts/test-net.sh
./scripts/test-wakeups.py --kernel build/vmlinux-mini --firecracker "$fc"
./scripts/benchmark-serial.sh "$fc" "$out"
./scripts/benchmark-lifecycle.sh "$fc" "$out"
for mode in init disk prewarm; do
    set --
    if [ "$mode" != init ]; then set -- "--$mode"; fi
    ./scripts/test-snapshot.py --kernel build/vmlinux-mini "$@" > "$out/$mode.json"
done
./scripts/benchmark-restore.py --kernel build/vmlinux-mini --firecracker "$fc" > "$out/fc-mini.json"
./scripts/test-snapshot.py --kernel build/vmlinux-mini --measure-api > "$out/supervisor.json"
./scripts/benchmark-commands.py --kernel vmlinux --worker --transport vsock --disk \
    --firecracker "$fc" --thp --boots 4 --count 100 > "$out/vmlinux-worker.json"
