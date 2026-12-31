#!/usr/bin/env python3
"""Compare independent network restores from one warm template per VMM on Linux KVM."""
import argparse
import ctypes
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import runpy
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, read, supervisor, check, elapsed = (fixture[k] for k in ("api", "read", "supervisor", "check", "elapsed"))
HOST, GUEST, PORT = "169.254.169.1", "169.254.169.2", 21506
MAC = "02:00:00:11:22:44"
BARRIER = None


def peer(tap):
    # The same L2 identities are safe only on disjoint links. A failed
    # unshare must abort before creating any host interface.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unshare(0x40000000):  # CLONE_NEWNET
        raise OSError(ctypes.get_errno(), "network namespace")
    for args in (["tuntap", "add", "dev", tap, "mode", "tap"],
                 ["link", "set", "dev", tap, "address", "02:00:00:11:22:33"],
                 ["addr", "add", HOST + "/24", "dev", tap], ["link", "set", "dev", tap, "up"]):
        subprocess.run(["ip", *args], check=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(8)
    sock.bind((HOST, PORT))
    return sock


def receive(sock, proc):
    try:
        payload, address = sock.recvfrom(1024)
    except TimeoutError:
        os.set_blocking(proc.stdout.fileno(), False)
        raise RuntimeError(("network timeout", proc.poll(), proc.stdout.read())) from None
    check(address[0] == GUEST, address)
    return payload, address


def wait_api(sock, proc):
    # bind() publishes the socket path before listen(). Probe a read-only
    # endpoint and never retry a state-changing request.
    end = time.monotonic() + 5
    while True:
        try:
            api(sock, "/", None, "GET", 200)
            return
        except ConnectionRefusedError:
            if time.monotonic() >= end or proc.poll() is not None:
                raise
            time.sleep(.0001)


def seed(directory, binary, fc, cpus, combined=False):
    sock = directory / "seed"
    args = (ROOT / "tests/command-cmdline").read_text().strip() + f" -- {GUEST} {HOST} {PORT}"
    machine = dict(vcpu_count=cpus, mem_size_mib=256)
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"), initrd_path=str(ROOT / "clone.cpio"), boot_args=args)
    nic = dict(iface_id="eth0", host_dev_name="seed0", guest_mac=MAC)
    config = dict(version="V2", network_interfaces=["eth0"])
    sentinel = secrets.token_hex(24)
    if combined:
        # Additional untimed test of the config-file path and both snapshot extensions.
        path = directory / "config.json"
        path.write_text(json.dumps({"machine-config": machine, "boot-source": boot,
                                    "network-interfaces": [nic], "mmds-config": config,
                                    "memory-hotplug": {"total_size_mib": 128}}))
        launch = fixture["guest"]([binary, "--api-sock", sock, "--config-file", path])
    else:
        launch = supervisor(binary, sock, firecracker=fc)
    with peer("seed0") as udp, launch as proc:
        if not combined:
            wait_api(sock, proc)
            api(sock, "/machine-config", machine)
            api(sock, "/boot-source", boot)
            api(sock, "/network-interfaces/eth0", nic)
            api(sock, "/mmds/config", config)
            api(sock, "/mmds", {"meta-data": {"id": sentinel}})
            api(sock, "/actions", dict(action_type="InstanceStart"))
        data, address = receive(udp, proc)
        check(data == b"seed", data)
        udp.sendto(data, address)
        read(proc, b"READY\n")
        if combined:
            api(sock, "/mmds", {"meta-data": {"id": sentinel}})
        api(sock, "/vm", {"state": "Paused"}, "PATCH")
        start = time.monotonic_ns()
        api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(directory / "state"),
            mem_file_path=str(directory / "ram")))
        ms = elapsed(start)
        check(sentinel.encode() not in (directory / "state").read_bytes(), "metadata in device state")
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
    return ms


