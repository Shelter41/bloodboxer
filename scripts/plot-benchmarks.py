#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib==3.10.7"]
# ///
"""Regenerate the README charts from the checked-in Intel runs."""

import json
import runpy
import statistics
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.transforms import blended_transform_factory

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / ".github" / "assets"
RED, BLUE, GRAY = "#ff655c", "#8dbbff", "#a3abba"
BG, TEXT, MUTED = "#141820", "#fafafa", "#c0c9d6"


def load(name):
    return json.loads((ROOT / "benchmarks" / f"intel-{name}.json").read_text())


def medians(run, case, *, unit="ms"):
    return [run["microseconds"][vmm][case]["wall"]["p50"] / (1000 if unit == "ms" else 1)
            for vmm in ("bloodboxer", "firecracker")]


def samples(run):
    return run["boots"] * run["count_per_boot"]


def chart(name, title, subtitle, rows, boot=False, *, unit="ms", savings=False):
    height = 1.55 + len(rows) * (0.53 if boot else 0.82)
    fig = Figure(figsize=(10, height), facecolor=BG)
    fig.text(.035, 1 - .41 / height, title, fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, 1 - .74 / height, subtitle, fontsize=11.5, color=MUTED)
    ax = fig.add_axes([.285, .16 / height, .54 if savings else .685, 1 - 1.55 / height])
    ax.set_axis_off()
    ax.set_ylim(len(rows) - .5, -.5)
    ax.set_xlim(0, max(max(values) for _, values in rows) * (1.32 if savings else 1.23))
    ax.axvline(0, color="#657284", lw=1)
    if not boot:
        for x, label, color in [(.035, "Bloodboxer", RED), (.24, "Firecracker v1.19.0", BLUE)]:
            fig.text(x, 1 - 1.15 / height, "■  " + label, color=color, fontsize=12, weight="bold")
    fig.text(.80 if savings else .965, 1 - 1.15 / height, f"Median ({unit})   ↓  Lower is faster",
             ha="right", fontsize=11, color=MUTED)
    if savings:
        fig.text(.965, 1 - 1.15 / height, "Time saved", ha="right", fontsize=11, color=MUTED)
    for i, (label, values) in enumerate(rows):
        ax.annotate(label, (0, i), (-12, 0), textcoords="offset points",
                    ha="right", va="center", color=TEXT, fontsize=12)
        if savings:
            current, reference = values
            ax.text(.965, i, f"{1 - current / reference:.1%}", ha="right", va="center",
                    color=TEXT, fontsize=14, weight="bold",
                    transform=blended_transform_factory(fig.transFigure, ax.transData))
        for j, value in enumerate(values):
            y = i if boot else i + (j - .5) * .36
            color = (GRAY, RED, BLUE)[i] if boot else (RED, BLUE)[j]
            ax.barh(y, value, height=.53 if boot else .27, color=color)
            # Keep half-way medians consistent with the README tables.
            quantum = Decimal("0.01" if savings else "0.1" if boot else "0.001")
            shown = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
            ax.annotate(str(shown), (value, y),
                        (7, 0), textcoords="offset points", va="center",
                        color=TEXT, fontsize=11, family="DejaVu Sans Mono")
    fig.savefig(ASSETS / f"intel-{name}.png", dpi=180)


def dirty():
    report = load("dirty/dirty-1024")
    med = report["median"]
    runs = len(report["samples"]["bloodboxer"])
    rows = [("One ping", "idle_ms"), ("Rewrite 64 MiB", "rewrite_ms"),
            ("Zero 64 MiB", "zero_ms")]
    chart("dirty", "Incremental snapshot save time",
          f"Intel i7-7700   /   2 vCPUs, 1 GiB   /   {runs} runs per VMM   /   Paused guest, tmpfs",
          [(label, [med[key][metric] for key in ("bloodboxer", "firecracker")])
           for label, metric in rows], savings=True)


