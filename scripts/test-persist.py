#!/usr/bin/env python3
"""Exercise COW, writer death, interrupted saves and recovery on disposable KVM guests."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import signal
import subprocess
import tempfile
import time

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
tools = runpy.run_path(str(ROOT / "scripts/benchmark-persist.py"))
api, check, supervisor, start, submit, status, wait, request, transition, verify, save = (
    tools[k] for k in ("api", "check", "supervisor", "start", "submit", "status", "wait",
                       "request", "transition", "verify", "save")
)


def child(pid):
    value, = subprocess.check_output(["ps", "--ppid", str(pid), "-o", "pid="], text=True).split()
    return int(value)


def stop_writer(vm, job):
    # Hold the real writer after fork. Only signal this test's known child,
    # through a pidfd so process ID recycling cannot target another task.
    writer = child(vm)
    fd = os.pidfd_open(writer)
    try:
        check(child(vm) == writer, "writer exited before stop")
        signal.pidfd_send_signal(fd, signal.SIGSTOP)
        deadline = time.monotonic() + 2
        while Path(f"/proc/{writer}/stat").read_text().rsplit(")", 1)[1].split()[0] != "T":
            check(time.monotonic() < deadline, "writer did not stop")
        check(not (job / "snapshot").exists(), "partial pair published")
        return fd
    except BaseException:
        os.close(fd)
        raise


def match_ram(file, reference):
    with file.open("rb") as a, reference.open("rb") as b:
        # Snapshot IDs differ. The logical RAM must match even across holes.
        a.seek(4096)
        b.seek(4096)
        while True:
            data = a.read(1 << 20)
            check(data == b.read(1 << 20), f"RAM mismatch at offset {a.tell()}")
            if not data:
                break


def run(args, root):
    sock = root / "api"
    base, failed, delta, lost = (root / key for key in ("base", "failed", "delta", "lost"))
    with ExitStack() as scratch, supervisor(args.binary, sock) as proc:
        start(proc, sock, args)
        vm = child(proc.pid)
        submit(sock, base, status=400)
        transition(sock, "Paused")
        submit(sock, base, diff=True, status=400)
        submit(sock, base)
        fd = stop_writer(vm, base)
        try:
            check(status(sock) == "Pending", "job lock")
            submit(sock, root / "overlap", status=400)
            save(sock, root, "overlap-sync", False, 400)
            transition(sock, "Resumed")
            check(int(request(proc, b"X")) > 0, "change live RAM")
            check(status(sock) == "Pending", "writer not blocked")
            signal.pidfd_send_signal(fd, signal.SIGCONT)
        finally:
            os.close(fd)
        check(wait(sock) == "Complete", "base failed")
        transition(sock, "Paused")
        submit(sock, base, status=400)
        submit(sock, failed)
        fd = stop_writer(vm, failed)
        try:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
        finally:
            os.close(fd)
        check(wait(sock) == "Failed", "dead writer")
        check(not (failed / "snapshot").exists(), "failed generation visible")
        transition(sock, "Resumed")
        check(request(proc, b"V") == b"64", "live RAM corrupted")
        transition(sock, "Paused")
        if args.small_fs:
            # Keep the failed job directory until the VMM observes its
            # final state. A missing path invalidates the delta chain.
            space = scratch.enter_context(tempfile.TemporaryDirectory(dir=args.small_fs))
            exhausted = Path(space) / "short"
            submit(sock, exhausted, diff=True)
            check(wait(sock) == "Failed", "short filesystem accepted a large delta")
            check(not (exhausted / "snapshot").exists(), "partial delta visible")
            check(not (exhausted / "pending").exists(), "partial files not reclaimed")
            print("Writer ran out of space and removed partial files", flush=True)
        submit(sock, delta, diff=True)
        transition(sock, "Resumed")
        check(int(request(proc, b"Y")) > 0, "zero live pages")
        check(wait(sock) == "Complete", "retry failed")
        transition(sock, "Paused")
        save(sock, root, "zero", True)
        transition(sock, "Resumed")
    print("Resumed while writer stopped, rejected overlaps and retried after SIGKILL", flush=True)

    # Kill the supervisor during a different write. No process state from
    # either supervisor is needed to check the published generations.
    proc = subprocess.Popen([args.binary, "--api-sock", sock], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    try:
        deadline = time.monotonic() + 5
        while not sock.exists():
            check(time.monotonic() < deadline, "no API")
            time.sleep(.001)
        start(proc, sock, args)
        transition(sock, "Paused")
        submit(sock, lost)
        fd = stop_writer(child(proc.pid), lost)
        proc.kill()
        proc.wait(timeout=5)
        os.close(fd)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        sock.unlink(missing_ok=True)

    with supervisor(args.binary, sock) as proc:
        check(wait(sock, lost) == "Failed", "orphan writer")
        check(status(sock, failed) == "Failed", "failed generation")
        check(status(sock, base) == status(sock, delta) == "Complete", "recovered generation")
        start(proc, sock, args)
        transition(sock, "Paused")
        job = root / "comparison"
        submit(sock, job)
        check(wait(sock) == "Complete", "comparison")
        save(sock, root, "reference", False)
        transition(sock, "Resumed")
        match_ram(job / "snapshot/memory", root / "reference")
        with (job / "snapshot/memory").open("r+b") as output:
            output.truncate(4096)
        api(sock, "/snapshot/status", dict(directory=str(job)), status=400)
    print("All RAM matched a synchronous full snapshot, truncated generation rejected", flush=True)
    full, change = base / "snapshot", delta / "snapshot"
    ram, diff = full / "memory", change / "memory"
    verify(args.binary, sock, full / "state", ram, [])
    verify(args.binary, sock, change / "state", ram, [diff])
    verify(args.binary, sock, root / "zero.state", ram, [diff, root / "zero"])
    with supervisor(args.binary, sock) as proc:
        doc = dict(snapshot_path=str(change / "state"), resume_vm=False,
                   mem_backend=dict(backend_type="File", backend_path=str(ram), diff_paths=[str(diff)]))
        api(sock, "/snapshot/load", doc)
        job = root / "from-file"
        submit(sock, job)
        check(wait(sock) == "Complete", "file-backed full")
        transition(sock, "Resumed")
    verify(args.binary, sock, job / "snapshot/state", job / "snapshot/memory", [])
    print("Recovered full and delta after supervisor death and verified subsequent synchronous diff", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--memory-mib", type=int, default=1024)
    parser.add_argument("--small-fs", type=Path, help="empty 1 MiB test tmpfs for an ENOSPC retry")
    args = parser.parse_args()
    if args.small_fs:
        stat = os.statvfs(args.small_fs)
        if stat.f_blocks * stat.f_frsize != 1 << 20:
            parser.error("--small-fs requires a disposable 1 MiB filesystem")
    args.binary = args.binary.resolve(strict=True)
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    with tempfile.TemporaryDirectory() as tmp:
        run(args, Path(tmp))


if __name__ == "__main__":
    main()
