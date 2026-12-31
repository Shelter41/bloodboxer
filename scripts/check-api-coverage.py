#!/usr/bin/env python3
"""Check the inventory of Firecracker operations. Behavioral tests run separately."""
import argparse
from collections import Counter
import hashlib
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
# Fingerprint sorted "VERB /path" lines from the pinned upstream specification.
OPERATIONS = "180dca3583fa203772035a08ccdc83cad2063370317f4769f0537183cc8675ff"
SCHEMA = "d077b0dfd6e2fdcb56f69e63c1e3c37574e7e2fe47a9772d3ce905ede4abcff4"


def reference(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SCHEMA:
        raise SystemExit("Expected Firecracker v1.19.0 src/firecracker/swagger/firecracker.yaml")
    # Only parse this exact revision's two levels of indentation.
    result = []
    for line in raw.decode().splitlines():
        if match := re.fullmatch(r"  (/\S*):", line):
            route = match[1]
        if match := re.fullmatch(r"    (get|put|patch|delete|post|head|trace|options):", line):
            result.append(f"{match[1].upper()} {route}")
    return sorted(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", type=Path, help="also compare against a local copy of the upstream YAML")
    args = parser.parse_args()
    doc = (ROOT / "docs/api-compatibility.md").read_text()
    rows = re.findall(r"^\| `([A-Z]+ /[^\s`]*)` \| (Supported|Partial|Missing) \| .+ \|$", doc, re.M)
    operations = sorted(op for op, _ in rows)
    if args.schema and reference(args.schema) != operations:
        raise SystemExit("Operation list differs from the upstream specification")
    if hashlib.sha256("\n".join(operations).encode()).hexdigest() != OPERATIONS:
        raise SystemExit("Check for missing, extra or duplicate Firecracker v1.19.0 operations")
    print(f"{len(rows)} operations inventoried", dict(Counter(status for _, status in rows)))


if __name__ == "__main__":
    main()