def persistence():
    med = load("persist/persist-1024")["median"]
    fig = Figure(figsize=(10, 5.2), facecolor=BG)
    fig.text(.035, .89, "Snapshot interruption and completion", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .81, "Intel i7-7700   /   2 vCPUs, 1 GiB   /   8 runs per mode   /   tmpfs   /   Median ms",
             fontsize=11.5, color=MUTED)
    for left, field, title in [(.035, "interruption_ms", "Pause request to first reply"),
                               (.54, "completion_ms", "Save request to completion")]:
        fig.text(left, .705, title, fontsize=13, weight="bold", color=TEXT)
        for bottom, case, label in [(.43, "full", "Full save"), (.112, "diff", "64 MiB rewrite · delta")]:
            fig.text(left, bottom + .192, label, fontsize=11, color=MUTED)
            ax = fig.add_axes([left + .116, bottom, .316, .18])
            ax.set_axis_off()
            ax.set_ylim(2.5, -.5)
            ax.axvline(0, color=MUTED)
            for i, (key, name, color) in enumerate([("async", "BB async", RED), ("sync", "BB sync", GRAY),
                                                     ("firecracker", "Firecracker", BLUE)]):
                value = med[key][case][field]
                ax.annotate(name, (0, i), (-7, 0), textcoords="offset points", ha="right", va="center",
                            color=TEXT, fontsize=11)
                ax.barh(i, value, height=.63, color=color)
                ax.annotate(f"{value:.2f}", (value, i), (5, 0), textcoords="offset points",
                            va="center", color=TEXT, family="DejaVu Sans Mono", fontsize=10)
            ax.margins(x=.35)
    fig.text(.035, .035, "BB = Bloodboxer. Firecracker v1.19.0 uses synchronous saves. Each panel has its own scale.",
             color=MUTED, fontsize=10.5)
    fig.savefig(ASSETS / "intel-persist.png", dpi=180)


def prefetch():
    fig = Figure(figsize=(10, 6), facecolor=BG)
    fig.text(.035, .91, "Restore to first completed command", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .84, "Intel i7-7700   /   2 vCPUs   /   30 restores per case   /   Median ms · lower is faster",
             fontsize=11.5, color=MUTED)
    ax = fig.add_axes([.245, .095, .71, .63])
    ax.set_axis_off()
    cases = [("evicted-1024", "1 GiB · evicted"), ("cached-1024", "1 GiB · warm"),
             ("evicted-256", "256 MiB · evicted"), ("cached-256", "256 MiB · warm")]
    series = [("demand", "Bloodboxer · demand", GRAY), ("prefetch", "Bloodboxer · profile", RED),
              ("firecracker", "Firecracker v1.19.0", BLUE)]
    ax.set_ylim(len(cases) - .5, -.5)
    ax.axvline(0, color=MUTED)
    for i, (name, label) in enumerate(cases):
        med = load(f"prefetch/{name}")["median"]
        ax.annotate(label, (0, i), (-12, 0), textcoords="offset points", ha="right", va="center",
                    fontsize=12, color=TEXT)
        for j, (key, title, color) in enumerate(series):
            if not i:
                fig.text(.035 + .33 * j, .76, "■  " + title, fontsize=11.5, weight="bold", color=color)
            y = i + .245 * (j - 1)
            value = med[key]["first_ms"]
            ax.barh(y, value, height=.185, color=color)
            shown = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ax.annotate(str(shown), (value, y), (6, 0), textcoords="offset points", va="center",
                        fontsize=11, color=TEXT, family="DejaVu Sans Mono")
    ax.margins(x=.15)
    fig.text(.035, .04, "Evicted runs use ext4 over RAM. Warm runs use tmpfs. The guest runs /bin/true.",
             color=MUTED, fontsize=11)
    fig.savefig(ASSETS / "intel-prefetch.png", dpi=180)


def density():
    summarize = runpy.run_path(str(ROOT / "scripts/summarize-density.py"))["summary"]
    rows = summarize(load("density/density"))
    fig = Figure(figsize=(10, 5), facecolor=BG)
    fig.text(.035, .90, "Command latency and background work", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .82, "Intel i7-7700   /   Two CPUs per VM by quota   /   Online counts apply to busy neighbours",
             fontsize=11.5, color=MUTED)
    modes = [
        ("auto", "Bloodboxer · auto", RED, "o", "-"),
        ("fixed", "Bloodboxer · 8 online", RED, "s", "--"),
        ("firecracker-matched", "Firecracker · 2 online", BLUE, "o", "-"),
        ("firecracker", "Firecracker · 8 online", BLUE, "s", "--"),
    ]
    for left, field, title in [(.085, "p95_ms", "p95 /bin/true (ms) · lower is better"),
                                (.58, "million_increments_per_second", "Million increments/s · higher is better")]:
        ax = fig.add_axes([left, .24, .38, .45], facecolor=BG)
        for key, label, color, marker, style in modes:
            series = [r for r in rows if r["mode"] == key]
            ax.plot([r["vms"] for r in series], [r[field] for r in series], color=color, label=label,
                    marker=marker, linestyle=style, lw=2, markeredgecolor=BG)
        ax.set_title(title, fontsize=11.5, loc="left", color=TEXT, pad=10)
        ax.set_xticks([r["vms"] for r in series])
        ax.set_ylim(bottom=0)
        ax.tick_params(colors=MUTED, length=0, pad=6)
        ax.set_xlabel("Total VMs", color=MUTED)
        ax.grid(axis="y", color="#3a4556")
        ax.spines[:].set_visible(False)
    fig.legend(*ax.get_legend_handles_labels(), loc="lower center", ncols=4,
               frameon=False, labelcolor=TEXT, fontsize=10, columnspacing=1.2, borderaxespad=1.2)
    fig.savefig(ASSETS / "intel-density.png", dpi=180)


