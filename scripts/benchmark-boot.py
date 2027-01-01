#!/usr/bin/env python3
"""Compare process start to the first userspace marker on a local KVM test host."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import selectors
import statistics
import subprocess
import tempfile
import time

TESTS = Path(__file__).resolve().parents[1] / "tests"
READY = b"Bloodboxer: init reached userspace"


@contextmanager
def trace_entry():
    """Private tracefs instance, following only this launcher and its children."""
    root = Path("/sys/kernel/tracing/instances") / f"boot-{os.getpid()}"
    root.mkdir()
    try:
        def put(path, value):
            (root / path).write_text(f"{value}\n")

        put("trace_clock", "mono")
        for kind in ("event", "ftrace"):
            put(f"set_{kind}_pid", os.getpid())
        put("options/event-fork", 1)
        put("options/function-fork", 1)
        put("set_ftrace_filter", "kvm_arch_init_vm kvm_arch_vcpu_create "
            "kvm_arch_vcpu_ioctl_run kvm_arch_prepare_memory_region ksys_read ksys_pread64")
        put("current_tracer", "function")
        put("events/kvm/kvm_entry/enable", 1)
        # Stop after the first entry. Logging every guest exit would skew console timings.
        put("events/kvm/kvm_entry/trigger", "traceoff:1")
        yield root
    finally:
        root.rmdir()


def entry_times(trace, start, ready):
    events = {}
    for line in trace.splitlines():
        m = re.search(r" (\d+\.\d+): (kvm_\w+|ksys_\w+)", line)
        if m:
            delta = round(float(m[1]) * 1000 - start / 1e6, 3)
            if delta >= 0:
                events.setdefault(m[2], []).append(delta)
    entries = events.get("kvm_entry", [])
    if len(entries) != 1 or entries[0] >= (ready - start) / 1e6:
        raise RuntimeError("missing or inconsistent first KVM entry")
    return events


def footprint(pid):
    root = Path("/proc") / str(pid)
    fields = {}
    for name in ("status", "smaps_rollup"):
        for line in (root / name).read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("Rss", "Pss", "Pss_Anon", "AnonHugePages", "VmHWM", "Threads"):
                fields[key] = int(value.split()[0])
    # utime includes guest time. Do not count it twice.
    ticks = (root / "stat").read_text().rsplit(")", 1)[1].split()
    fields["guest_ticks"] = int(ticks[40])
    fields["host_ticks"] = int(ticks[11]) + int(ticks[12]) - int(ticks[40])
    return fields


def measure(argv, work, trace=None, thp=False, cpu_mode=""):
    env = {**os.environ, "BLOODBOXER_THP": "1" if thp else "0"}
    env["BB_TEST_CPU"] = cpu_mode
    if cpu_mode:
        env["BLOODBOXER_CPU"] = "intel-no-pmu" if "pmu-off" in cpu_mode else "host"
    log = bytearray()
    ready = None
    profile = {}
    start = time.monotonic_ns()
    deadline = start + 30_000_000_000
    with subprocess.Popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    left = (deadline - time.monotonic_ns()) / 1e9
                    if left <= 0 or not poll.select(left):
                        raise TimeoutError("guest console stalled")
                    data = os.read(proc.stdout.fileno(), 16384)
                    if not data:
                        break
                    log.extend(data)
                    if len(log) > 2**20:
                        raise RuntimeError("guest console limit exceeded")
                    if ready is None and READY in log:
                        ready = time.monotonic_ns()
                        if trace:
                            profile["at_marker"] = footprint(proc.pid)
                            events = entry_times((trace / "trace").read_text(), start, ready)
                            profile["events_ms"] = events
                            entry = events["kvm_entry"][0]
                            profile["launch_to_entry_ms"] = entry
                            profile["entry_to_init_ms"] = round((ready - start) / 1e6 - entry, 3)
                            profile["console_bytes"] = len(log)
            rc = proc.wait(timeout=max(0, (deadline - time.monotonic_ns()) / 1e9))
        finally:
            if proc.poll() is None:
                proc.kill()
    if rc or ready is None or b"System RAM" not in log or b"Restarting system" not in log:
        raise RuntimeError(f"invalid boot (exit {rc}): {log[-800:]!r}")
    ranges = [(int(a, 16), int(b, 16)) for a, b in
              re.findall(rb"([0-9a-f]+)-([0-9a-f]+) : System RAM", log)]
    # Linux excludes the legacy firmware area. Check the guest view on
    # every boot so a VMM that ignored the requested size cannot win.
    expected = int(env["BLOODBOXER_MEMORY_MIB"]) << 20
    total = sum(b - a + 1 for a, b in ranges)
    if not expected - (1 << 20) < total <= expected:
        raise RuntimeError(f"expected {expected} bytes, saw {ranges}")
    profile["system_ram"] = ranges
    pio = re.search(rb"BB_PIO (\d+) (\d+)", log)
    if pio:
        profile["pio_ns_per_read"] = round(int(pio[2]) / int(pio[1]), 2)
    if trace and b"BB_COUNT " in log:
        profile["initcalls_seen"] = int(re.search(rb"BB_COUNT (\d+)", log)[1])
        profile["initcalls_ge_100us"] = [
            [name.decode(), int(us)] for name, us in re.findall(rb"BB_CALL (\S+) (\d+)", log)
        ]
    return round((ready - start) / 1e6, 3), profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bloodboxer", "firecracker", "kernel", "initramfs"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--baseline", type=Path, help="optional earlier Bloodboxer binary")
    parser.add_argument("--runs", type=int, default=10, help="measured boots per binary")
    parser.add_argument("--pio", action="store_true", help="require the guest COM1 exit fixture")
    parser.add_argument("--profile", action="store_true",
                        help="trace first KVM entry on an isolated Linux host with tracefs access")
    parser.add_argument("--thp", action="store_true",
                        help="also run both VMMs with transparent huge pages requested")
    parser.add_argument("--cpu-experiment", action="store_true",
                        help="Intel only, use the cpu-profile test binary with THP on both VMMs")
    parser.add_argument("--cmdline", type=Path, default=TESTS / "cmdline")
    parser.add_argument("--memory-mib", type=int, default=256)
    args = parser.parse_args()
    if not 256 <= args.memory_mib <= 16384:
        parser.error("--memory-mib must be between 256 and 16384")
    if args.runs < 1:
        parser.error("--runs must be positive")
    if args.cpu_experiment and (args.bloodboxer.name != "cpu-profile" or args.baseline
                                or "GenuineIntel" not in Path("/proc/cpuinfo").read_text()):
        parser.error("use --bloodboxer ./cpu-profile without --baseline on Intel")
    paths = {k: v.resolve(strict=True) for k, v in vars(args).items() if isinstance(v, Path) and k != "cmdline"}
    cmdline = args.cmdline.read_text().strip()
    config = json.loads((TESTS / "reference-boot.json").read_text())
    config["machine-config"]["mem_size_mib"] = args.memory_mib
    os.environ["BLOODBOXER_MEMORY_MIB"] = str(args.memory_mib)
    config["boot-source"]["boot_args"] = cmdline
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "vmlinux").symlink_to(paths["kernel"])
        (work / "init.cpio").symlink_to(paths["initramfs"])
        (work / "boot.json").write_text(json.dumps(config))
        guest = ["linux", "vmlinux", "init.cpio", cmdline]
        commands = {
            "bloodboxer": [paths["bloodboxer"], *guest],
            "firecracker": [paths["firecracker"], "--no-api", "--config-file", "boot.json"],
        }
        cpu_modes = {}
        if args.thp or args.cpu_experiment:
            commands["bloodboxer_thp"] = commands["bloodboxer"]
            config["machine-config"]["huge_pages"] = "Transparent"
            (work / "thp.json").write_text(json.dumps(config))
            commands["firecracker_thp"] = [*commands["firecracker"][:-1], "thp.json"]
        if args.cpu_experiment:
            cpu_modes = {name: name for name in ("pmu-off", "fast-string", "pmu-off+fast-string")}
            commands = {name: commands[name] for name in ("bloodboxer_thp", "firecracker_thp")}
            for name in cpu_modes:
                commands[name] = commands["bloodboxer_thp"]
        if args.baseline:
            commands["baseline"] = [paths["baseline"], *guest]
        maps = {}
        samples = {name: [] for name in commands}
        profiles = {name: [] for name in commands}
        names = list(commands)
        # Warm file caches once, then rotate the starting position each round.
        for i in range(args.runs + 1):
            for name in names:
                thp = name == "bloodboxer_thp" or name in cpu_modes
                mode = cpu_modes.get(name, "")
                if args.profile:
                    with trace_entry() as trace:
                        elapsed, profile = measure(commands[name], work, trace, thp, mode)
                else:
                    elapsed, profile = measure(commands[name], work, thp=thp, cpu_mode=mode)
                ranges = profile.pop("system_ram")
                if maps.setdefault(name, ranges) != ranges:
                    raise RuntimeError("inconsistent guest RAM map")
                if i:
                    samples[name].append(elapsed)
                    if args.pio and "pio_ns_per_read" not in profile:
                        raise RuntimeError(f"missing COM1 timing for {name} in round {i}")
                    if args.profile or args.pio:
                        profiles[name].append(profile)
            names = names[1:] + names[:1]
    print(json.dumps({
        "memory_mib": args.memory_mib,
        "host_kernel": platform.release(),
        "cpu_profile": os.getenv("BLOODBOXER_CPU", "host"),
        "cmdline": cmdline,
        "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
        "system_ram_inclusive": maps,
        "process_to_init_ms": samples,
        **({"profiles": profiles, "clock_ticks_per_sec": os.sysconf("SC_CLK_TCK")}
           if args.profile or args.pio else {}),
        "median_ms": {k: statistics.median(v) for k, v in samples.items()},
    }, indent=2))


if __name__ == "__main__":
    main()
