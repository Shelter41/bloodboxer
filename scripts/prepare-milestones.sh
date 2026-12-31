#!/bin/sh
# Assemble a self-contained KVM fixture on the build machine.
set -eu
cd "$(dirname "$0")/.."
./scripts/prepare-commands.sh
./scripts/prepare-disk.sh
./scripts/prepare-net.sh
dest=build/boot-fixture
cp scripts/run-milestones.sh scripts/build-kernel.sh scripts/check-reference.py "$dest/scripts/"
cp tests/kernel-mini.config tests/kernel-mini.sha256 tests/preboot.json tests/firecracker-1.19.0.json "$dest/tests/"
cp tests/smp-cmdline "$dest/tests/"
cp scripts/benchmark-persist.py scripts/test-persist.py scripts/run-on-ext4.sh "$dest/scripts/"
cp scripts/benchmark-dirty.py scripts/benchmark-prefetch.py scripts/benchmark-prefetch-cold.sh scripts/test-dirty.py "$dest/scripts/"
cp scripts/summarize-density.py scripts/test-cpu-budget.py scripts/benchmark-density.py scripts/test-smp.sh scripts/benchmark-smp.sh scripts/benchmark-scheduling.sh scripts/benchmark-smp.py scripts/benchmark-memory.sh scripts/benchmark-api.sh scripts/benchmark-lifecycle.sh scripts/benchmark-notify.sh scripts/benchmark-machine.sh scripts/benchmark-serial.sh "$dest/scripts/"
cp benchmarks/intel-api/python-baseline.py "$dest/"
