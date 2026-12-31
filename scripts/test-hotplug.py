#!/usr/bin/env python3
"""Exercise live virtio-mem growth and compare with Firecracker on the same host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import select
import statistics
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, supervisor = (fixture[k] for k in ("api", "check", "supervisor"))
PATH = "/hotplug/memory"
SIZE = {"total_size_mib": 14336, "block_size_mib": 2, "slot_size_mib": 128}


def receive(p, suffix=b"\n"):
    end = time.monotonic() + 40
    buf = bytearray()
    while not buf.endswith(suffix):
        left = end - time.monotonic()
        check(left > 0 and select.select([p.stdout], [], [], left)[0], ("guest timeout", buf[-512:]))
        part = os.read(p.stdout.fileno(), 4096)
        check(part and len(buf) < 65536, ("guest stopped", buf[-512:]))
        buf.extend(part)
    return bytes(buf)


def read_guest(p, command=b"C"):
    p.stdin.write(command)
    pid, ticks, total, held = map(int, receive(p).split())
    return dict(pid=pid, ticks=ticks, mem_total_mib=total, held_mib=held)


def trial(binary, ref, sock, cpus, kind, verify_pages):
    with supervisor(binary, sock, firecracker=ref) as p:
        cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " memhp_default_state=online"
        api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=2048))
        api(sock, PATH, SIZE)
        api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
                                       initrd_path=str(ROOT / "hotplug.cpio"), boot_args=cmd))
        api(sock, "/actions", {"action_type": "InstanceStart"})
        receive(p, b"BB_READY\n")

        def status():
            return api(sock, PATH, method="GET", status=200)

        check(status() == dict(SIZE, requested_size_mib=0, plugged_size_mib=0), "initial memory")
        for size in (1, 14338):
            api(sock, PATH, {"requested_size_mib": size}, "PATCH", status=400)
        check(status()["requested_size_mib"] == 0, "rejected request changed target")
        first = read_guest(p, b"P" if kind == "pressure" else b"C")
        check(1800 <= first["mem_total_mib"] <= 2048, first)
        check(first["held_mib"] == (1408 if kind == "pressure" else 0), first)
        steps = []
        previous = first
        for total in ([4096, 8192, 16384] if kind == "steps" else [8192]):
            target = total - 2048
            start = time.monotonic_ns()
            api(sock, PATH, {"requested_size_mib": target}, "PATCH")
            accepted = time.monotonic_ns()
            while True:
                result = status()
                check(result["requested_size_mib"] == target, result)
                if result["plugged_size_mib"] == target:
                    break
                check(time.monotonic_ns() - start < 15e9, ("plug timed out", result))
                time.sleep(.001)
            plugged = time.monotonic_ns()
            # A device ACK can precede the kernel onlining the final section.
            while True:
                current = read_guest(p)
                if current["mem_total_mib"] >= first["mem_total_mib"] + target - 64 and current["ticks"] > previous["ticks"]:
                    break
                check(time.monotonic_ns() - plugged < 10e9, ("online timed out", current))
                time.sleep(.005)
            online = time.monotonic_ns()
            check(first["pid"] == current["pid"] and current["mem_total_mib"] <= total, current)
            check(api(sock, "/machine-config", method="GET", status=200)["mem_size_mib"] == 2048, "boot RAM changed")
            api(sock, PATH, {"requested_size_mib": target}, "PATCH")
            check(status() == result, "repeated target changed memory")
            step = dict(total_mib=total, patch_ms=(accepted - start) / 1e6, plugged_ms=(plugged - start) / 1e6,
                        guest_check_ms=(online - start) / 1e6, guest=current)
            if verify_pages and total >= 8192:
                if total == 8192:
                    check(read_guest(p, b"A")["held_mib"] == 6144, "allocation failed")
                verified = read_guest(p, b"V")
                check(verified["held_mib"] == 6144 and verified["pid"] == first["pid"], verified)
                step["verified"] = verified
            steps.append(step)
            previous = current
        api(sock, "/vm", {"state": "Paused"}, "PATCH")
        check(status() == result, "pause changed memory")
        if not ref:
            api(sock, "/snapshot/create", dict(snapshot_path=str(sock.parent / "state"),
                mem_file_path=str(sock.parent / "mem")), status=400)
            check(not (sock.parent / "state").exists() and not (sock.parent / "mem").exists(), "partial save")
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        check(read_guest(p, b"V" if verify_pages else b"C")["pid"] == first["pid"], "worker replaced")
        return dict(case=kind, initial=first, steps=steps)


def rollback(binary, root, cpus):
    """Check config-file boot, a lower target and further growth after rollback."""
    cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " memhp_default_state=online"
    config = {"boot-source": dict(kernel_image_path=str(ROOT / "vmlinux"),
                                  initrd_path=str(ROOT / "hotplug.cpio"), boot_args=cmd),
              "machine-config": dict(vcpu_count=cpus, mem_size_mib=2048),
              "memory-hotplug": {"total_size_mib": SIZE["total_size_mib"]}}
    path, sock = root / "boot.json", root / "api"
    path.write_text(json.dumps(config))
    results = []
    with fixture["guest"]([binary, "--api-sock", sock, "--config-file", path]) as p:
        receive(p, b"BB_READY\n")
        check(api(sock, "/vm/config", method="GET", status=200)["memory-hotplug"] == SIZE, "config export")
        pid = read_guest(p)["pid"]
        for target in (512, 0, 1024):
            api(sock, PATH, dict(requested_size_mib=target), "PATCH")
            until = time.monotonic() + 3
            while True:
                result = api(sock, PATH, method="GET", status=200)
                check(result["requested_size_mib"] == target, result)
                if result["plugged_size_mib"] == target or time.monotonic() >= until:
                    break
                time.sleep(.005)
            # Linux can retain non-movable pages. Never claim these were released.
            check(result["plugged_size_mib"] == target if target else result["plugged_size_mib"] <= 512, result)
            current = read_guest(p)
            check(current["pid"] == pid, current)
            results.append(dict(requested_mib=target, plugged_mib=result["plugged_size_mib"], guest=current))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, help="run both VMMs in alternating order")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--case", choices=["steps", "direct", "pressure", "all", "timings"], default="all",
                        help="timings repeats direct and pressure without the later 6 GiB data check")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    binaries = {"bloodboxer": args.binary.resolve(strict=True)}
    if args.firecracker:
        binaries["firecracker"] = args.firecracker.resolve(strict=True)
    inputs = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "hotplug.cpio", cmdline=ROOT / "tests/command-cmdline")
    hashes = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in inputs.items()}
    cases = ["steps", "direct", "pressure"] if args.case == "all" else [args.case]
    if args.case == "timings":
        cases = ["direct", "pressure"]
    samples = {key: [] for key in binaries}
    for i in range(args.runs):
        for kind in cases:
            for name in list(binaries)[::1 if i % 2 == 0 else -1]:
                with tempfile.TemporaryDirectory() as tmp:
                    samples[name].append(trial(binaries[name], name == "firecracker", Path(tmp) / "api",
                                               args.vcpus, kind, args.case != "timings"))
    medians = {name: {kind: statistics.median(s["steps"][0]["plugged_ms"] for s in rows if s["case"] == kind)
                      for kind in cases if kind != "steps"} for name, rows in samples.items()}
    check_rollback = None
    if args.case in ("all", "steps"):
        with tempfile.TemporaryDirectory() as tmp:
            check_rollback = rollback(binaries["bloodboxer"], Path(tmp), args.vcpus)
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
                          vcpus=args.vcpus, runs=args.runs, sha256=hashes, median_plugged_ms=medians,
                          samples=samples, bloodboxer_rollback=check_rollback), indent=2))


if __name__ == "__main__":
    main()
