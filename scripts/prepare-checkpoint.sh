#!/bin/sh
set -eu
case "${1:-}" in
    --help) echo "Usage: $0"; exit 0 ;;
    "") ;;
    *) exit 2 ;;
esac
cd "$(dirname "$0")/.."
./scripts/prepare-disk.sh
./scripts/build-memory-reporter.sh
dest=build/boot-fixture
cp build/memory-reporter "$dest/"
cp tests/checkpoint-init.sh "$dest/tests/"
cp scripts/test-checkpoint.py scripts/test-memory-pool.py scripts/test-autoscale.py \
    scripts/test-memory-resize.py scripts/resize-memory.py scripts/test-hotplug.py "$dest/scripts/"
