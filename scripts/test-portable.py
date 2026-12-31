#!/usr/bin/env python3
"""Save or restore a trusted synthetic guest with a portable CPU profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import time

from detect_cpu import vendor

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, count, read, supervisor = (
    fixture[name] for name in ("api", "check", "count", "read", "supervisor")
)


def verify_guest(proc, n, command):
    proc.stdin.write(b"t")
    result = read(proc, b"\n").strip()
    check(result == f"Intel {n}".encode(), ("portable topology", result))
    proc.stdin.write(command)
    check(read(proc, b"\n") == b"64\n", "64 MiB memory pattern")


def disk_count(proc, expected):
    proc.stdin.write(b"D")
    check(read(proc, expected) == expected, "guest disk counter")


def disk_value(path, expected):
    # Check the ext4 bytes outside the guest. The restored page cache
    # alone could make a stale disk appear correct.
    value = subprocess.check_output(["debugfs", "-R", "cat /snapshot-counter", path],
                                    stderr=subprocess.PIPE, timeout=5)
    check(value == expected, ("ext4 disk counter", expected, value))


def disk_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def incompatible(binary, state, ram, n, scratch, extra):
    def rejected(path, **env):
        result = subprocess.run([binary, "restore", path, ram, *extra], env={**os.environ, **env},
                                timeout=5, stdin=subprocess.DEVNULL, capture_output=True)
        check(result.returncode == 1, ("accepted incompatible snapshot", env, result.stderr))
        return result.stderr

    error = rejected(state, BLOODBOXER_CPU="host", BLOODBOXER_TSC_KHZ="")
    check(b"CPU profile mismatch" in error, error)
    other = "portable-v1" if os.environ["BLOODBOXER_CPU"] == "portable-v2" else "portable-v2"
    check(b"CPU profile mismatch" in rejected(state, BLOODBOXER_CPU=other), "wrong portable profile")
    data = state.read_bytes()
    check(int.from_bytes(data[8:16], "little") == (n << 32 | 3), "portable format")
    rate = int.from_bytes(data[48:52], "little")
    rejected(state, BLOODBOXER_TSC_KHZ=str(rate + 1))
    # Exercise count, model and profile mismatches on the final CPU too.
    # Only mutate disposable copies, never the received snapshot.
    last = len(data) - len(data) // n
    for offset in (8, last + 52, last + 56, last + 60):
        broken = bytearray(data)
        broken[offset] ^= 1
        scratch.write_bytes(broken)
        rejected(scratch)


def exercise(command, directory, n, sock, disk, profile):
    binary = ROOT / "bloodboxer"
    state, ram = directory / "state", directory / "memory"
    meta = directory / "guest.json"
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    frozen = directory / "root.ext4"
    working = sock.parent / "working.ext4"
    if command == "save":
        os.environ["BLOODBOXER_CPU"] = profile
        directory.mkdir(mode=0o700)
        with supervisor(binary, sock) as proc:
            api(sock, "/machine-config", dict(vcpu_count=n, mem_size_mib=256, smt=False))
            cmdline = ROOT / "tests" / ("disk-cmdline" if disk else "command-cmdline")
            boot = dict(kernel_image_path=str(ROOT / "vmlinux"), boot_args=cmdline.read_text().strip())
            if not disk:
                boot["initrd_path"] = str(ROOT / "commands.cpio")
            api(sock, "/boot-source", boot)
            if disk:
                shutil.copyfile(ROOT / "portable.ext4", working)
                api(sock, "/drives/rootfs", dict(drive_id="rootfs", path_on_host=str(working),
                                                 is_root_device=True, is_read_only=False))
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            verify_guest(proc, n, b"M")
            if disk:
                disk_count(proc, b"1")
            before = count(proc, 1)
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                               mem_file_path=str(ram)))
            if disk:
                shutil.copyfile(working, frozen)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            count(proc, 2)
            if disk:
                disk_count(proc, b"2")
                disk_count(proc, b"3")
        saved = dict(vcpus=n, before=before, sha256=digest, source=vendor(), profile=profile)
        if disk:
            disk_value(frozen, b"1")
            disk_value(working, b"3")
            saved["disk_sha256"] = disk_hash(frozen)
        meta.write_text(json.dumps(saved))
        khz = int.from_bytes(state.read_bytes()[48:52], "little")
        print("Saved", profile, "ext4" if disk else "initramfs", n, "vCPUs on", vendor(), "at", khz, "kHz")
        return

    saved = json.loads(meta.read_text())
    check(saved["sha256"] == digest, "use the same VMM build")
    n = saved["vcpus"]
    profile = saved.get("profile", "portable-v1")
    check(profile in ("portable-v1", "portable-v2"), "unknown profile")
    os.environ["BLOODBOXER_CPU"] = profile
    disk = "disk_sha256" in saved
    overrides = []
    if disk:
        check(disk_hash(frozen) == saved["disk_sha256"], "snapshot disk changed")
        shutil.copyfile(frozen, working)
        overrides.append(dict(drive_id="rootfs", path_on_host=str(working)))
    incompatible(binary, state, ram, n, sock.parent / "invalid", [working] if disk else [])
    with supervisor(binary, sock) as proc:
        api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False, drive_overrides=overrides,
            mem_backend=dict(backend_type="File", backend_path=str(ram))))
        active = api(sock, "/machine-config", method="GET", status=200)
        check(active["vcpu_count"] == n and active["mem_size_mib"] == 256, active)
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        start = count(proc, 2)
        check(start >= saved["before"], "guest monotonic clock went backwards")
        verify_guest(proc, n, b"V")
        # A TSC running at the destination host rate may appear monotonic
        # yet advance too quickly or too slowly.
        first = count(proc, 3)
        then = time.monotonic_ns()
        time.sleep(.25)
        elapsed = count(proc, 4) - first
        wall = time.monotonic_ns() - then
        check(.90 < elapsed / wall < 1.10, ("guest clock drift", elapsed, wall))
        if disk:
            disk_count(proc, b"2")
        proc.stdin.write(b"A")
        check(read(proc, b"+") == b"+", "exec after restore")
    if disk:
        disk_value(working, b"2")
        check(disk_hash(frozen) == saved["disk_sha256"], "restore modified the frozen disk")
    print("Restored", profile, "ext4" if disk else "initramfs", n, "vCPUs from", saved["source"], "on", vendor(),
          "with CPU affinity, memory, counter, clock and exec intact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["save", "restore"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=1, help="CPU count for save")
    parser.add_argument("--tsc-khz", type=int, help="match a target without TSC scaling")
    parser.add_argument("--disk", action="store_true", help="save a writable ext4 guest")
    parser.add_argument("--profile", choices=["portable-v1", "portable-v2"], help="CPU profile for save")
    args = parser.parse_args()
    if args.command == "restore" and (args.disk or args.profile):
        parser.error("restore reads the profile and device configuration from guest.json")
    for key in list(os.environ):
        if key.startswith("BLOODBOXER_"):
            del os.environ[key]
    os.environ["BLOOD_THREADS"] = "2"
    if args.tsc_khz is not None:
        os.environ["BLOODBOXER_TSC_KHZ"] = str(args.tsc_khz)
    with tempfile.TemporaryDirectory() as tmp:
        exercise(args.command, args.directory.resolve(), args.vcpus, Path(tmp) / "api", args.disk, args.profile or "portable-v2")


if __name__ == "__main__":
    main()
