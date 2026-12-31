#!/usr/bin/env python3
"""Read or change total guest RAM over the local VMM socket. Boot RAM is the floor."""
import argparse
import http.client
import json
import math
import socket
import sys
import time

POOL = "/hotplug/memory"


def request(sock, path, body=None, timeout=5):
    conn = http.client.HTTPConnection("localhost")
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(timeout)
        stream.connect(str(sock))
        conn.sock = stream
        method = "GET" if body is None else "PATCH"
        conn.request(method, path, None if body is None else json.dumps(body),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        if response.status != (200 if body is None else 204):
            raise ValueError(f"{method} {path}: HTTP {response.status} {data.decode(errors='replace')}")
        return json.loads(data) if data else None


def resize(sock, total=None, wait=0):
    boot = request(sock, "/machine-config")["mem_size_mib"]
    pool = request(sock, POOL)
    ceiling = boot + pool["total_size_mib"]
    step = pool["block_size_mib"]
    if total is None:
        total = boot + pool["requested_size_mib"]
    if not boot <= total <= ceiling or (total - boot) % step:
        raise ValueError(f"Choose {boot} to {ceiling} MiB in steps of {step} MiB from boot RAM")
    if total != boot + pool["requested_size_mib"]:
        request(sock, POOL, {"requested_size_mib": total - boot})
        pool = request(sock, POOL)
    deadline = time.monotonic() + wait
    while True:
        actual = boot + pool["plugged_size_mib"]
        target = boot + pool["requested_size_mib"]
        status = "settled" if actual == target else "shrinking" if actual > target else "growing"
        result = dict(boot_mib=boot, ceiling_mib=ceiling, requested_mib=target,
                      plugged_total_mib=actual, status=status)
        # Another controller owns the new target. Never overwrite it during polling.
        if target != total:
            return dict(result, superseded_mib=total), 4
        if actual == target or not wait:
            return result, 0
        left = deadline - time.monotonic()
        if left <= 0:
            return dict(result, timed_out=True), 3
        time.sleep(min(.005, left))
        pool = request(sock, POOL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-sock", required=True, help="Unix socket of a started VM with a memory pool")
    parser.add_argument("--total-mib", type=int, help="boot RAM plus desired plugged RAM, omit for status")
    parser.add_argument("--wait", type=float, default=0, metavar="SECONDS",
                        help="poll for device convergence, timeout leaves the target active (exit 3)")
    args = parser.parse_args()
    if not math.isfinite(args.wait) or args.wait < 0:
        parser.error("--wait must be finite and nonnegative")
    try:
        result, code = resize(args.api_sock, args.total_mib, args.wait)
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError) as error:
        print(f"Memory request failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
