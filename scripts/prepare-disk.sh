#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
dest=build/boot-fixture
docker run --rm --network none --platform linux/amd64 -v "$PWD/$dest:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/disk-init.c -o /out/disk-init
docker run --rm --network none --platform linux/amd64 -v "$PWD/$dest:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/command-init.c -o /out/disk-agent
docker run --rm --network none --platform linux/amd64 -v "$PWD/$dest:/out" \
    bloodboxer-tests:local clang -Wall -Wextra -Werror -Os -static /src/tests/io-init.c -o /out/io-init
id=$(docker create --network none --platform linux/amd64 "$(cat tests/disk-image)")
trap 'docker rm "$id" >/dev/null' EXIT
docker export "$id" -o "$dest/ubuntu.tar"
gzip -f "$dest/ubuntu.tar"
cp scripts/test-snapshot.py scripts/benchmark-commands.py scripts/benchmark-block.py "$dest/scripts/"
cp tests/reference-disk.json tests/disk-cmdline "$dest/tests/"
cp scripts/test-disk.sh "$dest/scripts/"
