#!/usr/bin/env python3
"""Exercise live guest CPU changes and paused restore on an isolated x86-64 KVM host."""
import argparse
import os
from pathlib import Path
import runpy
import tempfile

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
load = runpy.run_path(str(ROOT / "scripts/benchmark-density.py"))
smp = runpy.run_path(str(ROOT / "scripts/benchmark-smp.py"))
api, check, supervisor = smp["api"], smp["check"], smp["supervisor"]


def verify_quota(binary, parent):
    # This subtree is ours. Never alter limits on the caller's cgroup.
    group = Path(tempfile.mkdtemp(prefix="bb-test-", dir=parent))
    try:
        (group / "cgroup.subtree_control").write_text("+cpu")
        (group / "cpu.max").write_text("250000 100000")
        with load["guest"](binary, "auto", group, 8, 8, 2):
            pass
        (group / "cpu.max").write_text("50000 100000")
        with load["guest"](binary, "auto", group, 8, 8, 1):
            pass
    finally:
        group.rmdir()
    print("Inherited and fractional quotas passed")


def verify_restore(binary, reference):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        state, ram = Path(tmp) / "state", Path(tmp) / "ram"
        cmd = (ROOT / "tests/command-cmdline").read_text().strip()
        os.environ["BLOODBOXER_ONLINE_VCPUS"] = "2"
        if reference:
            cmd = "maxcpus=2 " + cmd
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/machine-config", dict(vcpu_count=8, mem_size_mib=256, smt=False))
            api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
                initrd_path=str(ROOT / "commands.cpio"), boot_args=cmd))
            api(sock, "/actions", dict(action_type="InstanceStart"))
            smp["read"](proc, b"BB_READY\n")
            for key, expected in [(b"I", b"8"), (b"O", b"2"), (b"J", b"done"), (b"O", b"4")]:
                check(smp["request"](proc, key) == expected, ("resize", key))
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                               mem_file_path=str(ram)))
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        # A new boot setting must never rewrite the saved guest mask.
        os.environ["BLOODBOXER_ONLINE_VCPUS"] = "1"
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(ram))))
            check(api(sock, "/machine-config", method="GET", status=200)["vcpu_count"] == 8,
                  "configured CPU maximum changed")
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            for key, expected in [(b"O", b"4"), (b"j", b"done"), (b"O", b"2"), (b"L", b"started")]:
                check(smp["request"](proc, key) == expected, ("restore", key))
            smp["progress"](proc, [0, 0])
            check(smp["request"](proc, b"Z") == b"stopped", "stop")
    print(binary.name, "8 present, 2 online, grew to 4, restored at 4 and shrank to 2")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True, help="delegated cgroup with cpu enabled for children")
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("BLOODBOXER_"):
            del os.environ[key]
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    bb = args.binary.resolve(strict=True)
    load["verify"](bb, args.parent.resolve(strict=True))
    verify_quota(bb, args.parent.resolve(strict=True))
    verify_restore(bb, False)
    verify_restore(args.firecracker.resolve(strict=True), True)


if __name__ == "__main__":
    main()
