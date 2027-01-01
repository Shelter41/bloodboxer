#!/usr/bin/env python3
"""Verify the comparison binaries and print Markdown tables from benchmark-rewrite.sh."""
import argparse
import json
from pathlib import Path
from statistics import median

ORDER = ("bloodboxer", "baseline", "firecracker")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    hashes = {}

    def load(name, previous="baseline"):
        data = json.loads((args.directory / (name + ".json")).read_text())
        for key in ORDER:
            digest = data["sha256"][previous if key == "baseline" else key]
            if hashes.setdefault(key, digest) != digest:
                raise ValueError(f"{name} has a different {key} binary")
        return data

    def row(title, values):
        print(f"| {title} | " + " | ".join(values) + " |")

    def header(label):
        row(label, ("Bloodboxer", "Previous", "Firecracker"))
        row("---", ("---:", "---:", "---:"))

    def medians(label, values, precision=2):
        row(label, [f"{values[k]:.{precision}f}" for k in ORDER])

    header("Median, 1 vCPU")
    medians("Boot to userspace (ms)", load("boot")["median_ms"])
    profiles = load("exits")["profiles"]
    medians("COM1 read (µs)", {k: median(s["pio_ns_per_read"] for s in profiles[k]) / 1000 for k in ORDER}, 3)
    snapshot = load("snapshot", "previous")
    saved = snapshot["first_save"]["None"]["median"]
    for field, title in (("create_ms", "First full save (ms)"), ("api_to_ping_ms", "Restore to ping (ms)")):
        row(title, [f"{saved[k][field]:.2f}" for k in ("Sparse", "Previous", "Firecracker")])
    print()
    header("Request p50 / p99 (µs)")
    for n in (1, 2, 8, None):
        data = load(f"commands-{n}" if n else "vmlinux-mini-worker")
        if data["vcpus"] != (n or 1) or data["disk"] != (n is None):
            raise ValueError("unexpected command fixture")
        for key, title in (("ping", "Ping"), ("true", "Run /bin/true"), ("worker_echo", "Persistent echo")):
            times = [data["microseconds"][k][key]["wall"] for k in ORDER]
            label = f"{n} CPU" if n else "1 CPU, ext4"
            row(f"{label} · {title}", [f"{v['p50']:.1f} / {v['p99']:.1f}" for v in times])
    print()
    header("Pause median / maximum (ms)")
    for label in ("1", "2", "8", "8-repeat"):
        trial = f"load-{label}"
        if label == "8-repeat" and not (args.directory / (trial + ".json")).exists():
            continue
        data = load(trial)
        pauses = [[s["pause_ms"] for s in data["samples"][k]] for k in ORDER]
        row(f"{data['vcpus']} CPU, {len(pauses[0])} trials", [f"{median(p):.3f} / {max(p):.3f}" for p in pauses])
    print()
    header("Idle CPU (%) / PSS (MiB)")
    for n in (1, 2, 8):
        data = load(f"commands-{n}")
        cpu, pss = data["idle_cpu_percent_per_boot"], data["idle_pss_kib"]
        row(f"{n} CPU", [f"{median(cpu[k]):.1f} / {median(pss[k])/1024:.1f}" for k in ORDER])


if __name__ == "__main__":
    main()
