#!/bin/sh
set -eu
sim=$1
unset BB_TEST_FAULT
timeout 10 "$sim" probe
test "$(timeout 10 "$sim" hello)" = "Hello from Bloodboxer!"
check_failure() {
    status=0
    diagnostic=$(BB_TEST_FAULT="$1" timeout 10 "$sim" hello 2>&1) || status=$?
    test "$status" = 1
    printf '%s\n' "$diagnostic" | grep -F "$2"
}
check_failure version "expected KVM API 12"
check_failure memory "KVM_CAP_USER_MEMORY unavailable"
check_failure early-halt "unexpected KVM exit 5"
check_failure bad-offset "KVM_RUN failed"
echo "Simulated KVM checks passed"
