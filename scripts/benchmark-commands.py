#!/usr/bin/env python3
"""Measure sequential requests on a warm KVM guest over serial or virtio-vsock."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import select
import socket
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "P": ("ping", b"+"),
    "A": ("true_short", b"+"),
    "T": ("true", b""),
    "U": ("uname", b"Linux\n"),
    "uname -s\n": ("uname_text", b"Linux\n"),
    "B": ("shell_256", b"0" * 256),
    "S": ("shell_uname", b"Linux\n"),
    "E": ("shell_echo", b"hello\n"),
}
WARMUP = 10


def read_until(pipe, marker=None, length=0):
    data = bytearray()
    deadline = time.monotonic() + (15 if marker else 3)
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([pipe], [], [], left)[0]:
            raise TimeoutError(f"console stalled: {data[-300:]!r}")
        part = os.read(pipe.fileno(), 4096)
        if not part or len(data) > 2**20:
            raise RuntimeError(f"invalid guest output: {data[-300:]!r}")
        data.extend(part)
        if (marker and data.endswith(marker)) or (not marker and len(data) >= length):
            return data


def request(writer, reader, key):
    _, prefix = CASES[key]
    size = len(prefix) + (0 if prefix == b"+" else 10)
    token = key.encode()
    start = time.monotonic_ns()
    os.write(writer.fileno(), token)
    data = read_until(reader, length=size)
    wall = time.monotonic_ns() - start
    if len(data) != size or not data.startswith(prefix):
        raise RuntimeError(f"{key} unexpected output: {data!r}")
    if prefix == b"+":
        return wall, None
    match = re.fullmatch(rb"@([0-9a-f]{8})\n", data[len(prefix):])
    if not match:
        raise RuntimeError(f"{key} invalid completion: {data!r}")
    return wall, int(match[1], 16)


def cpu_seconds(pid):
    # Process totals include the vCPU thread. Split after comm, which may contain spaces.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def trace_pings(pid, stream, count):
    """Collect operation counts in an isolated tracefs instance, outside timing."""
    for _ in range(WARMUP):
        request(stream, stream, "P")
    root = Path("/sys/kernel/tracing/instances") / f"vsock-{os.getpid()}"
    root.mkdir()
    try:
        def put(path, value):
            (root / path).write_text(f"{value}\n")

        put("tracing_on", 0)
        tids = [p.name for p in Path(f"/proc/{pid}/task").iterdir()]
        put("set_event_pid", " ".join(tids))
        # x86-64 recvfrom and rt_sigtimedwait. Some kernels expose only
        # raw syscall tracing. Retain counts, never arguments or guest data.
        put("events/raw_syscalls/sys_enter/filter", "id == 45 || id == 128")
        events = ("kvm/kvm_userspace_exit", "kvm/kvm_mmio", "raw_syscalls/sys_enter")
        for event in events:
            put(f"events/{event}/enable", 1)
        put("tracing_on", 1)
        for _ in range(count):
            request(stream, stream, "P")
        put("tracing_on", 0)
        trace = (root / "trace").read_text()
        sizes = re.search(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)", trace)
        if not sizes or sizes[1] != sizes[2]:
            raise RuntimeError("missing or incomplete ping trace")
        totals = {event.split("/")[1]: trace.count(f": {event.split('/')[1]}:") for event in events}
        if not totals["kvm_userspace_exit"]:
            raise RuntimeError("no KVM exits captured")
        totals["recvfrom"] = trace.count(": sys_enter: NR 45 ")
        totals["rt_sigtimedwait"] = trace.count(": sys_enter: NR 128 ")
        if totals.pop("sys_enter") != totals["recvfrom"] + totals["rt_sigtimedwait"]:
            raise RuntimeError("unknown syscall trace format")
        totals["mmio_exits"] = trace.count("reason KVM_EXIT_MMIO ")
        totals["interrupted"] = trace.count("reason restart ")
        totals["rx_kicks"] = len(re.findall(r"mmio write len 4 gpa 0x[0-9a-f]+050 val 0x0\b", trace))
        totals["tx_kicks"] = len(re.findall(r"mmio write len 4 gpa 0x[0-9a-f]+050 val 0x1\b", trace))
        totals["pings"] = count
        return totals
    finally:
        root.rmdir()


def task_times(pid):
    # schedstat counts nanoseconds actually scheduled, including guest
    # execution on the vCPU. Only compare the same live threads.
    return {t.name: int((t / "schedstat").read_text().split()[0])
            for t in Path(f"/proc/{pid}/task").iterdir()}


@contextmanager
def launch_trace(enabled):
    """Count exits from launch to BB_READY. Never use traced boots for latency."""
    if not enabled:
        yield None
        return
    root = Path("/sys/kernel/tracing/instances") / f"launch-{os.getpid()}"
    root.mkdir()
    try:
        (root / "tracing_on").write_text("0")
        (root / "set_event_pid").write_text(str(os.getpid()))
        (root / "options/event-fork").write_text("1")
        (root / "events/kvm/kvm_userspace_exit/enable").write_text("1")
        (root / "tracing_on").write_text("1")
        yield root
    finally:
        root.rmdir()


def launch_counts(root):
    (root / "tracing_on").write_text("0")
    trace = (root / "trace").read_text()
    sizes = re.search(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)", trace)
    exits = trace.count(": kvm_userspace_exit:")
    if not sizes or not exits or exits != int(sizes[2]) or sizes[1] != sizes[2]:
        raise RuntimeError("incomplete launch trace")
    return dict(boot_exits=exits, boot_io=trace.count("reason KVM_EXIT_IO "),
                boot_mmio=trace.count("reason KVM_EXIT_MMIO "))


def run(argv, work, count, idle_ms, listener, wrap_test, trace_count, mode, machine):
    samples = {name: [] for name, _ in CASES.values()}
    stream = None
    output = subprocess.DEVNULL if listener else subprocess.PIPE
    env = os.environ.copy()
    if machine:
        env["BLOODBOXER_MACHINE"] = machine
    if mode:
        env["BLOODBOXER_VSOCK"] = mode
    launched = time.monotonic_ns()
    with launch_trace(machine and trace_count) as launch, subprocess.Popen(
            argv, cwd=work, env=env, stdin=subprocess.PIPE, stdout=output, bufsize=0) as proc:
        try:
            if listener:
                stream, _ = listener.accept()
                reader = writer = stream
            else:
                reader, writer = proc.stdout, proc.stdin
            read_until(reader, marker=b"BB_READY\n")
            boot_ms = round((time.monotonic_ns() - launched) / 1e6, 3)
            boot_trace = launch_counts(launch) if launch else {}
            time.sleep(0.2)
            pss = int(next(line for line in Path(f"/proc/{proc.pid}/smaps_rollup").read_text().splitlines()
                           if line.startswith("Pss:")).split()[1])
            cpu = cpu_seconds(proc.pid)
            start = time.monotonic()
            time.sleep(1)
            idle_percent = 100 * (cpu_seconds(proc.pid) - cpu) / (time.monotonic() - start)
            trace = trace_pings(proc.pid, stream, trace_count) if trace_count else None
            if trace:
                trace.update(boot_trace)
            if wrap_test:
                # Each exchange consumes at least one TX and RX entry. Force
                # both 16-bit indices to wrap on one live connection.
                for _ in range(65537):
                    request(writer, reader, "P")
            keys = list(CASES)
            for i in range(count + WARMUP):
                if mode and i == WARMUP:
                    begin = task_times(proc.pid)
                for key in keys:
                    if idle_ms:
                        time.sleep(idle_ms / 1000)
                    wall, guest = request(writer, reader, key)
                    if i >= WARMUP:
                        samples[CASES[key][0]].append((wall, guest))
                keys = keys[1:] + keys[:1]
            usage = None
            if mode:
                end = task_times(proc.pid)
                if begin.keys() != end.keys() or not end:
                    raise RuntimeError("thread set changed during timing")
                total_ns = sum(end[t] - begin[t] for t in end)
                usage = dict(threads=len(end), scheduled_ns=total_ns)
            os.write(writer.fileno(), b"Q")
            proc.communicate(timeout=10)
            if proc.returncode:
                raise RuntimeError(f"VMM exited with {proc.returncode}")
        finally:
            if stream:
                stream.close()
            if proc.poll() is None:
                proc.kill()
    return samples, round(idle_percent, 2), boot_ms, pss, trace, usage


def summarize(values):
    ordered = sorted(values)
    return {f"p{p}": round(ordered[math.ceil(len(values) * p / 100) - 1] / 1000, 2)
            for p in (50, 95, 99)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--bloodboxer", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path, help="another build supporting linux-stdio")
    parser.add_argument("--boots", type=int, default=6)
    parser.add_argument("--count", type=int, default=100, help="requests per case per boot")
    parser.add_argument("--transport", choices=("serial", "vsock"), default="serial")
    parser.add_argument("--worker", action="store_true",
                        help="include fixed echo in a persistent guest shell (new agent only)")
    parser.add_argument("--thp", action="store_true",
                        help="request transparent huge pages on both VMMs")
    parser.add_argument("--disk", action="store_true", help="boot the agent from a fresh Ubuntu ext4 image over vsock")
    parser.add_argument("--trace-pings", type=int, default=0,
                        help="count tracefs events for extra vsock pings before timed samples")
    parser.add_argument("--wrap-test", action="store_true",
                        help="verify 65537 vsock round trips before warmup on each boot")
    parser.add_argument("--vmm-cpu", type=int, help="pin each VMM process with taskset")
    parser.add_argument("--idle-ms", type=int, default=0, help="delay before each timed request")
    parser.add_argument("--raw", type=Path, help="save per-boot pairs [wall_ns, guest_ns]")
    parser.add_argument("--compare-notify", action="store_true",
                        help="rotate signal, irqfd and eventfd modes with Firecracker on vsock")
    parser.add_argument("--compare-machine", action="store_true",
                        help="rotate compatible and minimal hardware with Firecracker on vsock")
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=1)
    args = parser.parse_args()
    os.environ["BLOODBOXER_VCPUS"] = str(args.vcpus)
    if not 256 <= args.memory_mib <= 16384:
        parser.error("--memory-mib must be between 256 and 16384")
    if args.compare_machine and (args.transport != "vsock" or args.compare_notify or not args.firecracker):
        parser.error("--compare-machine requires vsock, --firecracker and no --compare-notify")
    if args.bloodboxer.name == "cpu-profile" and "pmu-off" in os.getenv("BB_TEST_CPU", ""):
        os.environ["BLOODBOXER_CPU"] = "intel-no-pmu"
    if args.compare_notify and args.transport != "vsock":
        parser.error("--compare-notify requires --transport vsock")
    if args.worker:
        CASES["W"] = ("worker_echo", b"hello\n")
    if args.disk and args.transport != "vsock":
        parser.error("--disk requires --transport vsock")
    if args.trace_pings < 0 or (args.trace_pings and args.transport != "vsock"):
        parser.error("--trace-pings needs a nonnegative count and vsock")
    if args.wrap_test and args.transport != "vsock":
        parser.error("--wrap-test requires --transport vsock")
    if args.idle_ms < 0:
        parser.error("idle-ms cannot be negative")
    if min(args.boots, args.count) < 1:
        parser.error("boots and count must be positive")
    fixture = ({"disk-agent": ROOT / "disk-agent", "ubuntu.tar.gz": ROOT / "ubuntu.tar.gz"}
               if args.disk else {"init.cpio": ROOT / "commands.cpio"})
    paths = {name: path.resolve(strict=True) for name, path in {
        "bloodboxer": args.bloodboxer, "firecracker": args.firecracker,
        "baseline": args.baseline, "vmlinux": args.kernel.resolve(strict=True),
        **fixture,
    }.items() if path}
    # The boot smoke test disables ACPI. That kept the reference vCPU busy
    # while idle on our test machine, skewing command timings after a pause.
    tests = ROOT / "tests"
    cmdline = (tests / ("disk-cmdline" if args.disk else "command-cmdline")).read_text().strip()
    config = json.loads((tests / ("reference-disk.json" if args.disk else "reference-boot.json")).read_text())
    os.environ["BLOODBOXER_THP"] = "1" if args.thp else "0"
    if args.thp:
        config["machine-config"]["huge_pages"] = "Transparent"
    vsock = args.transport == "vsock"
    if vsock:
        cmdline += " -- vsock"
        config["vsock"] = {"guest_cid": 3, "uds_path": "agent.sock"}
    config["machine-config"].update(mem_size_mib=args.memory_mib, vcpu_count=args.vcpus)
    os.environ["BLOODBOXER_MEMORY_MIB"] = str(args.memory_mib)
    config["boot-source"]["boot_args"] = cmdline
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        work = Path(tmp)
        if vsock:
            listener.bind(str(work / "agent.sock_5000"))
            listener.listen(1)
            listener.settimeout(15)
        (work / "vmlinux").symlink_to(paths["vmlinux"])
        if args.disk:
            root = work / "ubuntu"
            root.mkdir()
            subprocess.run(["tar", "--no-same-owner", "-xzf", paths["ubuntu.tar.gz"]], cwd=root, check=True)
            subprocess.run(["install", "-m755", paths["disk-agent"], root / "usr/sbin/init"], check=True)
            subprocess.run(["mkfs.ext4", "-q", "-F", "-d", root, "base.img", "256M"],
                           cwd=work, check=True, stdout=subprocess.DEVNULL)
        else:
            (work / "init.cpio").symlink_to(paths["init.cpio"])
        (work / "boot.json").write_text(json.dumps(config))
        names = [name for name in ("bloodboxer", "firecracker", "baseline") if name in paths]
        modes = {}
        if args.compare_notify:
            modes = {name: "signal" for name in names}
            for variant in ("irqfd", "eventfd"):
                paths[variant] = paths["bloodboxer"]
                modes[variant] = variant
                names.append(variant)
        machines = {}
        if args.compare_machine:
            paths["minimal"] = paths["bloodboxer"]
            names.append("minimal")
            modes = {name: "signal" for name in names}
            machines = {name: "minimal" if name == "minimal" else "compatible" for name in names}
        usage = {name: [] for name in names}
        samples = {name: [] for name in names}
        traces = {name: [] for name in names}
        idle_cpu = {name: [] for name in names}
        ready_ms = {name: [] for name in names}
        pss_kib = {name: [] for name in names}
        for _ in range(args.boots):
            for name in names:
                flags = (["--no-api", "--config-file", "boot.json"] if name == "firecracker"
                         else ["linux-stdio", "vmlinux", "init.cpio", cmdline])
                if vsock and name != "firecracker":
                    flags = ["linux-vsock", "vmlinux", "init.cpio", cmdline, "agent.sock"]
                if args.disk:
                    # Each VMM starts from identical bytes, without sharing writes.
                    subprocess.run(["cp", "--sparse=always", "base.img", "rootfs"], cwd=work, check=True)
                    if name != "firecracker":
                        flags = ["linux-block", "vmlinux", "rootfs", cmdline, "agent.sock"]
                argv = [paths[name], *flags]
                if args.vmm_cpu is not None:
                    argv = ["taskset", "-c", str(args.vmm_cpu), *argv]
                batch, cpu, boot, pss, trace, stats = run(argv, work, args.count, args.idle_ms,
                                 listener if vsock else None, args.wrap_test, args.trace_pings, modes.get(name), machines.get(name))
                if stats:
                    usage[name].append(stats)
                if trace:
                    traces[name].append(trace)
                if vsock:
                    (work / "agent.sock").unlink(missing_ok=True)
                samples[name].append(batch)
                idle_cpu[name].append(cpu)
                ready_ms[name].append(boot)
                pss_kib[name].append(pss)
            names = names[1:] + names[:1]
    if args.raw:
        args.raw.write_text(json.dumps(samples))
    results = {}
    for name, boots in samples.items():
        results[name] = {}
        for case, _ in CASES.values():
            pairs = [pair for boot in boots for pair in boot[case]]
            row = {"wall": summarize([v for v, _ in pairs]),
                   "boot_medians": [round(statistics.median(v for v, _ in b[case]) / 1000, 2)
                                    for b in boots]}
            if pairs[0][1] is not None:
                row["guest"] = summarize([v for _, v in pairs])
            results[name][case] = row
    print(json.dumps({
        "vcpus": args.vcpus, "memory_mib": args.memory_mib,
        "host_kernel": platform.release(), "cmdline": cmdline,
        "thp": args.thp, "cpu_profile": os.getenv("BLOODBOXER_CPU", "host"),
        "worker": args.worker,
        "test_cpu_mode": os.getenv("BB_TEST_CPU", "") if args.bloodboxer.name == "cpu-profile" else "",
        "disk": args.disk, "wrap_test": args.wrap_test, "transport": args.transport, "vmm_cpu": args.vmm_cpu,
        "idle_ms": args.idle_ms, "boots": args.boots, "count_per_boot": args.count, "warmup_per_boot": WARMUP,
        "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
        **({"notification_modes": {**modes, "firecracker": "reference"},
            "blood_threads": os.getenv("BLOOD_THREADS"), "task_usage": usage} if modes else {}),
        **({"machines": {**machines, "firecracker": "reference"}} if machines else {}),
        **({"ping_traces": traces} if args.trace_pings else {}),
        "idle_cpu_percent_per_boot": idle_cpu,
        "launch_to_ready_ms": ready_ms, "idle_pss_kib": pss_kib,
        "microseconds": results,
    }, indent=2))


if __name__ == "__main__":
    main()
