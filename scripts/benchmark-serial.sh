#!/bin/sh
# Keep the previous VMM as a regression control alongside Firecracker.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER OUTPUT_DIRECTORY [PREVIOUS_BLOODBOXER]"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
fc=$(realpath "$1")
mkdir -p "$2"
out=$(realpath "$2")
if [ "$#" = 3 ]; then set -- --baseline "$(realpath "$3")"; else set --; fi
cd "$(dirname "$0")/.."
BLOODBOXER_CPU=$(./scripts/detect_cpu.py)
export BLOODBOXER_CPU
unset BLOODBOXER_TAP BLOODBOXER_THP
for gap in 0 5; do
    ./scripts/benchmark-commands.py --firecracker "$fc" "$@" --kernel build/vmlinux-mini \
        --transport serial --boots 4 --count 50 --idle-ms "$gap" \
        --raw "$out/serial-$gap-raw.json" > "$out/serial-$gap.json"
done
