#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/net.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/net-init.c -o /out/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/net.cpio"
cp tests/command-cmdline tests/net.env tests/net-peer.py "$dest/tests/"
cp scripts/test-net.sh "$dest/scripts/"
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/clone-init.c -o /out/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/clone.cpio"
cp scripts/benchmark-clones.py scripts/clone_disk.py scripts/test-snapshot.py "$dest/scripts/"
