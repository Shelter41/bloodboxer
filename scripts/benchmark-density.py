#!/usr/bin/env python3
"""Measure a quiet VM beside CPU-bound neighbours. Requires an isolated cgroup v2 host."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import socket
import subprocess
import sys
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
commands = runpy.run_path(str(ROOT / "scripts/benchmark-commands.py"))
read, request = commands["read_until"], commands["request"]


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def exchange(stream, key, marker=b"\n"):
    stream.sendall(key)
    return read(stream, marker=marker).strip()


@contextmanager
def guest(binary, mode, parent, maximum, quota, online, affinity=None):
    """Move only this VM into its own leaf before exec. Never adjust the parent."""
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp)
        group = Path(tempfile.mkdtemp(prefix="bb-", dir=parent))
        stack.callback(group.rmdir)
        check((group / "cpu.max").exists(), "enable cpu in the delegated parent's subtree first")
        (group / "cpu.max").write_text(f"{quota * 100000} 100000")
        listener = stack.enter_context(socket.socket(socket.AF_UNIX))
        listener.bind(str(work / "agent.sock_5000"))
        listener.listen(1)
        listener.settimeout(20)
        (work / "vmlinux").symlink_to(ROOT / "vmlinux")
        (work / "init.cpio").symlink_to(ROOT / "commands.cpio")
        cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " -- vsock"
        env = os.environ.copy()
        for key in list(env):
            if key.startswith("BLOODBOXER_"):
                del env[key]
        env.update(BLOODBOXER_CPU=benchmark_profile(), BLOODBOXER_VCPUS=str(maximum), BLOOD_THREADS="2")
        if mode.startswith("firecracker"):
            if mode == "firecracker-matched" and online < maximum:
                cmd = f"maxcpus={online} " + cmd
            config = json.loads((ROOT / "tests/reference-boot.json").read_text())
            config["machine-config"]["vcpu_count"] = maximum
            config["boot-source"]["boot_args"] = cmd
            config["vsock"] = dict(guest_cid=3, uds_path="agent.sock")
            (work / "boot.json").write_text(json.dumps(config))
            argv = [binary, "--no-api", "--config-file", "boot.json"]
        else:
            if mode == "auto":
                env["BLOODBOXER_ONLINE_VCPUS"] = "auto"
            if mode == "explicit":
                env["BLOODBOXER_ONLINE_VCPUS"] = str(online)
            argv = [binary, "linux-vsock", "vmlinux", "init.cpio", cmd, "agent.sock"]

        def place():
            (group / "cgroup.procs").write_text("0")
            if affinity is not None:
                os.sched_setaffinity(0, affinity)

        proc = subprocess.Popen(argv, cwd=work, preexec_fn=place, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        try:
            stream, _ = listener.accept()
            stack.enter_context(stream)
            check(read(stream, marker=b"BB_READY\n").endswith(b"BB_READY\n"), "boot")
            actual = (int(exchange(stream, b"I")), int(exchange(stream, b"O")))
            check(actual == (maximum, online), (mode, "present/online", actual, maximum, online))
            yield stream, group, proc.pid
        finally:
            proc.kill()
            proc.wait()


def counters(group):
    return {k: int(v) for k, v in (line.split() for line in (group / "cpu.stat").read_text().splitlines())}


def progress(vm, online):
    stream, _, _ = vm
    before = time.monotonic_ns()
    values = list(map(int, exchange(stream, b"R").split()))
    check(len(values) == online and min(values) > 0, "missing worker")
    return (before + time.monotonic_ns()) // 2, values


def sample(guests, busy, online, count, seconds):
    stream = guests[0][0]
    for _ in range(10):
        request(stream, stream, "T")
    first = [progress(vm, online) for vm in busy]
    stats = [counters(vm[1]) for vm in guests]
    times = []
    start = time.monotonic()
    # Space commands across quota periods rather than sampling a single burst.
    for _ in range(count):
        wall, inner = request(stream, stream, "T")
        times.append([wall, inner])
        time.sleep(seconds / count)
    elapsed = time.monotonic() - start
    usage = []
    for vm, before in zip(guests, stats):
        after = counters(vm[1])
        usage.append({k: after[k] - before[k] for k in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec")})
    rates = []
    for vm, (stamp, previous) in zip(busy, first):
        end, current = progress(vm, online)
        check(all(b > a for a, b in zip(previous, current)), "stalled worker")
        rates.append(round(sum(b-a for a, b in zip(previous, current)) * 1e3 / (end - stamp), 3))
    return dict(vms=len(guests), online_per_busy_vm=online, seconds=elapsed,
                true_ns=times, million_increments_per_second=rates, cpu_stat=usage)


def run(binary, mode, args):
    online = args.quota if mode in ("auto", "firecracker-matched") else 8
    rows = []
    with ExitStack() as stack:
        guests = []
        if not args.loaded:
            guests.append(stack.enter_context(guest(binary, mode, args.parent, 2, 2, 2)))
        for n in args.sizes:
            while len(guests) < n:
                guests.append(stack.enter_context(guest(binary, mode, args.parent, 8, args.quota, online)))
            busy = guests if args.loaded else guests[1:]
            time.sleep(.25)
            pss = [int(next(line.split()[1] for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
                       if line.startswith("Pss:"))) for _, _, pid in guests]
            idle = [counters(group)["usage_usec"] for _, group, _ in guests]
            start = time.monotonic()
            time.sleep(.5)
            idle = [(counters(group)["usage_usec"] - old) / (time.monotonic() - start) / 10000
                    for old, (_, group, _) in zip(idle, guests)]
            for stream, _, _ in busy:
                check(exchange(stream, b"L") == b"started", "load")
            time.sleep(.5)
            row = sample(guests, busy, online, args.count, args.seconds)
            row.update(idle_pss_kib=pss, idle_cpu_percent=idle)
            rows.append(row)
            # Keep boot latency of the next size independent of saturation.
            for stream, _, _ in busy:
                check(exchange(stream, b"Z") == b"stopped", "stop")
            print(mode, n, "VMs verified", file=sys.stderr, flush=True)
    return rows


def verify(binary, parent):
    cpus = sorted(os.sched_getaffinity(0))
    check(len(cpus) >= 8, "verification needs 8 logical CPUs")
    with guest(binary, "auto", parent, 8, 4, 2, cpus[:2]):
        pass
    with guest(binary, "explicit", parent, 8, 4, 2) as (stream, _, _):
        for key, expected in [(b"G", b"0-7\ndone"), (b"K", b"done"), (b"J", b"done"), (b"j", b"done")]:
            check(exchange(stream, key, b"done\n") == expected, ("hotplug", key))
            check(int(exchange(stream, b"O")) == (4 if key == b"J" else 2), "online mask")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True, help="delegated cgroup with cpu enabled for children")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1, 2, 4, 8, 10], help="total VMs including target")
    parser.add_argument("--loaded", action="store_true", help="also saturate the command target with counter loops")
    parser.add_argument("--runs", type=int, default=4)
    parser.add_argument("--quota", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--seconds", type=float, default=2, help="minimum sample duration per size")
    parser.add_argument("--count", type=int, default=100, help="timed commands per size")
    args = parser.parse_args()
    args.parent = args.parent.resolve(strict=True)
    if (args.sizes != sorted(set(args.sizes)) or min(args.sizes) < 1 or
            min(args.runs, args.count) < 1 or not 0 < args.seconds < float("inf")):
        parser.error("use increasing positive sizes and positive runs, count and seconds")
    bb, fc = args.binary.resolve(strict=True), args.firecracker.resolve(strict=True)
    verify(bb, args.parent)
    binaries = {"auto": bb, "firecracker": fc, "fixed": bb, "firecracker-matched": fc}
    files = dict(bloodboxer=bb, firecracker=fc, kernel=ROOT/"vmlinux", agent=ROOT/"commands.cpio")
    data = dict(kernel=platform.release(), logical_cpus=len(os.sched_getaffinity(0)), quota=args.quota,
                loaded=args.loaded, delay_ms=1000 * args.seconds / args.count,
                sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in files.items()}, runs=[])
    modes = list(binaries)
    for _ in range(args.runs):
        trial = {}
        for mode in modes:
            trial[mode] = run(binaries[mode], mode, args)
        data["runs"].append(trial)
        modes = modes[1:] + modes[:1]
    print(json.dumps(data))


if __name__ == "__main__":
    main()
