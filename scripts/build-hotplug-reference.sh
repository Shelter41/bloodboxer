#!/bin/sh
# Benchmark-only x86-64 GNU build for hosts with 39 physical address bits.
# The GNU target uses an empty seccomp filter. Use only in isolation.
set -eu
if [ "$#" != 1 ] || [ "$1" = --help ]; then
    echo "Usage: $0 FIRECRACKER_CHECKOUT"
    if [ "${1:-}" = --help ]; then exit 0; fi
    exit 2
fi
source=$(cd "$1" && pwd)
cd "$(dirname "$0")/.."
dest=$PWD/build/boot-fixture
mkdir -p "$dest"
work=$(mktemp -d "$PWD/build/reference.XXXXXX")
trap 'rm -rf "$work"' EXIT
# Export the v1.19.0 commit without changing the caller's checkout.
git -C "$source" archive 2877ca690fcb45557ec9322bd5cca36a5883d941 > "$work/source.tar"
cd "$work"
tar xf source.tar
python3 - <<'PY'
from pathlib import Path
p = Path("src/vmm/src/arch/x86_64/layout.rs")
before = "pub const MMIO64_MEM_SIZE: u64 = 256 << 30;"
s = p.read_text()
if s.count(before) != 1:
    raise SystemExit("Unexpected Firecracker address layout")
p.write_text(s.replace(before, before.replace("256", "128")))
PY
target=x86_64-unknown-linux-gnu
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$work/build/cargo_target}"
CARGO_PROFILE_RELEASE_LTO=thin cargo build --release --locked --target "$target" -p firecracker --bin firecracker
"${STRIP:-strip}" -o "$dest/firecracker-384" "$CARGO_TARGET_DIR/$target/release/firecracker"
echo "Test-only build (GNU, empty seccomp filter) written to $dest/firecracker-384"
