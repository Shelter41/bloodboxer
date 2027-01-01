#!/usr/bin/env python3
"""Compare automatic, fixed and manual guest memory under a staged allocation."""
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
api, check, supervisor, receive = (hp[k] for k in ("api", "check", "supervisor", "receive"))
rss = runpy.run_path(str(ROOT / "scripts/test-memory-resize.py"))["rss"]
POOL = hp["PATH"]
SCALE = "/memory-autoscaling"
CONFIG = dict(enabled=True, min_size_mib=512, max_size_mib=1024, target_utilization=70,
              grow_threshold=85, shrink_threshold=40, shrink_delay_seconds=1)


def get(sock, path):
    return api(sock, path, method="GET", status=200)


def patch(sock, path, data, status=204):
    api(sock, path, data, "PATCH", status)


def config(cpus, mode):
    cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " memhp_default_state=online_movable psi=1"
    result = {"boot-source": dict(kernel_image_path=str(ROOT / "vmlinux"),
                                   initrd_path=str(ROOT / "autoscale.cpio"), boot_args=cmd),
              "machine-config": dict(mem_size_mib=1024 if mode == "fixed" else 512, vcpu_count=cpus)}
    if mode in ("manual", "auto"):
        result["memory-hotplug"] = {"total_size_mib": 512}
    if mode == "auto":
        result["memory-autoscaling"] = CONFIG
    return result


def ready(p):
    return b"PSI 1\n" in receive(p, b"BB_READY\n")


def work(p, cmd, held, killed=False):
    p.stdin.write(cmd)
    data = receive(p).strip()
    if killed:
        check(data == b"EXIT 9", data)
        return
    pid, actual, total = map(int, data.split())
    check(actual == held, data)
    return dict(pid=pid, held_mib=actual, guest_mib=total)


def until(fn, timeout=12):
    end = time.monotonic() + timeout
    while not fn():
        check(time.monotonic() < end, "condition timed out")
        time.sleep(.025)


def capacity(sock):
    return 512 + get(sock, POOL)["plugged_size_mib"]


def start(p, sock, cpus, mode):
    cfg = config(cpus, mode)
    api(sock, "/machine-config", cfg["machine-config"])
    if "memory-hotplug" in cfg:
        api(sock, POOL, cfg["memory-hotplug"])
    if mode == "auto":
        api(sock, SCALE, CONFIG)
    api(sock, "/boot-source", cfg["boot-source"])
    api(sock, "/actions", {"action_type": "InstanceStart"})
    psi = ready(p)
    if mode == "auto":
        until(lambda: get(sock, SCALE)["sample"] is not None)
    return psi


def trial(binary, reference, cpus, mode, root):
    sock = root / "api"
    with supervisor(binary, sock, firecracker=reference) as p:
        psi = start(p, sock, cpus, mode)
        first = work(p, b"V", 0)
        if mode == "small":
            work(p, b"A", 416)
            time.sleep(.75)
            work(p, b"B", 656, killed=True)
            return dict(psi=psi, first=first, killed=True)
        started = time.monotonic_ns()
        if mode == "manual":
            patch(sock, POOL, {"requested_size_mib": 512})
            until(lambda: capacity(sock) == 1024)
        samples = []
        for cmd, size in ((b"A", 416), (b"B", 656), (b"C", 704)):
            before = time.monotonic_ns()
            reply = work(p, cmd, size)
            elapsed = (time.monotonic_ns() - before) / 1e6
            check(reply["pid"] == first["pid"], reply)
            if cmd != b"C":
                time.sleep(.75)
            current = capacity(sock) if mode != "fixed" else 1024
            samples.append(dict(reply, command_ms=elapsed, capacity_mib=current))
        reached = (time.monotonic_ns() - started) / 1e6
        check(samples[-1]["capacity_mib"] == 1024, samples)
        work(p, b"V", 704)
        loaded = rss(p.pid)
        work(p, b"D", 64)
        dropped = time.monotonic_ns()
        if mode == "manual":
            patch(sock, POOL, {"requested_size_mib": 0})
        if mode != "fixed":
            until(lambda: capacity(sock) == 512)
        settled = (time.monotonic_ns() - dropped) / 1e6 if mode != "fixed" else None
        # A device response may precede Linux finishing the final section.
        while True:
            last = work(p, b"V", 64)
            check(last["pid"] == first["pid"], last)
            if abs(last["guest_mib"] - first["guest_mib"]) <= 4:
                break
            check(time.monotonic_ns() - dropped < 15e9, last)
            time.sleep(.025)
        guest_ms = (time.monotonic_ns() - dropped) / 1e6 if mode != "fixed" else None
        return dict(first=first, psi=psi, samples=samples, workload_ms=reached, release_ms=settled, last=last,
                    guest_release_ms=guest_ms,
                    loaded_rss_kib=loaded, idle_rss_kib=rss(p.pid))


