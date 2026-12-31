#!/usr/bin/env python3
"""Check each CPU across pause and same-host restore without running a load test."""
import argparse
import os
from pathlib import Path
import runpy
import tempfile

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, count, read, supervisor = (
    fixture[name] for name in ("api", "check", "count", "read", "supervisor")
)


def visit(proc, n, expected):
    proc.stdin.write(b"t")
    reply = read(proc, b"\n").strip()
    check(reply == expected, ("guest CPU check", n, reply))


def run(binary, reference, n, snapshot):
    name = "Firecracker" if reference else "Bloodboxer"
    expected = f"{'AMD' if os.environ['BLOODBOXER_CPU'] == 'host' else 'Intel'} {n}".encode()
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"), initrd_path=str(ROOT / "commands.cpio"),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    config = dict(vcpu_count=n, mem_size_mib=256, smt=False)
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        state, ram = Path(tmp) / "state", Path(tmp) / "ram"
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/machine-config", config)
            api(sock, "/boot-source", boot)
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            visit(proc, n, expected)
            count(proc, 1)
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            if snapshot:
                api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                                   mem_file_path=str(ram)))
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            visit(proc, n, expected)
            count(proc, 2)
        print(name, n, "boot, CPU affinity and pause/resume passed", flush=True)
        if not snapshot:
            return
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(ram))))
            active = api(sock, "/machine-config", method="GET", status=200)
            check(active["vcpu_count"] == n and active["mem_size_mib"] == 256, active)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            # The restored guest must resume from the saved counter, before
            # the original process received the second increment.
            count(proc, 2)
            visit(proc, n, expected)
        print(name, n, "same-host restore and CPU affinity passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--vcpus", type=int, nargs="+", choices=range(1, 9), default=range(1, 9))
    parser.add_argument("--no-snapshot", action="store_true", help="check only boot and live pause/resume")
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("BLOODBOXER_"):
            del os.environ[key]
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    for n in args.vcpus:
        for binary, reference in ((args.firecracker, True), (args.binary, False)):
            run(binary.resolve(strict=True), reference, n, not args.no_snapshot)


if __name__ == "__main__":
    main()
