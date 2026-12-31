#!/usr/bin/env python3
"""Check paused guest monotonic time on an idle KVM host."""
import argparse
import os
from pathlib import Path
import runpy
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
snapshot = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, count, check = (snapshot[k] for k in ("api", "count", "check"))


def transition(sock, state):
    api(sock, "/vm", {"state": state}, "PATCH")


def exercise(binary, mode, cpus, tmp):
    if mode == "default":
        os.environ.pop("BLOODBOXER_PAUSE_CLOCK", None)
    else:
        os.environ["BLOODBOXER_PAUSE_CLOCK"] = mode
    sock = tmp / "api"

    def check_pause(start, end, hold):
        # Allow guest scheduling and API work, but never a backwards step.
        delta = (end - start) / 1e9
        check(0 <= delta < .15 if mode != "elapsed" else delta >= hold,
              (mode, cpus, "guest advance during pause", delta, hold))

    with snapshot["supervisor"](binary, sock) as p:
        api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=256))
        api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
            initrd_path=str(ROOT / "commands.cpio"),
            boot_args=(ROOT / "tests/command-cmdline").read_text().strip()))
        api(sock, "/actions", dict(action_type="InstanceStart"))
        snapshot["read"](p, b"BB_READY\n")
        before = count(p, 1)
        transition(sock, "Paused")
        # A failed publication and a second save must not re-anchor the clock.
        for i in range(2):
            time.sleep(.2)
            save = dict(snapshot_type="Full", snapshot_path=str(tmp / f"state{i}"),
                        mem_file_path=str(tmp / f"ram{i}"))
            api(sock, "/snapshot/create", save)
            api(sock, "/snapshot/create", save, status=400)
        transition(sock, "Resumed")
        check_pause(before, count(p, 2), .4)
        start = count(p, 3)
        for delay in (.06, .06, .06, 1.1):
            transition(sock, "Paused")
            time.sleep(delay)
            transition(sock, "Resumed")
        end = count(p, 4)
        check_pause(start, end, 1.28)
        start_host = time.monotonic_ns()
        time.sleep(.2)
        advance = count(p, 5) - end
        ratio = advance / (time.monotonic_ns() - start_host)
        check(.9 < ratio < 1.1, (mode, cpus, "running clock ratio", ratio))

    for i in range(2):
        with snapshot["supervisor"](binary, sock) as p:
            api(sock, "/snapshot/load", dict(snapshot_path=str(tmp / f"state{i}"), resume_vm=False,
                mem_backend=dict(backend_type="File", backend_path=str(tmp / f"ram{i}"))))
            time.sleep(.2)
            transition(sock, "Resumed")
            check_pause(before, count(p, 2), .2 * (i + 2))
    print(mode, cpus, "vCPUs passed repeated pause, failed save, running rate and both restores")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    args = parser.parse_args()
    for mode in ("default", "elapsed", "freeze"):
        for cpus in (1, 8):
            with tempfile.TemporaryDirectory() as tmp:
                exercise(args.binary.resolve(strict=True), mode, cpus, Path(tmp))


if __name__ == "__main__":
    main()
