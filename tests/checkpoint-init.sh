#!/bin/sh
# Use a tmpfs working set so it must survive in guest RAM, independently
# of the root disk. Check it after the timed command, then allow shrink.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
if [ "${1:-}" = verify ]; then
    test "$(cksum /run/live)" = "$(cat /run/check)"
    rm /run/live
    exit 0
fi
mount -t proc proc /proc
mount -t tmpfs -o size=512m tmpfs /run
/usr/sbin/memory-reporter &
yes "checkpoint working set" | head -c 416M > /run/live
cksum /run/live > /run/check
exec /usr/sbin/clone-init "$@"
