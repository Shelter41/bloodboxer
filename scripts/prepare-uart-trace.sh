#!/bin/sh
# Optional instrumented binary for benchmark-smp.py. Use the same image
# and build flags as the release, with hooks only in the test translation unit.
set -eu
cd "$(dirname "$0")/.."
dest=build/boot-fixture
mkdir -p "$dest"
docker run --rm --platform linux/amd64 --network none -v "$PWD:/input:ro" -v "$PWD/$dest:/out" \
    -w /tmp/trace bloodboxer-tests:local sh -ec '
    cp /input/*.blood /input/*.h .
    cp -R /input/scripts .
    cp /input/kvm_linux.c host.c
    cp /input/tests/trace-uart.c kvm_linux.c
    ./scripts/build.sh
    cp build/bloodboxer /out/uart-trace
    '
