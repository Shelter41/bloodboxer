#!/bin/sh
# Reuse the boot comparison host bundle. Keep the guest tools out of the VMM image.
set -eu
cd "$(dirname "$0")/.."
./scripts/test-linux.sh --prepare
dest=build/boot-fixture
tmp=$(mktemp -d "$PWD/build/commands.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
# Recreate the pre-FIFO comparison build without modifying the source tree.
patch -o "$tmp/linux.blood" linux.blood < tests/no-fifo.patch
docker run --rm --platform linux/amd64 --network none -v "$tmp:/work" -w /work \
    bloodboxer-tests:local sh -ec '
    mkdir /tmp/baseline
    cp -R /src/*.blood /src/snapshot.h /src/persist.h /src/smp_linux.h /src/api_linux.h /src/scripts /src/kvm_linux.c /tmp/baseline/
    cp /work/linux.blood /tmp/baseline/
    /tmp/baseline/scripts/build.sh
    cp /tmp/baseline/build/bloodboxer /work/serial-baseline
    clang -Wall -Wextra -Werror -static -Os /src/tests/command-init.c -o init
    mkdir -p bin lib/x86_64-linux-gnu lib64
    cp /src/scripts/guest-cpus.sh bin/
    cp -L /bin/true /bin/sh /bin/uname /bin/gzip bin/
    clang -O2 -Wall -Wextra -Werror -fno-builtin-memchr /src/tests/scan.c -o bin/scan
    python3 -c "import gzip; open(\"bin/log.gz\", \"wb\").write(gzip.compress(b\"GET /index.html 200 1024 bytes!\\n\" * 1048576, mtime=0))"
    cp -L /lib/x86_64-linux-gnu/libc.so.6 lib/x86_64-linux-gnu/
    cp -L /lib64/ld-linux-x86-64.so.2 lib64/
    '
(cd "$tmp" && find init bin lib lib64 -print | cpio -o -H newc) > "$dest/commands.cpio"
cp "$tmp/serial-baseline" "$dest/"
cp tests/command-cmdline "$dest/tests/"
cp scripts/test-live-api.py scripts/benchmark-resume.sh scripts/benchmark-smp.py scripts/test-portable.py scripts/test-smp-compat.py scripts/benchmark-commands.py scripts/benchmark-restore.py scripts/test-snapshot.py scripts/benchmark-snapshot.py scripts/test-wakeups.py scripts/test-pause-clock.py "$dest/scripts/"
cp scripts/summarize-cpu.py scripts/command_channel.py scripts/benchmark-burst.py scripts/benchmark-channel.py scripts/benchmark-density.py scripts/test-burst.py "$dest/scripts/"
