#!/usr/bin/env python3
"""Exercise admission, transfers, restore and crash recovery on a dedicated Linux KVM host."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
auto = runpy.run_path(str(ROOT / "scripts/test-autoscale.py"))
api, get, check, work, until, capacity, patch = (
    auto[k] for k in ("api", "get", "check", "work", "until", "capacity", "patch"))
HOT, SCALE = auto["POOL"], auto["SCALE"]
POLICY = dict(auto["CONFIG"], shrink_delay_seconds=30)


def status(binary, pool):
    return json.loads(subprocess.check_output([binary, "memory-pool", pool], timeout=5))


def budget(root, limit):
    pool = root / "pool.json"
    pool.write_text(json.dumps(dict(budget_mib=limit, overhead_mib=128, host_reserve_mib=512)))
    return pool


@contextmanager
def server(binary, sock, pool):
    env = dict(os.environ, BLOODBOXER_MEMORY_POOL=str(pool))
    with subprocess.Popen([binary, "--api-sock", sock], env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as proc:
        try:
            until(sock.exists, 5)
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(4)
                except subprocess.TimeoutExpired:
                    proc.kill()


def boot(proc, sock, policy=None, expected=204):
    cfg = auto["config"](1, "manual")
    api(sock, "/machine-config", cfg["machine-config"])
    api(sock, HOT, cfg["memory-hotplug"])
    if policy:
        api(sock, SCALE, policy)
    api(sock, "/boot-source", cfg["boot-source"])
    api(sock, "/actions", dict(action_type="InstanceStart"), status=expected)
    if expected == 204:
        auto["ready"](proc)
        if policy:
            until(lambda: get(sock, SCALE)["sample"] is not None)


def transfer(binary, root, pool):
    with ExitStack() as stack:
        socks = [root / f"auto{i}" for i in range(2)]
        guests = [stack.enter_context(server(binary, sock, pool)) for sock in socks]
        for proc, sock in zip(guests, socks):
            boot(proc, sock, POLICY)
        with ThreadPoolExecutor(2) as threads:
            list(threads.map(lambda p: work(p, b"A", 416), guests))
        def sizes():
            return [capacity(s) for s in socks]
        until(lambda: sorted(sizes()) == [512, 768])
        first = sizes().index(768)
        second = 1 - first
        def waiting():
            sample = get(socks[second], SCALE)["sample"]
            return sample and sample["growth_blocked"] and sample["reason"] == "pool_full"
        until(waiting)
        report = status(binary, pool)
        check(report["free_mib"] == 0 and report["growth_waiting"], report)
        check(report["waiting_members"] == 1 and report["waiting_mib"] == 256, report)
        patch(socks[second], "/vm", {"state": "Paused"})
        report = status(binary, pool)
        check(report["charged_mib"] == 1536 and not report["growth_waiting"], report)
        check(report["waiting_members"] == report["waiting_mib"] == 0, report)
        patch(socks[second], "/vm", {"state": "Resumed"})
        until(waiting)
        begin = time.monotonic()
        work(guests[first], b"D", 64)
        until(lambda: capacity(socks[second]) == 768 and capacity(socks[first]) == 512, 10)
        report = status(binary, pool)
        check(report["charged_mib"] == 1536 and not report["growth_waiting"], report)
        check(report["waiting_members"] == report["waiting_mib"] == 0, report)
        work(guests[second], b"V", 416)
        work(guests[first], b"V", 64)
        print(f"Automatic transfer under pressure in {time.monotonic() - begin:.2f} s with a 30 s idle delay")


def manual(binary, root, pool):
    def resize(sock, mib, expected=204):
        patch(sock, HOT, dict(requested_size_mib=mib), expected)

    state, ram = root / "state", root / "memory"
    request = dict(snapshot_path=str(state), mem_file_path=str(ram))
    with ExitStack() as stack:
        socks = [root / f"manual{i}" for i in range(2)]
        guests = [stack.enter_context(server(binary, sock, pool)) for sock in socks]
        for proc, sock in zip(guests, socks):
            boot(proc, sock)
            patch(sock, "/vm", {"state": "Paused"})
        # Reserve a higher minimum even before a fresh guest report.
        api(socks[0], SCALE, dict(POLICY, min_size_mib=768))
        resize(socks[1], 256, 400)
        api(socks[0], SCALE, dict(enabled=False))
        for _ in range(10):
            def race(sock):
                try:
                    resize(sock, 256)
                    return True
                except RuntimeError as err:
                    if b"Memory pool" not in err.args[0][2]:
                        raise
                    return False
            with ThreadPoolExecutor(2) as threads:
                won = list(threads.map(race, socks))
            check(sum(won) == 1, won)
            winner = won.index(True)
            check(status(binary, pool)["charged_mib"] == 1536, "missing pending charge")
            resize(socks[winner], 0)
        resize(socks[0], 256)
        patch(socks[0], "/vm", {"state": "Resumed"})
        until(lambda: capacity(socks[0]) == 768)
        patch(socks[0], "/vm", {"state": "Paused"})
        resize(socks[0], 0)
        resize(socks[1], 256, 400)
        api(socks[0], "/snapshot/create", dict(request, snapshot_type="Full"))
        blocked = root / "blocked"
        with server(binary, blocked, pool) as proc:
            boot(proc, blocked, expected=400)
            check(get(blocked, "/")["state"] == "Not started", "admission failed open")
        with server(binary, root / "full", pool):
            api(root / "full", "/snapshot/load", dict(request, resume_vm=False), status=400)
        guests[0].kill()
        guests[0].wait(timeout=4)
        until(lambda: status(binary, pool)["charged_mib"] == 640)
        resize(socks[1], 256)
        resize(socks[1], 0)
        sock = root / "restored"
        with server(binary, sock, pool):
            api(sock, "/snapshot/load", dict(request, resume_vm=False))
            check(status(binary, pool)["charged_mib"] == 1536, "restored shrink undercharged")
            resize(socks[1], 256, 400)
            patch(sock, "/vm", {"state": "Resumed"})
            until(lambda: capacity(sock) == 512)
            resize(socks[1], 256)
    print("Verified concurrent resize, pending shrink, rejected launch and restore, crash cleanup and readmission")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        pool = budget(root, 1536)
        for test in (manual, transfer):
            test(binary, root, pool)
            until(lambda: status(binary, pool)["members"] == 0)
        with server(binary, root / "floor", pool) as proc:
            boot(proc, root / "floor", dict(POLICY, min_size_mib=768))
            check(status(binary, pool)["charged_mib"] == 896, "boot floor missing")
            until(lambda: capacity(root / "floor") == 768)
        until(lambda: status(binary, pool)["charged_mib"] == 0)
        with server(binary, root / "oversized", pool) as proc:
            boot(proc, root / "oversized", dict(POLICY, min_size_mib=896))
            with server(binary, root / "insufficient", pool) as other:
                boot(other, root / "insufficient", expected=400)
        until(lambda: status(binary, pool)["charged_mib"] == 0)
        # Exercise the host guard independently of the shared budget.
        reserve = root / "reserve.json"
        reserve.write_text(json.dumps(dict(budget_mib=4096, overhead_mib=128, host_reserve_mib=16777216)))
        with server(binary, root / "guard", reserve) as proc:
            boot(proc, root / "guard", expected=400)
        check(status(binary, reserve)["members"] == 0, "failed admission leaked capacity")
        print("Verified boot minimum, host reserve and empty pool after shutdown")


if __name__ == "__main__":
    main()
