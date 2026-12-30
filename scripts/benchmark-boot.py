#!/usr/bin/env python3
"""Compare process start to the first userspace marker on a local KVM test host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import selectors
import statistics
import subprocess
import tempfile
import time

TESTS = Path(__file__).resolve().parents[1] / "tests"
READY = b"Bloodboxer: init reached userspace"


def measure(argv, work):
    log = bytearray()
    ready = None
    start = time.monotonic_ns()
    deadline = start + 30_000_000_000
    with subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    left = (deadline - time.monotonic_ns()) / 1e9
                    if left <= 0 or not poll.select(left):
                        raise TimeoutError("guest console stalled")
                    data = os.read(proc.stdout.fileno(), 16384)
                    if not data:
                        break
                    log.extend(data)
                    if len(log) > 2**20:
                        raise RuntimeError("guest console limit exceeded")
                    if ready is None and READY in log:
                        ready = time.monotonic_ns()
            rc = proc.wait(timeout=max(0, (deadline - time.monotonic_ns()) / 1e9))
        finally:
            if proc.poll() is None:
                proc.kill()
    if rc or ready is None or b"System RAM" not in log or b"Restarting system" not in log:
        raise RuntimeError(f"invalid boot (exit {rc}): {log[-800:]!r}")
    return round((ready - start) / 1e6, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bloodboxer", "firecracker", "kernel", "initramfs"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--baseline", type=Path, help="optional earlier Bloodboxer binary")
    parser.add_argument("--runs", type=int, default=10, help="measured boots per binary")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    paths = {k: v.resolve(strict=True) for k, v in vars(args).items() if isinstance(v, Path)}
    cmdline = (TESTS / "cmdline").read_text().strip()
    config = json.loads((TESTS / "reference-boot.json").read_text())
    config["boot-source"]["boot_args"] = cmdline
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "vmlinux").symlink_to(paths["kernel"])
        (work / "init.cpio").symlink_to(paths["initramfs"])
        (work / "boot.json").write_text(json.dumps(config))
        guest = ["linux", "vmlinux", "init.cpio", cmdline]
        commands = {
            "bloodboxer": [paths["bloodboxer"], *guest],
            "firecracker": [paths["firecracker"], "--no-api", "--config-file", "boot.json"],
        }
        if args.baseline:
            commands["baseline"] = [paths["baseline"], *guest]
        samples = {name: [] for name in commands}
        names = list(commands)
        # Warm file caches once, then rotate the starting position each round.
        for i in range(args.runs + 1):
            for name in names:
                elapsed = measure(commands[name], work)
                if i:
                    samples[name].append(elapsed)
            names = names[1:] + names[:1]
    print(json.dumps({
        "host_kernel": platform.release(),
        "cmdline": cmdline,
        "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
        "process_to_init_ms": samples,
        "median_ms": {k: statistics.median(v) for k, v in samples.items()},
    }, indent=2))


if __name__ == "__main__":
    main()
