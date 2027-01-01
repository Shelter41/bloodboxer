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

import clone_disk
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


PROFILE = dict(guaranteed_mib=512, maximum_mib=1024, shrink_delay_seconds=1)


def capacity(sock, mib):
    end = time.monotonic() + 15
    while True:
        hot = api(sock, "/hotplug/memory", None, "GET", 200)
        if hot["requested_size_mib"] == hot["plugged_size_mib"] == mib:
            break
        check(time.monotonic() < end, (hot, api(sock, "/memory-autoscaling", None, "GET", 200)))
        time.sleep(.025)
    info = api(sock, "/memory-reservation", None, "GET", 200)
    check(info["profile"] == PROFILE and info["allocation"]["charged_mib"] == 640 + mib, info)


def seed(directory, binary, fc, cpus, combined=False, disk_mode=None, elastic=False, paired=False, fault=None):
    sock = directory / "seed"
    drive = clone_disk.prepare(ROOT, directory, elastic) if disk_mode else None
    line = "disk-cmdline" if drive else "command-cmdline"
    args = (ROOT / "tests" / line).read_text().strip() + f" -- {GUEST} {HOST} {PORT}"
    if elastic:
        args = args.replace("memhp_default_state=online ", "memhp_default_state=online_movable psi=1 ")
    memory = (768 if fc else 512) if elastic else 256
    machine = dict(vcpu_count=cpus, mem_size_mib=memory)
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"), boot_args=args)
    if not drive:
        boot["initrd_path"] = str(ROOT / "clone.cpio")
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
            if elastic and not fc:
                api(sock, "/memory-reservation", PROFILE)
            api(sock, "/boot-source", boot)
            if drive:
                api(sock, "/drives/rootfs", drive)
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
        if elastic and not fc:
            capacity(sock, 256)
        if paired:
            api(sock, "/snapshot/checkpoint", dict(directory=str(directory / "job")), status=400)
        if drive and not fc:
            api(sock, "/snapshot/disk", dict(drive_id="rootfs", path_on_host=str(directory / "bad")), status=400)
        api(sock, "/vm", {"state": "Paused"}, "PATCH")
        start = time.monotonic_ns()
        if paired:
            job = directory / "job"
            api(sock, "/snapshot/checkpoint", dict(directory=str(job)))
            ms = elapsed(start)
            state = job / "snapshot/state"
            check(api(sock, "/snapshot/status", dict(directory=str(job)), status=200)["state"] == "Complete", "publication")
            api(sock, "/snapshot/checkpoint", dict(directory=str(job)), status=400)
            if fault:
                fault(directory, sock, proc)
        else:
            state = directory / "state"
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                mem_file_path=str(directory / "ram")))
            ms = elapsed(start)
            if drive:
                clone_disk.capture(api, sock, directory, binary, fc, disk_mode)
        check(sentinel.encode() not in state.read_bytes(), "metadata in device state")
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
    return ms


def process_memory(pid, backing):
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
    totals = dict(pss_kib=0, private_kib=0, shared_kib=0)
    for proc in [root, *(Path("/proc") / n for n in children)]:
        for line in (proc / "smaps_rollup").read_text().splitlines():
            field = line.split(":")[0]
            if field in ("Pss", "Private_Clean", "Private_Dirty", "Shared_Clean", "Shared_Dirty"):
                totals[field.split("_")[0].lower() + "_kib"] += int(line.split()[1])
    if backing:
        # Count only VMAs backed by this snapshot. PSS apportions shared
        # pages. Anonymous bytes here are private writes to MAP_PRIVATE.
        totals.update(ram_pss_kib=0, ram_cow_kib=0, ram_shared_kib=0)
        for proc in [root, *(Path("/proc") / n for n in children)]:
            active = False
            for line in (proc / "smaps").read_text().splitlines():
                field = line.split()[0]
                if not field.endswith(":"):
                    active = line.endswith(" " + str(backing))
                elif active and field in ("Pss:", "Anonymous:", "Shared_Clean:", "Shared_Dirty:"):
                    key = {"Pss:": "pss", "Anonymous:": "cow"}.get(field, "shared")
                    totals[f"ram_{key}_kib"] += int(line.split()[1])
        check(totals["ram_pss_kib"] > 0, (backing, totals))
    # Older disk reports use private_kib and shared_kib for extents.
    return totals if backing else {"pss_kib": totals["pss_kib"]}


def clone(directory, binary, fc, index, preflight, disk_mode, elastic, paired):
    tap = f"clone{index}"
    sock = directory / tap
    identity = {"id": secrets.token_hex(16)}
    override = dict(iface_id="eth0", host_dev_name=tap)
    load = dict(snapshot_path=str(directory / "state"), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(directory / "ram")))
    if paired:
        load = dict(checkpoint_path=str(directory / "job"), resume_vm=False)
    try:
        with peer(tap) as udp:
            BARRIER.wait(30)
            start = time.monotonic_ns()
            if disk_mode:
                disk = directory / f"{tap}.img"
                if not paired:
                    clone_disk.provision(binary, fc, disk_mode, directory / "template.img", disk)
                    disk_ms = elapsed(start)
                load["drive_overrides"] = [dict(drive_id="rootfs", path_on_host=str(disk))]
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
                if elastic and not fc:
                    capacity(sock, 256)
                if preflight:
                    api(sock, "/mmds", {"meta-data": {"pad": "x" * 4096 + "verified-end"}}, "PATCH")
                    proc.stdin.write(b"V")
                    read(proc, b"VERIFIED\n")
                    if elastic and not fc:
                        capacity(sock, 0)
                    config = api(sock, "/vm/config", None, "GET", 200)
                    nic = config["network-interfaces"][0]
                    check(nic["guest_mac"] == MAC and nic["host_dev_name"] == tap, nic)
                    check(config["mmds-config"]["version"] == "V2", "lost MMDS policy")
                BARRIER.wait(30)
                backing = directory / ("job/snapshot/memory" if paired else "ram")
                memory = process_memory(proc.pid, backing if elastic else None)
                BARRIER.wait(30)
                sample = dict(startup_ms=startup, load_ms=restore, network_ms=ready,
                              exec_ms=latency, first_command_ms=total, **memory)
            if disk_mode:
                extents = clone_disk.verify(disk, identity)
                sample.update({"disk_" + k: v for k, v in extents.items()} if elastic else extents)
                if not paired:
                    sample["disk_ms"] = disk_ms
            return sample
    except BaseException:
        BARRIER.abort()
        raise


