#!/usr/bin/env python3
"""Measure a first restorable base and a final dirty cut, including guest work between them."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
tools = runpy.run_path(str(ROOT / "scripts/benchmark-persist.py"))
api, read, request, check, supervisor, start, submit, wait, save, transition, verify, overlay = (
    tools[k] for k in ("api", "read", "request", "check", "supervisor", "start", "submit", "wait",
                       "save", "transition", "verify", "overlay_fc")
)
now = time.monotonic_ns


def ping(proc):
    proc.stdin.write(b"P")
    check(read(proc, b"+") == b"+", "ping")


def finalize(sock, base, limit, expected=204):
    api(sock, "/snapshot/finalize", dict(directory=str(base), max_dirty_mib=limit), status=expected)


def trial(args, binary, mode, rewrite):
    fc = mode == "firecracker"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        sock, base = root / "api", root / "base"
        with supervisor(binary, sock, firecracker=fc) as proc:
            start(proc, sock, args)
            begin = now()
            transition(sock, "Paused")
            if fc:
                save(sock, root, "base", True)
                memory = base
            else:
                submit(sock, base)
                memory = base / "snapshot/memory"
            transition(sock, "Resumed")
            ping(proc)
            resumed = now()
            if rewrite:
                check(int(request(proc, b"X")) > 0, "rewrite")
            changed = now()
            if not fc:
                check(wait(sock) == "Complete", "base failed")
            cut = now()
            transition(sock, "Paused")
            if mode == "bloodboxer":
                finalize(sock, base, args.memory_mib)
                state, delta = base / "final/state", base / "final/delta"
            else:
                save(sock, root, "delta", True)
                state, delta = root / "delta.state", root / "delta"
            published = now()
            transition(sock, "Resumed")
            ping(proc)
            finished = now()
        layers = [delta]
        if fc:
            overlay(memory, delta)
            layers = []
        verify(binary, sock, state, memory, layers, fc)
        return dict(first_pause_ms=(resumed-begin)/1e6, rewrite_wall_ms=(changed-resumed)/1e6,
                    final_pause_ms=(finished-cut)/1e6, cut_to_save_ms=(published-cut)/1e6,
                    total_to_save_ms=(published-begin)/1e6, delta_bytes=delta.stat().st_blocks*512)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=12)
    parser.add_argument("--memory-mib", type=int, default=1024)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    args = parser.parse_args()
    if args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs must be positive, memory 256–16384 MiB")
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    modes = dict(bloodboxer=args.binary.resolve(), firecracker=args.firecracker.resolve(),
                 previous=args.before.resolve())
    names = list(modes)
    samples = {}
    for case in ("ping", "rewrite"):
        samples[case] = {k: [] for k in names}
        for i in range(args.runs + 1):
            for name in names:
                result = trial(args, modes[name], name, case == "rewrite")
                if i:
                    samples[case][name].append(result)
            names = names[1:] + names[:1]
    files = dict(modes, kernel=ROOT/"vmlinux", agent=ROOT/"commands.cpio", cmdline=ROOT/"tests/command-cmdline")
    print(json.dumps(dict(host_kernel=platform.release(), memory_mib=args.memory_mib, vcpus=args.vcpus,
                     sha256={k: hashlib.sha256(f.read_bytes()).hexdigest() for k, f in files.items()},
                     samples=samples), indent=2))


if __name__ == "__main__":
    main()
