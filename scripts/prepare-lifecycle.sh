#!/bin/sh
# Share the elastic guest and warm command workload with existing KVM tests.
set -eu
cd "$(dirname "$0")/.."
./scripts/prepare-commands.sh
./scripts/prepare-reservation.sh
./scripts/prepare-disk.sh
dest=build/boot-fixture
cp scripts/test-lifecycle.py scripts/benchmark-hibernate.py "$dest/scripts/"
mkdir -p "$dest/examples"
cp examples/lifecycle.json "$dest/examples/"
cp scripts/lifecycle.py "$dest/scripts/"
