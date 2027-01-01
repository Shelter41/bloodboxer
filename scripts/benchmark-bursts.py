#!/usr/bin/env python3
"""Measure continuous growth and synchronized memory bursts on isolated x86-64 KVM."""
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
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
ref = runpy.run_path(str(ROOT / "scripts/benchmark-reservation.py"))
auto, check, work, until, capacity, get, status = (
    ref[k] for k in ("auto", "check", "work", "until", "capacity", "get", "status"))
STEPS = [(b"A", 416, 768), (b"B", 656, 1152), (b"E", 992, 1792),
         (b"F", 1552, 2688), (b"H", 2336, 4096), (b"I", 3072, 4096)]


def launch(stack, binary, fixed, sock, pool):
    context = auto["supervisor"](binary, sock, firecracker=True) if fixed else ref["server"](binary, sock, pool)
    p = stack.enter_context(context)
    ref["start"](p, sock, "fixed" if fixed else "elastic")
    return p


def ms(start):
    return round((time.monotonic() - start) * 1000, 3)


def continuous(binary, mode):
    fixed = mode == "fixed"
    with tempfile.TemporaryDirectory() as name, ExitStack() as stack:
        root = Path(name)
        sock = root / "vm"
        pool = ref["tools"]["budget"](root, 4224)
        p = launch(stack, binary, fixed, sock, pool)
        start = time.monotonic()
        result = dict(steps=[])
        for cmd, size, target in STEPS:
            row = dict(held_mib=size)
            result["steps"].append(row)
            p.stdin.write(cmd)
            reply = auto["receive"](p).strip()
            if reply == b"EXIT 9":
                check(mode == "previous", reply)
                result["outcome"] = "worker_killed"
                return result
            check(int(reply.split()[1]) == size, reply)
            if not fixed:
                deadline = time.monotonic() + 5
                while capacity(sock) != target and time.monotonic() < deadline:
                    time.sleep(.025)
                row["device"] = get(sock, auto["POOL"])
                row["pool"] = status(binary, pool)
                row["sample"] = get(sock, auto["SCALE"])["sample"]
            p.stdin.write(b"Z")
            zones = auto["receive"](p).strip()
            if zones == b"EXIT 9":
                check(mode == "previous", zones)
                result["outcome"] = "worker_killed"
                return result
            row["kernel_free_kib"], row["movable_free_kib"] = map(int, zones.split())
            row["elapsed_ms"] = ms(start)
            if not fixed and row["device"]["plugged_size_mib"] + 512 != target:
                check(mode == "previous", row)
                result["outcome"] = "incomplete_plug"
                return result
        result["verified"] = work(p, b"V", 3072)
        if not fixed:
            check(result["verified"]["guest_mib"] >= 4000, result)
        result["outcome"] = "verified"
        start = time.monotonic()
        work(p, b"D", 64)
        if not fixed:
            until(lambda: capacity(sock) == 512, 35)
            check(status(binary, pool)["charged_mib"] == 640, "burst not released")
        work(p, b"V", 64)
        result["release_ms"] = ms(start)
        return result


def bursts(binary, mode, count, grants):
    fixed = mode == "fixed"
    with tempfile.TemporaryDirectory() as name, ExitStack() as stack:
        root = Path(name)
        base = count * 640
        pool = ref["tools"]["budget"](root, base + grants * 256)
        socks = [root / f"vm{i}" for i in range(count)]
        guests = [launch(stack, binary, fixed, s, pool) for s in socks]
        workers = stack.enter_context(ThreadPoolExecutor(count))
        all_ids = list(range(count))

        def batch(ids, cmd, size):
            gate = threading.Barrier(len(ids), timeout=10)

            def run(i):
                gate.wait()
                before = time.monotonic()
                work(guests[i], cmd, size)
                return ms(before)
            return list(workers.map(run, ids))

        batch(all_ids, b"D", 64)
        result = dict(allocate_ms=batch(all_ids, b"A", 416))
        if not fixed:
            def settled():
                return (sum(capacity(s) == 768 for s in socks) == grants and
                        sum(bool((get(s, auto["SCALE"])["sample"] or {}).get("growth_blocked"))
                            for s in socks) == count - grants)
            until(settled, 20)
            report = status(binary, pool)
            check(report["charged_mib"] == base + grants * 256 and report["growth_waiting"], report)
            if mode == "current":
                check(report["waiting_members"] == count - grants and
                      report["waiting_mib"] == (count - grants) * 256, report)
            result["pool"] = report
        result["pss_kib"] = sum(ref["reclaim"]["pss"](p.pid) for p in guests)
        result["gzip_ms"] = batch(all_ids, b"G", 416)
        if fixed:
            batch(all_ids, b"D", 64)
        else:
            # Release only guests that received their grant. The remaining
            # guests keep every page until they too have grown to 768 MiB.
            remaining = set(all_ids)
            waves = []
            start = time.monotonic()
            while remaining:
                report = status(binary, pool)
                check(base <= report["charged_mib"] <= base + grants * 256, report)
                check(ms(start) < 60000, ("starved", remaining, report))
                ready = [i for i in sorted(remaining) if capacity(socks[i]) == 768]
                if not ready:
                    time.sleep(.1)
                    continue
                waves.append(dict(at_ms=ms(start), guests=ready, pool=report))
                batch(ready, b"D", 64)
                remaining.difference_update(ready)
            until(lambda: status(binary, pool)["charged_mib"] == base, 15)
            result.update(waves=waves, settled_ms=ms(start), final_pool=status(binary, pool))
            check(not result["final_pool"]["growth_waiting"], result)
        batch(all_ids, b"V", 64)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path, required=True, help="previous elastic Bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--guests", type=int, default=50)
    parser.add_argument("--grants", type=int, default=14)
    parser.add_argument("--runs", type=int, default=3, help="single-VM repetitions")
    args = parser.parse_args()
    if not 1 <= args.grants < args.guests <= 50 or args.runs < 1:
        parser.error("require 1 <= grants < guests <= 50 and positive runs")
    os.environ.pop("BLOODBOXER_MEMORY_POOL", None)
    binaries = dict(previous=args.baseline, current=args.binary, fixed=args.firecracker)
    files = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "reservation.cpio", cmdline=ROOT / "tests/command-cmdline")
    report = dict(host=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"), profile=ref["PROFILE"],
                  guests=args.guests, grants=args.grants, sha256={k: hashlib.sha256(v.read_bytes()).hexdigest()
                                                               for k, v in files.items()}, continuous={}, bursts={})
    for mode, path in binaries.items():
        binary = path.resolve(strict=True)
        report["continuous"][mode] = [continuous(binary, mode) for _ in range(args.runs)]
        report["bursts"][mode] = bursts(binary, mode, args.guests, args.grants)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
