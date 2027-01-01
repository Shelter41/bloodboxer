#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/prepare-autoscale.sh
cp scripts/test-kvm.sh scripts/test-memory-pool.py scripts/benchmark-memory-pool.py scripts/benchmark-reclaim.py build/boot-fixture/scripts/
