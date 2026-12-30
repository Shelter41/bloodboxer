#!/bin/sh
# A missing device must fail this gate, including inside containers.
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -sm)" != "Linux x86_64" ] || [ ! -c /dev/kvm ]; then
    echo "Hardware test requires x86-64 Linux with /dev/kvm" >&2
    exit 1
fi
./scripts/build.sh
timeout 10 build/bloodboxer probe
for n in 1 2 3 4 5; do
    output=$(timeout 10 build/bloodboxer hello)
    test "$output" = "Hello from Bloodboxer!"
    printf 'Guest %s: %s\n' "$n" "$output"
done
