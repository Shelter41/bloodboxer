#!/bin/sh
# Exercise ENOSPC inside a private mount namespace, without filling a
# real filesystem or limiting the memory available to the guest itself.
set -eu
cd "$(dirname "$0")/.."
if [ "${1:-}" = --help ]; then
    echo "Usage: $0 [test-persist.py arguments]"
    exit 0
fi
small=$(mktemp -d)
trap 'rmdir "$small"' EXIT
unshare -m --propagation private sh -ec '
    small=$1
    shift
    mount -t tmpfs -o size=1m,nosuid,nodev,noexec tmpfs "$small"
    exec ./scripts/test-persist.py --small-fs "$small" "$@"
' sh "$small" "$@"