def scheduling():
    # Keep outliers visible even when the median falls in the fast cluster.
    fig = Figure(figsize=(10, 7.6), facecolor=BG)
    fig.text(.035, .93, "Time from resume request to first guest reply", color=TEXT,
             fontsize=19, weight="bold")
    fig.text(.035, .88, "Intel i7-7700   /   8 busy vCPUs   /   One dot per restore   /   Lower is faster",
             color=MUTED, fontsize=11.5)
    series = [("bloodboxer", RED, "Bloodboxer"), ("baseline", GRAY, "Previous build"),
              ("firecracker", BLUE, "Firecracker v1.19.0")]
    for x, (_, color, label) in zip([.035, .27, .54], series):
        fig.text(x, .82, "●  " + label, color=color, fontsize=12, weight="bold")
    panels = [
        ("load", .088, .48, .396, "80 ms hold before save and after load"),
        ("short", .56, .48, .396, "5 ms hold before save and after load"),
        ("normal", .088, .08, .245, "Normal priority"),
        ("background", .405, .08, .245, "Counters at nice +10"),
        ("settle", .725, .08, .245, "5 ms running before pause"),
    ]
    fig.text(.035, .38, "Repeat with updated guest   /   80 ms holds", color=MUTED, fontsize=11.5)
    runs = [load(f"scheduling/{case}-8") for case, *_ in panels]
    maximum = max(r["resume_to_ping_ms"] for run in runs for rows in run["samples"].values() for r in rows)
    top = 50 * (int(maximum / 50) + 1)
    for (_, left, base, width, title), run in zip(panels, runs):
        ax = fig.add_axes([left, base, width, .245], facecolor=BG)
        ax.set_title(title, loc="left", color=TEXT, fontsize=11, pad=10)
        for i, (name, color, _) in enumerate(series):
            times = [r["resume_to_ping_ms"] for r in run["samples"][name]]
            ax.scatter([j + 1 + .26 * (i - 1) for j in range(len(times))], times,
                       s=23, color=color, edgecolors=BG, linewidth=.55, zorder=3)
        ax.set(xlim=(.35, len(times) + .65), ylim=(-7, top), xticks=range(1, len(times) + 1))
        ax.set_yticks(range(0, top + 1, 50))
        if base < .1:
            ax.set_xlabel("Trial", color=MUTED)
        ax.set_ylabel("ms", color=MUTED)
        ax.tick_params(colors=MUTED, length=0, pad=6)
        ax.grid(axis="y", color="#3a4556")
        ax.spines[:].set_visible(False)
    fig.savefig(ASSETS / "intel-scheduling.png", dpi=180)


def highlights():
    snapshots = load("machine/snapshot")
    first = snapshots["first_save"]
    levels = {row["filled_mib"]: row for row in snapshots["levels"]}

    def times(row, key="create_ms"):
        return [row["median"][vmm][key] for vmm in ("Sparse", "Firecracker")]

    chart("snapshots", "Full snapshots and restore",
          f"Intel i7-7700   /   {len(levels[0]['samples'])} trials per case   /   256 MiB guest   /   RAM-backed storage",
          [("Repeat save · idle", times(levels[0])),
           ("Repeat save · 208 MiB", times(levels[208])),
           ("First save · huge pages", times(first["Transparent"])),
           ("First save · default", times(first["None"])),
           ("Restore to first ping", times(first["None"], "api_to_ping_ms"))],
          savings=True)

    vsock, serial = load("machine/spaced"), load("serial/serial-0")
    chart("round-trips", "Guest request latency",
          f"Intel i7-7700   /   {samples(vsock)} vsock requests per case, {vsock['idle_ms']} ms gap excluded"
          f"   /   {samples(serial)} back-to-back serial requests",
          [("Vsock · ping", medians(vsock, "ping", unit="µs")),
           ("Vsock · shell echo", medians(vsock, "worker_echo", unit="µs")),
           ("Serial · 256-byte reply", medians(serial, "shell_256", unit="µs"))],
          unit="µs", savings=True)


