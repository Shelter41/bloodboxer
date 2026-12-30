#!/bin/sh
# Run the VMM and its test peer together in a fresh, unrouted network namespace.
set -eu
cd "$(dirname "$0")/.."
exec unshare --net sh -ec '
    . ./tests/net.env
    ip tuntap add dev "$TAP" mode tap
    ip addr add "$HOST/24" dev "$TAP"
    ip link set dev "$TAP" up
    export BLOODBOXER_TAP=$TAP
    python3 tests/net-peer.py "$GUEST" "$HOST" "$PORT"
'
