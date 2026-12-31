#!/usr/bin/env python3
"""Run the pre-boot contract against a VMM in a disposable working directory."""
import argparse
import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time

TESTS = Path(__file__).resolve().parents[1] / "tests"


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


def capture(binary):
    requests = json.loads((TESTS / "preboot.json").read_text())
    results = []
    with tempfile.TemporaryDirectory() as root:
        # Firecracker opens boot and disk paths at configuration time.
        for name in ("kernel", "init.cpio", "root.img"):
            (Path(root) / name).write_bytes(bytes(4096))
        path = str(Path(root) / "api.sock")
        with subprocess.Popen([binary, "--api-sock", path], cwd=root,
                              stdout=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + 5
                for method, route, payload in requests:
                    while True:
                        conn = UnixHTTP(path, timeout=3)
                        try:
                            conn.connect()
                            break
                        except (FileNotFoundError, ConnectionRefusedError):
                            conn.close()
                            if proc.poll() is not None or time.monotonic() > deadline:
                                raise
                            time.sleep(0.02)
                    try:
                        data = None if payload is None else json.dumps(payload)
                        conn.request(method, route, data, {"Content-Type": "application/json"})
                        response = conn.getresponse()
                        raw = response.read()
                        body = json.loads(raw) if raw else None
                        if route == "/" and isinstance(body, dict):
                            # Implementation name, build and instance ID differ by design.
                            if not all(isinstance(body.get(k), str) and body[k] for k in
                                       ("id", "state", "app_name", "vmm_version")):
                                raise RuntimeError("missing instance identity")
                            body = {"state": body["state"], "id": body["id"]}
                        results.append([method, route, response.status, body])
                    finally:
                        conn.close()
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="path to a trusted VMM executable")
    parser.add_argument("--print", action="store_true", help="print a candidate fixture for review")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    first = capture(binary)
    if capture(binary) != first:
        raise SystemExit("Two fresh instances returned different responses")
    if args.print:
        print(json.dumps(first, indent=2, sort_keys=True))
        return
    expected = json.loads((TESTS / "firecracker-1.19.0.json").read_text())
    if first != expected:
        raise SystemExit("Pre-boot response mismatch\n" + json.dumps(first, indent=2))
    print(f"Matched {len(first)} pre-boot responses on two fresh instances")


if __name__ == "__main__":
    main()
