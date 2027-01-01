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
    sed -i "/^extern service Kvm {/a\    fn trace_byte(step: i32) = \"bb_trace_byte\"" main.blood
    sed -i "/^shareable extern service HostIo {/a\    fn trace_byte(step: i32) = \"bb_trace_byte\"" main.blood
    sed -i "/^        let n = HostIo.read(fd, mut data)/a\        if n == 1 \&\& data[0] == 80 { HostIo.trace_byte(0) }" host_events.blood
    sed -i "/^                kvm_reply(area, reply)/i\                if port == 0x3f8 \&\& reply == 80 { Kvm.trace_byte(1) }" linux.blood
    sed -i "/^        event.value = data\[0\]/a\        if event.port == 0x3f8 \&\& event.value == 43 { Kvm.trace_byte(2) }" run.blood
    ./scripts/build.sh
    cp build/bloodboxer /out/uart-trace
    '
