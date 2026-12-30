#!/usr/bin/env python3
"""Optional, single-VM Firecracker HTTP subset over a private Unix socket."""
import argparse
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import signal
import socket
from socketserver import UnixStreamServer
import struct
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PREBOOT = "The requested operation is not supported before starting the microVM."


def require(test, message="Unsupported or invalid configuration"):
    if not test:
        raise ValueError(message)


def path(value):
    require(isinstance(value, str) and value and "\0" not in value, "Invalid path")
    return value


class VM:
    def __init__(self, binary):
        self.binary = binary
        self.proc = self.channel = None
        self.state = "Not started"
        self.machine = dict(vcpu_count=1, mem_size_mib=128, smt=False, huge_pages="None",
                            track_dirty_pages=False, pcie_hotplug_ports=0)
        self.boot = self.disk = self.tap = self.vsock = None
        self.metadata = {}

    def close(self):
        if self.channel:
            self.channel.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def ack(self):
        try:
            data = self.channel.recv(4)
            if len(data) != 4:
                raise ConnectionError("VMM closed the control channel")
        except OSError:
            self.close()
            raise
        status, = struct.unpack("<i", data)
        if status:
            raise ValueError(os.strerror(-status))

    def launch(self, args, paused=False):
        require(self.proc is None)
        self.machine["mem_size_mib"] = 256
        env = os.environ.copy()
        for name in ("BLOODBOXER_TAP", "BLOODBOXER_PAUSED"):
            env.pop(name, None)
        if paused:
            env["BLOODBOXER_PAUSED"] = "1"
        if self.tap:
            env["BLOODBOXER_TAP"] = self.tap
        env["BLOODBOXER_THP"] = "1" if self.machine["huge_pages"] == "Transparent" else "0"
        self.channel, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.channel.settimeout(20)
        with child:
            env["BLOODBOXER_CONTROL_FD"] = str(child.fileno())
            self.proc = subprocess.Popen([self.binary, *args], pass_fds=(child.fileno(),), env=env)
        self.ack()
        self.state = "Paused" if paused else "Running"

    def start(self):
        require(self.boot, "Configure a boot source first")
        kernel = self.boot["kernel_image_path"]
        cmd = self.boot["boot_args"]
        if self.disk:
            require("initrd_path" not in self.boot)
            args = ["linux-block" if self.vsock else "linux-block-stdio", kernel, self.disk, cmd]
        else:
            require("initrd_path" in self.boot)
            args = ["linux-vsock" if self.vsock else "linux-stdio", kernel, self.boot["initrd_path"], cmd]
        if self.vsock:
            args.append(self.vsock)
        self.launch(args)

    def request(self, method, route, data):
        pre = self.state == "Not started"
        if method == "GET":
            if route == "/":
                return {"state": self.state, "app_name": "Bloodboxer"}
            if route == "/machine-config":
                return self.machine
            if route == "/mmds":
                return self.metadata
            if route == "/hotplug/memory" and pre:
                raise ValueError(PREBOOT)
            raise ValueError("Unsupported endpoint")
        require(isinstance(data, dict))
        if method == "PATCH" and route == "/vm":
            require(not pre, PREBOOT)
            require(set(data) == {"state"})
            if data["state"] == "Paused" and self.state == "Running":
                self.proc.send_signal(signal.SIGUSR2)
                self.ack()
                self.state = "Paused"
            elif data["state"] == "Resumed" and self.state == "Paused":
                self.channel.sendall(b"R")
                self.ack()
                self.state = "Running"
            else:
                raise ValueError("Invalid state transition")
            return
        if method == "PUT" and route == "/snapshot/create":
            require(self.state == "Paused", "Pause the VM before taking a snapshot")
            require(set(data) <= {"snapshot_type", "snapshot_path", "mem_file_path"}
                    and data.get("snapshot_type", "Full") == "Full")
            state = os.fsencode(path(data["snapshot_path"]))
            ram = os.fsencode(path(data["mem_file_path"]))
            require(max(len(state), len(ram)) < 4096)
            self.channel.sendall(b"S" + state + b"\0" + ram + b"\0")
            self.ack()
            return
        if method == "PUT" and route == "/mmds":
            # Host-side store only. No guest HTTP metadata service yet.
            self.metadata = data
            return
        require(method == "PUT" and pre, "Unsupported endpoint or state")
        if route == "/machine-config":
            require(set(data) <= set(self.machine) and data.get("mem_size_mib") == 256
                    and data.get("vcpu_count") == 1 and not data.get("smt")
                    and not data.get("track_dirty_pages") and not data.get("pcie_hotplug_ports")
                    and data.get("huge_pages", "None") in ("None", "Transparent"))
            self.machine.update(data)
        elif route == "/boot-source":
            require(set(data) <= {"kernel_image_path", "initrd_path", "boot_args"})
            path(data["kernel_image_path"])
            if "initrd_path" in data:
                path(data["initrd_path"])
            require(isinstance(data["boot_args"], str))
            self.boot = data
        elif route == "/drives/rootfs":
            require(set(data) <= {"drive_id", "is_root_device", "is_read_only", "path_on_host", "cache_type"}
                    and data["drive_id"] == "rootfs" and data["is_root_device"] is True
                    and data["is_read_only"] is False and data.get("cache_type") in (None, "Writeback"))
            self.disk = path(data["path_on_host"])
        elif route.startswith("/network-interfaces/"):
            require(set(data) == {"iface_id", "host_dev_name"}
                    and route == "/network-interfaces/" + path(data["iface_id"]) and self.tap is None)
            self.tap = path(data["host_dev_name"])
        elif route == "/vsock":
            require(set(data) == {"guest_cid", "uds_path"} and data["guest_cid"] == 3)
            self.vsock = path(data["uds_path"])
        elif route == "/snapshot/load":
            require(not (self.disk or self.boot or self.vsock or self.tap))
            require(set(data) <= {"snapshot_path", "mem_backend", "resume_vm", "drive_overrides"}
                    and isinstance(data.get("resume_vm", False), bool))
            backend = data["mem_backend"]
            require(isinstance(backend, dict) and set(backend) == {"backend_type", "backend_path"}
                    and backend["backend_type"] == "File")
            args = ["restore", path(data["snapshot_path"]), path(backend["backend_path"])]
            drives = data.get("drive_overrides", [])
            require(isinstance(drives, list) and len(drives) <= 1)
            for drive in drives:
                require(isinstance(drive, dict) and set(drive) == {"drive_id", "path_on_host"}
                        and drive["drive_id"] == "rootfs")
                self.disk = path(drive["path_on_host"])
                args.append(self.disk)
            self.launch(args, paused=not data.get("resume_vm"))
        elif route == "/actions":
            require(data == {"action_type": "InstanceStart"}, PREBOOT)
            self.start()
        else:
            raise ValueError("Unsupported endpoint")

    def config(self, cfg):
        require(isinstance(cfg, dict) and set(cfg) <= {
            "machine-config", "boot-source", "vsock", "drives", "network-interfaces"})
        for key in ("machine-config", "boot-source", "vsock"):
            if key in cfg:
                self.request("PUT", "/" + key, cfg[key])
        for key, ident in (("drives", "drive_id"), ("network-interfaces", "iface_id")):
            entries = cfg.get(key, [])
            require(isinstance(entries, list) and len(entries) <= 1)
            for item in entries:
                self.request("PUT", "/" + key + "/" + path(item[ident]), item)
        self.start()


class Request(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def dispatch(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            require(0 <= length <= 65536 and "Transfer-Encoding" not in self.headers)
            body = json.loads(self.rfile.read(length)) if length else None
            result = self.server.vm.request(self.command, self.path, body)
            status = 200 if result is not None else 204
        except (KeyError, ValueError, TypeError, OSError, RecursionError) as exc:
            result, status = {"fault_message": str(exc)}, 400
        payload = json.dumps(result).encode() if result is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    do_GET = do_PUT = do_PATCH = dispatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-sock", required=True)
    parser.add_argument("--config-file", type=Path)
    parser.add_argument("--binary", type=Path, default=ROOT / "build/bloodboxer" if (ROOT / "build/bloodboxer").exists() else ROOT / "bloodboxer")
    args = parser.parse_args()
    os.umask(0o077)
    vm = VM(args.binary.resolve(strict=True))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with UnixStreamServer(args.api_sock, Request) as server:
        try:
            server.vm = vm
            server.timeout = 0.05
            if args.config_file:
                vm.config(json.loads(args.config_file.read_text()))
            while vm.proc is None or vm.proc.poll() is None:
                server.handle_request()
            return vm.proc.returncode
        finally:
            vm.close()
            Path(args.api_sock).unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