def pss(pid):
    # Include the API supervisor and its VMM child. Shared pages count
    # proportionally while all members of this cohort are still running.
    root = Path("/proc") / str(pid)
    children = set()
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            if int(stat.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                children.add(stat.parent.name)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sum(int(line.split()[1]) for proc in [root, *(Path("/proc") / n for n in children)]
               for line in (proc / "smaps_rollup").read_text().splitlines() if line.startswith("Pss:"))


def clone(directory, binary, fc, index, preflight):
    tap = f"clone{index}"
    sock = directory / tap
    identity = {"id": secrets.token_hex(16)}
    override = dict(iface_id="eth0", host_dev_name=tap)
    load = dict(snapshot_path=str(directory / "state"), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(directory / "ram")))
    try:
        with peer(tap) as udp:
            BARRIER.wait(30)
            start = time.monotonic_ns()
            with supervisor(binary, sock, firecracker=fc) as proc:
                wait_api(sock, proc)
                startup = elapsed(start)
                if preflight and not fc:
                    api(sock, "/snapshot/load", load, status=400)
                    api(sock, "/snapshot/load", dict(load, network_overrides=[dict(override, iface_id="other")]), status=400)
                load["network_overrides"] = [override]
                before = time.monotonic_ns()
                api(sock, "/snapshot/load", load)
                restore = elapsed(before)
                check(api(sock, "/mmds", None, "GET", 200) == {}, "inherited metadata")
                api(sock, "/mmds", {"meta-data": identity})
                api(sock, "/vm", {"state": "Resumed"}, "PATCH")
                proc.stdin.write(b"G")
                data, address = receive(udp, proc)
                ready = elapsed(start)
                check(json.loads(data) == identity, "wrong metadata")
                command = time.monotonic_ns()
                udp.sendto(b"exec", address)
                reply, sender = receive(udp, proc)
                latency, total = elapsed(command), elapsed(start)
                check(sender == address and json.loads(reply) == identity, "crossed clone reply")
                if preflight:
                    api(sock, "/mmds", {"meta-data": {"pad": "x" * 4096 + "verified-end"}}, "PATCH")
                    proc.stdin.write(b"V")
                    read(proc, b"VERIFIED\n")
                    config = api(sock, "/vm/config", None, "GET", 200)
                    nic = config["network-interfaces"][0]
                    check(nic["guest_mac"] == MAC and nic["host_dev_name"] == tap, nic)
                    check(config["mmds-config"]["version"] == "V2", "lost MMDS policy")
                BARRIER.wait(30)
                kib = pss(proc.pid)
                BARRIER.wait(30)
                return dict(startup_ms=startup, load_ms=restore, network_ms=ready,
                            exec_ms=latency, first_command_ms=total, pss_kib=kib)
    except BaseException:
        BARRIER.abort()
        raise


def cohort(directory, binary, fc, count, warm=False):
    global BARRIER
    ctx = mp.get_context("fork")
    BARRIER = ctx.Barrier(count)
    with ProcessPoolExecutor(count, mp_context=ctx) as pool:
        jobs = [pool.submit(clone, directory, binary, fc, i, warm) for i in range(count)]
        rows, errors = [], []
        for job in jobs:
            try:
                rows.append(job.result())
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise next((e for e in errors if type(e).__name__ != "BrokenBarrierError"), errors[0])
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--check-config", action="store_true", help="also check a Bloodboxer template with a memory pool")
    parser.add_argument("--counts", nargs="+", type=int, default=[1, 10, 25])
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--vcpus", type=int, default=1, choices=range(1, 9))
    args = parser.parse_args()
    if args.rounds < 1 or min(args.counts) < 1:
        parser.error("counts and rounds must be positive")
    binaries = {"bloodboxer": args.binary.resolve(), "firecracker": args.firecracker.resolve()}
    files = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "clone.cpio")
    result = dict(host_kernel=platform.release(), vcpus=args.vcpus, memory_mib=256,
                  cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"), rounds=args.rounds,
                  sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in files.items()},
                  save_ms={}, samples={})
    with tempfile.TemporaryDirectory() as tmp:
        if args.check_config:
            extra = Path(tmp) / "combined"
            extra.mkdir()
            with ProcessPoolExecutor(1, mp_context=mp.get_context("fork")) as pool:
                pool.submit(seed, extra, binaries["bloodboxer"], False, args.vcpus, True).result()
            cohort(extra, binaries["bloodboxer"], False, 1, True)
            print("Network + memory pool restore passed", file=sys.stderr)
        for name, binary in binaries.items():
            dest = Path(tmp) / name
            dest.mkdir()
            fc = name == "firecracker"
            print("Preparing", name, file=sys.stderr)
            with ProcessPoolExecutor(1, mp_context=mp.get_context("fork")) as pool:
                result["save_ms"][name] = pool.submit(seed, dest, binary, fc, args.vcpus).result()
            cohort(dest, binary, fc, 1, True)
        for count in args.counts:
            runs = {name: [] for name in binaries}
            for i in range(args.rounds):
                for name in list(binaries)[::1 if i % 2 == 0 else -1]:
                    rows = cohort(Path(tmp) / name, binaries[name], name == "firecracker", count)
                    runs[name].append(rows)
            result["samples"][count] = runs
            for name, batches in runs.items():
                print(count, name, {key: round(statistics.median(r[key] for b in batches for r in b), 3)
                                    for key in batches[0][0]}, file=sys.stderr)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
