#!/bin/sh
# Build the Intel CPUID and MSR experiment separately from the regular VMM.
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
tmp=$(mktemp -d "$PWD/build/profile.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
patch -o "$tmp/kvm_linux.c" kvm_linux.c < tests/profile-cpu.patch
docker run --rm --platform linux/amd64 --network none -v "$tmp:/work" \
    bloodboxer-tests:local sh -ec '
    mkdir /tmp/profile
    cp -R /src/*.blood /src/snapshot.h /src/persist.h /src/smp_linux.h /src/api_linux.h /src/scripts /work/kvm_linux.c /tmp/profile/
    /tmp/profile/scripts/build.sh
    cp /tmp/profile/build/bloodboxer /work/cpu-profile'
cp "$tmp/cpu-profile" build/boot-fixture/
