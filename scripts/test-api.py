#!/usr/bin/env python3
"""Exercise native socket handling and validation on Linux without a KVM device."""
import argparse
import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time


def check(condition, context):
    if not condition:
        raise RuntimeError(context)


def exchange(address, parts, expected):
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(4)
        stream.connect(str(address))
        for part in parts:
            # A complete GET can be answered and closed before even a
            # zero-length send. Keep the split headers, skip empty bodies.
            if part:
                stream.sendall(part)
        response = http.client.HTTPResponse(stream)
        response.begin()
        body = response.read()
        check(response.status == expected, (response.status, body, parts[0][:100]))
        check(int(response.getheader("Content-Length")) == len(body), "wrong length")
        return json.loads(body) if body else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp) / "api"
        argv = [binary, "--api-sock", sock]

        def call(path, data=None, expected=204):
            body = b"" if data is None else json.dumps(data).encode()
            method = "GET" if data is None else "PUT"
            head = f"{method} {path} HTTP/1.1\r\ncontent-length: {len(body)}\r\n\r\n".encode()
            return exchange(sock, [head[:-2], head[-2:], body], expected)

        with subprocess.Popen(argv, cwd=tmp) as server:
            try:
                deadline = time.monotonic() + 5
                while not sock.exists():
                    check(server.poll() is None and time.monotonic() < deadline, "API failed to start")
                    time.sleep(0.005)
                check(sock.stat().st_mode & 0o077 == 0, "socket permissions")
                conflict = subprocess.run(argv, stderr=subprocess.PIPE, timeout=5)
                check(conflict.returncode == 1, "replaced an existing listener")
                # An abandoned request must not prevent a fresh connection.
                with socket.socket(socket.AF_UNIX) as abandoned:
                    abandoned.connect(str(sock))
                    abandoned.sendall(b"PUT /machine-config HTTP/1.1\r\n")
                check(call("/", expected=200)["state"] == "Not started", "lost client")
                for header in (b"Content-Length: 65537", b"Content-Length: -1",
                               b"Content-Length: 0\r\ncontent-length: 0",
                               b"Transfer-Encoding: chunked", b"Content-Length : 0"):
                    exchange(sock, [b"PUT /mmds HTTP/1.1\r\n" + header + b"\r\n\r\n"], 400)
                for body in (b'{}extra', b'{"vcpu_count":1,"vcpu_count":2,"mem_size_mib":256}',
                             b'{"vcpu_count":true,"mem_size_mib":256}', b'{"a":"\\xff"}'):
                    exchange(sock, [b"PUT /machine-config HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(body), body], 400)
                for cpus in range(1, 9):
                    call("/machine-config", dict(vcpu_count=cpus, mem_size_mib=512))
                    check(call("/machine-config", expected=200)["vcpu_count"] == cpus, "CPU round trip")
                for invalid in (0, 9, -1, 1.5, True, "2", None):
                    call("/machine-config", dict(vcpu_count=invalid, mem_size_mib=512), 400)
                check(call("/machine-config", expected=200)["vcpu_count"] == 8, "partial CPU update")
                for mib in (256, 1025, 3072, 3073, 16384):
                    call("/machine-config", dict(vcpu_count=1, mem_size_mib=mib, huge_pages="Transparent"))
                    check(call("/machine-config", expected=200)["mem_size_mib"] == mib, "RAM round trip")
                for mib in (0, 255, 16385, -1, 512.5, "512", None, True):
                    call("/machine-config", dict(vcpu_count=1, mem_size_mib=mib), 400)
                check(call("/machine-config", expected=200)["mem_size_mib"] == 16384, "partial RAM update")
                call("/machine-config", dict(vcpu_count=1, mem_size_mib=256, huge_pages="bad"), 400)
                check(call("/machine-config", expected=200)["huge_pages"] == "Transparent", "partial update")
                metadata = {"unicode": "⚡", "nested": [False, {}, 123], "large": "a" * 32000}
                call("/mmds", metadata)
                check(call("/mmds", expected=200) == metadata, "metadata round trip")
                call("/boot-source", dict(kernel_image_path="bad\0name", boot_args=""), 400)
                call("/snapshot/load", dict(snapshot_path="no-state", mem_backend={
                    "backend_type": "File", "backend_path": "no-ram"}), 400)
                check(call("/", expected=200)["state"] == "Not started", "failed launch left stale state")
                call("/drives/rootfs", dict(drive_id="rootfs", is_read_only=False,
                                            is_root_device=True, path_on_host="disk"))
                call("/network-interfaces/eth0", dict(iface_id="eth0", host_dev_name="tap0"))
                call("/network-interfaces/eth1", dict(iface_id="eth1", host_dev_name="tap1"), 400)
                call("/vsock", dict(guest_cid=3, uds_path="sock"))
                call("/boot-source", dict(kernel_image_path="missing", boot_args="quiet"))
                call("/actions", dict(action_type="InstanceStart"), 400)
                check(call("/", expected=200)["state"] == "Not started", "API did not recover")
                # A half-written body should not delay shutdown until timeout.
                stalled = socket.socket(socket.AF_UNIX)
                stalled.connect(str(sock))
                stalled.sendall(b"PUT /mmds HTTP/1.1\r\nContent-Length: 2\r\n\r\n{")
                time.sleep(.02)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    server.kill()
                    raise
        stalled.close()
        check(not sock.exists(), "listener not cleaned up")
        print("Native API framing, validation, recovery and shutdown passed")


if __name__ == "__main__":
    main()