def check_budget(binary, cpus, root):
    sock = root / "api"
    with supervisor(binary, sock) as p:
        start(p, sock, cpus, "auto")
        work(p, b"A", 416)
        until(lambda: (get(sock, SCALE)["sample"] or {}).get("growth_blocked"))
        check(get(sock, SCALE)["sample"]["reason"] == "host_or_cgroup", "wrong reason")
        check(capacity(sock) == 512 and get(sock, POOL)["requested_size_mib"] == 0, "exceeded budget")
        work(p, b"V", 416)
    print("Verified blocked growth under a host cgroup memory limit")


def lifecycle(binary, cpus, root):
    sock = root / "api"
    cfg = config(cpus, "auto")
    cfg["machine-config"]["track_dirty_pages"] = True
    path = root / "config"
    path.write_text(json.dumps(cfg))
    def save(name, kind):
        api(sock, "/snapshot/create", dict(snapshot_path=str(root / name),
            mem_file_path=str(root / (name + ".ram")), snapshot_type=kind))

    with hp["fixture"]["guest"]([binary, "--api-sock", sock, "--config-file", path]) as p:
        ready(p)
        check(get(sock, "/vm/config")["memory-autoscaling"] == CONFIG, "config file")
        until(lambda: get(sock, SCALE)["sample"] is not None)
        patch(sock, POOL, dict(requested_size_mib=128), 400)
        patch(sock, "/vm", {"state": "Paused"})
        save("base", "Full")
        patch(sock, "/vm", {"state": "Resumed"})
        held = work(p, b"A", 416)
        until(lambda: capacity(sock) == 768)
        patch(sock, "/vm", {"state": "Paused"})
        save("next", "Diff")
        patch(sock, "/vm", {"state": "Resumed"})

    for name in ("base", "next"):
        with supervisor(binary, sock) as p:
            backend = dict(backend_type="File", backend_path=str(root / "base.ram"))
            if name == "next":
                backend["diff_paths"] = [str(root / "next.ram")]
            api(sock, "/snapshot/load", dict(snapshot_path=str(root / name), mem_backend=backend, resume_vm=False))
            check(get(sock, SCALE) == dict(policy=CONFIG, sample=None), "lost policy or retained stale sample")
            patch(sock, "/vm", {"state": "Resumed"})
            until(lambda: get(sock, SCALE)["sample"] is not None)
            if name == "next":
                check(work(p, b"V", 416)["pid"] == held["pid"], "restored data")
                work(p, b"D", 64)
                until(lambda: capacity(sock) == 512)
            api(sock, SCALE, {"enabled": False})
            patch(sock, POOL, dict(requested_size_mib=128))
            until(lambda: capacity(sock) == 640)
            api(sock, SCALE, CONFIG)
            until(lambda: capacity(sock) == 512)
    print("Verified config file, automatic growth, Full and Diff, fresh telemetry, manual override and re-enable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, help="stock fixed RAM reference")
    parser.add_argument("--manual-reference", type=Path, help="optional alternate Firecracker build for hotplug")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--check-budget", action="store_true", help="run under a 640 MiB memory.max")
    parser.add_argument("--check", action="store_true", help="check policy lifecycle and snapshot restore")
    parser.add_argument("--oom", action="store_true", help="also run a synthetic undersized fixed guest")
    args = parser.parse_args()
    if args.runs < 1 or (args.manual_reference and not args.firecracker):
        parser.error("positive run count required and --manual-reference requires --firecracker")
    binary = args.binary.resolve(strict=True)
    if args.check_budget:
        with tempfile.TemporaryDirectory() as tmp:
            check_budget(binary, args.vcpus, Path(tmp))
        return
    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            lifecycle(binary, args.vcpus, Path(tmp))
        return
    binaries = {"bloodboxer": binary}
    if args.firecracker:
        binaries["firecracker"] = args.firecracker.resolve(strict=True)
        binaries["manual"] = (args.manual_reference or args.firecracker).resolve(strict=True)
    cases = {"bloodboxer_auto": ("bloodboxer", "auto"), "bloodboxer_fixed": ("bloodboxer", "fixed"),
             "bloodboxer_manual": ("bloodboxer", "manual")}
    if args.firecracker:
        cases.update(firecracker_fixed=("firecracker", "fixed"), firecracker_manual=("manual", "manual"))
    if args.oom:
        cases["bloodboxer_small"] = ("bloodboxer", "small")
        if args.firecracker:
            cases["firecracker_small"] = ("firecracker", "small")
    samples = {key: [] for key in cases}
    for i in range(args.runs):
        for name in list(cases)[::1 if i % 2 == 0 else -1]:
            key, mode = cases[name]
            with tempfile.TemporaryDirectory() as tmp:
                samples[name].append(trial(binaries[key], key != "bloodboxer", args.vcpus, mode, Path(tmp)))
    inputs = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "autoscale.cpio", cmdline=ROOT / "tests/command-cmdline")
    hashes = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in inputs.items()}
    medians = {k: {field: statistics.median(r[field] for r in rows) for field in ("workload_ms", "release_ms", "guest_release_ms", "loaded_rss_kib", "idle_rss_kib")
                   if rows[0].get(field) is not None} for k, rows in samples.items()}
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
                          policy=CONFIG, vcpus=args.vcpus, sha256=hashes, medians=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
