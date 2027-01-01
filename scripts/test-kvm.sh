#!/bin/sh
# A missing device must fail this gate, including inside containers.
set -eu
case "$#:${1:-}" in
    0:) binary= ;;
    1:--help) echo "Usage: $0 [--binary PATH]"; exit 0 ;;
    2:--binary) binary=$2 ;;
    *) echo "Usage: $0 [--binary PATH]" >&2; exit 2 ;;
esac
if [ "$(uname -sm)" != "Linux x86_64" ] || [ ! -c /dev/kvm ]; then
    echo "Hardware test requires x86-64 Linux with /dev/kvm" >&2
    exit 1
fi
if [ -z "$binary" ]; then
    cd "$(dirname "$0")/.."
    ./scripts/build.sh
    binary=build/bloodboxer
fi
timeout 10 "$binary" security-check
timeout 10 "$binary" probe
for n in 1 2 3 4 5; do
    output=$(timeout 10 "$binary" hello)
    test "$output" = "Hello from Bloodboxer!"
    printf 'Guest %s: %s\n' "$n" "$output"
done
