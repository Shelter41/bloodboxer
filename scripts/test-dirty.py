#!/usr/bin/env python3
"""Verify incremental snapshots against an independent reconstruction and full RAM dump."""
import argparse
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

from detect_cpu import benchmark_profile

ROOT = Path(__file__).resolve().parents[1]
tools = runpy.run_path(str(ROOT / "scripts/benchmark-dirty.py"))
api, read, request, check, supervisor, save, transition = (
    tools[k] for k in ("api", "read", "request", "check", "supervisor", "save", "transition")
)


def compare(full, base, layers):
    # Independent decoder. Walk the bitmap one byte at a time and compare
    # every guest byte, including zeros over nonzero data and the final page.
    size = base.stat().st_size - 4096
    check(full.stat().st_size == size + 4096, "full size")
    with base.open("rb") as source, full.open("rb") as expected:
        header = source.read(40)
        overlays = []
        try:
            for file in layers:
                delta = file.open("rb")
                overlays.append((delta, delta.read(56), delta.read(size // 32768)))
                _, prefix, bits = overlays[-1]
                check(prefix[:8] == b"BBXDIFF1" and prefix[8:24] == header[8:24]
                      and prefix[40:] == header[24:40], "wrong parent")
                header = prefix
                delta.seek((56 + len(bits) + 4095) // 4096 * 4096)
            source.seek(4096)
            expected.seek(4096)
            for pos in range(0, size, 1 << 20):
                buf = bytearray(source.read(1 << 20))
                for delta, _, bits in overlays:
                    start = pos // 32768
                    for i, mask in enumerate(bits[start:start+32]):
                        while mask:
                            page = i * 8 + (mask & -mask).bit_length() - 1
                            buf[page*4096:(page+1)*4096] = delta.read(4096)
                            mask &= mask - 1
                want = expected.read(1 << 20)
                if buf != want:
                    raise RuntimeError(f"RAM mismatch in MiB {pos >> 20}")
            for delta, _, _ in overlays:
                check(not delta.read(1), "trailing data")
        finally:
            for delta, _, _ in overlays:
                delta.close()


def precopy(args, root, proc, sock):
    tools = runpy.run_path(str(ROOT / "scripts/benchmark-precopy.py"))
    job = root / "copy"
    finish = tools["finalize"]
    finish(sock, job, 128, 400)
    tools["submit"](sock, job)
    transition(sock, "Resumed")
    check(int(request(proc, b"Y")) > 0, "zero pages during copy")
    if args.disk:
        proc.stdin.write(b"D")
        check(read(proc, b"1") == b"1", "disk")
    check(tools["wait"](sock) == "Complete", "base")
    finish(sock, job, 128, 400)
    transition(sock, "Paused")
    finish(sock, root / "other", 128, 400)
    finish(sock, job, 1, 400)
    check(not (job/"final").exists(), "over-budget publication")
    finish(sock, job, 128)
    finish(sock, job, 128, 400)
    # Independent reference, including absent pages and zero overwrites.
    for mode in ("Dense", "Sparse", "Auto"):
        api(sock, "/snapshot/create", dict(memory_mode=mode, snapshot_path=str(root/(mode+".state")),
                                            mem_file_path=str(root/mode)))
        compare(root/mode, job/"snapshot/memory", [job/"final/delta"])
    transition(sock, "Resumed")
    if args.disk:
        proc.stdin.write(b"D")
        check(read(proc, b"2") == b"2", "live disk")
    with supervisor(args.binary, root/"clone.sock") as clone:
        doc = dict(snapshot_path=str(job/"final/state"), resume_vm=True,
                   mem_backend=dict(backend_type="File", backend_path=str(job/"snapshot/memory"),
                                    diff_paths=[str(job/"final/delta")]))
        if args.disk:
            shutil.copyfile(job/"final/disk", root/"private")
            doc["drive_overrides"] = [dict(drive_id="rootfs", path_on_host=str(root/"private"))]
        api(root/"clone.sock", "/snapshot/load", doc)
        check(request(clone, b"V") == b"64", "restored zero pages")
        if args.disk:
            clone.stdin.write(b"D")
            check(read(clone, b"2") == b"2", "final disk")
    print("Verified bounded finalization, all RAM bytes, zero overwrites and independent restore", flush=True)


def run(args, root):
    sock = root / "api"
    profile = root / "working-set"

    def capture(status=204):
        api(sock, "/snapshot/working-set", dict(profile_path=str(profile)), status=status)

    disk = root / "root.ext4"
    frozen = root / "frozen"
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"),
                boot_args=(ROOT / "tests" / ("disk-cmdline" if args.disk else "command-cmdline")).read_text().strip())
    if args.disk:
        fs = root / "ubuntu"
        fs.mkdir()
        subprocess.run(["tar", "--no-same-owner", "-xzf", ROOT / "ubuntu.tar.gz"], cwd=fs, check=True)
        subprocess.run(["install", "-m755", ROOT / "disk-agent", fs / "usr/sbin/init"], check=True)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-d", fs, disk, "256M"], stdout=subprocess.DEVNULL, check=True)
    else:
        boot["initrd_path"] = str(ROOT / "commands.cpio")
    with supervisor(args.binary, sock) as proc:
        cfg = dict(vcpu_count=args.vcpus, mem_size_mib=args.memory_mib)
        api(sock, "/machine-config", dict(cfg, track_dirty_pages=1), status=400)
        api(sock, "/machine-config", dict(cfg, track_dirty_pages=True))
        api(sock, "/boot-source", boot)
        if args.disk:
            api(sock, "/drives/rootfs", dict(drive_id="rootfs", path_on_host=str(disk),
                                             is_root_device=True, is_read_only=False))
        api(sock, "/actions", dict(action_type="InstanceStart"))
        read(proc, b"BB_READY\n")
        check(request(proc, b"M") == b"64", "populate")
        transition(sock, "Paused")
        if args.precopy:
            return precopy(args, root, proc, sock)
        capture(400)  # A fresh boot has no restore generation.
        save(sock, root, "orphan", True, 400)
        save(sock, root, "base", False)
        save(sock, root, "clean", True)
        transition(sock, "Resumed")
        check(int(request(proc, b"X")) > 0, "rewrite")
        if args.disk:
            proc.stdin.write(b"D")
            check(read(proc, b"1") == b"1", "disk")
        transition(sock, "Paused")
        # Fail after the kernel log has been drained and data synced.
        (root / "retry.state").write_bytes(b"keep")
        save(sock, root, "retry", True, 400)
        check((root / "retry.state").read_bytes() == b"keep", "overwritten state")
        # Accumulate more changes without writing the first 64 MiB again.
        transition(sock, "Resumed")
        check(request(proc, b"V") == b"64", "verify after failure")
        transition(sock, "Paused")
        save(sock, root, "rewrite", True)
        if args.disk:
            shutil.copyfile(disk, frozen)
        save(sock, root, "check", False)
        transition(sock, "Resumed")
    layers = [root / "clean", root / "rewrite"]
    compare(root / "check", root / "base", layers)
    print("All packed RAM bytes matched after a failed save and retry", flush=True)

    def load(paths, state="rewrite", status=204, *, base="base", track=True, prefetch=None, state_path=None):
        doc = dict(snapshot_path=str(state_path or root / (state + ".state")), resume_vm=True, track_dirty_pages=track,
                   mem_backend=dict(backend_type="File", backend_path=str(root / base),
                                    diff_paths=[str(p) for p in paths]))
        if prefetch is not None:
            doc["mem_backend"]["prefetch_path"] = str(prefetch)
        if args.disk:
            doc["drive_overrides"] = [dict(drive_id="rootfs", path_on_host=str(disk))]
        api(sock, "/snapshot/load", doc, status=status)

    if args.disk:
        shutil.copyfile(frozen, disk)
    with supervisor(args.binary, sock) as proc:
        for bad in [layers[1:], layers[::-1], layers[:1], layers * 2, layers * 33]:
            load(bad, status=400)
        load(layers, status=400, base="check")
        with layers[-1].open("rb") as source:
            (root / "bad").write_bytes(source.read(65536))
        load([layers[0], root / "bad"], status=400)
        load(layers)
        capture(400)
        proc.stdin.write(b"A")
        check(read(proc, b"+") == b"+", "training command")
        transition(sock, "Paused")
        capture()
        data = profile.read_bytes()
        check(data[:8] == b"BBXWORK1" and data[24:40] == (root / "rewrite.state").read_bytes()[24:40],
              "profile must identify the final layer")
        capture(400)
        check(profile.read_bytes() == data, "profile overwritten")
        transition(sock, "Resumed")
        check(request(proc, b"V") == b"64", "clone bytes")
        check(int(request(proc, b"Y")) > 0, "zero")
        transition(sock, "Paused")
        save(sock, root, "zero", True)
        profile.rename(root / "trained")
        capture(400)  # A save invalidates the training window.
        (root / "trained").rename(profile)
        if args.disk:
            shutil.copyfile(disk, root / "next-disk")
        save(sock, root, "check2", False)
        if not args.disk:
            # A new full resets the ancestry limit, even on a restored VM.
            chain = [root / f"step{i}" for i in range(64)]
            for path in chain:
                save(sock, root, path.name, True)
            save(sock, root, "overflow", True, 400)
        transition(sock, "Resumed")
    compare(root / "check2", root / "base", layers + [root / "zero"])
    for zero in [True, False]:
        if args.disk:
            shutil.copyfile(root / "next-disk" if zero else frozen, disk)
        with supervisor(args.binary, sock) as proc:
            if zero:
                load(layers + [root / "zero"], "zero", 400, prefetch=profile)
                load(layers + [root / "zero"], "zero")
            else:
                load(layers, status=400, prefetch=root / "missing")
                bad = root / "bad-profile"
                for content in [data[:-1], data[:40] + b"\xff" * 8 + data[48:]]:
                    bad.write_bytes(content)
                    load(layers, status=400, prefetch=bad)
                load(layers, prefetch=profile)
            check(request(proc, b"V") == b"64", "clone isolation")
            if args.disk:
                proc.stdin.write(b"D")
                check(read(proc, b"2") == b"2", "disk counter")
                if zero:
                    persist = runpy.run_path(str(ROOT / "scripts/benchmark-persist.py"))
                    transition(sock, "Paused")
                    persist["submit"](sock, root / "point", diff=True)
                    shutil.copyfile(disk, root / "point-disk")
                    transition(sock, "Resumed")
                    proc.stdin.write(b"D")
                    check(read(proc, b"3") == b"3", "live disk progressed")
                    check(persist["wait"](sock) == "Complete", "async disk save")
    if args.disk:
        shutil.copyfile(root / "point-disk", disk)
        pair = root / "point/snapshot"
        with supervisor(args.binary, sock) as proc:
            load([*layers, root / "zero", pair / "memory"], state_path=pair / "state")
            check(request(proc, b"V") == b"64", "async disk RAM")
            proc.stdin.write(b"D")
            check(read(proc, b"3") == b"3", "async disk branch")
        print("Verified async delta with a matching private root disk", flush=True)
    print("Rejected invalid chains, verified zero overwrite and independent clones", flush=True)
    print("Verified working set capture, validation and prefetch on a layered VM", flush=True)
    if not args.disk:
        with supervisor(args.binary, sock) as proc:
            load(chain, "step63", base="check2")
            check(request(proc, b"V") == b"64", "maximum depth")
            transition(sock, "Paused")
            save(sock, root, "overflow", True, 400)
            transition(sock, "Resumed")
        with supervisor(args.binary, sock) as proc:
            load(layers, track=False)
            check(request(proc, b"V") == b"64", "untracked restore")
            transition(sock, "Paused")
            save(sock, root, "untracked", True, 400)
            transition(sock, "Resumed")
        print("Verified 64-layer restore, depth limit and opt-in tracking", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--precopy", action="store_true", help="test background copy and finalization")
    parser.add_argument("--disk", action="store_true")
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    os.environ.pop("BLOODBOXER_ONLINE_VCPUS", None)
    os.environ.update(BLOODBOXER_CPU=benchmark_profile(), BLOOD_THREADS="2")
    with tempfile.TemporaryDirectory() as tmp:
        run(args, Path(tmp))


if __name__ == "__main__":
    main()
