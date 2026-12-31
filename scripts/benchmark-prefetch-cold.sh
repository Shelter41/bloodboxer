#!/bin/sh
# Cold memory-file cache on temporary ext4 over RAM. No global cache flush.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
    ""|--help)
        echo "Usage: $0 --firecracker PATH [--before PATH] [--memory-mib 256|1024] [--runs N]"
        echo "Requires root on an isolated Linux KVM test host, loop support and tmpfs at TMPDIR or /tmp."
        exit 0 ;;
esac
exec ./scripts/run-on-ext4.sh ./scripts/benchmark-prefetch.py --cold "$@"
