#!/bin/sh
# Optional Intel KVM test double. Keep it separate from production builds.
set -eu
cd "$(dirname "$0")/.."
docker build --platform linux/amd64 --target build -t bloodboxer-tests:local .
mkdir -p build/boot-fixture/scripts
docker run --rm --platform linux/amd64 --network none \
    -v "$PWD/build/boot-fixture:/out" bloodboxer-tests:local sh -ec '
    mkdir /tmp/fixture
    cp -R /src/*.blood /src/*.h /src/scripts /tmp/fixture/
    cp /src/kvm_linux.c /tmp/fixture/kvm_real.h
    cp /src/tests/amd-fixture.c /tmp/fixture/kvm_linux.c
    /tmp/fixture/scripts/build.sh
    cp /tmp/fixture/build/bloodboxer /out/test-amd-topology'
cp scripts/test-amd-topology.py build/boot-fixture/scripts/
