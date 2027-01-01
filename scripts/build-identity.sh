#!/bin/sh
# Linux x86-64, static so the helper can run before mounting a root disk.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
    --help) echo "Usage: $0"; exit 0 ;;
    "") ;;
    *) exit 2 ;;
esac
test "$(uname -sm)" = "Linux x86_64"
mkdir -p build
tmp=$(mktemp -d "$PWD/build/identity.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
blood=$(./scripts/setup.sh)
(cd guest/identity && "$blood" check && "$blood" lint && "$blood" test && "$blood" build --emit ir -o "$tmp/ir")
clang -static -O2 -Wno-override-module "$tmp/ir/"*.ll -lm -pthread -o build/refresh-identity
