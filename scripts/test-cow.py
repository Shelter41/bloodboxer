#!/usr/bin/env python3
"""Check offline disk cloning without KVM. Use --require-reflink for the positive gate."""
import argparse
import concurrent.futures
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--require-reflink", action="store_true")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)

        def clone(source, target, status=0):
            p = subprocess.run([binary, "clone-disk", source, target], cwd=work, timeout=10,
                               capture_output=True, text=True)
            check(p.returncode == status, (source, target, p.returncode, p.stderr))
            return p.stderr

        source = work / "base"
        for size in (0, 511, 513):
            source.write_bytes(bytes(size))
            clone("base", "out", 1)
            check(not (work / "out").exists(), "partial clone after invalid length")
        clone(".", "out", 1)
        clone("missing", "out", 1)
        os.mkfifo(work / "pipe")
        clone("pipe", "out", 1)
        with source.open("wb") as disk:
            disk.write(os.urandom(4096))
            disk.seek(2**20)
            disk.write(os.urandom(512))
        original = source.read_bytes()
        (work / "alias").symlink_to("base")
        with source.open("rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            check("busy" in clone("alias", "out", 1), "source lock bypassed")
        clone("base", "missing/out", 1)
        clone("base", "base", 1)
        (work / "dangling").symlink_to("absent")
        clone("base", "dangling", 1)
        check((work / "dangling").is_symlink() and not (work / "absent").exists(), "followed destination")
        check(source.read_bytes() == original and not (work / "out").exists(), "changed source or left debris")
        # An independent probe distinguishes an unsupported build filesystem
        # from a regression in the VMM. Never fall back to a full copy.
        probe = subprocess.run(["cp", "--reflink=always", "base", "probe"], cwd=work, capture_output=True)
        if probe.returncode and not args.require_reflink:
            clone("base", "out", 1)
            check(not (work / "out").exists(), "unexpected copy")
            print("CoW rejection paths passed, filesystem lacks reflinks")
            return
        (work / "private").mkdir()
        source.chmod(0o400)
        clone("alias", "child")
        first = work / "child"
        second = work / "private/other"
        clone(source, second)
        check(first.read_bytes() == second.read_bytes() == original, "sparse disk mismatch")
        check(len({p.stat().st_ino for p in (source, first, second)}) == 3, "clone is a hard link")
        check(first.stat().st_mode & 0o777 == 0o600, "clone permissions")
        with first.open("r+b") as disk:
            disk.write(bytes(4096))
            disk.seek(8192)
            disk.write(b"new")
            disk.truncate(2**21)
            disk.flush()
            os.fsync(disk.fileno())
        check(source.read_bytes() == second.read_bytes() == original, "source or sibling changed")
        check("exists" in clone("base", "child", 1) and first.stat().st_size == 2**21, "replaced destination")
        clone("child", "grandchild")
        check((work / "grandchild").read_bytes() == first.read_bytes(), "nested clone")
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            jobs = [pool.submit(subprocess.run, [binary, "clone-disk", source, work / "race"],
                                capture_output=True, timeout=10) for _ in range(8)]
            codes = sorted(job.result().returncode for job in jobs)
        check(codes == [0] + [1]*7 and (work / "race").read_bytes() == original, "publication race")
        source.unlink()
        check(second.read_bytes() == original, "lost clone after source removal")
    print("CoW disk sharing, sparse writes, growth, locking and atomic publication passed")


if __name__ == "__main__":
    main()
