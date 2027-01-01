#!/bin/sh
# Use the same build image as the regular boot fixture.
set -eu
cd "$(dirname "$0")/.."
dest=build/boot-fixture
mkdir -p "$dest"
tmp=$(mktemp -d "$PWD/build/exit.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --platform linux/amd64 --network none -v "$PWD/tests:/tests:ro" -v "$tmp:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static -DBENCH_EXIT /tests/init.c -o /out/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/exit.cpio"
