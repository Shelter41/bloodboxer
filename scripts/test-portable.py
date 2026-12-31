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


def vectors(proc, start):
    proc.stdin.write(b"y" if start else b"z")
    check(read(proc, b"\n").strip() == (b"started" if start else b"vectors ok"), "YMM15 mismatch")
    if start:
        # Give the control process time to sleep and its pinned worker
        # time to reclaim that CPU before pausing the VM.
        time.sleep(.08)


def vector_offsets(data, n):
    # Check both halves in the KVM records. A successful guest check alone
    # could mean the guest kernel had spilled every worker into guest RAM.
    stride = len(data) // n
    for i in range(n):
        marker = bytes(2 * (17 + 7 * i + j) for j in range(32))
        base = i * stride
        low = data.find(marker[:16], base, base + stride)
        xsave = low - (160 + 15 * 16)
        high = xsave + 576 + 15 * 16
        check(xsave >= base and high + 16 <= base + stride and data[high:high + 16] == marker[16:],
              ("missing live YMM15", i))
        check(data[xsave + 512] & 4 and data[xsave + 4100 + 16] == 7, ("missing YMM state", i))
        yield xsave


def incompatible(binary, state, ram, n, scratch, extra, profile):
    def rejected(path, **env):
        result = subprocess.run([binary, "restore", path, ram, *extra], env={**os.environ, **env},
                                timeout=5, stdin=subprocess.DEVNULL, capture_output=True)
        check(result.returncode == 1, ("accepted incompatible snapshot", env, result.stderr))
        return result.stderr

    error = rejected(state, BLOODBOXER_CPU="host", BLOODBOXER_TSC_KHZ="")
    check(b"CPU profile mismatch" in error, error)
    other = "portable-v1" if profile == "portable-v2" else "portable-v2"
    check(b"CPU profile mismatch" in rejected(state, BLOODBOXER_CPU=other), "wrong portable profile")
    data = state.read_bytes()
    check(int.from_bytes(data[8:16], "little") == (n << 32 | 3), "portable format")
    rate = int.from_bytes(data[48:52], "little")
    rejected(state, BLOODBOXER_TSC_KHZ=str(rate + 1))
    for malformed in ("", "v2:bad:0"):
        check(b"invalid BLOODBOXER_PEER" in rejected(state, BLOODBOXER_PEER=malformed), "bad probe")
    conflict = rejected(state, BLOODBOXER_PEER=f"avx2:fixed:{rate + 1}")
    check(b"incompatible peer" in conflict, "conflicting peer clock")
    if profile == "portable-avx2":
        last_xsave = list(vector_offsets(data, n))[-1]
        for offset in (512, 520, 832, 4100 + 16):
            broken = bytearray(data)
            broken[last_xsave + offset] |= 8
            scratch.write_bytes(broken)
            check(b"invalid portable AVX state" in rejected(scratch), "accepted invalid AVX state")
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
        if profile:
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
            if profile == "portable-avx2":
                vectors(proc, True)
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                               mem_file_path=str(ram)))
            if disk:
                shutil.copyfile(working, frozen)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            if profile == "portable-avx2":
                vectors(proc, False)
            count(proc, 2)
            if disk:
                disk_count(proc, b"2")
                disk_count(proc, b"3")
        record = state.read_bytes()
        detected = {b"BBP1": "portable-v1", b"BBP2": "portable-v2", b"BBPA": "portable-avx2"}.get(record[60:64])
        check(detected and (not profile or profile == detected), ("saved CPU profile", detected))
        profile = detected
        if profile == "portable-avx2":
            check(len(list(vector_offsets(record, n))) == n, "incomplete vector state")
        saved = dict(vcpus=n, before=before, sha256=digest, source=vendor(), profile=profile)
        if disk:
            disk_value(frozen, b"1")
            disk_value(working, b"3")
            saved["disk_sha256"] = disk_hash(frozen)
        meta.write_text(json.dumps(saved))
        khz = int.from_bytes(record[48:52], "little")
        print("Saved", profile, "ext4" if disk else "initramfs", n, "vCPUs on", vendor(), "at", khz, "kHz")
        return

    saved = json.loads(meta.read_text())
    check(saved["sha256"] == digest, "use the same VMM build")
    n = saved["vcpus"]
    profile = saved.get("profile", "portable-v1")
    check(profile in ("portable-v1", "portable-v2", "portable-avx2"), "unknown profile")
    # Restore uses only the state record. Never supply the source CPU settings.
    disk = "disk_sha256" in saved
    overrides = []
    if disk:
        check(disk_hash(frozen) == saved["disk_sha256"], "snapshot disk changed")
        shutil.copyfile(frozen, working)
        overrides.append(dict(drive_id="rootfs", path_on_host=str(working)))
    incompatible(binary, state, ram, n, sock.parent / "invalid", [working] if disk else [], profile)
    with supervisor(binary, sock) as proc:
        api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False, drive_overrides=overrides,
            mem_backend=dict(backend_type="File", backend_path=str(ram))))
        active = api(sock, "/machine-config", method="GET", status=200)
        check(active["vcpu_count"] == n and active["mem_size_mib"] == 256, active)
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        if profile == "portable-avx2":
            vectors(proc, False)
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
    parser.add_argument("--peer", help="destination probe-portable output for automatic selection on save")
    parser.add_argument("--disk", action="store_true", help="save a writable ext4 guest")
    parser.add_argument("--profile", choices=["portable-v1", "portable-v2", "portable-avx2"], help="CPU profile for save")
    args = parser.parse_args()
    if args.command == "restore" and (args.disk or args.profile or args.peer):
        parser.error("restore reads the profile and device configuration from guest.json")
    for key in list(os.environ):
        if key.startswith("BLOODBOXER_"):
            del os.environ[key]
    os.environ["BLOOD_THREADS"] = "2"
    if args.peer is not None:
        if not args.peer:
            parser.error("empty peer offer")
        os.environ["BLOODBOXER_PEER"] = args.peer
    if args.tsc_khz is not None:
        os.environ["BLOODBOXER_TSC_KHZ"] = str(args.tsc_khz)
    with tempfile.TemporaryDirectory() as tmp:
        exercise(args.command, args.directory.resolve(), args.vcpus, Path(tmp) / "api", args.disk,
                 args.profile or (None if args.peer else "portable-v2"))


if __name__ == "__main__":
    main()
