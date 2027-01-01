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
        argv = [binary, "--id", "test-7", "--api-sock", sock]
        version = subprocess.check_output([binary, "--version"], text=True, timeout=5)
        check(version.startswith("Bloodboxer ") and "1.19.0" in version, "CLI version")
        for options in (["--id", "bad/id"], ["--id", "x" * 65], ["--id", "a", "--id", "b"]):
            result = subprocess.run([binary, "--api-sock", sock, *options], timeout=5)
            check(result.returncode == 2 and not sock.exists(), "accepted invalid instance ID")

        def call(path, data=None, expected=204, method=None):
            body = b"" if data is None else json.dumps(data).encode()
            method = method or ("GET" if data is None else "PUT")
            head = f"{method} {path} HTTP/1.1\r\ncontent-length: {len(body)}\r\n\r\n".encode()
            return exchange(sock, [head[:-2], head[-2:], body], expected)

        with subprocess.Popen(argv, cwd=tmp) as server:
            try:
                deadline = time.monotonic() + 5
                while not sock.exists():
                    check(server.poll() is None and time.monotonic() < deadline, "API failed to start")
                    time.sleep(0.005)
                check(sock.stat().st_mode & 0o077 == 0, "socket permissions")
                call("/snapshot/prepare", {}, 400)
                call("/snapshot/activate", {"meta-data": "no jail"}, 400)
                conflict = subprocess.run(argv, stderr=subprocess.PIPE, timeout=5)
                check(conflict.returncode == 1, "replaced an existing listener")
                # An abandoned request must not prevent a fresh connection.
                with socket.socket(socket.AF_UNIX) as abandoned:
                    abandoned.connect(str(sock))
                    abandoned.sendall(b"PUT /machine-config HTTP/1.1\r\n")
                check(call("/", expected=200)["state"] == "Not started", "lost client")
                info = call("/", expected=200)
                check(info["id"] == "test-7" and info["app_name"] == "Bloodboxer", "wrong identity")
                check(call("/version", expected=200) == {"firecracker_version": "1.19.0"}, "API target")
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
                before = call("/vm/config", expected=200)
                for patch in ({"mem_size_mib": 512, "vcpu_count": 9},
                              {"vcpu_count": 3, "huge_pages": "invalid"},
                              {"track_dirty_pages": 1}, {"unknown": 2}, {"smt": True}):
                    call("/machine-config", patch, 400, "PATCH")
                    check(call("/vm/config", expected=200) == before, "partial PATCH")
                metadata = {"unicode": "⚡", "nested": [False, {}, 123], "large": "a" * 32000}
                call("/mmds", metadata)
                check(call("/mmds", expected=200) == metadata, "metadata round trip")
                call("/mmds", {"extra": "b" * 25000}, 413, "PATCH")
                check(call("/mmds", expected=200) == metadata, "failed merge replaced data")
                call("/mmds", {"nested": {"remove": None, "keep": [1, False]}}, method="PATCH")
                check(call("/mmds", expected=200)["nested"] == {"keep": [1, False]}, "object replaces array")
                call("/boot-source", dict(kernel_image_path="bad\0name", boot_args=""), 400)
                call("/snapshot/disk", dict(drive_id="rootfs", path_on_host="copy"), 400)
                load = dict(snapshot_path="no-state", mem_backend={
                    "backend_type": "File", "backend_path": "no-ram"})
                for change in ({"mem_file_path": "also-ram"}, {"mem_backend": None},
                               {"clock_realtime": 1}, {"enable_diff_snapshots": "false"},
                               {"network_overrides": [{}]}, {"pmem_overrides": [{}]},
                               {"huge_pages": "invalid"}):
                    reply = call("/snapshot/load", {**load, **change}, 400)
                    check("launch" not in reply["fault_message"], "launched invalid restore")
                call("/snapshot/load", dict(load, huge_pages="None", track_dirty_pages=True), 400)
                check(call("/vm/config", expected=200) == before, "failed restore changed settings")
                check(call("/", expected=200)["state"] == "Not started", "failed launch left stale state")
                call("/machine-config", dict(vcpu_count=2, mem_size_mib=2048))
                policy = dict(enabled=True, min_size_mib=2048, max_size_mib=8192, target_utilization=70,
                              grow_threshold=85, shrink_threshold=40, shrink_delay_seconds=30)
                scale = "/memory-autoscaling"
                check(call(scale, expected=200) == {"policy": {"enabled": False}, "sample": None}, "default")
                call(scale, policy, 400)  # no pool yet
                call("/hotplug/memory", {"total_size_mib": 14336})
                before = call("/vm/config", expected=200)
                check(before["memory-hotplug"] == dict(total_size_mib=14336, slot_size_mib=128,
                                                       block_size_mib=2), "hotplug defaults")
                call(scale, policy)
                for change in (dict(enabled=1), dict(extra=True), dict(min_size_mib=2049),
                               dict(max_size_mib=16386), dict(min_size_mib=1024),
                               dict(shrink_threshold=70), dict(target_utilization=85),
                               dict(grow_threshold=101), dict(shrink_delay_seconds=0)):
                    call(scale, dict(policy, **change), 400)
                call("/hotplug/memory", {"total_size_mib": 512}, 400)
                check(call(scale, expected=200)["policy"] == policy, "invalid edits changed policy")
                check(call("/vm/config", expected=200)["memory-autoscaling"] == policy, "export")
                call(scale, dict(enabled=False))
                for invalid in (0, -128, 1, 129, 14464, True, 128.5, None, "128"):
                    call("/hotplug/memory", {"total_size_mib": invalid}, 400)
                for option in ({"block_size_mib": 4}, {"slot_size_mib": 64}, {"unknown": 1}):
                    call("/hotplug/memory", dict(total_size_mib=128, **option), 400)
                call("/machine-config", dict(mem_size_mib=4096), 400, "PATCH")
                call("/machine-config", dict(track_dirty_pages=True), method="PATCH")
                call("/machine-config", dict(track_dirty_pages=False), method="PATCH")
                check(call("/vm/config", expected=200) == before, "invalid config mutated hotplug or boot RAM")
                balloon = dict(amount_mib=0, free_page_reporting=True, deflate_on_oom=False)
                call("/balloon", balloon)
                call("/balloon", dict(balloon, amount_mib=1), 400)
                call("/balloon", dict(balloon, deflate_on_oom=True), 400)
                call("/memory-reclamation", expected=400)
                expected = dict(balloon, stats_polling_interval_s=0, free_page_hinting=False)
                check(call("/balloon", expected=200) == expected, "balloon changed on failure")
                check(call("/vm/config", expected=200)["balloon"] == expected, "lost balloon")
                call("/drives/rootfs", dict(drive_id="rootfs", is_read_only=False,
                                            is_root_device=True, path_on_host="disk"))
                mmds = dict(version="V2", network_interfaces=["eth0"])
                call("/mmds/config", mmds, 400)
                nic = dict(iface_id="eth0", host_dev_name="tap0")
                for mac in ["", "bad", "01:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"]:
                    call("/network-interfaces/eth0", dict(nic, guest_mac=mac), 400)
                call("/network-interfaces/eth0", nic)
                call("/network-interfaces/eth0", dict(nic, guest_mac="02:00:00:11:22:44"))
                for bad in [dict(version="V1"), dict(network_interfaces=["other"]),
                            dict(ipv4_address="192.0.2.1"), dict(network_interfaces=[])]:
                    call("/mmds/config", dict(mmds, **bad), 400)
                call("/mmds/config", mmds)
                call("/network-interfaces/eth1", dict(iface_id="eth1", host_dev_name="tap1"), 400)
                call("/vsock", dict(guest_cid=3, uds_path="sock"))
                call("/boot-source", dict(kernel_image_path="missing", boot_args="quiet"), 400)
                (Path(tmp) / "kernel").write_bytes(b"not an ELF")
                call("/boot-source", dict(kernel_image_path="kernel", boot_args="quiet"))
                config = call("/vm/config", expected=200)
                check(config["network-interfaces"][0]["iface_id"] == "eth0", "lost network")
                check(config["mmds-config"]["version"] == "V2", "lost MMDS")
                check(config["network-interfaces"][0]["guest_mac"] == "02:00:00:11:22:44", "lost MAC")
                check(config["vsock"]["uds_path"] == "sock", "lost vsock")
                check(config["drives"][0]["path_on_host"] == "disk", "lost disk")
                call("/drives/other", dict(drive_id="other", is_read_only=False,
                                           is_root_device=True, path_on_host="other"), 400)
                call("/vsock", dict(guest_cid=3, uds_path='a"b'))
                check(call("/vm/config", expected=200)["vsock"]["uds_path"] == 'a"b', "escaped path")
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
