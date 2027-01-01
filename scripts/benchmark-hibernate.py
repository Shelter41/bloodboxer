#!/usr/bin/env python3
"""Measure save-through-release and wake-through-command on an isolated KVM host."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import runpy
import statistics
import subprocess
import sys
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
test = runpy.run_path(str(ROOT / "scripts/test-lifecycle.py"))
api, read, count, check = (test[k] for k in ("api", "read", "count", "check"))
elapsed, pss = test["fixture"]["elapsed"], test["reclaim"]["pss"]
request = runpy.run_path(str(ROOT / "scripts/benchmark-commands.py"))["request"]


def start(stack, binary, sock, fc):
    sock.unlink(missing_ok=True)
    argv = [binary, "--api-sock", sock]
    if fc:
        argv += ["--log-path", "/dev/null"]
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    stack.callback(stop, proc)
    deadline = time.monotonic() + 5
    while not sock.exists():
        check(proc.poll() is None and time.monotonic() < deadline, "API startup failed")
        time.sleep(.0001)
    return proc


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
    proc.stdin.close()
    proc.stdout.close()


def run(binary, mode, fill, cpus):
    native = mode == "lifecycle"
    fc = mode == "firecracker"
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        sock, state, mem = root / "api", root / "state", root / "memory"
        proc = start(stack, binary, sock, fc)
        test["command_boot"](sock, proc, cpus=cpus)
        if native:
            api(sock, "/lifecycle", dict(test["plan"](root), idle_after_seconds=60,
                                         suspend_after_seconds=120, hibernate_after_seconds=180))
        count(proc, 1)
        if fill:
            proc.stdin.write(b"M")
            check(int(read(proc, b"\n")) == 64, "fill failed")
        request(proc.stdin, proc.stdout, "T")
        time.sleep(.1)
        active = pss(proc.pid)
        begin = time.monotonic_ns()
        if native:
            api(sock, "/lifecycle/hibernate", {})
        else:
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                                mem_file_path=str(mem)))
            stop(proc)
        save = elapsed(begin)
        if native:
            check(len(test["processes"](proc.pid)) == 1, "KVM child retained")
        sleeping = pss(proc.pid) if native else 0
        allocated = sum(f.stat().st_blocks * 512 for f in (state, mem))
        time.sleep(.1)
        begin = time.monotonic_ns()
        if native:
            api(sock, "/lifecycle/activity", {})
        else:
            proc = start(stack, binary, sock, fc)
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=True,
                                            mem_backend=dict(backend_type="File", backend_path=str(mem))))
        ready = elapsed(begin)
        wall, inner = request(proc.stdin, proc.stdout, "T")
        wake = elapsed(begin)
        count(proc, 2)
        if fill:
            proc.stdin.write(b"V")
            check(int(read(proc, b"\n")) == 64, "guest RAM mismatch")
        if native:
            check(not mem.exists() and not state.exists(), "stale hibernation files")
        proc.stdin.write(b"Q")
        check(proc.wait(timeout=5) == 0, "guest shutdown")
        return dict(mode=mode, fill_mib=fill, save_ms=save, ready_ms=ready, wake_ms=wake,
                    command_ns=wall, inner_ns=inner, active_pss_kib=active, asleep_pss_kib=sleeping,
                    snapshot_bytes=allocated)


def summarize(data):
    print("MiB mode          save p50/p95 ms    wake p50/p95 ms   active/asleep PSS MiB   snapshot MiB")
    for fill in (0, 64):
        for name in ("previous", "lifecycle", "firecracker"):
            rows = [r for r in data["rows"] if r["mode"] == name and r["fill_mib"] == fill]

            def median(k):
                return statistics.median(r[k] for r in rows)

            def times(k):
                p95 = sorted(r[k] for r in rows)[math.ceil(.95 * len(rows)) - 1]
                return f"{median(k):7.2f}/{p95:7.2f}"

            print(f"{fill:3} {name:12} {times('save_ms')}    {times('wake_ms')}    "
                  f"{median('active_pss_kib')/1024:8.2f}/{median('asleep_pss_kib')/1024:6.2f}         "
                  f"{median('snapshot_bytes')/2**20:.2f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--firecracker", type=Path)
    parser.add_argument("--runs", type=int, default=12)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        summarize(json.loads(args.summary.read_text()))
        return
    if not args.baseline or not args.firecracker or args.runs < 1:
        parser.error("supply --baseline, --firecracker and a positive run count")
    for k in list(os.environ):
        if k.startswith("BLOODBOXER_"):
            del os.environ[k]
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    modes = dict(previous=args.baseline.resolve(), lifecycle=args.binary.resolve(),
                 firecracker=args.firecracker.resolve())
    files = dict(modes, kernel=ROOT / "vmlinux", guest=ROOT / "commands.cpio")
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in files.items()}
    data = dict(kernel=platform.release(), hashes=hashes, vcpus=args.vcpus, memory_mib=256,
                cpu=benchmark_profile(), rows=[])
    for fill in (0, 64):
        order = list(modes)
        for trial in range(-1, args.runs):
            for mode in order:
                row = run(modes[mode], mode, fill, args.vcpus)
                if trial >= 0:
                    data["rows"].append(dict(row, trial=trial))
            print(fill, "MiB", trial, "verified", file=sys.stderr, flush=True)
            order = order[1:] + order[:1]
    print(json.dumps(data))


if __name__ == "__main__":
    main()
