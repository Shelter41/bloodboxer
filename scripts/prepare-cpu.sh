#!/bin/sh
# Build the Intel CPUID and MSR experiment separately from the regular VMM.
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
tmp=$(mktemp -d "$PWD/build/profile.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --platform linux/amd64 --network none -v "$tmp:/work" \
    bloodboxer-tests:local sh -ec '
    mkdir /tmp/profile
    cp -R /src/*.blood /src/snapshot.h /src/persist.h /src/smp_linux.h /src/api_linux.h /src/scripts /tmp/profile/
    cd /tmp/profile
    cp /src/kvm_linux.c kvm_real.h
    cp /src/tests/profile-cpu.c kvm_linux.c
    sed -i "/^extern service Kvm {/a\    fn fast_string(cpu: i32) -> i32 = \"bb_fast_string\"" main.blood
    sed -i "/^    kvm_cpuid(cpu, KVM_SET_CPUID2/s/^    /    rc = /; /^    rc = kvm_cpuid(cpu, KVM_SET_CPUID2/a\    if rc < 0 { return rc }\n    Kvm.fast_string(cpu)" machine.blood
    /tmp/profile/scripts/build.sh
    cp /tmp/profile/build/bloodboxer /work/cpu-profile'
cp "$tmp/cpu-profile" build/boot-fixture/
