#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/prepare-memory-pool.sh
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/reservation.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
docker run --rm --network none --platform linux/amd64 -v "$tmp:/out" bloodboxer-tests:local sh -ec '
    clang -Wall -Wextra -Werror -DELASTIC_WORKLOAD -Os -static /src/tests/autoscale-init.c -o /out/init
    mkdir -p /out/lib64 /out/lib/x86_64-linux-gnu
    cp -L /lib64/ld-linux-x86-64.so.2 /out/lib64/
    cp -L /lib/x86_64-linux-gnu/libc.so.6 /out/lib/x86_64-linux-gnu/
    cp /usr/bin/gzip /out/gzip'
cp build/memory-reporter "$tmp/"
(cd "$tmp" && printf '%s\n' init memory-reporter gzip lib64 lib64/ld-linux-x86-64.so.2 lib lib/x86_64-linux-gnu lib/x86_64-linux-gnu/libc.so.6 | cpio -o -H newc) > "$dest/reservation.cpio"
cp scripts/benchmark-reservation.py scripts/benchmark-bursts.py scripts/benchmark-reporter.py "$dest/scripts/"
