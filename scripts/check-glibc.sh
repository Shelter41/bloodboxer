#!/bin/sh
# Fail when an executable needs a newer glibc than the given version.
set -eu
[ "$#" = 2 ] || { echo "Usage: $0 BINARY MAX_GLIBC" >&2; exit 2; }
needs=$(objdump -p "$1" | grep -o 'GLIBC_[0-9A-Z_.]*' | sort -uV)
# ABI markers such as GLIBC_ABI_DT_RELR (2.36) have no number to compare.
if echo "$needs" | grep GLIBC_ABI_; then echo "$1 needs a newer glibc ABI" >&2; exit 1; fi
newest=$(echo "$needs" | sed -n 's/^GLIBC_\([0-9]\)/\1/p' | tail -1)
[ -n "$newest" ] || { echo "No glibc versions found in $1" >&2; exit 1; }
if [ "$(printf '%s\n%s\n' "$newest" "$2" | sort -V | tail -1)" != "$2" ]; then
    echo "$1 needs glibc $newest, newer than $2" >&2; exit 1
fi
echo "Needs glibc $newest or newer"
