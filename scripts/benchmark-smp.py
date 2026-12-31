#!/usr/bin/env python3
"""Verify CPU progress under load, pause and full restore on both VMMs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import select
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, elapsed, read, supervisor = (
    fixture[name] for name in ("api", "check", "elapsed", "read", "supervisor")
)


def request(proc, command):
    proc.stdin.write(command)
    return read(proc, b"\n").strip()


def progress(proc, previous):
    time.sleep(.08)
    current = list(map(int, request(proc, b"R").split()))
    check(len(previous) == len(current) and all(a < b for a, b in zip(previous, current)),
          ("pinned CPU stalled", previous, current))
    return current


def paused(proc, reference):
    # Verify the host-side execution threads stop consuming CPU. The API
    # process can sleep independently of its vCPUs, so inspect the VM pid.
    pid = proc.pid
    if not reference:
        pid, = subprocess.check_output(["ps", "--ppid", str(pid), "-o", "pid="], text=True).split()

    def ticks():
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])

    before = ticks()
    check(not select.select([proc.stdout], [], [], .08)[0], "guest output while paused")
    check(ticks() - before <= 1, "VMM still busy after pause")


def trial(binary, reference, boot, cpus, memory):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        state, ram = Path(tmp) / "state", Path(tmp) / "ram"
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=memory, smt=False))
            api(sock, "/boot-source", boot)
            start = time.monotonic_ns()
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            ready = elapsed(start)
            check(int(request(proc, b"O")) == cpus, "unexpected number of online CPUs")
            check(request(proc, b"L") == b"started", "start workers")
            before = progress(proc, [0] * cpus)
            start = time.monotonic_ns()
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            pause = elapsed(start)
            paused(proc, reference)
            start = time.monotonic_ns()
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                               mem_file_path=str(ram)))
            save = elapsed(start)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            progress(proc, before)
            check(request(proc, b"Z") == b"stopped", "stop workers")
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(ram))))
            active = api(sock, "/machine-config", method="GET", status=200)
            check(active["vcpu_count"] == cpus and active["mem_size_mib"] == memory, active)
            paused(proc, reference)
            start = time.monotonic_ns()
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            proc.stdin.write(b"P")
            check(read(proc, b"+") == b"+", "ping after resume")
            resume = elapsed(start)
            check(int(request(proc, b"O")) == cpus, "CPU count changed on restore")
            # Check twice so that ticks before the original pause cannot
            # mask a failure to run a secondary CPU after restore.
            after = progress(proc, progress(proc, before))
            check(request(proc, b"Z") == b"stopped", "stop restored workers")
        return dict(start_to_ready_ms=ready, pause_ms=pause, create_ms=save,
                    resume_to_ping_ms=resume, ticks_before=before, ticks_restored=after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), required=True)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs must be positive and memory must be 256–16384 MiB")
    files = dict(bloodboxer=args.binary.resolve(strict=True), firecracker=args.firecracker.resolve(strict=True),
                 kernel=args.kernel.resolve(strict=True), init=ROOT / "commands.cpio")
    boot = dict(kernel_image_path=str(files["kernel"]), initrd_path=str(files["init"]),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    samples = {"bloodboxer": [], "firecracker": []}
    names = list(samples)
    for i in range(args.runs + 1):
        for key in names:
            row = trial(files[key], key == "firecracker", boot, args.vcpus, args.memory_mib)
            if i:
                samples[key].append(row)
        names.reverse()
    medians = {k: {field: statistics.median(r[field] for r in rows)
                   for field in rows[0] if field.endswith("_ms")} for k, rows in samples.items()}
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "host"),
          vcpus=args.vcpus, memory_mib=args.memory_mib, cmdline=boot["boot_args"],
          sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
          median=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
