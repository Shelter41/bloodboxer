#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/hotplug.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" bloodboxer-tests:local \
    clang -Wall -Wextra -Werror -Os -static /src/tests/hotplug-init.c -o /out/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/hotplug.cpio"
cp scripts/resize-memory.py scripts/test-memory-resize.py scripts/test-hotplug.py scripts/test-hotplug-snapshot.py scripts/test-snapshot.py "$dest/scripts/"
cp tests/command-cmdline "$dest/tests/"
