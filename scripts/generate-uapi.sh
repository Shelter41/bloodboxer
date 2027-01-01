#!/bin/sh
# Linux headers are the source of truth. A change to the checked-in
# snapshot offsets still needs an explicit compatibility review.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
    --help) echo "Usage: $0 [--check]"; exit 0 ;;
    --check|"") ;;
    *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
esac
test "$(uname -sm)" = "Linux x86_64" || { echo "Requires x86-64 Linux headers" >&2; exit 1; }
mkdir -p build
tmp=$(mktemp -d build/uapi.XXXXXX)
trap 'rm -rf "$tmp"' EXIT
clang -std=c11 -Wall -Wextra -Werror tests/uapi.c -o "$tmp/uapi"
"$tmp/uapi" > "$tmp/uapi.blood"
if [ "${1:-}" = --check ]; then
    diff -u uapi.blood "$tmp/uapi.blood"
else
    mv "$tmp/uapi.blood" uapi.blood
fi
