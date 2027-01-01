#!/bin/sh
# Use the same kernel, initramfs and command line for both test backends.
set -eu
case "${1:-}" in
    --help) echo "Usage: $0 --tcg | --kvm | --prepare | --kernel-only"; exit 0 ;;
    --tcg|--kvm|--prepare|--kernel-only) mode=$1 ;;
    *) echo "Usage: $0 --tcg | --kvm | --prepare | --kernel-only" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
if [ "$mode" = --kvm ] && { [ "$(uname -sm)" != "Linux x86_64" ] || [ ! -c /dev/kvm ]; }; then
    echo "Hardware test requires Linux x86-64 and /dev/kvm" >&2
    exit 1
fi
mkdir -p build
tmp=$(mktemp -d "$PWD/build/linux.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
kernel=$(awk '{print $2}' tests/kernel.sha256)
if [ ! -f "build/$kernel" ]; then
    curl -fsSL --retry 3 -o "$tmp/$kernel" "https://s3.amazonaws.com/spec.ccfc.min/firecracker-ci/v1.15/x86_64/$kernel"
    mv "$tmp/$kernel" "build/$kernel"
fi
if command -v sha256sum >/dev/null; then
    (cd build && sha256sum -c ../tests/kernel.sha256)
else
    (cd build && shasum -a 256 -c ../tests/kernel.sha256)
fi
if [ "$mode" = --kernel-only ]; then exit 0; fi
docker build --platform linux/amd64 --target build -t bloodboxer-tests:local .
run_guest() {
    docker run --rm --network none --platform linux/amd64 -v "$tmp:/work" -w /work \
        -v "$PWD/build/$kernel:/kernel:ro" "$@"
}
run_guest bloodboxer-tests:local cp /src/build/init /work/init
(cd "$tmp" && printf 'init\n' | cpio -o -H newc > init.cpio)
if [ "$mode" = --prepare ]; then
    # Keep the test host independent of Docker, the SDK and the source tree.
    dest=build/boot-fixture
    mkdir -p "$dest/scripts" "$dest/tests"
    run_guest bloodboxer-tests:local cp /src/build/bloodboxer /work/bloodboxer
    cp "$tmp/bloodboxer" "$tmp/init.cpio" "$dest/"
    cp "build/$kernel" "$dest/vmlinux"
    cp scripts/detect_cpu.py scripts/benchmark-boot.py scripts/test-api.py "$dest/scripts/"
    cp tests/reference-boot.json tests/cmdline tests/quiet-cmdline tests/minimal-cmdline tests/initcalls-cmdline "$dest/tests/"
    echo "Prepared $dest"
    exit 0
fi
cmdline=$(cat tests/cmdline)
if [ "$mode" = --tcg ]; then
    docker build -t bloodboxer-test-qemu:local - < tests/Dockerfile.tcg
    # The simulator exports RAM just before the first KVM_RUN, then checks
    # a synthetic UART read, write and reset independently of TCG.
    run_guest bloodboxer-tests:local python3 /src/tests/pause-policy.py /src/build/simulated /kernel init.cpio "$cmdline"
    output=$(run_guest -e BB_TEST_EXPORT=1 bloodboxer-tests:local \
        timeout 30 /src/build/simulated linux /kernel init.cpio "$cmdline")
    test "$output" = X
    output=$(printf AB | run_guest -i -e BLOODBOXER_CPU=intel-no-pmu -e BB_TEST_STDIN=1 bloodboxer-tests:local \
        timeout 30 /src/build/simulated linux-stdio /kernel init.cpio "$cmdline")
    test "$output" = X
    run_guest bloodboxer-tests:local timeout 30 /src/build/simulated \
        linux-block /kernel test-disk "$(cat tests/disk-cmdline)"
    docker run --rm --network none -v "$tmp:/work" -w /work -v "$PWD/tests:/tests:ro" \
        bloodboxer-test-qemu:local /tests/run-tcg.sh > "$tmp/console" || {
        cat "$tmp/console" >&2; exit 1
    }
else
    run_guest --device /dev/kvm bloodboxer-tests:local \
        timeout 60 /src/build/bloodboxer linux /kernel init.cpio "$cmdline" > "$tmp/console" || {
        cat "$tmp/console" >&2; exit 1
    }
fi
cat "$tmp/console"
grep -q 'System RAM' "$tmp/console"
grep -q 'Bloodboxer: init reached userspace' "$tmp/console"
grep -q 'Restarting system' "$tmp/console"
echo "Linux boot passed ($mode)"
