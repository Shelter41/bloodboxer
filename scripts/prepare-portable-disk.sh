#!/bin/sh
# Use a small synthetic filesystem so a complete disk transfer can run
# entirely in tmpfs. The guest and test host never need a loop device.
set -eu
cd "$(dirname "$0")/.."
./scripts/prepare-commands.sh
dest=build/boot-fixture
docker run --rm --platform linux/amd64 --network none -v "$PWD/$dest:/out" \
    bloodboxer-tests:local sh -ec '
    mkdir -p /tmp/root/sbin /tmp/root/dev /tmp/root/bin /tmp/root/lib/x86_64-linux-gnu /tmp/root/lib64
    clang -Wall -Wextra -Werror -static -Os /src/tests/command-init.c -o /tmp/root/sbin/init
    cp -L /bin/true /tmp/root/bin/
    cp -L /lib/x86_64-linux-gnu/libc.so.6 /tmp/root/lib/x86_64-linux-gnu/
    cp -L /lib64/ld-linux-x86-64.so.2 /tmp/root/lib64/
    mkfs.ext4 -q -F -d /tmp/root /tmp/portable.ext4 32M
    cp /tmp/portable.ext4 /out/'
cp tests/disk-cmdline "$dest/tests/"
