#!/usr/bin/env python3
"""Compare idle host CPU for two guest reporters on the same KVM host."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import runpy
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
ref = runpy.run_path(str(ROOT / "scripts/benchmark-reservation.py"))


def scheduled(procs):
    # Include the VMM child of the Bloodboxer API supervisor.
    return {t.name: int((t / "schedstat").read_text().split()[0])
            for proc in procs for t in (proc / "task").iterdir()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--previous-guest", type=Path, required=True, help="previous reservation.cpio")
    args = parser.parse_args()
    os.environ.pop("BLOODBOXER_MEMORY_POOL", None)
    files = dict(previous=args.previous_guest, current=ROOT / "reservation.cpio", kernel=ROOT / "vmlinux",
                 bloodboxer=args.binary, firecracker=args.firecracker)
    hashes = {k: hashlib.sha256(f.read_bytes()).hexdigest() for k, f in files.items()}
    with tempfile.TemporaryDirectory() as name, ExitStack() as stack:
        root = Path(name)
        pool = ref["tools"]["budget"](root, 20 * 640)
        guests = []
        for i in range(10):
            for mode in ("bloodboxer", "firecracker"):
                for variant in (("current", "previous") if i % 2 else ("previous", "current")):
                    sock = root / str(len(guests))
                    binary = files[mode].resolve()
                    fixed = mode == "firecracker"
                    context = (ref["auto"]["supervisor"](binary, sock, firecracker=True) if fixed
                               else ref["server"](binary, sock, pool))
                    p = stack.enter_context(context)
                    api = ref["api"]
                    api(sock, "/machine-config", dict(vcpu_count=1, mem_size_mib=512))
                    if fixed:
                        api(sock, "/balloon", ref["reclaim"]["CONFIG"])
                    else:
                        api(sock, ref["ROUTE"], ref["PROFILE"])
                    api(sock, "/boot-source", dict(ref["source"](), initrd_path=str(files[variant].resolve())))
                    api(sock, "/actions", dict(action_type="InstanceStart"))
                    ref["auto"]["ready"](p)
                    ref["work"](p, b"D", 64)
                    guests.append((p, mode, variant))
        time.sleep(2)
        procs = [ref["reclaim"]["processes"](p.pid) for p, _, _ in guests]
        for group, (_, mode, _) in zip(procs, guests):
            ref["check"](len(group) == (2 if mode == "bloodboxer" else 1), group)
        start = time.monotonic()
        before = [scheduled(group) for group in procs]
        time.sleep(15)
        after = [scheduled(group) for group in procs]
        elapsed = time.monotonic() - start
        samples = []
        for (p, mode, variant), a, b in zip(guests, before, after):
            ref["check"](a.keys() == b.keys() and a, "thread set changed")
            ref["work"](p, b"V", 64)
            samples.append(dict(mode=mode, reporter=variant, cpu_ms=(sum(b.values()) - sum(a.values())) / 1e6))
        print(json.dumps(dict(sha256=hashes, elapsed_s=elapsed, samples=samples), indent=2))


if __name__ == "__main__":
    main()
