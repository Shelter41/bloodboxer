#!/usr/bin/env python3
"""Compare tracked and untracked snapshots on Linux KVM using a serial guest."""
import argparse
import errno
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
fixture = runpy.run_path(str(ROOT / "scripts/benchmark-smp.py"))
api, read, request, check, supervisor, elapsed = (
    fixture[k] for k in ("api", "read", "request", "check", "supervisor", "elapsed")
)


def transition(sock, phase):
    start = time.monotonic_ns()
    api(sock, "/vm", {"state": phase}, "PATCH")
    return elapsed(start)


def save(sock, root, name, diff, status=204):
    path = root / name
    start = time.monotonic_ns()
    api(sock, "/snapshot/create", dict(snapshot_type="Diff" if diff else "Full",
        snapshot_path=str(root / (name + ".state")), mem_file_path=str(path)), status=status)
    ms = elapsed(start)
    if status != 204:
        check(not path.exists(), "memory file left by failed save")
        return
    return dict(ms=ms, allocated_bytes=path.stat().st_blocks * 512, file_bytes=path.stat().st_size)


def overlay_fc(base, delta):
    # Firecracker diffs use sparse file offsets. Explicitly allocated
    # zeros must replace old bytes too. Use only a disposable base copy.
    with base.open("r+b") as output, delta.open("rb") as source:
        offset = 0
        while offset < delta.stat().st_size:
            try:
                offset = os.lseek(source.fileno(), offset, os.SEEK_DATA)
            except OSError as e:
                if e.errno == errno.ENXIO:
                    break
                raise
            end = os.lseek(source.fileno(), offset, os.SEEK_HOLE)
            output.seek(offset)
            source.seek(offset)
            while offset < end:
                data = source.read(min(1024**2, end - offset))
                check(data, "short Firecracker diff")
                output.write(data)
                offset += len(data)


def trial(binary, reference, tracking, boot, args):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sock = root / "api"
        snapshots = {}
        row = dict(snapshots=snapshots)
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/machine-config", dict(vcpu_count=args.vcpus, mem_size_mib=args.memory_mib,
                                             smt=False, track_dirty_pages=tracking))
            api(sock, "/boot-source", boot)
            start = time.monotonic_ns()
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            row["boot_ms"] = elapsed(start)
            cfg = api(sock, "/machine-config", method="GET", status=200)
            check(cfg["track_dirty_pages"] == tracking, "incorrect tracking state")
            check(request(proc, b"M") == b"64", "populate")
            row["pause_ms"] = transition(sock, "Paused")
            snapshots["base"] = save(sock, root, "base", False)
            # Drain any boot marks left by a Full on either implementation.
            if tracking:
                snapshots["prime"] = save(sock, root, "prime", True)
            transition(sock, "Resumed")
            proc.stdin.write(b"P")
            check(read(proc, b"+") == b"+", "ping")
            transition(sock, "Paused")
            snapshots["idle"] = save(sock, root, "idle", tracking)
            for name, token in [("rewrite", b"X"), ("zero", b"Y")]:
                transition(sock, "Resumed")
                row[name + "_guest_ms"] = int(request(proc, token)) / 1e6
                transition(sock, "Paused")
                snapshots[name] = save(sock, root, name, tracking)
            transition(sock, "Resumed")
            check(request(proc, b"V") == b"64", "zeroing")
            row["true_ms"] = []
            for _ in range(30):
                start = time.monotonic_ns()
                proc.stdin.write(b"A")
                check(read(proc, b"+") == b"+", "true")
                row["true_ms"].append(elapsed(start))
        backend = dict(backend_type="File", backend_path=str(root / ("base" if tracking else "zero")))
        if tracking:
            diffs = [str(root / name) for name in ("prime", "idle", "rewrite", "zero")]
            if reference:
                start = time.monotonic_ns()
                for path in diffs:
                    overlay_fc(root / "base", Path(path))
                row["merge_ms"] = elapsed(start)
            else:
                backend["diff_paths"] = diffs
        with supervisor(binary, sock, firecracker=reference) as clone:
            start = time.monotonic_ns()
            api(sock, "/snapshot/load", dict(snapshot_path=str(root / "zero.state"),
                                               resume_vm=True, mem_backend=backend))
            clone.stdin.write(b"P")
            check(read(clone, b"+") == b"+", "restored ping")
            row["load_to_ping_ms"] = elapsed(start)
            check(request(clone, b"V") == b"64", "stale data after restore")
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=8)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--memory-mib", type=int, default=1024)
    args = parser.parse_args()
    if args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs must be positive, memory 256–16384 MiB")
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    files = dict(bloodboxer=args.binary.resolve(strict=True), firecracker=args.firecracker.resolve(strict=True),
                 kernel=ROOT / "vmlinux", agent=ROOT / "commands.cpio")
    boot = dict(kernel_image_path=str(files["kernel"]), initrd_path=str(files["agent"]),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    names = ["bloodboxer", "firecracker", "bloodboxer-full", "firecracker-full"]
    samples = {key: [] for key in names}
    for i in range(args.runs + 1):
        for key in names:
            engine = key.split("-")[0]
            row = trial(files[engine], engine == "firecracker", "-" not in key, boot, args)
            if i:
                samples[key].append(row)
        names = names[1:] + names[:1]
    medians = {}
    for key, rows in samples.items():
        stats = {k: statistics.median(r[k] for r in rows) for k in rows[0]
                 if k.endswith("_ms") and k != "true_ms"}
        stats["true_ms"] = statistics.median(t for r in rows for t in r["true_ms"])
        for name in rows[0]["snapshots"]:
            stats[name + "_ms"] = statistics.median(r["snapshots"][name]["ms"] for r in rows)
        medians[key] = stats
    print(json.dumps(dict(host_kernel=platform.release(), vcpus=args.vcpus, memory_mib=args.memory_mib,
        cmdline=boot["boot_args"], sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k,p in files.items()},
        median=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
