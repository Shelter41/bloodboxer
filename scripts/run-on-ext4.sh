#!/bin/sh
# Use a private, disposable filesystem for a snapshot test.
set -eu
case "${1:-}" in
    ""|--help)
        echo "Usage: $0 PROGRAM [ARG ...]"
        echo "Runs with TMPDIR on a 6 GiB ext4 loop image backed by tmpfs. Needs root and mount namespaces."
        exit 0 ;;
esac
test "$(id -u)" = 0 || { echo "Private loop mount requires root" >&2; exit 1; }
scratch=${TMPDIR:-/tmp}
test "$(findmnt -no FSTYPE -T "$scratch")" = tmpfs || { echo "Use a tmpfs temporary directory" >&2; exit 1; }
base=$(mktemp -d "$scratch/snapshot.XXXXXX")
trap 'rm -f "$base/fs"; rmdir "$base/mount" "$base"' EXIT
mkdir "$base/mount"
truncate -s 6G "$base/fs"
mkfs.ext4 -q -F "$base/fs"
# Only the disposable file is formatted. The mount and automatic loop
# device go away with this private namespace, including on test failure.
unshare -m --propagation private sh -ec '
    base=$1
    shift
    mount -o loop,nodev,noexec,nosuid,noatime "$base/fs" "$base/mount"
    test "$(findmnt -no FSTYPE -T "$base/mount")" = ext4
    export TMPDIR="$base/mount"
    exec "$@"
' sh "$base" "$@"
