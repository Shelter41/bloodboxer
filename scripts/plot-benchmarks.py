#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib==3.10.7"]
# ///
"""Regenerate the README charts from the checked-in Intel runs."""

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from matplotlib.figure import Figure

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / ".github" / "assets"
RED, BLUE, GRAY = "#ff655c", "#8dbbff", "#a3abba"
BG, TEXT, MUTED = "#141820", "#fafafa", "#c0c9d6"


def load(name):
    return json.loads((ROOT / "benchmarks" / f"intel-{name}.json").read_text())


def medians(run, case):
    return [run["microseconds"][vmm][case]["wall"]["p50"] / 1000
            for vmm in ("bloodboxer", "firecracker")]


def samples(run):
    return run["boots"] * run["count_per_boot"]


def chart(name, title, subtitle, rows, boot=False):
    height = 1.55 + len(rows) * (0.53 if boot else 0.82)
    fig = Figure(figsize=(10, height), facecolor=BG)
    fig.text(.035, 1 - .41 / height, title, fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, 1 - .74 / height, subtitle, fontsize=11.5, color=MUTED)
    ax = fig.add_axes([.285, .16 / height, .685, 1 - 1.55 / height])
    ax.set_axis_off()
    ax.set_ylim(len(rows) - .5, -.5)
    ax.set_xlim(0, max(max(values) for _, values in rows) * 1.23)
    ax.axvline(0, color="#657284", lw=1)
    if not boot:
        for x, label, color in [(.035, "Bloodboxer", RED), (.24, "Firecracker v1.19.0", BLUE)]:
            fig.text(x, 1 - 1.15 / height, "■  " + label, color=color, fontsize=12, weight="bold")
    fig.text(.965, 1 - 1.15 / height, "Median (ms)   ↓  Lower is faster",
             ha="right", fontsize=11, color=MUTED)
    for i, (label, values) in enumerate(rows):
        ax.annotate(label, (0, i), (-12, 0), textcoords="offset points",
                    ha="right", va="center", color=TEXT, fontsize=12)
        for j, value in enumerate(values):
            y = i if boot else i + (j - .5) * .36
            color = (GRAY, RED, BLUE)[i] if boot else (RED, BLUE)[j]
            ax.barh(y, value, height=.53 if boot else .27, color=color)
            # Keep half-way medians consistent with the README tables.
            quantum = Decimal("0.1" if boot else "0.001")
            shown = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
            ax.annotate(str(shown), (value, y),
                        (7, 0), textcoords="offset points", va="center",
                        color=TEXT, fontsize=11, family="DejaVu Sans Mono")
    fig.savefig(ASSETS / f"intel-{name}.png", dpi=180)


def main():
    ASSETS.mkdir(parents=True, exist_ok=True)
    boot = load("boot")
    times = boot["median_ms"]
    count = len(boot["process_to_init_ms"]["baseline"])
    chart("boot", "Linux boot to the first userspace marker",
          f"Intel i7-7700   /   {count} boots per binary   /   One vCPU, 256 MiB, initramfs",
          [("Bloodboxer, no i8042", [times["baseline"]]),
           ("Bloodboxer, i8042", [times["bloodboxer"]]),
           ("Firecracker v1.19.0", [times["firecracker"]])], boot=True)

    disk = load("disk")
    chart("disk", "Warm commands on an ext4 root",
          f"Intel i7-7700   /   {samples(disk)} requests per case per VMM   /   vsock round trip",
          [(label, medians(disk, case)) for label, case in [
              ("true · timed", "true"), ("uname -s · full text", "uname_text"),
              ("Shell echo", "shell_echo"), ("Shell printf · 256 B", "shell_256")]])

    warm, spaced = load("commands"), load("commands-spaced")
    pause = f"{spaced['idle_ms']} ms"
    chart("commands", "Serial command latency after an idle gap",
          f"Intel i7-7700   /   {samples(warm)} back-to-back or {samples(spaced)} spaced requests per case   /   Gap excluded",
          [(f"{label} · {gap}", medians(run, case))
           for label, case in [("true", "true"), ("uname -s", "uname_text")]
           for gap, run in [("no gap", warm), (pause + " gap", spaced)]])

    stream = load("vsock-warm")
    chart("transport", "Shell round trip with a 256-byte reply",
          f"Intel i7-7700   /   {samples(stream['serial'])} requests per case per VMM   /   Warm guest, open connection",
          [("Serial", medians(stream["serial"], "shell_256")),
           ("virtio-vsock", medians(stream["vsock"], "shell_256"))])


if __name__ == "__main__":
    main()
