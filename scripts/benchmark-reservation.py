#!/usr/bin/env python3
"""Check elastic admission and compare staged log compression in live KVM guests."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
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
tools = runpy.run_path(str(ROOT / "scripts/test-memory-pool.py"))
auto, api, get, check, work, until, capacity, patch, server, status = (
    tools[k] for k in ("auto", "api", "get", "check", "work", "until", "capacity", "patch", "server", "status"))
reclaim = runpy.run_path(str(ROOT / "scripts/benchmark-reclaim.py"))
ROUTE = "/memory-reservation"
PROFILE = dict(guaranteed_mib=512, maximum_mib=4096, shrink_delay_seconds=1)


def source():
    cfg = auto["config"](1, "manual")["boot-source"]
    cfg["initrd_path"] = str(ROOT / "reservation.cpio")
    return cfg


def start(p, sock, mode):
    api(sock, "/machine-config", dict(vcpu_count=1, mem_size_mib=4096 if mode == "fixed" else 512))
    if mode == "elastic":
        api(sock, ROUTE, PROFILE)
    else:
        api(sock, "/balloon", reclaim["CONFIG"])
        if mode == "baseline":
            api(sock, auto["POOL"], dict(total_size_mib=3584))
            api(sock, auto["SCALE"], dict(auto["CONFIG"], max_size_mib=4096))
    api(sock, "/boot-source", source())
    api(sock, "/actions", dict(action_type="InstanceStart"))
    auto["ready"](p)
    if mode != "fixed":
        until(lambda: get(sock, auto["SCALE"])["sample"] is not None)
        check(get(sock, "/memory-reclamation")["active"], "balloon not negotiated")


def ceiling(p, sock, floor):
    def total():
        return floor + get(sock, auto["POOL"])["plugged_size_mib"]

    for cmd, size, target in [(b"E", 992, 1792), (b"F", 1552, 2688),
                              (b"H", 2336, 4096), (b"I", 3072, 4096)]:
        work(p, cmd, size)
        until(lambda: total() == target)
        charge = get(sock, ROUTE)["allocation"]["charged_mib"]
        check(charge == target + 128, charge)
    work(p, b"D", 64)
    until(lambda: total() == floor, 35)
    check(get(sock, ROUTE)["allocation"]["charged_mib"] == floor + 128, "leaked burst")
    work(p, b"V", 64)
    print(f"Verified {floor} to 4096 MiB and back")


def lifecycle(binary, root):
    pool = tools["budget"](root, 4224)
    request = dict(snapshot_path=str(root / "state"), mem_file_path=str(root / "ram"))
    sock = root / "boot"
    with server(binary, sock, pool) as p:
        api(sock, ROUTE, PROFILE)
        check(get(sock, ROUTE) == dict(profile=PROFILE, allocation=None), "premature charge")
        api(sock, "/machine-config", dict(mem_size_mib=256), "PATCH", 400)
        api(sock, auto["SCALE"], dict(enabled=False), status=400)
        api(sock, auto["POOL"], dict(total_size_mib=128), status=400)
        api(sock, "/balloon", reclaim["CONFIG"], status=400)
        boot = source()
        boot["boot_args"] = boot["boot_args"].replace(" memhp_default_state=online_movable", "")
        api(sock, "/boot-source", boot)
        config = get(sock, "/vm/config")
        check(config["memory-reservation"] == PROFILE, "missing profile")
        api(sock, "/actions", dict(action_type="InstanceStart"))
        auto["ready"](p)
        api(sock, ROUTE, PROFILE, status=400)
        api(sock, auto["SCALE"], dict(enabled=False), status=400)
        check(status(binary, pool)["charged_mib"] == 640, "wrong initial charge")
        work(p, b"A", 416)
        until(lambda: capacity(sock) == 768)
        patch(sock, "/vm", {"state": "Paused"})
        saved = get(sock, ROUTE)
        check(saved["allocation"] == dict(charged_mib=896, overhead_mib=128, burst_mib=256), saved)
        api(sock, "/snapshot/create", dict(request, snapshot_type="Full"))
    until(lambda: status(binary, pool)["members"] == 0)
    with server(binary, root / "unmanaged", ""):
        api(root / "unmanaged", ROUTE, PROFILE, status=400)
        api(root / "unmanaged", "/snapshot/load", dict(request, resume_vm=False), status=400)
    sock = root / "restore"
    with server(binary, sock, pool) as p:
        api(sock, "/snapshot/load", dict(request, resume_vm=False))
        check(get(sock, ROUTE) == saved, "restored reservation changed")
        patch(sock, "/vm", {"state": "Resumed"})
        work(p, b"V", 416)
        work(p, b"B", 656)
        until(lambda: capacity(sock) == 1152)
        check(get(sock, ROUTE)["allocation"]["charged_mib"] == 1280, "missing burst")
        # A second job can use movable RAM after the first releases its
        # pages. Keeping 416 MiB resident in boot RAM can starve vmemmap.
        work(p, b"D", 64)
        ceiling(p, sock, 512)
    with server(binary, root / "continuous", pool) as p:
        sock = root / "continuous"
        api(sock, ROUTE, dict(PROFILE, guaranteed_mib=1152))
        api(sock, "/boot-source", source())
        api(sock, "/actions", dict(action_type="InstanceStart"))
        auto["ready"](p)
        ceiling(p, sock, 1152)
    config_path = root / "config.json"
    config_path.write_text(json.dumps(config))
    with ExitStack() as stack:
        os.environ["BLOODBOXER_MEMORY_POOL"] = str(pool)
        stack.callback(os.environ.pop, "BLOODBOXER_MEMORY_POOL")
        proc = stack.enter_context(auto["hp"]["fixture"]["guest"](
            [binary, "--api-sock", root / "config.sock", "--config-file", config_path]))
        auto["ready"](proc)
        check(get(root / "config.sock", ROUTE)["profile"] == PROFILE, "config round trip")
    print("Verified API and config, admission and snapshot")


def measure(binary, mode, root, sizes):
    pool = tools["budget"](root, sizes[-1] * 640 + 3584)
    guests, sockets, rows = [], [], []
    with ExitStack() as stack:
        for count in sizes:
            while len(guests) < count:
                sock = root / f"vm{len(guests)}"
                context = (auto["supervisor"](binary, sock, firecracker=True) if mode == "fixed"
                           else server(binary, sock, pool))
                proc = stack.enter_context(context)
                start(proc, sock, mode)
                work(proc, b"D", 64)
                guests.append(proc)
                sockets.append(sock)
            active = (count + 9) // 10
            def snapshot():
                total = sum(reclaim["pss"](p.pid) for p in guests)
                current = dict(pss_kib=total)
                if mode != "fixed":
                    current["pool"] = status(binary, pool)
                    check(current["pool"]["members"] == count, current)
                return current
            def compress(proc):
                before = time.monotonic_ns()
                work(proc, b"G", 656)
                return round((time.monotonic_ns() - before) / 1e6, 3)
            row = dict(guests=count, active=active, mode=mode, start=snapshot())
            with ThreadPoolExecutor(active) as workers:
                for cmd, size, target in [(b"A", 416, 768), (b"B", 656, 1152)]:
                    list(workers.map(lambda p: work(p, cmd, size), guests[:active]))
                    if mode != "fixed":
                        until(lambda: all(capacity(s) >= target for s in sockets[:active]), 20)
                row["loaded"] = snapshot()
                row["gzip_ms"] = [list(workers.map(compress, guests[:active])) for _ in range(3)]
                row["median_ms"] = statistics.median(v for batch in row["gzip_ms"] for v in batch)
                list(workers.map(lambda p: work(p, b"D", 64), guests[:active]))
            time.sleep(8)
            row["idle"] = snapshot()
            if mode != "fixed":
                check(row["idle"]["pool"]["charged_mib"] == count * 640, row)
            for proc in guests:
                work(proc, b"V", 64)
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path)
    parser.add_argument("--baseline", type=Path, help="Bloodboxer before the reservation API")
    parser.add_argument("--sizes", nargs="+", type=int, default=[10, 25, 50])
    parser.add_argument("--check", action="store_true", help="check the elastic lifecycle instead")
    args = parser.parse_args()
    os.environ.pop("BLOODBOXER_MEMORY_POOL", None)
    if args.check:
        with tempfile.TemporaryDirectory() as name:
            lifecycle(args.binary.resolve(), Path(name))
        return
    if not args.firecracker or args.sizes != sorted(set(args.sizes)) or not 1 <= min(args.sizes) <= max(args.sizes) <= 50:
        parser.error("provide --firecracker and increasing guest counts between 1 and 50")
    binaries = dict(elastic=args.binary, fixed=args.firecracker)
    if args.baseline:
        binaries["baseline"] = args.baseline
    files = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "reservation.cpio", cmdline=ROOT / "tests/command-cmdline")
    report = dict(host=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"), profile=PROFILE,
                  sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in files.items()}, trials=[])
    for mode, binary in binaries.items():
        with tempfile.TemporaryDirectory() as name:
            report["trials"].extend(measure(binary.resolve(), mode, Path(name), args.sizes))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
