#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/reclaim.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/reclaim-init.c -o /out/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/reclaim.cpio"
cp tests/command-cmdline "$dest/tests/"
cp scripts/benchmark-reclaim.py scripts/test-snapshot.py "$dest/scripts/"
