#!/usr/bin/env python3
"""Check serial and vsock input across API pause and resume on both VMMs."""
import argparse
import json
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


def serial(binary, kernel, reference):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        with snapshot["supervisor"](binary, sock, firecracker=reference) as p:
            api(sock, "/machine-config", dict(vcpu_count=1, mem_size_mib=256))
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


def exercise(binary, kernel, reference):
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        base = Path(tmp)
        sock = base / "api"
        uds = base / "agent"
        listener.bind(str(uds) + "_5000")
        listener.listen(1)
        listener.settimeout(10)
        config = json.loads((ROOT / "tests/reference-boot.json").read_text())
        line = (ROOT / "tests/command-cmdline").read_text().strip()
        config["boot-source"].update(kernel_image_path=str(kernel), initrd_path=str(ROOT / "commands.cpio"),
                                     boot_args=line + " -- vsock")
        config["vsock"] = dict(guest_cid=3, uds_path=str(uds))
        path = base / "boot.json"
        path.write_text(json.dumps(config))
        argv = [binary, "--api-sock", sock, "--config-file", path]
        if reference:
            argv += ["--log-path", "/dev/null"]
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as p:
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
                    conn.sendall(b"Q")
                    if p.wait(timeout=5):
                        raise RuntimeError("guest shutdown failed")
            finally:
                if p.poll() is None:
                    p.kill()
    print(binary.name, "passed vsock bursts across four pause/resume cycles")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    args = parser.parse_args()
    kernel = args.kernel.resolve(strict=True)
    for binary, reference in ((args.binary, False), (args.firecracker, True)):
        path = binary.resolve(strict=True)
        serial(path, kernel, reference)
        exercise(path, kernel, reference)


if __name__ == "__main__":
    main()
