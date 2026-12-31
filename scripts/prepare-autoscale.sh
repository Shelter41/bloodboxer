#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
./scripts/build-memory-reporter.sh
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/autoscale.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" bloodboxer-tests:local \
    clang -Wall -Wextra -Werror -Os -static /src/tests/autoscale-init.c -o /out/init
cp build/memory-reporter "$tmp/"
(cd "$tmp" && printf 'init\nmemory-reporter\n' | cpio -o -H newc) > "$dest/autoscale.cpio"
cp scripts/test-autoscale.py scripts/test-memory-resize.py scripts/resize-memory.py scripts/test-hotplug.py scripts/test-snapshot.py "$dest/scripts/"
cp tests/command-cmdline "$dest/tests/"
