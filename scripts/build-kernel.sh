#!/bin/sh
# Build a test guest, never install a kernel on the host.
set -eu
cd "$(dirname "$0")/.."
case ${1:-} in --help) echo "Usage: $0 [parallel-jobs]"; exit;; esac
jobs=${1:-$(nproc)}
case "$jobs" in ''|*[!0-9]*|0) echo "Expected a positive job count" >&2; exit 2;; esac
mkdir -p build/kernel
cd build/kernel
archive=$(awk '{print $2}' ../../tests/kernel-mini.sha256)
if [ ! -f "$archive" ]; then
    curl -fLsS --retry 3 "https://cdn.kernel.org/pub/linux/kernel/v6.x/$archive" -o "$archive.part"
    mv "$archive.part" "$archive"
fi
sha256sum -c ../../tests/kernel-mini.sha256
src=${archive%.tar.xz}
if [ ! -e "$src/.extracted" ]; then
    tar -xf "$archive"
    touch "$src/.extracted"
fi
cd "$src"
export ARCH=x86_64 KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=linux KBUILD_BUILD_TIMESTAMP='2025-01-01 00:00:00 UTC' KBUILD_BUILD_VERSION=1
make -s tinyconfig
scripts/kconfig/merge_config.sh -m .config ../../../tests/kernel-mini.config
make -s olddefconfig
for flag in 64BIT BINFMT_ELF ACPI SERIAL_8250_CONSOLE KVM_GUEST VIRTIO_BLK VIRTIO_NET VIRTIO_MMIO VIRTIO_VSOCKETS EXT4_FS; do
    grep -q "^CONFIG_${flag}=y$" .config || { echo "Missing CONFIG_$flag" >&2; exit 1; }
done
make -s -j"$jobs" vmlinux
cp .config ../../mini.config
cp vmlinux ../../vmlinux-mini
