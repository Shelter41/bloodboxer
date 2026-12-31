#!/usr/bin/env python3
"""Check synthetic AMD CPUID on Intel KVM. No performance or migration claims."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
smp = runpy.run_path(str(ROOT / "scripts/benchmark-smp.py"))
api, check, paused, progress, read, request, supervisor = (
    smp[name] for name in ("api", "check", "paused", "progress", "read", "request", "supervisor")
)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    for key in list(os.environ):
        if key.startswith("BLOODBOXER_"):
            del os.environ[key]
    os.environ.update(BLOODBOXER_CPU="host", BLOOD_THREADS="2")
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"), initrd_path=str(ROOT / "commands.cpio"),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    # Only SMP rewrites the host topology. The synthetic CPUID model and
    # native Intel MSRs do not form a restorable machine.
    for n in range(2, 9):
        # Keep kernel logs off the worker protocol's serial stream.
        log = subprocess.check_output(
            [ROOT / "test-amd-topology", "linux", ROOT / "vmlinux", ROOT / "init.cpio",
             (ROOT / "tests/smp-cmdline").read_text().strip()],
            env={**os.environ, "BLOODBOXER_VCPUS": str(n)}, timeout=15)
        check(b"smpboot: CPU0: AMD" in log, "expected synthetic AMD CPU")
        check(any(line.endswith(b"smpboot: Max logical packages: 1") for line in log.splitlines()),
              "expected one socket")
        check(f"smpboot: Total of {n} processors activated".encode() in log, "CPU startup")
        check(b"Bloodboxer: init reached userspace" in log, "userspace")
        with tempfile.TemporaryDirectory() as tmp:
            sock = Path(tmp) / "api"
            with supervisor(ROOT / "test-amd-topology", sock) as proc:
                api(sock, "/machine-config", dict(vcpu_count=n, mem_size_mib=256, smt=False))
                api(sock, "/boot-source", boot)
                api(sock, "/actions", dict(action_type="InstanceStart"))
                read(proc, b"BB_READY\n")
                check(int(request(proc, b"O")) == n, "online CPU count")
                check(request(proc, b"L") == b"started", "start workers")
                before = progress(proc, [0] * n)
                api(sock, "/vm", {"state": "Paused"}, "PATCH")
                paused(proc, False, 80)
                api(sock, "/vm", {"state": "Resumed"}, "PATCH")
                progress(proc, progress(proc, before))
                check(request(proc, b"Z") == b"stopped", "stop workers")
        print(f"Verified AMD CPUID, one socket and pinned workers across pause on {n} vCPUs")


if __name__ == "__main__":
    main()
