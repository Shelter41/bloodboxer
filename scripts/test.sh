#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
./scripts/build.sh
blood=$(./scripts/setup.sh)
"$blood" check
"$blood" lint
"$blood" test
./tests/check-ownership.sh
build/bloodboxer --help
status=0
build/bloodboxer unknown 2>/dev/null || status=$?
test "$status" = 2
if [ "$(uname -sm)" = "Linux x86_64" ]; then
    ./scripts/check-reference.py build/bloodboxer
    ./scripts/test-api.py build/bloodboxer
    ./scripts/test-cow.py build/bloodboxer
    ./scripts/test-resize-client.py
    # Link the generated Blood IR against a test-only syscall translation unit.
    # Production always links kvm_linux.c directly.
    tmp=$(mktemp -d build/simulation.XXXXXX)
    trap 'rm -rf "$tmp"' EXIT
    "$blood" build --emit ir -o "$tmp/ir"
    clang -std=c11 -Wall -Wextra -Werror -O2 -c tests/simulated.c -o "$tmp/sim.o"
    clang -O2 -Wno-override-module "$tmp/ir/"*.ll "$tmp/sim.o" -lm -pthread -o build/simulated
    ./tests/check-simulation.sh build/simulated
    clang -std=c11 -Wall -Wextra -Werror -O2 -DCHECK_WAKEUPS tests/simulated.c -pthread -o "$tmp/wake"
    timeout 10 "$tmp/wake"
    clang -std=c11 -Wall -Wextra -Werror -O2 tests/smp.c -pthread -o "$tmp/smp"
    timeout 10 "$tmp/smp"
    clang -std=c11 -Wall -Wextra -Werror -O2 tests/hotplug.c -pthread -o "$tmp/protect"
    timeout 10 "$tmp/protect"
    clang -std=c11 -Wall -Wextra -Werror -O2 tests/pool.c -pthread -o "$tmp/pool"
    timeout 10 "$tmp/pool"
else
    echo "Linux syscall simulation skipped on $(uname -sm)"
fi
