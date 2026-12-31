#!/usr/bin/env python3
"""Verify CPU progress under load, pause and full restore on both VMMs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import select
import statistics
import subprocess
import tempfile
import time

from detect_cpu import vendor

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, elapsed, read, supervisor = (
    fixture[name] for name in ("api", "check", "elapsed", "read", "supervisor")
)


def request(proc, command):
    proc.stdin.write(command)
    return read(proc, b"\n").strip()


def progress(proc, previous, command=b"R"):
    time.sleep(.08)
    current = list(map(int, request(proc, command).split()))
    check(len(previous) == len(current) and all(a < b for a, b in zip(previous, current)),
          ("pinned CPU stalled", previous, current))
    return current


def paused(proc, reference, hold_ms):
    # Verify the host-side execution threads stop consuming CPU. The API
    # process can sleep independently of its vCPUs, so inspect the VM pid.
    pid = proc.pid
    if not reference:
        pid, = subprocess.check_output(["ps", "--ppid", str(pid), "-o", "pid="], text=True).split()

    def ticks():
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])

    before = ticks()
    check(not select.select([proc.stdout], [], [], hold_ms / 1000)[0], "guest output while paused")
    check(ticks() - before <= 1, "VMM still busy after pause")
    return int(pid)


def scheduled(pid):
    # Read only this test VM's task counters. Keep host TIDs out of reports.
    tasks = Path(f"/proc/{pid}/task")
    counters = {}
    for task in tasks.iterdir():
        try:
            counters[int(task.name)] = tuple(map(int, (task / "schedstat").read_text().split()))
        except (FileNotFoundError, ProcessLookupError):
            # A helper can exit between directory enumeration and read.
            if int(task.name) == pid:
                raise
    return counters


def scheduling(pid, start):
    end = scheduled(pid)
    # A VMM may create threads on resume. New tasks start at zero.

    def delta(tid):
        runtime, wait, slices = (b - a for a, b in zip(start.get(tid, (0, 0, 0)), end[tid]))
        return dict(cpu_ms=round(runtime/1e6, 3), wait_ms=round(wait/1e6, 3), slices=slices)
    others = [delta(t) for t in end if t != pid]
    return dict(main=delta(pid), other_threads=others,
                created=len(end.keys() - start.keys()), exited=len(start.keys() - end.keys()))


def trial(binary, reference, boot, cpus, memory, profile, hold_ms, background, settle_ms, throughput, guest_time):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        state, ram = Path(tmp) / "state", Path(tmp) / "ram"
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=memory, smt=False))
            api(sock, "/boot-source", boot)
            start = time.monotonic_ns()
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(proc, b"BB_READY\n")
            ready = elapsed(start)
            check(int(request(proc, b"O")) == cpus, "unexpected number of online CPUs")
            workload = {}
            if throughput:
                # The guest reports the elapsed time around fork/exec/wait.
                # gzip -t validates the CRC and scan checks every search.
                for cmd, field in [(b"g", "gzip_ms"), (b"m", "scan_ms")]:
                    reply = request(proc, cmd)
                    if cmd == b"m":
                        flag, _, ack = reply.partition(b"\n")
                        check(flag in (b"avx2", b"no-avx2"), reply)
                        workload["avx2"] = flag == b"avx2"
                        reply = ack or read(proc, b"\n").strip()
                    check(reply.startswith(b"@") and len(reply) == 9, reply)
                    workload[field] = int(reply[1:], 16) / 1e6
            check(request(proc, b"N" if background else b"L") == b"started", "start workers")
            before = progress(proc, [0] * cpus, b"r" if guest_time else b"R")
            # Separate the last console write from pause without changing
            # either paused interval or interrupting the pinned workers.
            if settle_ms:
                time.sleep(settle_ms / 1000)
            start = time.monotonic_ns()
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            pause = elapsed(start)
            paused(proc, reference, hold_ms)
            start = time.monotonic_ns()
            api(sock, "/snapshot/create", dict(snapshot_type="Full", snapshot_path=str(state),
                                               mem_file_path=str(ram)))
            save = elapsed(start)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            progress(proc, before)
            check(request(proc, b"Z") == b"stopped", "stop workers")
        with supervisor(binary, sock, firecracker=reference) as proc:
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(ram))))
            active = api(sock, "/machine-config", method="GET", status=200)
            check(active["vcpu_count"] == cpus and active["mem_size_mib"] == memory, active)
            pid = paused(proc, reference, hold_ms)
            if profile:
                tasks = scheduled(pid)
                host = scheduled(os.getpid())
            start = time.monotonic_ns()
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            ack = elapsed(start)
            proc.stdin.write(b"P")
            check(read(proc, b"+") == b"+", "ping after resume")
            resume = elapsed(start)
            stats = {}
            if profile:
                stats = scheduling(pid, tasks)
                stats["client"] = scheduling(os.getpid(), host)["main"]
            if guest_time:
                # The last counter write can straddle the snapshot. Report
                # how much of that interval Linux charged to the agent.
                stamps = list(map(int, request(proc, b"p").split()))
                check(len(stamps) == 6 and all(stamps[i] >= stamps[i-2] for i in range(2, 6)),
                      ("guest clock went backwards", stamps))
                workload["guest_ns"] = dict(zip(
                    ("report_wall", "report_cpu", "written_wall", "written_cpu", "ping_wall", "ping_cpu"), stamps))
            check(int(request(proc, b"O")) == cpus, "CPU count changed on restore")
            # Check twice so that ticks before the original pause cannot
            # mask a failure to run a secondary CPU after restore.
            after = progress(proc, progress(proc, before))
            check(request(proc, b"Z") == b"stopped", "stop restored workers")
        return dict(start_to_ready_ms=ready, pause_ms=pause, create_ms=save,
                    resume_api_ms=ack, resume_to_ping_ms=resume, scheduling=stats,
                    ticks_before=before, ticks_restored=after, **workload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), required=True)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--baseline", type=Path, help="rotate an earlier SMP build with both VMMs")
    profiles = ("host", "intel-no-pmu", "portable-v1", "portable-v2", "portable-avx2")
    parser.add_argument("--compare-cpu", choices=profiles, help="rotate another CPU profile on the current executable")
    parser.add_argument("--baseline-cpu", choices=profiles,
                        help="CPU profile for the baseline binary only")
    parser.add_argument("--baseline-pause-clock", choices=("elapsed", "freeze"),
                        help="override the pause clock for the baseline, including same-binary comparisons")
    parser.add_argument("--guest-time", action="store_true",
                        help="sample guest monotonic and thread CPU clocks around the final write and ping")
    parser.add_argument("--throughput", action="store_true",
                        help="also time 32 MiB gzip decompression and 2 GiB of libc byte searches")
    parser.add_argument("--background-load", action="store_true",
                        help="run only the pinned guest counter loops at nice +10")
    parser.add_argument("--settle-ms", type=int, default=0,
                        help="leave the guest running after its last counter reply before pausing")
    parser.add_argument("--hold-ms", type=int, default=80,
                        help="check for a quiet VM for this long before save and again before resume")
    parser.add_argument("--schedstat", action="store_true", help="sample per-thread CPU and run queue time around resume")
    args = parser.parse_args()
    if args.baseline_cpu and not args.baseline:
        parser.error("--baseline-cpu requires --baseline")
    if args.baseline_pause_clock and not args.baseline:
        parser.error("--baseline-pause-clock requires --baseline")
    if args.settle_ms < 0:
        parser.error("settle-ms cannot be negative")
    if args.hold_ms < 1 or args.runs < 1 or not 256 <= args.memory_mib <= 16384:
        parser.error("runs and hold-ms must be positive and memory must be 256–16384 MiB")
    files = dict(bloodboxer=args.binary.resolve(strict=True), firecracker=args.firecracker.resolve(strict=True),
                 kernel=args.kernel.resolve(strict=True), init=ROOT / "commands.cpio")
    boot = dict(kernel_image_path=str(files["kernel"]), initrd_path=str(files["init"]),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    samples = {"bloodboxer": [], "firecracker": []}
    if args.baseline:
        files["baseline"] = args.baseline.resolve(strict=True)
        samples["baseline"] = []
    if args.compare_cpu:
        files["comparison"] = files["bloodboxer"]
        samples["comparison"] = []
    names = list(samples)
    profile = os.getenv("BLOODBOXER_CPU", "host")
    clock = os.getenv("BLOODBOXER_PAUSE_CLOCK", "freeze")
    baseline_clock = args.baseline_pause_clock or clock
    modes = dict(baseline=args.baseline_cpu or profile, comparison=args.compare_cpu)
    for i in range(args.runs + 1):
        for key in names:
            os.environ["BLOODBOXER_CPU"] = modes.get(key, profile)
            os.environ["BLOODBOXER_PAUSE_CLOCK"] = baseline_clock if key == "baseline" else clock
            row = trial(files[key], key == "firecracker", boot, args.vcpus, args.memory_mib,
                        args.schedstat, args.hold_ms, args.background_load, args.settle_ms, args.throughput, args.guest_time)
            if i:
                samples[key].append(row)
        names = names[1:] + names[:1]
    medians = {k: {field: statistics.median(r[field] for r in rows)
                   for field in rows[0] if field.endswith("_ms")} for k, rows in samples.items()}
    print(json.dumps(dict(host_kernel=platform.release(), cpu_vendor=vendor(), cpu_profile=profile,
          pause_clock=clock, baseline_pause_clock=baseline_clock if args.baseline else None,
          guest_time=args.guest_time,
          baseline_cpu=args.baseline_cpu or (profile if args.baseline else None), compare_cpu=args.compare_cpu,
          vcpus=args.vcpus, hold_ms=args.hold_ms, worker_nice=10 if args.background_load else 0,
          settle_ms=args.settle_ms, memory_mib=args.memory_mib, cmdline=boot["boot_args"],
          sha256={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()},
          median=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
