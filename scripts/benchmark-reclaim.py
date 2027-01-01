#!/usr/bin/env python3
"""Measure proportional host memory before and after the same guest frees 704 MiB."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import platform
import runpy
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, check, supervisor, read = (fixture[k] for k in ("api", "check", "supervisor", "read"))
CONFIG = dict(amount_mib=0, deflate_on_oom=False, stats_polling_interval_s=0,
              free_page_hinting=False, free_page_reporting=True)


def processes(pid):
    # Include the API supervisor and its VMM child. Shared pages count
    # proportionally. Linux may not expose task/children on every host.
    procs = [Path("/proc") / str(pid)]
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            if int(stat.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                procs.append(stat.parent)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return procs


def pss(pid):
    return sum(int(line.split()[1]) for proc in processes(pid)
               for line in (proc / "smaps_rollup").read_text().splitlines() if line.startswith("Pss:"))


def get(sock, path):
    return api(sock, path, method="GET", status=200)


def step(proc, op, expected):
    start = time.monotonic_ns()
    proc.stdin.write(op)
    check(read(proc, b"\n").strip() == expected, "guest capacity changed")
    return round((time.monotonic_ns() - start) / 1e6, 3)


def start(proc, sock, reporting, dirty=False):
    api(sock, "/machine-config", dict(vcpu_count=2, mem_size_mib=1024, track_dirty_pages=dirty))
    if reporting:
        api(sock, "/balloon", CONFIG)
        check(get(sock, "/balloon") == CONFIG, "balloon configuration")
        check(get(sock, "/vm/config")["balloon"] == CONFIG, "exported configuration")
    api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
                                   initrd_path=str(ROOT / "reclaim.cpio"),
                                   boot_args=(ROOT / "tests/command-cmdline").read_text().strip()))
    api(sock, "/actions", {"action_type": "InstanceStart"})
    for _ in range(512):
        ready = read(proc, b"\n").strip().splitlines()
        if ready and ready[-1].startswith(b"RAM "):
            return ready[-1]
    raise RuntimeError("no guest ready marker")


def trial(binary, reference, reporting, sock):
    with supervisor(binary, sock, firecracker=reference) as proc:
        ready = start(proc, sock, reporting)
        grow = step(proc, b"G", ready)
        peak = pss(proc.pid)
        release = step(proc, b"F", ready)
        begin = time.monotonic()
        samples = []
        for second in range(1, 11):
            time.sleep(max(0, begin + second - time.monotonic()))
            samples.append(pss(proc.pid))
        step(proc, b"V", ready)
        stats = None
        if reporting and not reference:
            stats = get(sock, "/memory-reclamation")
            check(stats["active"] and stats["reported_pages"] > 0, stats)
        regrow = step(proc, b"G", ready)
        reused = pss(proc.pid)
        step(proc, b"F", ready)
        check(peak > 740 * 1024 and reused > 740 * 1024, (peak, reused))
        if reporting:
            check(peak - samples[-1] > 512 * 1024, (peak, samples))
        return dict(vmm="Firecracker" if reference else "Bloodboxer", reporting=reporting,
                    guest_bytes=int(ready.split()[1]), grow_ms=grow, free_ms=release, reuse_ms=regrow,
                    peak_pss_kib=peak, after_free_pss_kib=samples, reuse_pss_kib=reused, status=stats)


def resume(sock):
    api(sock, "/vm", {"state": "Resumed"}, "PATCH")


def save(sock, root, kind):
    api(sock, "/vm", {"state": "Paused"}, "PATCH")
    stats = get(sock, "/memory-reclamation")
    check(stats["active"], stats)
    api(sock, "/snapshot/create", dict(snapshot_path=str(root / kind), snapshot_type=kind,
                                       mem_file_path=str(root / (kind + ".mem"))))
    resume(sock)
    return stats


def restore(sock, root, kind):
    backend = dict(backend_type="File", backend_path=str(root / "Full.mem"))
    if kind == "Diff":
        backend["diff_paths"] = [str(root / "Diff.mem")]
    api(sock, "/snapshot/load", dict(snapshot_path=str(root / kind), mem_backend=backend,
                                    resume_vm=False, track_dirty_pages=True))
    check(get(sock, "/balloon") == CONFIG, "restored configuration")
    check(get(sock, "/memory-reclamation") == dict(active=True, reported_pages=0), "queue restore")
    resume(sock)


def check_discarded_pages(root):
    # Check the layer itself. A userspace read after MADV_DONTNEED in the
    # guest could return zero even if a stale physical page survived.
    zero = bytes(4096)
    count = 0
    with (root / "Full.mem").open("rb") as parent, (root / "Diff.mem").open("rb") as delta, \
            mmap.mmap(parent.fileno(), 0, access=mmap.ACCESS_READ) as base, \
            mmap.mmap(delta.fileno(), 0, access=mmap.ACCESS_READ) as diff:
        bitmap_size = (len(base) - 4096) // (4096 * 8)
        offset = (56 + bitmap_size + 4095) & ~4095
        for i, mask in enumerate(diff[56:56 + bitmap_size]):
            for bit in range(8):
                if mask & (1 << bit):
                    start = (8 * i + bit + 1) * 4096
                    if base[start] and diff[offset:offset + 4096] == zero:
                        count += 1
                    offset += 4096
        check(offset == len(diff) and count > 512 * 256, (count, offset, len(diff)))
    return count


def snapshots(binary, root):
    sock = root / "snapshot.sock"
    with supervisor(binary, sock) as proc:
        ready = start(proc, sock, True, True)
        step(proc, b"G", ready)
        save(sock, root, "Full")
    sock = root / "full.sock"
    with supervisor(binary, sock) as proc:
        restore(sock, root, "Full")
        step(proc, b"F", ready)
        time.sleep(10)
        step(proc, b"V", ready)
        stats = save(sock, root, "Diff")
        check(stats["reported_pages"] > 512 * 256, stats)
    sock = root / "diff.sock"
    with supervisor(binary, sock) as proc:
        restore(sock, root, "Diff")
        step(proc, b"V", ready)
        step(proc, b"G", ready)
        step(proc, b"F", ready)
    return dict(status=stats, nonzero_to_zero_pages=check_discarded_pages(root),
                diff_bytes=(root / "Diff.mem").stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    check(args.rounds > 0, "positive rounds required")
    files = [args.binary, args.firecracker, ROOT / "vmlinux", ROOT / "reclaim.cpio"]
    results = dict(host=platform.release(), cpu=next(line.split(":", 1)[1].strip()
                   for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")),
                   sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, trials=[])
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        for i in range(args.rounds):
            order = [(False, False), (False, True), (True, False), (True, True)]
            for ref, enabled in (reversed(order) if i % 2 else order):
                binary = args.firecracker if ref else args.binary
                results["trials"].append(trial(binary.resolve(), ref, enabled, root / f"api-{i}-{ref}-{enabled}"))
        results["restored_before_diff"] = snapshots(args.binary.resolve(), root)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
