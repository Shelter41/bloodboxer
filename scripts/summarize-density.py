#!/usr/bin/env python3
"""Summarize one benchmark-density.py report. Each row pools one size and mode."""
import argparse
import json
import math
from pathlib import Path
from statistics import median


def quantile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1]


def summary(data):
    runs = data["runs"]
    modes = list(runs[0])
    sizes = [row["vms"] for row in runs[0][modes[0]]]
    result = []
    for i, size in enumerate(sizes):
        for mode in modes:
            rows = [run[mode][i] for run in runs]
            loaded = data.get("loaded", False)
            start = 0 if loaded else 1
            for row in rows:
                if (row["vms"] != size or len(row["cpu_stat"]) != size or
                    len(row["million_increments_per_second"]) != size - start):
                    raise ValueError(f"incomplete {mode} run at size {size}")
            times = [pair[0] / 1e6 for row in rows for pair in row["true_ns"]]
            samples = [quantile([p[0] / 1e6 for p in row["true_ns"]], 95) for row in rows]
            stats = [stat for row in rows for stat in row["cpu_stat"][start:]]
            periods = sum(s["nr_periods"] for s in stats)
            result.append(dict(
                vms=size, mode=mode, count=len(times),
                **{f"p{p}_ms": round(quantile(times, p), 3) for p in (50, 95, 99)},
                run_p95_ms=[round(value, 3) for value in samples],
                million_increments_per_second=round(median(sum(r["million_increments_per_second"])
                                                           for r in rows), 1),
                throttled_periods_pct=round(100 * sum(s["nr_throttled"] for s in stats) / periods, 2)
                    if periods else None,
                idle_pss_mib_per_vm=round(median(v for r in rows for v in r["idle_pss_kib"]) / 1024, 2),
                idle_cpu_pct_per_vm=round(median(v for r in rows for v in r["idle_cpu_percent"]), 2),
            ))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    print(json.dumps(summary(json.loads(parser.parse_args().report.read_text())), indent=2))
