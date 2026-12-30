#!/usr/bin/env python3
"""Measure sequential requests on a warm KVM guest over serial or virtio-vsock."""
import argparse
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


def run(argv, work, count, idle_ms, listener, wrap_test):
    samples = {name: [] for name, _ in CASES.values()}
    stream = None
    output = subprocess.DEVNULL if listener else subprocess.PIPE
    with subprocess.Popen(argv, cwd=work, stdin=subprocess.PIPE, stdout=output, bufsize=0) as proc:
        try:
            if listener:
                stream, _ = listener.accept()
                reader = writer = stream
            else:
                reader, writer = proc.stdout, proc.stdin
            read_until(reader, marker=b"BB_READY\n")
            time.sleep(0.2)
            cpu = cpu_seconds(proc.pid)
            start = time.monotonic()
            time.sleep(1)
            idle_percent = 100 * (cpu_seconds(proc.pid) - cpu) / (time.monotonic() - start)
            if wrap_test:
                # Each exchange consumes at least one TX and RX entry. Force
                # both 16-bit indices to wrap on one live connection.
                for _ in range(65537):
                    request(writer, reader, "P")
            keys = list(CASES)
            for i in range(count + WARMUP):
                for key in keys:
                    if idle_ms:
                        time.sleep(idle_ms / 1000)
                    wall, guest = request(writer, reader, key)
                    if i >= WARMUP:
                        samples[CASES[key][0]].append((wall, guest))
                keys = keys[1:] + keys[:1]
            os.write(writer.fileno(), b"Q")
            proc.communicate(timeout=10)
            if proc.returncode:
                raise RuntimeError(f"VMM exited with {proc.returncode}")
        finally:
            if stream:
                stream.close()
            if proc.poll() is None:
                proc.kill()
    return samples, round(idle_percent, 2)


def summarize(values):
    ordered = sorted(values)
    return {f"p{p}": round(ordered[math.ceil(len(values) * p / 100) - 1] / 1000, 2)
            for p in (50, 95, 99)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--bloodboxer", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path, help="another build supporting linux-stdio")
    parser.add_argument("--boots", type=int, default=6)
    parser.add_argument("--count", type=int, default=100, help="requests per case per boot")
    parser.add_argument("--transport", choices=("serial", "vsock"), default="serial")
    parser.add_argument("--disk", action="store_true", help="boot the agent from a fresh Ubuntu ext4 image over vsock")
    parser.add_argument("--wrap-test", action="store_true",
                        help="verify 65537 vsock round trips before warmup on each boot")
    parser.add_argument("--vmm-cpu", type=int, help="pin each VMM process with taskset")
    parser.add_argument("--idle-ms", type=int, default=0, help="delay before each timed request")
    parser.add_argument("--raw", type=Path, help="save per-boot pairs [wall_ns, guest_ns]")
    args = parser.parse_args()
    if args.disk and args.transport != "vsock":
        parser.error("--disk requires --transport vsock")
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
        "baseline": args.baseline, "vmlinux": ROOT / "vmlinux",
        **fixture,
    }.items() if path}
    # The boot smoke test disables ACPI. That kept the reference vCPU busy
    # while idle on our test machine, skewing command timings after a pause.
    tests = ROOT / "tests"
    cmdline = (tests / ("disk-cmdline" if args.disk else "command-cmdline")).read_text().strip()
    config = json.loads((tests / ("reference-disk.json" if args.disk else "reference-boot.json")).read_text())
    vsock = args.transport == "vsock"
    if vsock:
        cmdline += " -- vsock"
        config["vsock"] = {"guest_cid": 3, "uds_path": "agent.sock"}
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
        samples = {name: [] for name in names}
        idle_cpu = {name: [] for name in names}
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
                batch, cpu = run(argv, work, args.count, args.idle_ms,
                                 listener if vsock else None, args.wrap_test)
                if vsock:
                    (work / "agent.sock").unlink(missing_ok=True)
                samples[name].append(batch)
                idle_cpu[name].append(cpu)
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
        "host_kernel": platform.release(), "cmdline": cmdline,
        "disk": args.disk, "wrap_test": args.wrap_test, "transport": args.transport, "vmm_cpu": args.vmm_cpu,
        "idle_ms": args.idle_ms, "boots": args.boots, "count_per_boot": args.count, "warmup_per_boot": WARMUP,
        "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
        "idle_cpu_percent_per_boot": idle_cpu,
        "microseconds": results,
    }, indent=2))


if __name__ == "__main__":
    main()
