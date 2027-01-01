#!/usr/bin/env python3
"""Verify cgroup ownership, shutdown and contention in a disposable delegated child."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

burst = runpy.run_path(str(Path(__file__).with_name("benchmark-burst.py")))
check, wait_for = burst["check"], burst["wait_for"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    with ExitStack() as stack:
        group = Path(tempfile.mkdtemp(prefix="bb-burst-", dir=args.parent.resolve()))
        stack.callback(group.rmdir)
        maximum, shares = group / "cpu.max", group / "cpu.weight"
        cmd = [args.binary.resolve(), "cpu-burst", group, "100", "25"]

        def rejected(command):
            result = subprocess.run(command, timeout=2, stderr=subprocess.PIPE)
            check(result.returncode == 1, (command, result.returncode))

        rejected(cmd)  # Unlimited
        maximum.write_text("200000 100000")
        shares.write_text("75")
        rejected(cmd[:-1] + ["10001"])
        rejected(cmd[:-2] + ["200", "25"])
        check(shares.read_text().strip() == "75", "rejection changed weight")

        # Keep test load on one CPU. Only the controller sees that CPU count.
        cpu = min(os.sched_getaffinity(0))
        for _ in range(3):
            worker = subprocess.Popen(["taskset", "-c", str(cpu), "yes"], stdout=subprocess.DEVNULL)
            stack.callback(worker.wait)
            stack.callback(worker.kill)
        with subprocess.Popen(["taskset", "-c", str(cpu), *cmd]) as process:
            try:
                wait_for(shares, "25")
                wait_for(maximum, "100000 100000")
                rejected(cmd[:-2] + ["50", "30"])
            finally:
                process.terminate()
                check(process.wait(timeout=3) == 0, "controller shutdown")
        wait_for(maximum, "200000 100000")
        wait_for(shares, "75")
        with subprocess.Popen(cmd) as process:
            try:
                wait_for(shares, "25")
                shares.write_text("200")
            finally:
                process.terminate()
                check(process.wait(timeout=3) == 1, "external change should fail")
        wait_for(shares, "200")
    print("CPU budget rejection, locking, rollback and external changes passed")


if __name__ == "__main__":
    main()
