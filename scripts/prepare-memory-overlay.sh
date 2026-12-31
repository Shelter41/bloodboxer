#!/bin/sh
# Stage a rootfs overlay for a systemd guest. Never install on the build host.
set -eu
cd "$(dirname "$0")/.."
./scripts/build-memory-reporter.sh
root=build/memory-overlay
units=$root/etc/systemd/system
mkdir -p "$units/multi-user.target.wants" "$root/usr/local/sbin"
install -m 755 build/memory-reporter "$root/usr/local/sbin/bloodboxer-memory"
install -m 644 guest/bloodboxer-memory.service "$units/"
ln -sf ../bloodboxer-memory.service "$units/multi-user.target.wants/bloodboxer-memory.service"
echo "Prepared Linux guest files under $root"
