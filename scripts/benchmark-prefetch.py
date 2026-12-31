#!/usr/bin/env python3
"""Measure snapshot load through the first completed serial command on Linux KVM."""
import argparse
import ctypes
import hashlib
import json
import mmap
import os
from pathlib import Path
import platform
import runpy
import statistics
import struct
import subprocess
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/benchmark-dirty.py"))
api, read, request, check, supervisor, elapsed, save, transition = (
    fixture[k] for k in ("api", "read", "request", "check", "supervisor", "elapsed", "save", "transition")
)


def evict(memory):
    # Only this trial's disposable memory file. On tmpfs DONTNEED can
    # succeed without evicting data, so verify before claiming a cold run.
    with memory.open("r+b") as f:
        os.fsync(f.fileno())
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_COPY) as mapping:
            resident = (ctypes.c_ubyte * (len(mapping) // 4096))()
            ptr = ctypes.addressof(ctypes.c_char.from_buffer(mapping))
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.mincore(ctypes.c_void_p(ptr), ctypes.c_size_t(len(mapping)), resident):
                raise OSError(ctypes.get_errno(), "mincore")
            check(not any(resident), "memory file still cached, use an evictable filesystem for --cold")


def profile_pages(file, memory):
    data = file.read_bytes()
    magic, count, size, generation = struct.unpack_from("<8sQQ16s", data)
    with memory.open("rb") as stream:
        header = stream.read(40)
    check(magic == b"BBXWORK1" and generation == header[24:40], "wrong generation")
    check(size + 4096 == memory.stat().st_size and len(data) <= 8232, "wrong size")
    pages = set()
    for first, length in struct.iter_unpack("<II", data[40:]):
        check(length > 0 and first + length <= size // 4096, "out of range")
        pages.update(range(first, first + length))
    check(0 < count == len(pages) <= 8192, "wrong page count")
    return pages


def counters(proc, reference):
    # Read only after the timed reply. Count the VMM process, excluding
    # Bloodboxer's separate HTTP supervisor. Includes setup and non-RAM I/O.
    pid = proc.pid
    if not reference:
        child, = subprocess.check_output(["ps", "--ppid", str(pid), "-o", "pid="], text=True).split()
        pid = int(child)
    stats = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    io = dict(line.split(": ") for line in Path(f"/proc/{pid}/io").read_text().splitlines())
    return dict(major_faults=int(stats[9]), read_bytes=int(io["read_bytes"]), threads=int(stats[17]))


def run(args, tmp):
    sock = tmp / "api"
    files = dict(bloodboxer=args.binary.resolve(strict=True), firecracker=args.firecracker.resolve(strict=True),
                 kernel=ROOT / "vmlinux", agent=ROOT / "commands.cpio")
    if args.before:
        files["before"] = args.before.resolve(strict=True)
    boot = dict(kernel_image_path=str(files["kernel"]), initrd_path=str(files["agent"]),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    for name in ("bloodboxer", "firecracker"):
        with supervisor(files[name], sock, firecracker=name == "firecracker") as proc:
            api(sock, "/machine-config", dict(vcpu_count=args.vcpus, mem_size_mib=args.memory_mib, smt=False))
            api(sock, "/boot-source", boot)
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            check(request(proc, b"M") == b"64", "populate")
            transition(sock, "Paused")
            save(sock, tmp, name, False)
            transition(sock, "Resumed")

    def restore(mode, capture=None):
        ref = mode == "firecracker"
        name = "firecracker" if ref else "bloodboxer"
        binary = files["before"] if mode == "before" else files[name]
        memory = tmp / name
        backend = dict(backend_type="File", backend_path=str(memory))
        if mode in ("prefetch", "inline"):
            backend["prefetch_path"] = str(tmp / "training")
        doc = dict(snapshot_path=str(tmp / (name + ".state")), resume_vm=True, mem_backend=backend)
        if args.cold and not capture:
            evict(memory)
        # Firecracker can leave its socket name after the previous run.
        sock.unlink(missing_ok=True)
        os.environ["BLOOD_THREADS"] = "1" if mode == "inline" else "2"
        with supervisor(binary, sock, firecracker=ref) as proc:
            start = time.monotonic_ns()
            api(sock, "/snapshot/load", doc)
            ack = elapsed(start)
            proc.stdin.write(b"A")
            check(read(proc, b"+") == b"+", "first command")
            first = elapsed(start)
            result = dict(ack_ms=ack, first_ms=first, **counters(proc, ref))
            if capture:
                transition(sock, "Paused")
                start = time.monotonic_ns()
                api(sock, "/snapshot/working-set", dict(profile_path=str(tmp / capture)))
                result["capture_ms"] = elapsed(start)
                transition(sock, "Resumed")
            check(request(proc, b"V") == b"64", "restored data")
            return result

    training = restore("demand", "training")
    restore("demand", "validation")
    profiles = [profile_pages(tmp / p, tmp / "bloodboxer") for p in ("training", "validation")]
    training.update(profile_bytes=(tmp / "training").stat().st_size, pages=len(profiles[0]),
                    validation_pages=len(profiles[1]), shared_pages=len(profiles[0] & profiles[1]))
    modes = ["demand", "inline", "prefetch", "firecracker"]
    if args.before:
        modes.append("before")
    samples = {mode: [] for mode in modes}
    for i in range(args.runs + 1):
        for mode in modes:
            result = restore(mode)
            if i:
                samples[mode].append(result)
        modes = modes[1:] + modes[:1]
    medians = {mode: {k: statistics.median(row[k] for row in rows) for k in rows[0]}
               for mode, rows in samples.items()}
    return dict(host_kernel=platform.release(), vcpus=args.vcpus, memory_mib=args.memory_mib,
                cold_memory_file=args.cold, cmdline=boot["boot_args"], training=training,
                sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
                median=medians, samples=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--before", type=Path, help="additional Bloodboxer build for the same full snapshot")
    parser.add_argument("--memory-mib", type=int, default=1024)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--cold", action="store_true", help="evict and verify each memory file before load")
    args = parser.parse_args()
    if args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs must be positive, memory 256–16384 MiB")
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(args, Path(tmp)), indent=2))


if __name__ == "__main__":
    main()
