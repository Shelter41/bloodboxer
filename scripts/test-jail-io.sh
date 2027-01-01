#!/bin/sh
# Unlike run-on-xfs.sh, this test needs the service manager to see the
# mount. Never supply an existing device. Format only a new tmpfs file.
set -eu
case "$#:${1:-}" in
    1:--help) echo "Usage: $0 SERVICE_USER_1 SERVICE_USER_2 | --benchmark --users USER... [OPTIONS]"; exit 0 ;;
    *:--benchmark) ;;
    2:*) ;;
    *) echo "Usage: $0 SERVICE_USER_1 SERVICE_USER_2" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
test "$(id -u)" = 0 && test "$(findmnt -no FSTYPE -T /tmp)" = tmpfs || {
    echo 'Requires root on a disposable host with tmpfs at /tmp' >&2
    exit 1
}
dir=$(mktemp -d /tmp/bb-sec.XXXXXXXX)
cleanup() {
    if mountpoint -q "$dir/mount"; then umount "$dir/mount" || return 1; fi
    rm -f "$dir/disk"
    rmdir "$dir/mount" "$dir"
}
trap cleanup EXIT
mkdir "$dir/mount"
truncate -s 8G "$dir/disk"
mkfs.xfs -q "$dir/disk"
mount -t xfs -o loop,nodev,noexec,nosuid "$dir/disk" "$dir/mount"
export TMPDIR="$dir/mount"
if [ "$1" = --benchmark ]; then
    shift
    ./scripts/benchmark-isolated.py "$@"
else
    ./scripts/test-security.py --users "$1" "$2" --io 256
fi
