#!/bin/sh
# Native Linux build. The fixture runs without a compiler or Docker on the KVM host.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
    --help) echo "Usage: $0"; exit 0 ;;
    "") ;;
    *) exit 2 ;;
esac
./scripts/test-linux.sh --kernel-only
./scripts/build.sh
./scripts/build-identity.sh
dest=build/boot-fixture
mkdir -p "$dest/scripts" "$dest/tests"
cp build/bloodboxer "$dest/"
cp "build/$(awk '{print $2}' tests/kernel.sha256)" "$dest/vmlinux"
tmp=$(mktemp -d "$PWD/build/jailed.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
clang -static -Wall -Wextra -Werror -Os tests/clone-init.c -o "$tmp/init"
(cd "$tmp" && printf 'init\n' | cpio -o -H newc) > "$dest/clone.cpio"
clang -static -Wall -Wextra -Werror -Os -DJAILED_CLONE tests/clone-init.c -o "$tmp/init"
cp build/refresh-identity "$tmp/"
(cd "$tmp" && printf 'init\nrefresh-identity\n' | cpio -o -H newc) > "$dest/jailed.cpio"
cp scripts/run-jailed.sh scripts/test-jail-io.sh scripts/test-snapshot.py scripts/test-security.py scripts/benchmark-security.py "$dest/scripts/"
cp tests/command-cmdline "$dest/tests/"
mkdir -p "$tmp/dev" "$tmp/etc" "$tmp/sbin"
clang -static -Wall -Wextra -Werror -Os -DJAILED_CLONE -DDISK_CLONE tests/clone-init.c -o "$tmp/init"
# The repeated command execs /init probe on the mounted writable disk.
rm -f "$dest/jailed.ext4"
mkfs.ext4 -q -F -d "$tmp" "$dest/jailed.ext4" 64M
cp scripts/seal-checkpoint.sh scripts/run-prepared.sh scripts/benchmark-isolated.py scripts/clone_disk.py "$dest/scripts/"
cp tests/disk-cmdline "$dest/tests/"
