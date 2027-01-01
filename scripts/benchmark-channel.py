#!/usr/bin/env python3
"""Measure warm /bin/true replies over persistent vsock with synchronized arrivals."""
import argparse
import asyncio
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import platform
import runpy
import sys
import time

from command_channel import CommandChannel

ROOT = Path(__file__).resolve().parents[1]
density = runpy.run_path(str(ROOT / "scripts/benchmark-density.py"))


async def wave(peers, depth):
    async def command(peer):
        if isinstance(peer, CommandChannel):
            reply = await peer.call(b"T")
            if len(reply) != 8:
                raise RuntimeError("missing framed completion")
            inner = int.from_bytes(reply, "big")
        else:
            reader, writer = peer
            writer.write(b"T")
            line = await reader.readexactly(10)
            if line[:1] != b"@" or line[-1:] != b"\n":
                raise RuntimeError("missing legacy completion")
            inner = int(line[1:-1], 16)
        # Shared release time includes host dispatch and response processing.
        return time.monotonic_ns() - start, inner

    start = time.monotonic_ns()
    return await asyncio.wait_for(asyncio.gather(
        *(command(p) for _ in range(depth) for p in peers)), timeout=10)


async def measure(guests, count):
    peers = []
    channels = []
    rows = []
    try:
        for stream, _, _ in guests:
            peers.append(await asyncio.open_unix_connection(sock=stream.dup()))
        for mode, depth in (("legacy", 1), ("framed", 1), ("framed", 4)):
            if mode == "framed" and not channels:
                channels = [CommandChannel(*pair) for pair in peers]
            active = channels or peers
            for n in (1, len(guests)):
                if n == 1 and depth > 1:
                    continue
                await wave(active[:n], depth)
                samples = []
                for i in range(count):
                    # Rotate dispatch order so a single VM never leads every batch.
                    offset = i % len(active)
                    samples.append(await wave((active[offset:] + active[:offset])[:n], depth))
                    await asyncio.sleep(.005)
                rows.append(dict(mode=mode, parallel=n, depth=depth, waves_ns=samples))
        return rows
    finally:
        for channel in channels:
            await channel.close()
        for _, writer in peers:
            writer.close()


def run(binary, mode, args):
    with ExitStack() as stack:
        guests = [stack.enter_context(density["guest"](binary, mode, args.parent, 1, 1, 1))
                  for _ in range(args.vms)]
        time.sleep(1)
        usage = lambda: [density["counters"](group)["usage_usec"] for _, group, _ in guests]
        before = usage()
        start = time.monotonic()
        time.sleep(3)
        after = usage()
        seconds = time.monotonic() - start
        idle = [(b-a) / (10000 * seconds) for a, b in zip(before, after)]
        return dict(idle_cpu_percent=idle, cases=asyncio.run(measure(guests, args.count)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "baseline", "firecracker", "parent"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--vms", type=int, default=50)
    args = parser.parse_args()
    if args.runs < 1 or args.count < 1 or args.vms < 2:
        parser.error("require positive runs and count and at least two VMs")
    order = ["baseline", "binary", "firecracker"]
    files = {k: getattr(args, k).resolve() for k in order}
    files.update(kernel=ROOT / "vmlinux", guest=ROOT / "commands.cpio")
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in files.items()}
    data = dict(kernel=platform.release(), hashes=hashes, vms=args.vms, rows=[])
    for trial in range(args.runs):
        for name in order:
            row = run(files[name], "firecracker" if name == "firecracker" else "fixed", args)
            row.update(run=trial, vmm=name)
            data["rows"].append(row)
            print(trial, name, args.vms, "verified", file=sys.stderr, flush=True)
        order = order[1:] + order[:1]
    print(json.dumps(data))


if __name__ == "__main__":
    main()
