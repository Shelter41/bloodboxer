#!/bin/sh
# A separate entry point exercises real KVM errors without adding a test
# command to the production VMM or requiring KVM on the build machine.
set -eu
cd "$(dirname "$0")/.."
dest=build/boot-fixture
mkdir -p "$dest"
docker run --rm --platform linux/amd64 --network none -v "$PWD:/in:ro" -v "$PWD/$dest:/out" \
    -w /tmp/retry bloodboxer-tests:local sh -ec '
    cp /in/*.blood /in/*.h /in/kvm_linux.c .
    cp /in/tests/slot-retry.blood.in slot-retry.blood
    cp -R /in/scripts .
    sed -i "/^pub fn main(/,/^}/d" main.blood
    ./scripts/build.sh
    cp build/bloodboxer /out/test-slot-retry
    '
