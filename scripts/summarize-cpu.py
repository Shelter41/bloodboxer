#!/usr/bin/env python3
"""Pool requests per configuration and report CPU and command benchmarks."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median


def timings(samples):
    wall = sorted(pair[0] / 1e6 for pair in samples)
    print(f"{len(wall):5} {median(wall):6.3f} {wall[math.ceil(.95 * len(wall)) - 1]:6.3f} "
          f"{wall[math.ceil(.99 * len(wall)) - 1]:6.3f} {median(x[1] for x in samples)/1e6:6.3f}", end=" ")


def contention(data):
    groups = defaultdict(list)
    for row in data["rows"]:
        groups[row["vmm"], row["adaptive"]].append(row)
    print("VMM         adaptive     n    p50    p95    p99  guest  Minc/s  cut_ms  release_ms")
    for (name, adaptive), rows in groups.items():
        print(f"{name:12} {str(adaptive):6}", end=" ")
        timings([x for row in rows for x in row["true_ns"]])
        print(f"{median(sum(row['million_increments_per_second']) for row in rows):7.1f}", end=" ")
        if adaptive and rows[0]["cut_ms"] is not None:
            print(*(median(row[k] for row in rows) for k in ("cut_ms", "release_ms")), end="")
        print()


def channel(data):
    groups = defaultdict(list)
    idle = defaultdict(list)
    for row in data["rows"]:
        name = row["vmm"]
        idle[name].append(sum(row["idle_cpu_percent"]))
        for case in row["cases"]:
            groups[name, case["mode"], case["parallel"], case["depth"]].extend(case["waves_ns"])
    print("VMM          framing VMs depth     n    p50    p95    p99  guest  cmds/s")
    for (name, mode, n, depth), waves in groups.items():
        print(f"{name:12} {mode:7} {n:3} {depth:4}", end=" ")
        timings([x for wave in waves for x in wave])
        print(round(1e9 * n * depth * len(waves) / sum(max(x[0] for x in wave) for wave in waves)))
    print("Median aggregate idle CPU %", {k: round(median(v), 3) for k, v in idle.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    for path in parser.parse_args().reports:
        data = json.loads(path.read_text())
        print(path.name, "milliseconds")
        if "vms" in data:
            channel(data)
        else:
            contention(data)


if __name__ == "__main__":
    main()
