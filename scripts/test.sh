#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/build.sh
blood=$(./scripts/setup.sh)
"$blood" check
"$blood" lint
"$blood" test
build/bloodboxer --help
status=0
build/bloodboxer unknown 2>/dev/null || status=$?
test "$status" = 2
if [ "$(uname -sm)" = "Linux x86_64" ]; then
    # Link the generated Blood IR against a test-only syscall translation unit.
    # Production always links kvm_linux.c directly.
    tmp=$(mktemp -d build/simulation.XXXXXX)
    trap 'rm -rf "$tmp"' EXIT
    "$blood" build --emit ir -o "$tmp/ir"
    clang -std=c11 -Wall -Wextra -Werror -O2 -c tests/simulated.c -o "$tmp/sim.o"
    clang -O2 -Wno-override-module "$tmp/ir/"*.ll "$tmp/sim.o" -lm -pthread -o build/simulated
    ./tests/check-simulation.sh build/simulated
else
    echo "Linux syscall simulation skipped on $(uname -sm)"
fi
