#!/usr/bin/env python3
"""Check live growth across fresh-process snapshots, including optional host transfers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import statistics
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
hp = runpy.run_path(str(ROOT / "scripts/test-hotplug.py"))
api, check, supervisor, receive, read_guest = (hp[k] for k in ("api", "check", "supervisor", "receive", "read_guest"))
PATH = hp["PATH"]
SIZE = dict(hp["SIZE"], total_size_mib=512)


def status(sock):
    return api(sock, PATH, method="GET", status=200)


def start(p, sock, cpus, movable=False, boot=256, pool=SIZE):
    cmd = (ROOT / "tests/command-cmdline").read_text().strip() + " memhp_default_state=online"
    if movable:
        cmd += "_movable"
    api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=boot, track_dirty_pages=True))
    api(sock, PATH, pool)
    api(sock, "/boot-source", dict(kernel_image_path=str(ROOT / "vmlinux"),
                                   initrd_path=str(ROOT / "hotplug.cpio"), boot_args=cmd))
    api(sock, "/actions", {"action_type": "InstanceStart"})
    receive(p, b"BB_READY\n")
    return read_guest(p)


def grow(p, sock, target, first, cmd, pool=SIZE):
    api(sock, PATH, dict(requested_size_mib=target), "PATCH")
    until = time.monotonic() + 10
    while True:
        current = read_guest(p)
        if (status(sock) == dict(pool, requested_size_mib=target, plugged_size_mib=target)
                and current["mem_total_mib"] >= first["mem_total_mib"] + target - (64 if pool == hp["SIZE"] else 24)
                and current["ticks"] > first["ticks"]):
            break
        check(time.monotonic() < until, (current, status(sock)))
        time.sleep(.005)
    held = read_guest(p, cmd)
    check(held["pid"] == first["pid"] and held["held_mib"] == {b"H": 384, b"L": 640, b"S": 16, b"V": 16, b"A": 6144}[cmd], held)
    return held


def vm(sock, state):
    api(sock, "/vm", {"state": state}, "PATCH")


def save(sock, root, first, held, kind="Full"):
    root.mkdir()
    vm(sock, "Paused")
    meta = dict(first=first, held=held, device=status(sock))
    doc = dict(snapshot_path=str(root / "state"), mem_file_path=str(root / "memory"), snapshot_type=kind)
    before = time.monotonic_ns()
    api(sock, "/snapshot/create", doc)
    elapsed = (time.monotonic_ns() - before) / 1e6
    vm(sock, "Resumed")
    (root / "guest.json").write_text(json.dumps(meta))
    return dict(save_ms=elapsed, allocated_bytes=(root / "memory").stat().st_blocks * 512, **meta)


def load(p, sock, root, base=None, boot=256):
    meta = json.loads((root / "guest.json").read_text())
    backend = dict(backend_type="File", backend_path=str((base or root) / "memory"))
    if base:
        backend["diff_paths"] = [str(root / "memory")]
    doc = dict(snapshot_path=str(root / "state"), mem_backend=backend, resume_vm=False, track_dirty_pages=True)
    before = time.monotonic_ns()
    api(sock, "/snapshot/load", doc)
    loaded = time.monotonic_ns()
    check(status(sock) == meta["device"], "paused topology changed")
    check(api(sock, "/machine-config", method="GET", status=200)["mem_size_mib"] == boot, "boot RAM changed")
    resume = time.monotonic_ns()
    vm(sock, "Resumed")
    current = read_guest(p)
    ready = time.monotonic_ns()
    verified = read_guest(p, b"V" if meta["held"]["held_mib"] else b"C")
    for result in current, verified:
        for key in ("pid", "held_mib", "mem_total_mib"):
            check(result[key] == meta["held"][key], (result, meta))
        check(result["ticks"] >= meta["held"]["ticks"], (result, meta))
    check(status(sock) == meta["device"], "running topology changed")
    return dict(load_ms=(loaded - before) / 1e6, resume_to_reply_ms=(ready - resume) / 1e6,
                verified=verified), meta


def trial(binary, ref, cpus, root, large):
    boot, pool, step, cmd, more = (2048, hp["SIZE"], 6144, b"A", b"A") if large else (256, SIZE, 256, b"H", b"L")
    sock, base, delta = root / "api", root / "full", root / "diff"
    with supervisor(binary, sock, firecracker=ref) as p:
        first = start(p, sock, cpus, boot=boot, pool=pool)
        held = grow(p, sock, step, first, cmd, pool)
        sample = save(sock, base, first, held)
    with supervisor(binary, sock, firecracker=ref) as p:
        measured, _ = load(p, sock, base, boot=boot)
        sample.update(measured)
        sample["grown"] = grow(p, sock, pool["total_size_mib"], first, more, pool)
        if not ref:
            sample["diff"] = save(sock, delta, first, sample["grown"], "Diff")
    if not ref:
        with supervisor(binary, sock) as p:
            restored, _ = load(p, sock, delta, base, boot)
            sample["diff"].update(restored)
    return sample


def settled_floor(p, sock, first):
    # The last unplug acknowledgement can precede guest RAM accounting.
    # Require the worker to make progress at the floor across consecutive
    # guest samples before capturing it. Keep exact checks on both replies
    # after restore, including the first one.
    deadline = time.monotonic() + 2
    previous = first["ticks"]
    stable = 0
    while True:
        held = read_guest(p, b"V")
        check(held["held_mib"] == 16 and held["pid"] == first["pid"], held)
        check(status(sock) == dict(SIZE, requested_size_mib=0, plugged_size_mib=0), "floor changed")
        if held["mem_total_mib"] == first["mem_total_mib"] and held["ticks"] > previous:
            stable += 1
            if stable == 3:
                return held
        else:
            stable = 0
        check(time.monotonic() < deadline, ("guest did not settle after unplug", held))
        previous = held["ticks"]
        time.sleep(.02)


def edge_checks(binary, cpus, root):
    """Paused target change, sparse holes, failed delta retry, release and replug."""
    sock = root / "api"
    state, memory = root / "state", root / "memory"
    doc = dict(snapshot_path=str(state), mem_file_path=str(memory))
    with supervisor(binary, sock) as p:
        first = start(p, sock, cpus, movable=True)
        vm(sock, "Paused")
        api(sock, PATH, dict(requested_size_mib=256), "PATCH")
        pending = dict(SIZE, requested_size_mib=256, plugged_size_mib=0)
        check(status(sock) == pending, "target changed actual size while stopped")
        api(sock, "/snapshot/create", dict(doc, memory_mode="Dense"))
        check(memory.stat().st_blocks * 512 <= (257 << 20), "dense save populated holes")
        vm(sock, "Resumed")
    backend = dict(backend_type="File", backend_path=str(memory))
    request = dict(snapshot_path=str(state), mem_backend=backend, resume_vm=False, track_dirty_pages=True)
    with supervisor(binary, sock) as p:
        bad = root / "bad"
        raw = state.read_bytes()
        for data in (raw[:-1], raw[:-1024] + b"\x01" + raw[-1023:],
                     raw[:10] + b"\x03" + raw[11:]):
            bad.write_bytes(data)
            api(sock, "/snapshot/load", dict(request, snapshot_path=str(bad)), status=400)
        api(sock, "/snapshot/load", request)
        check(status(sock) == pending, "lost pending configuration interrupt")
        vm(sock, "Resumed")
        until = time.monotonic() + 10
        while status(sock)["plugged_size_mib"] != 256:
            check(time.monotonic() < until, "pending growth lost")
            time.sleep(.005)
        held = grow(p, sock, 256, first, b"S")
        base = root / "full"
        save(sock, base, first, held)
    # Branch from the same base twice. One clone saves at the floor,
    # the other reuses the released range before saving its first delta.
    resize = runpy.run_path(str(ROOT / "scripts/resize-memory.py"))["resize"]
    floor = root / "floor"
    with supervisor(binary, sock) as p:
        load(p, sock, base)
        vm(sock, "Paused")
        pending, rc = resize(sock, 256, wait=.05)
        check(rc == 3 and pending["plugged_total_mib"] == 512, pending)
        vm(sock, "Resumed")
        result, rc = resize(sock, wait=10)
        check(rc == 0 and result["plugged_total_mib"] == 256, result)
        held = settled_floor(p, sock, first)
        save(sock, floor, first, held, "Diff")
    with supervisor(binary, sock) as p:
        load(p, sock, floor, base)
        check(resize(sock)[0]["plugged_total_mib"] == 256, "restored above floor")
        grow(p, sock, 512, first, b"V")
    with supervisor(binary, sock) as p:
        load(p, sock, base)
        api(sock, PATH, dict(requested_size_mib=0), "PATCH")
        until = time.monotonic() + 10
        while status(sock)["plugged_size_mib"] != 0:
            check(time.monotonic() < until, ("guest retained movable blocks", status(sock)))
            time.sleep(.005)
        current = grow(p, sock, 256, first, b"H")
        vm(sock, "Paused")
        # Fail at state publication, after KVM has consumed the dirty bits.
        retry = root / "retry"
        api(sock, "/snapshot/create", dict(doc, snapshot_type="Diff", mem_file_path=str(retry)), status=400)
        check(not retry.exists(), "partial delta")
        vm(sock, "Resumed")
        delta = root / "diff"
        save(sock, delta, first, current, "Diff")
        with (delta / "memory").open("rb") as stream:
            stream.seek(56)
            check(stream.read(16) == bytes([255]) * 16, "missing reset bits after retry")
    with supervisor(binary, sock) as p:
        load(p, sock, delta, base)
        grow(p, sock, 512, first, b"L")
    print("Verified pending resize, invalid records, release, replug, failed delta retry and further growth")


def reporting_check(binary, cpus, root):
    """Plug a pool, keep the boot pages accessible, restore both devices and grow again."""
    base = root / "reporting"
    sock = root / "reporting.sock"
    with supervisor(binary, sock) as p:
        api(sock, "/balloon", dict(amount_mib=0, deflate_on_oom=False, free_page_reporting=True))
        first = start(p, sock, cpus, movable=True)
        held = grow(p, sock, 256, first, b"S")
        until = time.monotonic() + 10
        while not api(sock, "/memory-reclamation", method="GET", status=200)["reported_pages"]:
            check(time.monotonic() < until, "no free pages reported with virtio-mem")
            time.sleep(.1)
        save(sock, base, first, held)
    with supervisor(binary, sock) as p:
        load(p, sock, base)
        check(api(sock, "/memory-reclamation", method="GET", status=200)["active"], "lost balloon queue")
        grow(p, sock, 512, first, b"V")
    print("Verified reporting alongside live growth and snapshot restore")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--firecracker", type=Path)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--runs", type=int, default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--large", action="store_true", help="grow 2 to 8 to 16 GiB and retain 6 GiB")
    mode.add_argument("--check", action="store_true", help="test unplug and snapshot failure recovery")
    mode.add_argument("--save", type=Path, help="create a small transfer fixture")
    mode.add_argument("--restore", type=Path, help="verify transfer fixture and grow another 128 MiB")
    parser.add_argument("--save-next", type=Path, help="save again after --restore")
    args = parser.parse_args()
    if args.runs < 1 or (args.save_next and not args.restore):
        parser.error("positive run count required and --save-next requires --restore")
    binary = args.binary.resolve(strict=True)
    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            edge_checks(binary, args.vcpus, Path(tmp))
            reporting_check(binary, args.vcpus, Path(tmp))
        return
    if args.save or args.restore:
        with tempfile.TemporaryDirectory() as tmp:
            sock = Path(tmp) / "api"
            with supervisor(binary, sock) as p:
                if args.save:
                    first = start(p, sock, args.vcpus)
                    held = grow(p, sock, 128, first, b"S")
                    print(json.dumps(save(sock, args.save.resolve(), first, held)))
                else:
                    measured, meta = load(p, sock, args.restore.resolve())
                    held = grow(p, sock, meta["device"]["plugged_size_mib"] + 128, meta["first"], b"V")
                    print(json.dumps(dict(measured, grown=held)))
                    if args.save_next:
                        print(json.dumps(save(sock, args.save_next.resolve(), meta["first"], held)))
        return
    binaries = {"bloodboxer": binary}
    if args.firecracker:
        binaries["firecracker"] = args.firecracker.resolve(strict=True)
    samples = {key: [] for key in binaries}
    for i in range(args.runs):
        for name in list(binaries)[::1 if i % 2 == 0 else -1]:
            with tempfile.TemporaryDirectory() as tmp:
                samples[name].append(trial(binaries[name], name == "firecracker", args.vcpus, Path(tmp), args.large))
    inputs = dict(binaries, kernel=ROOT / "vmlinux", guest=ROOT / "hotplug.cpio", cmdline=ROOT / "tests/command-cmdline")
    hashes = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in inputs.items()}
    medians = {k: {key: statistics.median(r[key] for r in rows)
                   for key in ("save_ms", "load_ms", "resume_to_reply_ms", "allocated_bytes")}
               for k, rows in samples.items()}
    print(json.dumps(dict(host_kernel=platform.release(), cpu_profile=os.getenv("BLOODBOXER_CPU", "auto"),
                          vcpus=args.vcpus, sha256=hashes, medians=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
