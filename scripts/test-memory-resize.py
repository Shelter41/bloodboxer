#!/usr/bin/env python3
"""Measure a Linux guest and its VMM through growth, shrink and regrowth."""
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

ROOT = Path(__file__).resolve().parents[1]
hp = runpy.run_path(str(ROOT / "scripts/test-hotplug.py"))
api, check, supervisor, receive, guest = (hp[k] for k in ("api", "check", "supervisor", "receive", "read_guest"))
resize = runpy.run_path(str(ROOT / "scripts/resize-memory.py"))["resize"]
BOOT = 2048


def rss(pid):
    # Include the API supervisor and its direct VM child. Some kernels omit
    # /proc/PID/task/TID/children, so identify the child by its parent PID.
    processes = [Path("/proc") / str(pid)]
    for status in Path("/proc").glob("[0-9]*/status"):
        try:
            if f"PPid:\t{pid}" in status.read_text(errors="replace").splitlines():
                processes.append(status.parent)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return sum(next(int(line.split()[1]) for line in (proc / "smaps_rollup").read_text().splitlines()
                    if line.startswith("Rss:")) for proc in processes)


def trial(binary, ref, sock, cpus, pressure):
    cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " memhp_default_state=online_movable"
    with supervisor(binary, sock, firecracker=ref) as p:
        api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=BOOT))
        api(sock, hp["PATH"], hp["SIZE"])
        api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
                                      initrd_path=str(ROOT / "hotplug.cpio"), boot_args=cmd))
        api(sock, "/actions", {"action_type": "InstanceStart"})
        receive(p, b"BB_READY\n")
        first = guest(p)
        check(resize(sock)[0]["plugged_total_mib"] == BOOT, first)
        for invalid in (BOOT - 2, BOOT + 1, 16386):
            try:
                resize(sock, invalid)
            except ValueError as exc:
                check("Choose" in str(exc), exc)
            else:
                raise RuntimeError("invalid target accepted")
        steps = []

        def change(total):
            previous = guest(p)
            start = time.monotonic_ns()
            reply, code = resize(sock, total, wait=20)
            done = time.monotonic_ns()
            check(code == 0 and reply["plugged_total_mib"] == total, reply)
            while True:
                current = guest(p)
                if (abs(current["mem_total_mib"] - (first["mem_total_mib"] + total - BOOT)) <= 64
                        and current["ticks"] > previous["ticks"]):
                    break
                check(time.monotonic_ns() - done < 10e9, current)
                time.sleep(.005)
            check(first["pid"] == current["pid"], current)
            steps.append(dict(total_mib=total, request_to_settled_ms=(done - start) / 1e6,
                              guest=current, rss_kib=rss(p.pid)))

        change(8192)
        held = guest(p, b"A")
        check(held["held_mib"] == 6144, held)
        peak = rss(p.pid)
        pending = None
        if pressure:
            # There is no swap. Linux cannot fit 6 GiB of live data into 4 GiB.
            pending, code = resize(sock, 4096, wait=1)
            check(code == 3 and pending["status"] == "shrinking" and pending["plugged_total_mib"] > 4096, pending)
            check(guest(p, b"V")["held_mib"] == 6144, "live data lost")
        keep = guest(p, b"R")
        check(keep["held_mib"] == 1408, keep)
        before = rss(p.pid)
        change(4096)
        check(guest(p, b"V")["held_mib"] == 1408, "4 GiB verification")
        change(2048)
        check(guest(p, b"V")["held_mib"] == 1408, "boot floor verification")
        released = before - steps[-1]["rss_kib"]
        check(peak - steps[-1]["rss_kib"] > 3 * 1024 * 1024, "no substantial host reclaim")
        change(8192)
        verified = guest(p, b"A")
        check(guest(p, b"V")["held_mib"] == 6144 and verified["pid"] == first["pid"], verified)
        return dict(first=first, steps=steps, peak_rss_kib=peak, pending=pending, after_drop=keep,
                    before_shrink_rss_kib=before, released_kib=released, regrown=verified)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--pressure", action="store_true", help="request shrink before dropping temporary data")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    binaries = {"bloodboxer": args.binary.resolve(strict=True)}
    if args.firecracker:
        binaries["firecracker"] = args.firecracker.resolve(strict=True)
    samples = {key: [] for key in binaries}
    for i in range(args.runs):
        for name in list(binaries)[::1 if i % 2 == 0 else -1]:
            with tempfile.TemporaryDirectory() as tmp:
                samples[name].append(trial(binaries[name], name == "firecracker", Path(tmp) / "api",
                                           args.vcpus, args.pressure))
    inputs = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "hotplug.cpio", cmdline=ROOT / "tests/command-cmdline",
                  client=ROOT / "scripts/resize-memory.py")
    hashes = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in inputs.items()}
    medians = {k: dict(released_kib=statistics.median(r["released_kib"] for r in rows),
                       request_to_settled_ms=[statistics.median(r["steps"][i]["request_to_settled_ms"]
                                                                for r in rows) for i in range(4)])
               for k, rows in samples.items()}
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
                          vcpus=args.vcpus, pressure=args.pressure, sha256=hashes, medians=medians,
                          samples=samples), indent=2))


if __name__ == "__main__":
    main()