def cohort(directory, binary, fc, count, warm=False, disk_mode=None, elastic=False, paired=False):
    global BARRIER
    ctx = mp.get_context("fork")
    BARRIER = ctx.Barrier(count)
    with ProcessPoolExecutor(count, mp_context=ctx) as pool:
        jobs = [pool.submit(clone, directory, binary, fc, i, warm, disk_mode, elastic, paired) for i in range(count)]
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
    parser.add_argument("--disk", choices=["reflink", "copy"], help="include Ubuntu disk provisioning and a synced guest write")
    parser.add_argument("--elastic", action="store_true", help="checkpoint a 416 MiB live working set and Ubuntu disk")
    parser.add_argument("--baseline", type=Path, help="previous Bloodboxer with separate disk and RAM capture")
    parser.add_argument("--baseline-paired", action="store_true", help="use paired checkpoints on both Bloodboxer builds")
    parser.add_argument("--check-config", action="store_true", help="also check a Bloodboxer template with a memory pool")
    parser.add_argument("--counts", nargs="+", type=int, default=[1, 10, 25])
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--vcpus", type=int, default=1, choices=range(1, 9))
    args = parser.parse_args()
    if args.elastic and (args.disk != "reflink" or max(args.counts) > 50):
        parser.error("--elastic requires --disk reflink and at most 50 guests")
    if args.baseline_paired and not args.baseline:
        parser.error("--baseline-paired requires --baseline")
    if args.baseline and not args.elastic:
        parser.error("--baseline requires --elastic")
    if args.disk and args.check_config:
        parser.error("--check-config requires the initramfs fixture")
    if args.rounds < 1 or min(args.counts) < 1:
        parser.error("counts and rounds must be positive")
    binaries = {"bloodboxer": args.binary.resolve(), "firecracker": args.firecracker.resolve()}
    if args.baseline:
        binaries["previous"] = args.baseline.resolve()
    files = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "clone.cpio")
    if args.disk:
        files.update(guest=ROOT / "clone-disk-init", ubuntu=ROOT / "ubuntu.tar.gz", cmdline=ROOT / "tests/disk-cmdline")
    if args.elastic:
        files.update(init=ROOT / "tests/checkpoint-init.sh", reporter=ROOT / "memory-reporter")
    result = dict(host_kernel=platform.release(), vcpus=args.vcpus, memory_mib=768 if args.elastic else 256,
                  cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"), rounds=args.rounds,
                  sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in files.items()},
                  save_ms={}, samples={})
    if args.disk:
        result["disk_mode"] = args.disk
        result["disk_mib"] = 256
        result["before_boot"] = {}
    if args.baseline_paired:
        result["baseline_paired"] = True

    def uses_pair(name):
        return args.elastic and (name == "bloodboxer" or (name == "previous" and args.baseline_paired))

    templates = {}
    with tempfile.TemporaryDirectory() as tmp:
        if args.elastic:
            pool_path = Path(tmp) / "pool"
            result.update(reservation=PROFILE, working_set_mib=416, pool_mib=max(args.counts) * 896)
            pool_path.write_text(json.dumps(dict(budget_mib=result["pool_mib"], overhead_mib=128, host_reserve_mib=512)))
            os.environ["BLOODBOXER_MEMORY_POOL"] = str(pool_path)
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
            paired = uses_pair(name)
            print("Preparing", name, file=sys.stderr)
            with ProcessPoolExecutor(1, mp_context=mp.get_context("fork")) as pool:
                result["save_ms"][name] = pool.submit(seed, dest, binary, fc, args.vcpus, False, args.disk, args.elastic, paired).result()
            if args.disk:
                template = dest / ("job/snapshot/disk" if paired else "template.img")
                templates[template] = clone_disk.digest(template)
                trial = dest / "unused.img"
                clone_disk.provision(binary, fc, args.disk, template, trial)
                result["before_boot"][name] = clone_disk.allocation(trial)
                trial.unlink()
            cohort(dest, binary, fc, 1, True, args.disk, args.elastic, paired)
        for count in args.counts:
            runs = {name: [] for name in binaries}
            for i in range(args.rounds):
                for name in list(binaries)[::1 if i % 2 == 0 else -1]:
                    rows = cohort(Path(tmp) / name, binaries[name], name == "firecracker", count, disk_mode=args.disk,
                                  elastic=args.elastic, paired=uses_pair(name))
                    if args.elastic and name != "firecracker":
                        stats = json.loads(subprocess.check_output([binaries[name], "memory-pool", pool_path]))
                        check(stats["members"] == stats["charged_mib"] == 0, stats)
                    runs[name].append(rows)
            result["samples"][count] = runs
            for name, batches in runs.items():
                print(count, name, {key: round(statistics.median(r[key] for b in batches for r in b), 3)
                                    for key in batches[0][0]}, file=sys.stderr)
        for path, digest in templates.items():
            check(clone_disk.digest(path) == digest, "clone modified its template")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
