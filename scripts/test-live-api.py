#!/usr/bin/env python3
"""Compare the same Unix API requests on live Bloodboxer and Firecracker guests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, count, read, supervisor = (
    fixture[k] for k in ("api", "check", "count", "read", "supervisor")
)


def launch(sock, disk=None):
    line = "disk-cmdline" if disk else "command-cmdline"
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"), boot_args=(ROOT / "tests" / line).read_text().strip())
    if not disk:
        boot.update(initrd_path=str(ROOT / "commands.cpio"))
        boot["boot_args"] += " clocksource=kvm-clock"
        api(sock, "/mmds", {"node": {"keep": True, "old": 1}})
    api(sock, "/machine-config", dict(vcpu_count=1, mem_size_mib=256))
    api(sock, "/machine-config", dict(vcpu_count=2), "PATCH")
    api(sock, "/boot-source", boot)
    if disk:
        api(sock, "/drives/system", dict(drive_id="system", path_on_host=str(disk),
            is_root_device=True, is_read_only=False, cache_type="Writeback"))
    api(sock, "/actions", dict(action_type="InstanceStart"))


def get(sock, route):
    return api(sock, route, method="GET", status=200)


def lifecycle(binary, reference, rounds, tmp):
    state, ram, sock = tmp / "state", tmp / "ram", tmp / "api"
    with supervisor(binary, sock, firecracker=reference) as p:
        launch(sock)
        read(p, b"BB_READY\n")
        check(get(sock, "/")["state"] == "Running", "start")
        machine = get(sock, "/machine-config")
        check(machine["vcpu_count"] == 2, "PATCH ignored")
        check(get(sock, "/vm/config")["machine-config"] == machine, "export disagrees")
        api(sock, "/machine-config", dict(vcpu_count=1), "PATCH", status=400)
        check(get(sock, "/machine-config") == machine, "post-boot configuration changed")
        # Without a guest-facing MMDS interface Firecracker detaches the
        # pre-boot store. A 204 here would mislead a metadata client.
        for method in ["GET", "PUT", "PATCH"]:
            fault = api(sock, "/mmds", None if method == "GET" else {"x": 1}, method, status=400)
            check(fault == {"fault_message": "MMDS error: The MMDS data store is not initialized."}, fault)
        for route in ["/balloon", "/balloon/statistics", "/balloon/hinting/status", "/hotplug/memory", "/enclave"]:
            check("fault_message" in api(sock, route, method="GET", status=400), route)
        exported = get(sock, "/vm/config")
        before = count(p, 1)
        samples = {}
        for route in ["/", "/machine-config", "/vm/config"]:
            expected = get(sock, route)
            durations = []
            for i in range(rounds + 5):
                start = time.monotonic_ns()
                reply = get(sock, route)
                us = (time.monotonic_ns() - start) / 1000
                check(reply == expected, route)
                if i >= 5:
                    durations.append(us)
            samples[route] = durations
        api(sock, "/vm", {"state": "Paused"}, "PATCH")
        check(get(sock, "/")["state"] == "Paused", "pause")
        api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state), mem_file_path=str(ram)))
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        count(p, 2)
    if not reference:
        config = tmp / "boot.json"
        config.write_text(json.dumps(exported))
        with fixture["guest"]([binary, "--api-sock", sock, "--config-file", config]) as p:
            read(p, b"BB_READY\n")
            check(get(sock, "/vm/config") == exported, "configuration export did not round-trip")
    time.sleep(.35)
    deltas = {}
    for realtime in (False, True):
        with supervisor(binary, sock, firecracker=reference) as p:
            load = dict(snapshot_path=str(state), resume_vm=False, clock_realtime=realtime)
            if realtime:
                load.update(mem_backend=dict(backend_type="File", backend_path=str(ram)))
            else:
                load.update(mem_file_path=str(ram), enable_diff_snapshots=True)
            api(sock, "/snapshot/load", load)
            check(get(sock, "/")["state"] == "Paused", "restore")
            check(get(sock, "/machine-config")["track_dirty_pages"] == (not realtime), "restore dirty flag")
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            after = count(p, 2)
            check(after >= before, "clock regressed")
            deltas[str(realtime).lower()] = (after - before) / 1e6
    check(deltas["true"] - deltas["false"] >= 300, ("missing kvm-clock advancement", deltas))
    return samples, deltas


def grow(binary, reference, tmp, paused):
    root, disk, sock = tmp / "root", tmp / "drive", tmp / "api"
    root.mkdir()
    subprocess.run(["tar", "--no-same-owner", "-xzf", ROOT / "ubuntu.tar.gz", "-C", root], check=True)
    shutil.copy2(ROOT / "disk-init", root / "usr/sbin/init")
    subprocess.run(["mkfs.ext4", "-q", "-F", "-d", root, disk, "256M"], check=True, stdout=subprocess.DEVNULL)
    argv = [binary, "--api-sock", sock]
    if reference:
        argv += ["--log-path", "/dev/null"]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as p:
        try:
            end = time.monotonic() + 5
            while not sock.exists():
                check(p.poll() is None and time.monotonic() < end, "no API")
                time.sleep(.001)
            launch(sock, disk)
            read(p, b"BB_GROW\n")
            if paused:
                api(sock, "/vm", {"state": "Paused"}, "PATCH")
            req = dict(drive_id="system", path_on_host=str(disk))
            api(sock, "/drives/other", req, "PATCH", status=400)
            if not reference:
                # A replaced path must not silently rescan the prior descriptor.
                old = tmp / "old"
                disk.rename(old)
                disk.write_bytes(bytes(512))
                api(sock, "/drives/system", req, "PATCH", status=400)
                old.replace(disk)
            os.truncate(disk, 384 * 1024 * 1024)
            api(sock, "/drives/system", req, "PATCH")
            if paused:
                check(get(sock, "/")["state"] == "Paused", "rescan resumed guest")
                api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            output = p.communicate(timeout=40)[0]
            check(p.returncode == 0 and b"BB_RESIZED 402653184" in output and b"BB_CLEAN" in output, output[-500:])
        finally:
            if p.poll() is None:
                p.kill()
    subprocess.run(["e2fsck", "-fn", disk], check=True, stdout=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--disk", action="store_true", help="also grow a private ext4 guest while running and paused")
    parser.add_argument("--rounds", type=int, default=100)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    binaries = {"bloodboxer": args.binary.resolve(strict=True), "firecracker": args.firecracker.resolve(strict=True)}
    files = dict(binaries, kernel=ROOT / "vmlinux", init=ROOT / "commands.cpio")
    if args.disk:
        files.update(disk_init=ROOT / "disk-init", root=ROOT / "ubuntu.tar.gz")
    results, clocks = {}, {}
    for name, binary in binaries.items():
        ref = name == "firecracker"
        with tempfile.TemporaryDirectory() as tmp:
            results[name], clocks[name] = lifecycle(binary, ref, args.rounds, Path(tmp))
        if args.disk:
            for paused in (False, True):
                with tempfile.TemporaryDirectory() as tmp:
                    grow(binary, ref, Path(tmp), paused)
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
        sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
        disk=args.disk, guest_clock_delta_ms=clocks, rounds=args.rounds, vcpus=2, memory_mib=256,
        median_us={k: {r: statistics.median(v) for r, v in rows.items()} for k, rows in results.items()},
        samples_us=results), indent=2))


if __name__ == "__main__":
    main()
