#!/bin/sh
set -eu
sim=$1
unset BB_TEST_FAULT BLOODBOXER_MEMORY_MIB BLOODBOXER_VCPUS BLOODBOXER_ONLINE_VCPUS
timeout 10 "$sim" probe
test "$(timeout 10 "$sim" hello)" = "Hello from Bloodboxer!"
check_failure() {
    status=0
    diagnostic=$(BB_TEST_FAULT="$1" timeout 10 "$sim" hello 2>&1) || status=$?
    test "$status" = 1
    printf '%s\n' "$diagnostic" | grep -F "$2"
}
check_failure short-run "KVM_GET_VCPU_MMAP_SIZE failed"
check_failure version "expected KVM API 12"
check_failure memory "KVM_CAP_USER_MEMORY unavailable"
check_failure map-ram "map guest RAM failed"
check_failure create-vm "KVM_CREATE_VM failed"
check_failure register "KVM_SET_USER_MEMORY_REGION failed"
check_failure create-cpu "KVM_CREATE_VCPU failed"
check_failure map-run "map kvm_run failed"
check_failure early-halt "unexpected KVM exit 5"
check_failure bad-offset "KVM_RUN failed"
# Exercise real read-only descriptors through the simulator. An invalid header
# or special file must fail before any vCPU runs, including with THP enabled.
for image in tests/no-fifo.patch /dev/null; do
    status=0
    diagnostic=$(BLOODBOXER_THP=1 timeout 10 "$sim" linux "$image" tests/cmdline quiet 2>&1) || status=$?
    test "$status" = 1
    printf '%s\n' "$diagnostic" | grep -F "could not prepare Linux boot memory"
done
for invalid in 0 01 9 AUTO; do
    status=0
    diagnostic=$(BLOODBOXER_ONLINE_VCPUS="$invalid" timeout 10 "$sim" linux tests/no-fifo.patch tests/cmdline quiet 2>&1) || status=$?
    test "$status" = 1
    printf '%s\n' "$diagnostic" | grep -F "invalid or unavailable BLOODBOXER_ONLINE_VCPUS"
done
status=0
diagnostic=$(BLOODBOXER_ONLINE_VCPUS=2 timeout 10 "$sim" linux tests/no-fifo.patch tests/cmdline quiet 2>&1) || status=$?
test "$status" = 1
printf '%s\n' "$diagnostic" | grep -F "conflicting CPU boot settings"
for invalid in 0 255 16385 512M -1; do
    status=0
    diagnostic=$(BLOODBOXER_MEMORY_MIB="$invalid" timeout 10 "$sim" linux tests/no-fifo.patch tests/cmdline quiet 2>&1) || status=$?
    test "$status" = 1
    printf '%s\n' "$diagnostic" | grep -F "invalid BLOODBOXER_MEMORY_MIB"
done
status=0
diagnostic=$(BLOODBOXER_MEMORY_MIB=3073 BB_TEST_FAULT=high-slot timeout 10 "$sim" linux tests/no-fifo.patch tests/cmdline quiet 2>&1) || status=$?
test "$status" = 1
printf '%s\n' "$diagnostic" | grep -F "KVM_SET_USER_MEMORY_REGION failed"
echo "Simulated KVM checks passed"
