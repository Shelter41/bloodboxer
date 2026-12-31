#!/bin/sh
# Only format a disposable sparse file in tmpfs. No persistent mount or
# host block device is used. Place the benchmark's temp directories on XFS.
set -eu
case "${1:-}" in
    ""|--help)
        echo "Usage: $0 PROGRAM [ARG ...]"
        echo "Runs with TMPDIR on a temporary 12 GiB reflink XFS loop image. Requires root and tmpfs."
        exit 0 ;;
esac
test "$(id -u)" = 0 || { echo "Private loop mount requires root" >&2; exit 1; }
scratch=${TMPDIR:-/tmp}
test "$(findmnt -no FSTYPE -T "$scratch")" = tmpfs || { echo "Use a tmpfs temporary directory" >&2; exit 1; }
base=$(mktemp -d "$scratch/cow.XXXXXXXX")
trap 'rm -f "$base/fs"; rmdir "$base/mount" "$base"' EXIT
mkdir "$base/mount"
truncate -s 12G "$base/fs"
mkfs.xfs -q -m reflink=1 "$base/fs"
unshare -m --propagation private sh -ec '
    base=$1
    shift
    mount -t xfs -o loop,nodev,noexec,nosuid,noatime "$base/fs" "$base/mount"
    test "$(findmnt -no FSTYPE -T "$base/mount")" = xfs
    export TMPDIR="$base/mount"
    exec "$@"
' sh "$base" "$@"
