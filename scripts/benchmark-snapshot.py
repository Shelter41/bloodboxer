#!/usr/bin/env python3
"""Compare Bloodboxer sparse/dense and Firecracker Full saves and API restores."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, count, elapsed, read, supervisor = (
    fixture[name] for name in ("api", "check", "count", "elapsed", "read", "supervisor")
)


@contextmanager
def seed(binary, sock, boot, capacity, huge="None", *, fc=False):
    with supervisor(binary, sock, firecracker=fc) as p:
        api(sock, "/machine-config", dict(vcpu_count=1, mem_size_mib=capacity, huge_pages=huge))
        api(sock, "/boot-source", boot)
        api(sock, "/actions", dict(action_type="InstanceStart"))
        read(p, b"BB_READY\n")
        count(p, 1)
        child = p.pid
        if not fc:
            child, = subprocess.check_output(["ps", "--ppid", str(p.pid), "-o", "pid="],
                                             text=True).split()
        yield p, child


def faults(child):
    fields = Path(f"/proc/{child}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[7])  # minflt, field 10


def save(sock, pair, mode, pid, capacity):
    state, ram = pair
    request = dict(snapshot_type="Full", snapshot_path=str(state), mem_file_path=str(ram))
    if mode == "Dense":
        request.update(memory_mode=mode)
    before = faults(pid)
    start = time.monotonic_ns()
    api(sock, "/snapshot/create", request)
    latency = elapsed(start)
    minor = faults(pid) - before
    stat = ram.stat()
    check(stat.st_size == (capacity << 20) + (0 if mode == "Firecracker" else 4096), "wrong RAM size")
    if mode != "Firecracker":
        with state.open("rb") as a, ram.open("rb") as b:
            check(a.read(40) == b.read(40), "mismatched generation")
    return dict(create_ms=latency, allocated_bytes=stat.st_blocks * 512, minor_faults=minor)


def high_fill_pages(ram):
    # Count full pages of the agent's fill pattern above the 3 GiB split.
    # A nonzero result plus the guest's V check exercises high RAM restore.
    pattern = b"\x5a" * 4096
    with ram.open("rb") as f:
        f.seek(4096 + (3072 << 20))
        return sum(chunk.count(pattern) for chunk in iter(lambda: f.read(1 << 20), b""))


def compare(dense, sparse):
    with dense.open("rb") as a, sparse.open("rb") as b:
        check(a.read(24) == b.read(24), "RAM format differs")
        # Only generation IDs at offsets 24..39 may differ.
        check(a.read(16) != b.read(16), "repeated generation")
        while True:
            chunk = a.read(1 << 20)
            check(chunk == b.read(1 << 20), "RAM data differs at chunk ending %d" % a.tell())
            if not chunk:
                return


def restore(binary, pair, mib, *, fc=False):
    state, ram = pair
    sock = state.with_suffix(".sock")
    payload = dict(snapshot_path=str(state), resume_vm=True,
                   mem_backend=dict(backend_type="File", backend_path=str(ram)))
    launch = time.monotonic_ns()
    with supervisor(binary, sock, firecracker=fc) as p:
        start = time.monotonic_ns()
        api(sock, "/snapshot/load", payload)
        p.stdin.write(b"P")
        check(read(p, b"+") == b"+", "restore ping failed")
        reply = time.monotonic_ns()
        count(p, 2)
        p.stdin.write(b"V")
        check(int(read(p, b"\n")) == mib, "guest memory verification failed")
    return dict(api_to_ping_ms=round((reply - start) / 1e6, 3),
                launch_to_ping_ms=round((reply - launch) / 1e6, 3))


def rotate(pairs, index):
    modes = list(pairs)
    offset = index % len(modes)
    return modes[offset:] + modes[:offset]


def summarize(samples):
    return {mode: {key: round(statistics.median(r[mode][key] for r in samples), 4)
                   for key in samples[0][mode]} for mode in samples[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--runs", type=int, default=6, help="measured rounds per level after one warm-up")
    parser.add_argument("--previous", type=Path, help="also check v1 compatibility in both directions")
    parser.add_argument("--time-previous", action="store_true",
                        help="include the previous sparse writer in all timed rotations")
    parser.add_argument("--memory-mib", type=int, default=256,
                        help="allow disk space for three simultaneous full snapshots")
    parser.add_argument("--first-only", action="store_true",
                        help="save and restore one fresh guest at a time, skipping simultaneous RAM files")
    args = parser.parse_args()
    if args.first_only and args.previous:
        parser.error("checking both directions with --previous requires repeated saves")
    capacity = args.memory_mib
    if not 256 <= capacity <= 16384:
        parser.error("--memory-mib must be between 256 and 16384")
    if args.time_previous and not args.previous:
        parser.error("--time-previous requires --previous")
    if args.runs < 1:
        parser.error("runs must be positive")
    binary = args.binary.resolve(strict=True)
    kernel = args.kernel.resolve(strict=True)
    init = ROOT / "commands.cpio"
    reference = args.firecracker.resolve(strict=True)
    files = dict(bloodboxer=binary, firecracker=reference, vmlinux=kernel, initramfs=init)
    boot = dict(kernel_image_path=str(kernel), initrd_path=str(init),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    results = []

    def report(first_save):
        print(json.dumps(dict(host_kernel=platform.release(), cmdline=boot["boot_args"],
            cpu_profile=os.getenv("BLOODBOXER_CPU", "host"), guest_bytes=capacity << 20,
            firecracker_version=subprocess.check_output([reference, "--version"], text=True).splitlines()[0],
            sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
            first_save=first_save, levels=results), indent=2))

    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        fc_sock = Path(tmp) / "reference"
        modes = ("Sparse", "Dense", "Firecracker")
        binaries = {"Sparse": binary, "Dense": binary, "Firecracker": reference}
        pairs = {m: (Path(tmp) / (m + ".state"), Path(tmp) / (m + ".ram")) for m in modes}
        if args.previous:
            previous = args.previous.resolve(strict=True)
            files.update(previous=previous)
            with seed(previous, sock, boot, capacity) as (_, child):
                api(sock, "/vm", {"state": "Paused"}, "PATCH")
                save(sock, pairs["Sparse"], "Sparse", child, capacity)
                api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            restore(binary, pairs["Sparse"], 0)
            for path in pairs["Sparse"]:
                path.unlink()
        if args.time_previous:
            binaries["Previous"] = previous
            pairs["Previous"] = (Path(tmp) / "Previous.state", Path(tmp) / "Previous.ram")
        # The first pass over guest RAM can fault in untouched anonymous
        # pages. Give each mode its own fresh VM to measure that cost fairly.
        first_save = {}
        for huge in ("None", "Transparent"):
            first = []
            for i in range(args.runs + 1):
                row = {}
                for m in rotate(pairs, i):
                    fc = m == "Firecracker"
                    path = fc_sock if fc else sock
                    with seed(binaries[m], path, boot, capacity, huge, fc=fc) as (_, child):
                        api(path, "/vm", {"state": "Paused"}, "PATCH")
                        row[m] = save(path, pairs[m], m, child, capacity)
                        api(path, "/vm", {"state": "Resumed"}, "PATCH")
                    row[m].update(restore(binaries[m], pairs[m], 0, fc=fc))
                    for path in pairs[m]:
                        path.unlink()
                if i:
                    first.append(row)
            first_save[huge] = dict(median=summarize(first), samples=first)
        if args.first_only:
            report(first_save)
            return
        # Save dense and sparse from the same paused guest. Other
        # executables get their own guests with the same fill pattern.
        with ExitStack() as stack:
            guests, targets = [], {}
            for mode in pairs:
                if mode == "Dense":
                    targets[mode] = targets["Sparse"]
                    continue
                path = Path(tmp) / (mode + ".api")
                proc, pid = stack.enter_context(seed(binaries[mode], path, boot, capacity, fc=mode == "Firecracker"))
                targets[mode] = (path, pid)
                guests.append((proc, path))
            for mib, cmd in ((0, b"V"), (64, b"M"), (160, b"H"), (208, b"F")):
                for proc, path in guests:
                    proc.stdin.write(cmd)
                    check(int(read(proc, b"\n")) == mib, "guest fill failed")
                    api(path, "/vm", {"state": "Paused"}, "PATCH")
                samples = []
                for i in range(args.runs + 1):
                    order = rotate(pairs, i)
                    row = {}
                    for m in order:
                        path, owner = targets[m]
                        row[m] = save(path, pairs[m], m, owner, capacity)
                    for m in order:
                        row[m].update(restore(binaries[m], pairs[m], mib, fc=m == "Firecracker"))
                    compare(pairs["Dense"][1], pairs["Sparse"][1])
                    if not i and capacity > 3072:
                        high_pages = high_fill_pages(pairs["Sparse"][1])
                    if args.previous and not i:
                        restore(previous, pairs["Sparse"], mib)
                    for pair in pairs.values():
                        for path in pair:
                            path.unlink()
                    if i:
                        samples.append(row)
                for _, path in guests:
                    api(path, "/vm", {"state": "Resumed"}, "PATCH")
                results.append(dict(filled_mib=mib, median=summarize(samples), samples=samples,
                                    **({"high_fill_pages": high_pages} if capacity > 3072 else {})))
        report(first_save)


if __name__ == "__main__":
    main()
