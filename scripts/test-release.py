#!/usr/bin/env python3
"""Run a release archive inside stock cloud images, each on its own kernel.

Needs an x86-64 KVM host with nested virtualization, QEMU, qemu-img and
genisoimage. Images are downloaded once. Prepare the kernel and initramfs
with ./scripts/test-linux.sh --prepare.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
CHECKS = ("BB_HELLO passed", "BB_LINUX passed", "BB_API passed, ")


def run(*command, **options):
    return subprocess.run([str(part) for part in command], check=True, **options)


def check(name, url, args, fixture, seed, tmp):
    image = args.images / name
    if not image.exists():
        partial = image.with_suffix(".partial")
        with urllib.request.urlopen(url, timeout=60) as source, partial.open("wb") as dest:
            shutil.copyfileobj(source, dest)
        partial.rename(image)
    disk = tmp / f"{name}.qcow2"
    run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", image.resolve(), disk)
    log = args.logs / f"{name}.log"
    boot = args.logs / f"{name}.boot.log"
    try:
        run("qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", 2, "-m", 2048, "-no-reboot",
            "-display", "none", "-monitor", "none", "-serial", f"file:{boot}", "-serial", f"file:{log}", "-nic", "user,restrict=on",
            "-drive", f"file={disk},if=none,id=root",
            "-device", "virtio-blk-pci,drive=root,bootindex=0",
            "-drive", f"file={fixture},if=none,id=fixture,format=raw,readonly=on",
            "-device", "virtio-blk-pci,drive=fixture,serial=fixture",
            "-drive", f"file={seed},if=virtio,format=raw,readonly=on", timeout=args.timeout)
    except subprocess.TimeoutExpired:
        pass
    console = log.read_text(errors="replace") if log.exists() else ""
    system = next((line.split("BB_SYSTEM ", 1)[1].strip() for line in console.splitlines()
                   if "BB_SYSTEM " in line), "did not reach the test")
    missing = [mark for mark in CHECKS if mark not in console]
    if missing:
        return False, f"{name}: {system}: FAILED, no '{missing[0]}', see {log}"
    return True, f"{name}: {system}: passed, API " + console.split(CHECKS[-1], 1)[1].splitlines()[0]


def main():
    images = json.loads((TESTS / "release-images.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("archive", type=Path)
    parser.add_argument("names", nargs="*", help=f"any of {', '.join(images)} (default all)")
    parser.add_argument("--fixture", type=Path, default=ROOT / "build/boot-fixture", help="has vmlinux and init.cpio")
    parser.add_argument("--images", type=Path, default=ROOT / "build/images")
    parser.add_argument("--logs", type=Path, default=ROOT / "build/release-logs")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=240, help="seconds per image")
    args = parser.parse_args()
    names = args.names or list(images)
    if unknown := set(names) - set(images):
        parser.error(f"unknown image {', '.join(sorted(unknown))}")
    for path in (args.images, args.logs):
        path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        stage = tmp / "stage"
        stage.mkdir()
        cmdline = (TESTS / "cmdline").read_text().strip()
        shutil.copy(args.archive, stage / "bloodboxer-linux-x86_64.tar.gz")
        for name in ("vmlinux", "init.cpio"):
            shutil.copy(args.fixture / name, stage)
        (stage / "cmdline").write_text(cmdline)
        (stage / "vm.json").write_text((TESTS / "release-vm.json").read_text().replace("@CMDLINE@", cmdline))
        run("tar", "-cf", tmp / "fixture.tar", "-C", stage, ".")
        shutil.copy(TESTS / "release-guest.sh", tmp / "user-data")
        (tmp / "meta-data").write_text("instance-id: bloodboxer-release\n")
        run("genisoimage", "-quiet", "-volid", "cidata", "-joliet", "-rock", "-output", tmp / "seed.iso",
            tmp / "user-data", tmp / "meta-data")
        with ThreadPoolExecutor(args.jobs) as pool:
            jobs = [pool.submit(check, name, images[name], args, tmp / "fixture.tar", tmp / "seed.iso", tmp)
                    for name in names]
            results = [job.result() for job in jobs]
    for _, line in results:
        print(line)
    raise SystemExit(0 if all(ok for ok, _ in results) else 1)


if __name__ == "__main__":
    main()
