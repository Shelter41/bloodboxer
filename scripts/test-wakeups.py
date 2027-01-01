#!/usr/bin/env python3
"""Check serial and vsock input across API pause and resume on both VMMs."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import runpy
import select
import socket
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
snapshot = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api = snapshot["api"]


def expect(stream, expected):
    while expected:
        data = stream.recv(len(expected))
        if not data or not expected.startswith(data):
            raise RuntimeError("missing or incorrect guest response")
        expected = expected[len(data):]


def serial(binary, kernel, reference, mib, cpus):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        with snapshot["supervisor"](binary, sock, firecracker=reference) as p:
            api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=mib))
            api(sock, "/boot-source", dict(kernel_image_path=str(kernel),
                initrd_path=str(ROOT / "commands.cpio"),
                boot_args=(ROOT / "tests/command-cmdline").read_text().strip()))
            api(sock, "/actions", dict(action_type="InstanceStart"))
            snapshot["read"](p, b"BB_READY\n")
            # Straddle the 64-byte receiver and force several refills from
            # a single host write. No later command can wake a stranded byte.
            for i, size in enumerate((1, 63, 64, 65, 128, 257), 1):
                api(sock, "/vm", {"state": "Paused"}, "PATCH")
                if p.stdin.write(b"P" * size) != size or select.select([p.stdout], [], [], .01)[0]:
                    raise RuntimeError(f"failed to queue {size} bytes while paused")
                api(sock, "/vm", {"state": "Resumed"}, "PATCH")
                if snapshot["read"](p, b"+" * size) != b"+" * size:
                    raise RuntimeError(f"incorrect serial response for {size} bytes")
                snapshot["count"](p, i)
    print(binary.name, "passed serial bursts across six pause/resume cycles")


async def framed(conn, sock):
    from command_channel import CommandChannel
    channel = CommandChannel(*await asyncio.open_unix_connection(sock=conn.dup()))
    try:
        for _ in range(3):
            channel.pause()
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            try:
                await channel.call(b"T")
            except ConnectionError:
                pass
            else:
                raise RuntimeError("accepted command during pause")
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            channel.resume()
            results = await asyncio.gather(*(channel.call(b"T") for _ in range(8)))
            if any(len(reply) != 8 or not int.from_bytes(reply, "big") for reply in results):
                raise RuntimeError("unexpected framed reply")
    finally:
        await channel.close()


def exercise(binary, kernel, reference, mib, cpus, mode=None, machine=None, channel=False):
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        base = Path(tmp)
        sock = base / "api"
        uds = base / "agent"
        listener.bind(str(uds) + "_5000")
        listener.listen(1)
        listener.settimeout(10)
        config = json.loads((ROOT / "tests/reference-boot.json").read_text())
        line = (ROOT / "tests/command-cmdline").read_text().strip()
        config["machine-config"].update(mem_size_mib=mib, vcpu_count=cpus)
        config["boot-source"].update(kernel_image_path=str(kernel), initrd_path=str(ROOT / "commands.cpio"),
                                     boot_args=line + " -- vsock")
        config["vsock"] = dict(guest_cid=3, uds_path=str(uds))
        path = base / "boot.json"
        path.write_text(json.dumps(config))
        argv = [binary, "--api-sock", sock, "--config-file", path]
        if reference:
            argv += ["--log-path", "/dev/null"]
        env = os.environ.copy()
        if machine:
            env["BLOODBOXER_MACHINE"] = machine
        if mode:
            env.update(BLOODBOXER_VSOCK=mode, BLOOD_THREADS="2")
        with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as p:
            try:
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(5)
                    expect(conn, b"BB_READY\n")
                    for size in (1, 8, 128, 4097):
                        api(sock, "/vm", {"state": "Paused"}, "PATCH")
                        # Spread input across writes while the vCPU is stopped.
                        # The last burst also spans the 4 KiB payload limit.
                        for i in range(0, size, 64):
                            conn.sendall(b"P" * min(64, size - i))
                        if select.select([conn], [], [], .01)[0]:
                            raise RuntimeError("guest responded while paused")
                        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
                        expect(conn, b"+" * size)
                        conn.sendall(b"U")
                        expect(conn, b"Linux\n@")
                        # Completion can be split across stream reads.
                        stamp = bytearray()
                        while len(stamp) < 9:
                            chunk = conn.recv(9 - len(stamp))
                            if not chunk:
                                break
                            stamp.extend(chunk)
                        if not re.fullmatch(rb"[0-9a-f]{8}\n", stamp):
                            raise RuntimeError("missing command completion")
                    if channel:
                        asyncio.run(framed(conn, sock))
                        print(binary.name, "passed framed commands after three resumes")
                    conn.sendall(b"Q")
                    if p.wait(timeout=5):
                        raise RuntimeError("guest shutdown failed")
            finally:
                if p.poll() is None:
                    p.kill()
    print(binary.name, machine or mode or "", "passed vsock bursts across four pause/resume cycles")


def worker_errors(binary, kernel):
    # A dropped transport must wake an otherwise idle vCPU. A single task
    # slot must fail before trying to run a blocking poll inline.
    line = (ROOT / "tests/command-cmdline").read_text().strip() + " -- vsock"
    for threads, reason in (("1", b"two task slots"), ("2", b"vsock worker")):
        env = dict(os.environ, BLOODBOXER_VSOCK="eventfd", BLOOD_THREADS=threads)
        with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
            uds = Path(tmp) / "agent"
            listener.bind(str(uds) + "_5000")
            listener.listen(1)
            listener.settimeout(5)
            argv = [binary, "linux-vsock", kernel, ROOT / "commands.cpio", line, uds]
            with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
                try:
                    if threads == "2":
                        conn, _ = listener.accept()
                        with conn:
                            conn.settimeout(5)
                            expect(conn, b"BB_READY\n")
                    _, error = proc.communicate(timeout=5)
                    if proc.returncode != 1 or reason not in error:
                        raise RuntimeError(f"expected {reason!r}, got {proc.returncode} {error!r}")
                finally:
                    if proc.poll() is None:
                        proc.kill()
    print(binary.name, "rejected one task slot and stopped on worker disconnect")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--channel", action="store_true", help="also check framed commands across pauses")
    parser.add_argument("--compare-notify", action="store_true",
                        help="also exercise both experimental Bloodboxer modes and worker errors")
    parser.add_argument("--compare-machine", action="store_true",
                        help="exercise the headless vsock profile and reject a serial-only boot")
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=1)
    args = parser.parse_args()
    os.environ["BLOODBOXER_VCPUS"] = str(args.vcpus)
    if not 256 <= args.memory_mib <= 16384:
        parser.error("--memory-mib must be between 256 and 16384")
    os.environ["BLOODBOXER_MEMORY_MIB"] = str(args.memory_mib)
    kernel = args.kernel.resolve(strict=True)
    for binary, reference in ((args.binary, False), (args.firecracker, True)):
        path = binary.resolve(strict=True)
        serial(path, kernel, reference, args.memory_mib, args.vcpus)
        if args.compare_notify and not reference:
            for mode in ("signal", "irqfd", "eventfd"):
                exercise(path, kernel, reference, args.memory_mib, args.vcpus, mode, channel=args.channel)
            worker_errors(path, kernel)
        else:
            exercise(path, kernel, reference, args.memory_mib, args.vcpus, channel=args.channel)
        if args.compare_machine and not reference:
            exercise(path, kernel, False, args.memory_mib, args.vcpus, machine="minimal")
            bad = subprocess.run([path, "linux", kernel, ROOT / "commands.cpio", "quiet"],
                                 env=dict(os.environ, BLOODBOXER_MACHINE="minimal"),
                                 stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=5)
            if bad.returncode != 1 or b"minimal without vsock" not in bad.stderr:
                raise RuntimeError("minimal profile accepted a guest without vsock")


if __name__ == "__main__":
    main()
