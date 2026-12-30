#!/usr/bin/env python3
"""Measure one synchronous stream on a disposable, host-cached ext4 root."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def measure(work, argv):
    shutil.copyfile(work / "base.img", work / "rootfs")
    result = subprocess.run(argv, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=30, text=True)
    rows = re.findall(r"^BB_IO (\d+) (\d+) (\d+) (\d+)$", result.stdout, re.M)
    if result.returncode or "BB_CLEAN" not in result.stdout or len(rows) != 2:
        raise RuntimeError(result.stdout[-1600:])
    sample = {}
    for size, block, write, read in rows:
        for op, ns in (("write_sync", write), ("read", read)):
            sample[f"{block}_{op}"] = round(int(size) * 1e9 / (int(ns) * 2**20), 3)
    if sorted(int(row[1]) for row in rows) != [4096, 131072]:
        raise RuntimeError("unexpected block sizes")
    return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firecracker", type=Path, required=True)
    parser.add_argument("--bloodboxer", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--baseline", type=Path, help="previous Bloodboxer build for a rotating comparison")
    parser.add_argument("--runs", type=int, default=6)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")
    inputs = {"bloodboxer": args.bloodboxer.resolve(), "firecracker": args.firecracker.resolve(),
              **{name: ROOT / name for name in ("io-init", "ubuntu.tar.gz", "vmlinux")}}
    cfg = json.loads((ROOT / "tests/reference-disk.json").read_text())
    cmdline = (ROOT / "tests/disk-cmdline").read_text().strip()
    cfg["boot-source"]["boot_args"] = cmdline
    cfg["drives"][0]["cache_type"] = "Writeback"
    commands = {
        "bloodboxer": [inputs["bloodboxer"], "linux-block", "vmlinux", "rootfs", cmdline],
        "firecracker": [inputs["firecracker"], "--no-api", "--config-file", "boot.json"],
    }
    if args.baseline:
        inputs["baseline"] = args.baseline.resolve(strict=True)
        commands["baseline"] = [inputs["baseline"], *commands["bloodboxer"][1:]]
    samples = {name: [] for name in commands}
    names = list(commands)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "vmlinux").symlink_to(inputs["vmlinux"])
        (work / "boot.json").write_text(json.dumps(cfg))
        root = work / "ubuntu"
        root.mkdir()
        subprocess.run(["tar", "--no-same-owner", "-xzf", inputs["ubuntu.tar.gz"]], cwd=root, check=True)
        subprocess.run(["install", "-m755", inputs["io-init"], root / "usr/sbin/init"], check=True)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-d", root, "base.img", "256M"],
                       cwd=work, check=True, stdout=subprocess.DEVNULL)
        for i in range(args.runs + 1):
            for name in names:
                row = measure(work, commands[name])
                if i:
                    samples[name].append(row)
            names = names[1:] + names[:1]
    print(json.dumps({
        "host_kernel": platform.release(), "config": cfg,
        "sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in inputs.items()},
        "samples_mib_s": samples,
        "median_mib_s": {name: {key: statistics.median(r[key] for r in rows)
                                for key in rows[0]} for name, rows in samples.items()},
    }, indent=2))


if __name__ == "__main__":
    main()
