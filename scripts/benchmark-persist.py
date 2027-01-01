#!/usr/bin/env python3
"""Measure guest interruption separately from completion of a file snapshot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import statistics
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/benchmark-dirty.py"))
api, read, request, check, supervisor, save, transition, overlay_fc = (
    fixture[k] for k in ("api", "read", "request", "check", "supervisor", "save", "transition", "overlay_fc")
)


def submit(sock, directory, diff=False, status=202):
    api(sock, "/snapshot/async", dict(directory=str(directory), snapshot_type="Diff" if diff else "Full"), status=status)


def status(sock, directory=None):
    if directory is not None:
        return api(sock, "/snapshot/status", dict(directory=str(directory)), status=200)["state"]
    return api(sock, "/snapshot/status", method="GET", status=200)["state"]


def wait(sock, directory=None):
    end = time.monotonic() + 30
    while True:
        state = status(sock, directory)
        if state != "Pending":
            return state
        check(time.monotonic() < end, "snapshot completion timeout")
        time.sleep(.001)


def start(proc, sock, args):
    api(sock, "/machine-config", dict(vcpu_count=args.vcpus, mem_size_mib=args.memory_mib,
                                     smt=False, track_dirty_pages=True))
    api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"), initrd_path=str(ROOT / "commands.cpio"),
                                   boot_args=(ROOT / "tests/command-cmdline").read_text().strip()))
    api(sock, "/actions", dict(action_type="InstanceStart"))
    read(proc, b"BB_READY\n")
    check(request(proc, b"M") == b"64", "populate")


def verify(binary, sock, state, base, layers, reference=False):
    sock.unlink(missing_ok=True)
    with supervisor(binary, sock, firecracker=reference) as proc:
        backend = dict(backend_type="File", backend_path=str(base))
        if layers:
            backend["diff_paths"] = list(map(str, layers))
        api(sock, "/snapshot/load", dict(snapshot_path=str(state), mem_backend=backend, resume_vm=True))
        check(request(proc, b"V") == b"64", "restored guest memory")


def trial(args, binary, mode):
    ref, background = mode in ("firecracker", "firecracker-first-diff"), mode == "async"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        sock = root / "api"
        pairs = {}
        row = {}
        with supervisor(binary, sock, firecracker=ref) as proc:
            start(proc, sock, args)
            for name in ("full", "diff"):
                diff = name == "diff"
                if diff:
                    check(int(request(proc, b"X")) > 0, "rewrite")
                begin = time.monotonic_ns()
                transition(sock, "Paused")
                paused = time.monotonic_ns()
                if background:
                    submit(sock, root / name, diff)
                else:
                    api(sock, "/snapshot/create", dict(snapshot_type="Diff" if diff or mode == "firecracker-first-diff" else "Full",
                        snapshot_path=str(root / (name + ".state")), mem_file_path=str(root / name)))
                accepted = time.monotonic_ns()
                transition(sock, "Resumed")
                proc.stdin.write(b"P")
                check(read(proc, b"+") == b"+", "post-save ping")
                ping = time.monotonic_ns()
                if background:
                    check(wait(sock) == "Complete", "writer failed")
                    finished = time.monotonic_ns()
                    directory = root / name / "snapshot"
                    state, memory = directory / "state", directory / "memory"
                else:
                    finished = accepted
                    state, memory = root / (name + ".state"), root / name
                pairs[name] = (state, memory)
                row[name] = dict(pause_ms=(paused-begin)/1e6, accepted_ms=(accepted-paused)/1e6,
                                 interruption_ms=(ping-begin)/1e6, completion_ms=(finished-paused)/1e6,
                                 allocated_bytes=memory.stat().st_blocks * 512)
                if not diff:
                    # Include any marks left by Full in an untimed first delta.
                    transition(sock, "Paused")
                    save(sock, root, "prime", True)
                    transition(sock, "Resumed")
        state, base = pairs["full"]
        # A first Diff from boot must restore on its own before any merge.
        verify(binary, sock, state, base, [], ref)
        state, delta = pairs["diff"]
        layers = [root / "prime", delta]
        if ref:
            for layer in layers:
                overlay_fc(base, layer)
            layers = []
        verify(binary, sock, state, base, layers, ref)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--firecracker-first-diff", action="store_true",
                        help="also measure a tracked first Diff as the directly restorable base")
    parser.add_argument("--memory-mib", type=int, default=1024)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--runs", type=int, default=8)
    args = parser.parse_args()
    if args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs must be positive, memory 256–16384 MiB")
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    modes = {"async": args.binary, "sync": args.binary, "firecracker": args.firecracker}
    if args.firecracker_first_diff:
        modes["firecracker-first-diff"] = args.firecracker
    if args.before:
        modes["before"] = args.before
    names = list(modes)
    samples = {k: [] for k in names}
    for i in range(args.runs + 1):
        for name in names:
            result = trial(args, modes[name].resolve(strict=True), name)
            if i:
                samples[name].append(result)
        names = names[1:] + names[:1]
    med = {name: {case: {k: statistics.median(row[case][k] for row in rows) for k in rows[0][case]}
                  for case in ("full", "diff")} for name, rows in samples.items()}
    files = dict(modes, kernel=ROOT / "vmlinux", agent=ROOT / "commands.cpio")
    print(json.dumps(dict(host_kernel=platform.release(), memory_mib=args.memory_mib, vcpus=args.vcpus,
                     cmdline=(ROOT / "tests/command-cmdline").read_text().strip(),
                     sha256={k: hashlib.sha256(f.read_bytes()).hexdigest() for k, f in files.items()},
                     median=med, samples=samples), indent=2))


if __name__ == "__main__":
    main()
