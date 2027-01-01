#!/usr/bin/env python3
"""Compare four simultaneous guests, two burst slots and an idle handoff."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixtures = runpy.run_path(str(ROOT / "scripts/test-memory-pool.py"))
reclaim = runpy.run_path(str(ROOT / "scripts/benchmark-reclaim.py"))
pss = reclaim["pss"]
auto, work, until, check, capacity = (fixtures[k] for k in ("auto", "work", "until", "check", "capacity"))
COUNT = 4


def trial(binary, mode, root, reporting):
    pooled, fc = mode == "pool", mode == "firecracker"
    pool = fixtures["budget"](root, 3072)
    socks = [root / f"vm{i}" for i in range(COUNT)]
    with ExitStack() as stack, ThreadPoolExecutor(COUNT) as workers:
        guests = []
        for sock in socks:
            if pooled:
                proc = stack.enter_context(fixtures["server"](binary, sock, pool))
            else:
                proc = stack.enter_context(auto["supervisor"](binary, sock, firecracker=fc))
            if reporting:
                auto["api"](sock, "/balloon", reclaim["CONFIG"])
            if pooled:
                fixtures["boot"](proc, sock, auto["CONFIG"])
            else:
                auto["start"](proc, sock, 1, "fixed" if fc else "auto")
            guests.append(proc)

        def snapshot():
            sizes = [1024] * COUNT if fc else [capacity(s) for s in socks]
            result = dict(guest_mib=sizes, pss_kib=sum(pss(p.pid) for p in guests))
            if pooled:
                result["pool"] = fixtures["status"](binary, pool)
                check(result["pool"]["charged_mib"] == sum(sizes) + COUNT * 128, result)
            return result

        def batch(indexes, cmd, held):
            start = time.monotonic_ns()
            list(workers.map(lambda i: work(guests[i], cmd, held), indexes))
            return round((time.monotonic_ns() - start) / 1e6, 3)

        def expanded():
            return [i for i, sock in enumerate(socks) if capacity(sock) >= 768]

        batch(range(COUNT), b"D", 64)
        initial = snapshot()
        load_ms = batch(range(COUNT), b"A", 416)
        if not fc:
            until(lambda: len(expanded()) == (2 if pooled else COUNT))
        if pooled:
            until(lambda: sum((auto["get"](s, auto["SCALE"])["sample"] or {}).get("growth_blocked", False)
                              for s in socks) == 2)
        loaded = snapshot()
        winners = expanded() if pooled else [0, 1]
        others = [i for i in range(COUNT) if i not in winners]
        batch(winners, b"D", 64)
        released = time.monotonic()
        if not fc:
            until(lambda: all(capacity(socks[i]) == 512 for i in winners)
                  and all(capacity(socks[i]) == 768 for i in others))
        handoff = round(1000 * (time.monotonic() - released), 3) if not fc else None
        batch(others, b"V", 416)
        batch(others, b"D", 64)
        time.sleep(3)
        final = snapshot()
        check(fc or final["guest_mib"] == [512] * COUNT, final)
        if reporting:
            time.sleep(4)
            final["settled_pss_kib"] = sum(pss(p.pid) for p in guests)
            check(final["settled_pss_kib"] < loaded["pss_kib"] - 512 * 1024, final)
        batch(range(COUNT), b"V", 64)
        return dict(mode=mode, initial=initial, loaded=loaded, load_ms=load_ms,
                    handoff_ms=handoff, idle=final)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path, help="previous Bloodboxer autoscaler")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--reporting", action="store_true", help="enable free-page reporting on every VMM")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("positive round count required")
    os.environ.pop("BLOODBOXER_MEMORY_POOL", None)
    binaries = dict(pool=args.binary, local=args.binary, firecracker=args.firecracker)
    if args.baseline:
        binaries["baseline"] = args.baseline
    files = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "autoscale.cpio",
                 cmdline=ROOT / "tests/command-cmdline")
    report = dict(kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
                  vcpus_per_vm=1, guests=COUNT, rounds=args.rounds, policy=auto["CONFIG"],
                  sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in files.items()}, trials=[])
    if args.reporting:
        report["balloon"] = reclaim["CONFIG"]
    for i in range(args.rounds):
        for mode in list(binaries)[::1 if i % 2 == 0 else -1]:
            with tempfile.TemporaryDirectory() as name:
                report["trials"].append(trial(binaries[mode].resolve(), mode, Path(name), args.reporting))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
