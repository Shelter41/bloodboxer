#!/bin/sh
# Run from a temporary directory containing the simulator's RAM dump.
set -eu
read -r gdt limit root entry params bytes < registers
nasm -f bin -DGDT="$gdt" -DLIMIT="$limit" -DROOT="$root" -DENTRY="$entry" \
    -DPARAMS="$params" "$(dirname "$0")/reset.asm" -o reset.bin
timeout 60 qemu-system-x86_64 -machine pc,accel=tcg -cpu max -icount shift=3,sleep=off -m "$((bytes / 1048576))" \
    -nodefaults -no-reboot -display none -serial stdio -bios reset.bin \
    -device loader,file=low.bin,addr=0,force-raw=on \
    -device loader,file=high.bin,addr=0x100000,force-raw=on
