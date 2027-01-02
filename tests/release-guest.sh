#!/bin/sh
# Runs as cloud-init user data in a stock cloud image, see scripts/test-release.py.
# A login prompt on ttyS0 would hang up our output. Nothing else uses ttyS1.
exec > /dev/ttyS1 2>&1
# Let the serial port drain, or the last lines are lost.
trap 'sync; sleep 2; poweroff -f' EXIT
set -eu
. /etc/os-release
echo "BB_SYSTEM $PRETTY_NAME, Linux $(uname -r), $(getconf GNU_LIBC_VERSION)"
modprobe kvm_intel 2>/dev/null || modprobe kvm_amd
mkdir /bb
tar -xf /dev/disk/by-id/virtio-fixture -C /bb
cd /bb
tar -xzf bloodboxer-linux-x86_64.tar.gz
bb=./bloodboxer-linux-x86_64/bloodboxer
$bb --version
timeout 10 $bb security-check
timeout 10 $bb probe
for n in 1 2 3 4 5; do
    test "$(timeout 10 $bb hello)" = "Hello from Bloodboxer!"
done
echo "BB_HELLO passed"
timeout 60 $bb linux vmlinux init.cpio "$(cat cmdline)" > console
grep "init reached userspace" console
echo "BB_LINUX passed"
# The API runs the VM in a child process that loads the executable again
# under the syscall filter, so the system's dynamic loader matters here.
api() {
    rm -f api.sock
    timeout 40 $bb --api-sock api.sock --config-file vm.json > api-console 2>&1 &
    pid=$!
    while kill -0 $pid 2>/dev/null; do
        if grep "init reached userspace" api-console; then return 0; fi
        sleep 1
    done
    grep "init reached userspace" api-console && return 0
    status=0
    wait $pid || status=$?
    cat api-console
    # A filtered syscall kills the process silently. The kernel log names it.
    echo "BB_API exited with status $status"
    dmesg | grep -i seccomp | tail -3
    return 1
}
# Linux before 5.16 has no vCPU TSC offset, so guest time cannot be frozen.
if api; then
    echo "BB_API passed, with the default clock"
elif grep -q "TSC offset unavailable" api-console; then
    export BLOODBOXER_PAUSE_CLOCK=elapsed
    api && echo "BB_API passed, needs BLOODBOXER_PAUSE_CLOCK=elapsed"
fi
