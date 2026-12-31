#!/usr/bin/env python3
"""Pick the native benchmark CPU profile without changing the VMM default."""
import argparse
from pathlib import Path


def vendor():
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "vendor_id":
            return value.strip()
    raise RuntimeError("no x86 CPU vendor in /proc/cpuinfo")


def benchmark_profile():
    name = vendor()
    if name == "GenuineIntel":
        return "intel-no-pmu"
    if name == "AuthenticAMD":
        return "host"
    raise RuntimeError(f"unsupported benchmark CPU vendor: {name}")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(benchmark_profile())
