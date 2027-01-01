#!/bin/sh
# Mutate a disposable copy of the real launcher. Check the diagnostic too,
# so a compiler or dependency failure cannot satisfy these negative tests.
set -eu
cd "$(dirname "$0")/.."
blood=$(./scripts/setup.sh)
tmp=$(mktemp -d "$PWD/build/ownership.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
cp ./*.blood ./*.h kvm_linux.c "$tmp/"
reject() {
    file=${3:-main.blood}
    sed "$1" "$file" > "$tmp/$file"
    if (cd "$tmp" && "$blood" check) > "$tmp/log" 2>&1 ||
        ! grep -q "rejected $2:" "$tmp/log"; then
        cat "$tmp/log" >&2
        echo "Expected $2 for $1" >&2
        exit 1
    fi
    cp "$file" "$tmp/$file"
}
for owner in device memory bitmap machine processor run_page ap page disk_owner socket_owner input_owner tap_owner pool_owner; do
    reject "/defer .*move $owner)/d" linear_not_consumed
    reject "/defer .*move $owner)/p" use_after_move
done
for owner in origin directory target; do
    reject "/defer close_handle(move $owner)/d" linear_not_consumed cow.blood
    reject "/defer close_handle(move $owner)/p" use_after_move cow.blood
done
for owner in line tx quit; do
    reject "/defer close_handle(move $owner)/d" linear_not_consumed device_io.blood
    reject "/defer close_handle(move $owner)/p" use_after_move device_io.blood
done
for owner in meta backing; do
    for pattern in "defer close_handle(move $owner)" "finish_file(move $owner,"; do
        reject "/$pattern/d" linear_not_consumed snapshot.blood
        reject "/$pattern/p" use_after_move snapshot.blood
    done
done
for owner in parent job; do
    reject "/defer close_handle(move $owner)/d" linear_not_consumed persistence.blood
    reject "/defer close_handle(move $owner)/p" use_after_move persistence.blood
done
echo "Compiler rejected missing and duplicate cleanup for KVM, devices and snapshot files"