def clones(name, source, title, setup):
    report = load(source)
    rows = []
    for count, runs in report["samples"].items():
        values = [statistics.median(sample["first_command_ms"] for batch in runs[key] for sample in batch)
                  for key in ("bloodboxer", "firecracker")]
        rows.append((f"{count} clone" + ("" if count == "1" else "s"), values))
    chart(name, title, f"Intel i7-7700   /   {setup}   /   {report['rounds']} rounds per group size",
          rows, savings=True)


def reclamation():
    trials = load("reclaim/paired")["trials"]
    fig = Figure(figsize=(10, 4.7), facecolor=BG)
    fig.text(.035, .89, "Host memory after Linux frees 704 MiB", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .815, "Median process PSS   /   Intel i7-7700   /   2 vCPUs, 1 GiB guest   /   3 trials per setting",
             fontsize=11.5, color=MUTED)
    ax = fig.add_axes([.09, .16, .86, .51], facecolor=BG)
    for name, color, marker in [("Bloodboxer", RED, "o"), ("Firecracker", BLUE, "s")]:
        for enabled in (False, True):
            series = [[r["peak_pss_kib"], *r["after_free_pss_kib"]] for r in trials
                      if r["vmm"] == name and r["reporting"] == enabled]
            points = [statistics.median(column) / 1024 for column in zip(*series)]
            label = f"{name} " + ("on" if enabled else "off")
            ax.plot(points, color=color, marker=marker, markersize=7 if name == "Bloodboxer" else 4,
                    linestyle="-" if enabled else "--", linewidth=2, label=label)
    ax.set_xticks(range(len(points)))
    ax.set_yticks(range(0, 1000, 200))
    ax.set_ylim(0, 900)
    ax.set_ylabel("MiB", color=TEXT)
    ax.set_xlabel("Seconds after release (0 = before release)", color=TEXT, labelpad=8)
    ax.tick_params(colors=MUTED)
    ax.spines[:].set_visible(False)
    ax.grid(axis="y", color=GRAY, alpha=.25)
    ax.legend(loc="lower center", bbox_to_anchor=(.5, 1), ncols=4, frameon=False, labelcolor=TEXT)
    fig.savefig(ASSETS / "intel-reclaim.png", dpi=180)


def memory_pool():
    runs = [load(f"pool/{case}")["trials"] for case in ("paired", "combined")]
    modes = ["pool", "local", "firecracker"]
    labels = ["Bloodboxer pool", "Bloodboxer local", "Firecracker fixed"]
    fig = Figure(figsize=(10, 4.7), facecolor=BG)
    fig.text(.035, .89, "Four guests sharing one host", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .81, "Intel i7-7700   /   1 vCPU each   /   416 MiB per workload, then 64 MiB   /   Median of 3 runs",
             fontsize=11, color=MUTED)

    def totals(rows, measure):
        return [statistics.median(measure(r) for r in rows if r["mode"] == mode) for mode in modes]

    sizes = totals(runs[0], lambda r: sum(r["loaded"]["guest_mib"]))
    idle = [totals(rows, lambda r: r["idle"]["pss_kib"] / 1024) for rows in runs]
    left = fig.add_axes([.21, .19, .32, .44], facecolor=BG)
    right = fig.add_axes([.59, .19, .35, .44], facecolor=BG)
    for ax, title, maximum in [(left, "Guest capacity at load", 5200), (right, "Host PSS after 3 s idle", 2450)]:
        ax.set_ylim(2.5, -.5)
        ax.set_xlim(0, maximum)
        ax.set_axis_off()
        ax.set_title(title + " (MiB)", color=TEXT, fontsize=12, weight="bold", pad=18)
    for i, label in enumerate(labels):
        left.annotate(label, (0, i), (-8, 0), textcoords="offset points", ha="right", va="center", color=TEXT)
        for ax, y, value, color in [(left, i, sizes[i], GRAY),
                                    (right, i - .18, idle[0][i], RED), (right, i + .18, idle[1][i], BLUE)]:
            ax.barh(y, value, color=color, height=.42 if ax is left else .27)
            ax.annotate(f"{value:,.0f}", (value, y), (5, 0), textcoords="offset points", va="center", color=TEXT)
    fig.text(.035, .071, "■   Guest RAM", color=GRAY, weight="bold", fontsize=11)
    fig.text(.31, .071, "■   Free-page reporting off", color=RED, weight="bold", fontsize=11)
    fig.text(.67, .071, "■   Free-page reporting on", color=BLUE, weight="bold", fontsize=11)
    fig.savefig(ASSETS / "intel-pool.png", dpi=180)


