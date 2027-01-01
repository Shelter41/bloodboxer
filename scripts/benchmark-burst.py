#!/usr/bin/env python3
"""Compare persistent command latency on an isolated eight-thread KVM host."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
density = runpy.run_path(str(ROOT / "scripts/benchmark-density.py"))
check, guest, exchange = (density[name] for name in ("check", "guest", "exchange"))


def wait_for(path, value):
    start = time.monotonic()
    while path.read_text().strip() != value:
        if time.monotonic() - start > 5:
            raise TimeoutError(f"{path} expected {value}, got {path.read_text()}")
        time.sleep(.01)
    return round((time.monotonic() - start) * 1000, 1)


@contextmanager
def govern(binary, group, base, weight):
    maximum, shares = group / "cpu.max", group / "cpu.weight"
    original = maximum.read_text(), shares.read_text()
    with subprocess.Popen([binary, "cpu-burst", group, str(base), str(weight)]) as process:
        try:
            wait_for(shares, str(weight))
            yield process
        finally:
            process.terminate()
            check(process.wait(timeout=3) == 0, "controller stopped unexpectedly")
            check(original == (maximum.read_text(), shares.read_text()), "limits not restored")


def spare(binary, mode, adaptive, args):
    # Compare a fixed base with permission to borrow the other two CPUs.
    # Run the command inside the loaded guest, with no noisy neighbours.
    with ExitStack() as stack:
        vm = stack.enter_context(guest(binary, mode, args.parent, 4, 4, 4))
        stream, group, _ = vm
        maximum = group / "cpu.max"
        limit = (400 if adaptive else args.base) * args.period // 100
        expected = f"{limit} {args.period}"
        maximum.write_text(expected)
        if adaptive:
            stack.enter_context(govern(args.binary, group, args.base, args.weight))
        check(exchange(stream, b"L") == b"started", "load")
        time.sleep(.8)
        row = density["sample"]([vm], [vm], 4, args.count, 1.5)
        check(maximum.read_text().strip() == expected, "unexpected host demand")
        check(exchange(stream, b"Z") == b"stopped", "stop")
        row.update(cut_ms=None, release_ms=None, quota=expected)
        return row


def contention(binary, mode, adaptive, args):
    with ExitStack() as stack:
        background = Path(tempfile.mkdtemp(prefix="bb-workers-", dir=args.parent))
        stack.callback(background.rmdir)
        maximum = background / "cpu.max"
        ceiling = f"{8 * args.period} {args.period}"
        maximum.write_text(ceiling)
        (background / "cgroup.subtree_control").write_text("+cpu")
        target = stack.enter_context(guest(binary, mode, args.parent, 2, 2, 2))
        busy = [stack.enter_context(guest(binary, mode, background, 4, 4, 4)) for _ in range(9)]
        if adaptive:
            controller = stack.enter_context(govern(args.binary, background, args.base, args.weight))
        time.sleep(.8)
        check(maximum.read_text().strip() == ceiling, "no idle burst")
        for stream, _, _ in busy:
            check(exchange(stream, b"L") == b"started", "load")
        limited = f"{args.base * args.period // 100} {args.period}"
        cut = wait_for(maximum, limited) if adaptive else None
        time.sleep(.5)
        row = density["sample"]([target, *busy], busy, 4, args.count, 1.5)
        row.update(cut_ms=cut, quota=maximum.read_text().strip())
        if adaptive:
            check(controller.poll() is None and row["quota"] == limited, "limit lost")
        for stream, _, _ in busy:
            check(exchange(stream, b"Z") == b"stopped", "stop")
        row["release_ms"] = wait_for(maximum, ceiling) if adaptive else None
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "baseline", "firecracker", "parent"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--spare", action="store_true", help="single busy VM, static base versus up to four CPUs")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--period", type=int, choices=(1000, 10000, 100000), default=10000)
    parser.add_argument("--base", type=int, default=750)
    parser.add_argument("--weight", type=int, default=25)
    args = parser.parse_args()
    check(len(os.sched_getaffinity(0)) == 8, "eight logical CPUs required")
    check(args.runs > 0 and args.count > 0 and args.base * args.period >= 100000 and args.base < 800 and 1 <= args.weight < 100,
          "invalid benchmark settings")
    if args.spare and args.base >= 400:
        parser.error("--spare requires --base below 400")
    files = {k: getattr(args, k).resolve() for k in ("binary", "baseline", "firecracker")}
    files.update(kernel=ROOT / "vmlinux", guest=ROOT / "commands.cpio")
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in files.items()}
    args.binary = files["binary"]
    data = dict(kernel=platform.release(), hashes=hashes, spare=args.spare, period=args.period, base=args.base, weight=args.weight, rows=[])
    cases = [("baseline", False), ("binary", True), ("firecracker", False),
             ("binary", False), ("firecracker", True)]
    for run in range(args.runs):
        for name, adaptive in cases:
            mode = "firecracker" if name == "firecracker" else "fixed"
            row = (spare if args.spare else contention)(files[name], mode, adaptive, args)
            row.update(run=run, vmm=name, adaptive=adaptive)
            data["rows"].append(row)
            print(run, name, adaptive, row["cut_ms"], row["release_ms"],
                  round(sum(row["million_increments_per_second"])), file=sys.stderr, flush=True)
        cases = cases[2:] + cases[:2]
    print(json.dumps(data))


if __name__ == "__main__":
    main()
