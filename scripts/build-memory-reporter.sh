#!/bin/sh
# Build the standalone reporter for a Linux x86-64 guest.
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
if [ "$(uname -sm)" = "Linux x86_64" ] && command -v cc >/dev/null; then
    exec cc -Wall -Wextra -Werror -Os -static guest/memory-reporter.c -o build/memory-reporter
fi
if ! docker image inspect bloodboxer-tests:local >/dev/null 2>&1; then
    docker build --platform linux/amd64 --target build -t bloodboxer-tests:local .
fi
docker run --rm --platform linux/amd64 --network none \
    -v "$PWD/guest:/guest:ro" -v "$PWD/build:/out" bloodboxer-tests:local \
    clang -Wall -Wextra -Werror -Os -static /guest/memory-reporter.c -o /out/memory-reporter