def reservations():
    trials = load("reservation/paired")["trials"]
    sizes = [r["guests"] for r in trials if r["mode"] == "elastic"]
    fig = Figure(figsize=(10, 4.8), facecolor=BG)
    fig.text(.035, .89, "Host memory across live sandboxes", fontsize=19, weight="bold", color=TEXT)
    fig.text(.035, .81, "Intel i7-7700   /   1 vCPU each   /   Free-page reporting on   /   Total process PSS in GiB",
             fontsize=11, color=MUTED)
    for x, label, color in [(.035, "Elastic 512 MiB to 4 GiB", RED), (.47, "Firecracker v1.19.0 fixed 4 GiB", BLUE)]:
        fig.text(x, .703, "■  " + label, color=color, fontsize=11.5, weight="bold")
    limit = max(r[k]["pss_kib"] for k in ("loaded", "idle") for r in trials) / 1048576 * 1.28
    for pos, key, title in [(.12, "loaded", "Working set loaded"), (.595, "idle", "8 seconds after release")]:
        ax = fig.add_axes([pos, .08, .37, .455], facecolor=BG)
        ax.set_ylim(len(sizes) - .5, -.5)
        ax.set_xlim(0, limit)
        ax.set_axis_off()
        ax.set_title(title, fontsize=12, color=TEXT, pad=12, weight="bold")
        for i, size in enumerate(sizes):
            ax.annotate(f"{size} VMs", (0, i), (-8, 0), textcoords="offset points", ha="right", va="center", color=TEXT)
            for mode, color, y in [("elastic", RED, i - .18), ("fixed", BLUE, i + .18)]:
                row = next(r for r in trials if r["guests"] == size and r["mode"] == mode)
                value = row[key]["pss_kib"] / 1048576
                ax.barh(y, value, height=.28, color=color)
                ax.annotate(f"{value:.2f}", (value, y), (5, 0), textcoords="offset points", va="center", color=TEXT)
    fig.savefig(ASSETS / "intel-reservation.png", dpi=180)


def latency():
    runs = load("latency/batch")["samples"]
    rows = []
    for count in (1, 10, 50):
        numbers = [statistics.median(r["first_ms"] for g in runs
                                     if g["count"] == count and g["name"] == name for r in g["rows"])
                   for name in ("bloodboxer", "firecracker")]
        rows.append((f"First reply × {count}", numbers))
    saves = load("latency/persist")["median"]
    for title, case, mode, metric in [
            ("Base completion", "full", "sync", "completion_ms"),
            ("Base interruption", "full", "async", "interruption_ms"),
            ("Delta completion", "diff", "sync", "completion_ms"),
            ("Delta interruption", "diff", "async", "interruption_ms")]:
        rows.append((title, [saves[name][case][metric] for name in (mode, "firecracker-first-diff")]))
    chart("latency", "First commands and snapshots on Intel KVM",
          "Prepared jails   /   1 GiB snapshot, tracked first Diff on Firecracker   /   64 MiB changed", rows)


def main():
    ASSETS.mkdir(parents=True, exist_ok=True)
    clones("clones", "clones/paired", "Network restore to first command reply", "1 vCPU, 256 MiB per guest")
    clones("cow", "cow/reflink", "Ubuntu disk clone to first synced command reply",
           "RAM-backed XFS   /   Reflinks for both VMMs")
    latency()
    reservations()
    memory_pool()
    reclamation()
    highlights()
    dirty()
    persistence()
    prefetch()
    scheduling()
    density()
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
