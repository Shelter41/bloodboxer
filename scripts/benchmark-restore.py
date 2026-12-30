#!/usr/bin/env python3
"""Firecracker reference only. Time file-backed restore to a verified guest reply."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import select
import socket
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def ms(start):
    return round((time.monotonic_ns() - start) / 1e6, 3)


def api(path, endpoint, body, method="PUT"):
    conn = http.client.HTTPConnection("localhost", timeout=15)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect(str(path))
        conn.sock = sock
        conn.request(method, endpoint, json.dumps(body), {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        if response.status != 204:
            raise RuntimeError(f"{endpoint}: {response.status}: {data!r}")


def read_until(proc, marker):
    deadline = time.monotonic() + 10
    output = bytearray()
    while not output.endswith(marker):
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
            raise TimeoutError(f"missing {marker!r}: {output[-200:]!r}")
        block = os.read(proc.stdout.fileno(), 4096)
        if not block or len(output) > 1024 * 1024:
            raise RuntimeError(f"invalid console: {output[-200:]!r}")
        output.extend(block)
    return output


def ping(proc):
    proc.stdin.write(b"P")
    data = read_until(proc, b"+")
    if data != b"+":
        raise RuntimeError(f"unexpected ping response: {data[-200:]!r}")


@contextmanager
def instance(binary, work, boot=False):
    path = work / "api.sock"
    path.unlink(missing_ok=True)
    argv = [binary, "--api-sock", path, "--log-path", "/dev/null"]
    if boot:
        argv += ["--config-file", "boot.json"]
    with subprocess.Popen(argv, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as proc:
        try:
            deadline = time.monotonic() + 5
            while not path.exists():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Firecracker API failed to start")
                time.sleep(0.0001)
            yield proc, path
            proc.stdin.write(b"Q")
            proc.communicate(timeout=5)
            if proc.returncode:
                raise RuntimeError(f"guest shutdown failed: {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()


def footprint(pid):
    result = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("Rss", "Pss", "Private_Dirty", "Pss_File"):
            result[key] = int(value.split()[0])
    return result


def restore(binary, work, inspect=False):
    start = time.monotonic_ns()
    with instance(binary, work) as (proc, path):
        t = time.monotonic_ns()
        api(path, "/snapshot/load", {
            "snapshot_path": "state", "resume_vm": not inspect,
            "mem_backend": {"backend_type": "File", "backend_path": "memory"},
        })
        loaded = ms(t)
        if inspect:
            paused = footprint(proc.pid)
            api(path, "/vm", {"state": "Resumed"}, "PATCH")
        ping(proc)
        request_to_ping = ms(t)
        total = ms(start)
        after = footprint(proc.pid)
        # Measure the first program invocation since resume, separately from ping.
        t = time.monotonic_ns()
        proc.stdin.write(b"A")
        if read_until(proc, b"+") != b"+":
            raise RuntimeError("guest true failed")
        command = ms(t)
        if inspect:
            return {"paused": paused, "after_ping": after, "after_true": footprint(proc.pid)}
        return {"launch_to_ping_ms": total, "load_resume_api_ms": loaded,
                "api_request_to_ping_ms": request_to_ping,
                "first_true_ms": command, "after_ping_kib": after}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--prewarm", action="store_true",
                        help="run /bin/true once before taking the snapshot")
    parser.add_argument("--runs", type=int, default=12)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")
    binary = args.firecracker.resolve(strict=True)
    inputs = {"firecracker": binary, "vmlinux": args.kernel.resolve(strict=True), "init.cpio": ROOT / "commands.cpio"}
    cfg = json.loads((ROOT / "tests/reference-boot.json").read_text())
    cfg["boot-source"]["boot_args"] = (ROOT / "tests/command-cmdline").read_text().strip()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("init.cpio", "vmlinux"):
            (work / name).symlink_to(inputs[name])
        (work / "boot.json").write_text(json.dumps(cfg))
        with instance(binary, work, True) as (proc, path):
            read_until(proc, b"BB_READY\n")
            ping(proc)
            if args.prewarm:
                proc.stdin.write(b"A")
                if read_until(proc, b"+") != b"+":
                    raise RuntimeError("prewarm failed")
            t = time.monotonic_ns()
            api(path, "/vm", {"state": "Paused"}, "PATCH")
            pause = ms(t)
            t = time.monotonic_ns()
            api(path, "/snapshot/create", {"snapshot_type": "Full", "snapshot_path": "state",
                                           "mem_file_path": "memory"})
            save = ms(t)
            api(path, "/vm", {"state": "Resumed"}, "PATCH")
            ping(proc)
        # Separate inspection boot doubles as warm-up. Never stop for smaps in timed restore.
        memory = restore(binary, work, True)
        samples = [restore(binary, work) for _ in range(args.runs)]
        print(json.dumps({
            "host_kernel": platform.release(), "config": cfg, "prewarm": args.prewarm,
            "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in inputs.items()},
            "pause_ms": pause, "full_snapshot_ms": save,
            "memory_bytes": (work / "memory").stat().st_size,
            "inspection_kib": memory, "samples": samples,
            "median_ms": {k: statistics.median(s[k] for s in samples)
                          for k in samples[0] if k.endswith("_ms")},
        }, indent=2))


if __name__ == "__main__":
    main()
