#!/usr/bin/env python3
"""Interrupt a real checkpoint and verify recovery on an isolated Linux KVM host."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import importlib
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

bench = importlib.import_module("benchmark-clones")
pool = importlib.import_module("test-memory-pool")
api, check = bench.api, bench.check


class Interrupted(Exception):
    pass


def fail_capture(root, sock, proc):
    # Reuse a paused machine to get two distinct IDs with identical layout.
    api(sock, "/snapshot/checkpoint", dict(directory=str(root / "second")))
    job = root / "interrupted"
    child, = subprocess.check_output(["ps", "--ppid", str(proc.pid), "-o", "pid="], text=True).split()
    fd = os.pidfd_open(int(child))
    try:
        check(proc.poll() is None and int(Path(f"/proc/{child}/stat").read_text().rsplit(")", 1)[1].split()[1])
              == proc.pid, "lost VMM child")
        with ThreadPoolExecutor(1) as writer:
            request = writer.submit(api, sock, "/snapshot/checkpoint", dict(directory=str(job)), status=400)
            deadline = time.monotonic() + 10
            while not (job / "pending/memory").exists():
                check(not request.done() and time.monotonic() < deadline, "missed capture")
                time.sleep(.001)
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            try:
                request.result()
            except ConnectionError:
                pass
    finally:
        os.close(fd)
    check(not (job / "snapshot").exists(), "interrupted job was published")
    raise Interrupted()


def crash(root, binary):
    try:
        bench.seed(root, binary, False, 1, disk_mode="reflink", elastic=True, paired=True, fault=fail_capture)
    except Interrupted:
        return
    raise RuntimeError("expected interrupted save")


@contextmanager
def exchange(first, second):
    tmp = first.with_suffix(".held")
    first.rename(tmp)
    second.rename(first)
    try:
        yield
    finally:
        first.rename(second)
        tmp.rename(first)


def reject(root, binary, budget):
    job = root / "job"
    dest = root / "fresh.img"
    sock = root / "probe"
    load = dict(checkpoint_path=str(job), network_overrides=[dict(iface_id="eth0", host_dev_name="check0")],
                drive_overrides=[dict(drive_id="rootfs", path_on_host=str(dest))])

    def status(path, expected):
        reply = api(sock, "/snapshot/status", dict(directory=str(path)), status=200)
        check(reply == {"state": expected}, reply)

    def rejected(doc):
        api(sock, "/snapshot/load", doc, status=400)
        check(not dest.exists() and pool.status(binary, budget)["charged_mib"] == 0, "leaked disk or memory")
        check(pool.get(sock, "/")["state"] == "Not started", "failed restore started")

    with bench.peer("check0"), pool.server(binary, sock, budget) as proc:
        bench.wait_api(sock, proc)
        status(job, "Complete")
        status(root / "interrupted", "Failed")
        rejected(dict(load, checkpoint_path=str(root / "interrupted")))
        rejected(dict(load, mem_file_path=str(job / "snapshot/memory")))
        rejected(dict(load, drive_overrides=[]))
        loose = dict(load, snapshot_path=str(job / "snapshot/state"), mem_file_path=str(job / "snapshot/memory"))
        del loose["checkpoint_path"]
        loose["drive_overrides"] = [dict(drive_id="rootfs", path_on_host=str(root / "source.img"))]
        rejected(loose)
        for part in ("state", "memory", "disk"):
            with exchange(job / "snapshot" / part, root / "second/snapshot" / part):
                api(sock, "/snapshot/status", dict(directory=str(job)), status=400)
                rejected(load)
            status(job, "Complete")
        with (root / "second/snapshot/disk").open("r+b") as output:
            output.write(b"modified")
        rejected(dict(load, checkpoint_path=str(root / "second")))
        dest.write_bytes(b"untouched")
        api(sock, "/snapshot/load", load, status=400)
        check(dest.read_bytes() == b"untouched", "existing destination overwritten")
        dest.unlink()
    limited = root / "limited"
    limited.mkdir()
    sock = limited / "api"
    budget = pool.budget(limited, 640)
    with pool.server(binary, sock, budget) as proc:
        bench.wait_api(sock, proc)
        rejected(load)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=bench.ROOT / "bloodboxer")
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        budget = pool.budget(root, 896)
        os.environ["BLOODBOXER_MEMORY_POOL"] = str(budget)
        for task, args in [(crash, (root, binary)), (reject, (root, binary, budget))]:
            with bench.ProcessPoolExecutor(1, mp_context=bench.mp.get_context("fork")) as workers:
                workers.submit(task, *args).result()
        bench.cohort(root, binary, False, 1, warm=True, disk_mode="reflink", elastic=True, paired=True)
        check(pool.status(binary, budget)["members"] == 0, "leaked lease")
        print("Recovered prior generation after SIGKILL, rejected mixed files, verified RAM, disk, metadata and shrink")


if __name__ == "__main__":
    main()
