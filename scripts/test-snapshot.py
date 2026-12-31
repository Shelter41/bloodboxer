#!/usr/bin/env python3
"""Test live serial snapshots and measure fresh-process lazy restores."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import select
import shutil
import socket
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def api(sock, path, data=None, method="PUT", status=204):
    conn = http.client.HTTPConnection("localhost")
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(20)
        stream.connect(str(sock))
        conn.sock = stream
        conn.request(method, path, None if data is None else json.dumps(data),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read()
        check(response.status == status, (path, response.status, body))
        return json.loads(body) if body else None


def read(p, suffix):
    data = bytearray()
    deadline = time.monotonic() + 5
    while not data.endswith(suffix):
        left = deadline - time.monotonic()
        check(left > 0 and select.select([p.stdout], [], [], left)[0], ("timeout", data[-100:]))
        part = os.read(p.stdout.fileno(), 4096)
        check(part and len(data) < 65536, ("console stopped", data[-100:]))
        data.extend(part)
    return data


def count(p, expected):
    p.stdin.write(b"C")
    counter, timestamp = map(int, read(p, b"\n").split())
    check(counter == expected, (counter, expected))
    return timestamp


@contextmanager
def guest(argv):
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as p:
        try:
            yield p
            p.stdin.write(b"Q")
            p.communicate(timeout=5)
            check(p.returncode == 0, "guest shutdown")
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()


@contextmanager
def supervisor(binary, sock, baseline=None, *, firecracker=False):
    command = [baseline, "--binary", binary] if baseline else [binary]
    if firecracker:
        command += ["--log-path", "/dev/null"]
        sock.unlink(missing_ok=True)
    with guest([*command, "--api-sock", sock]) as p:
        end = time.monotonic() + 5
        while not sock.exists():
            check(p.poll() is None and time.monotonic() < end, "no API")
            time.sleep(.0001)
        yield p


def elapsed(start):
    return round((time.monotonic_ns() - start) / 1e6, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    parser.add_argument("--kernel", type=Path, default=ROOT / "vmlinux")
    parser.add_argument("--runs", type=int, default=12)
    parser.add_argument("--prewarm", action="store_true", help="run /bin/true before taking the snapshot")
    parser.add_argument("--measure-api", action="store_true", help="also time fresh supervisor launch to ping")
    parser.add_argument("--settle-ms", type=int, default=0,
                        help="delay after socket creation before timing an already-running API")
    parser.add_argument("--baseline-api", type=Path,
                        help="alternate with an older supervisor supporting --binary on the same snapshot")
    parser.add_argument("--restore-with", type=Path, help="also verify this snapshot with a second Bloodboxer build")
    parser.add_argument("--disk", action="store_true", help="test a writable ext4 root and drive overrides")
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--vcpus", type=int, choices=range(1, 9), default=1)
    args = parser.parse_args()
    os.environ["BLOODBOXER_VCPUS"] = str(args.vcpus)
    if not 256 <= args.memory_mib <= 16384:
        parser.error("--memory-mib must be between 256 and 16384")
    if args.settle_ms < 0:
        parser.error("settle-ms must be nonnegative")
    if args.settle_ms:
        args.measure_api = True
    if args.runs < 1:
        parser.error("runs must be positive")
    binary = args.binary.resolve(strict=True)
    kernel = args.kernel.resolve(strict=True)
    init = ROOT / "commands.cpio"
    cmdline = (ROOT / "tests" / ("disk-cmdline" if args.disk else "command-cmdline")).read_text().strip()
    files = dict(bloodboxer=binary, vmlinux=kernel)

    supervisors = [("", None)]
    if args.baseline_api:
        args.measure_api = True
        files["baseline_api"] = args.baseline_api.resolve(strict=True)
        supervisors.append(("baseline_", files["baseline_api"]))

    def disk_write(p, value):
        if args.disk:
            p.stdin.write(b"D")
            check(read(p, value) == value, "guest disk counter mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        disk = Path(tmp) / "root.ext4"
        frozen = Path(tmp) / "frozen.ext4"
        clone = Path(tmp) / "clone.ext4"
        boot = dict(kernel_image_path=str(kernel), boot_args=cmdline)
        overrides = []
        extra = []
        if args.disk:
            root = Path(tmp) / "ubuntu"
            root.mkdir()
            files.update(ubuntu=ROOT / "ubuntu.tar.gz", agent=ROOT / "disk-agent")
            subprocess.run(["tar", "--no-same-owner", "-xzf", files["ubuntu"]], cwd=root, check=True)
            subprocess.run(["install", "-m755", files["agent"], root / "usr/sbin/init"], check=True)
            subprocess.run(["mkfs.ext4", "-q", "-F", "-d", root, disk, "256M"],
                           stdout=subprocess.DEVNULL, check=True)
            overrides.append(dict(drive_id="rootfs", path_on_host=str(clone)))
            extra.append(clone)
        else:
            files.update(initramfs=init)
            boot.update(initrd_path=str(init))
        sock = Path(tmp) / "api"
        state = Path(tmp) / "state"
        memory = Path(tmp) / "memory"
        config = {"machine-config": {"vcpu_count": args.vcpus, "mem_size_mib": args.memory_mib}, "boot-source": boot}
        if args.disk:
            config["drives"] = [dict(drive_id="rootfs", path_on_host=str(disk),
                                     is_root_device=True, is_read_only=False)]
            shutil.copyfile(disk, clone)
        config_file = Path(tmp) / "boot.json"
        config_file.write_text(json.dumps(config))
        with guest([binary, "--api-sock", sock, "--config-file", config_file]) as p:
            read(p, b"BB_READY\n")
            check(api(sock, "/", method="GET", status=200)["state"] == "Running", "config boot")
            active = api(sock, "/machine-config", method="GET", status=200)
            check((active["mem_size_mib"], active["vcpu_count"]) == (args.memory_mib, args.vcpus),
                  "wrong active machine size")
            api(sock, "/actions", dict(action_type="InstanceStart"), status=400)
        if args.disk:
            shutil.copyfile(clone, disk)
        # Stop a paused supervisor and check that the child and socket are gone.
        with subprocess.Popen([binary, "--api-sock", sock, "--config-file", config_file],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as proc:
            try:
                read(proc, b"BB_READY\n")
                api(sock, "/vm", {"state": "Paused"}, "PATCH")
                proc.terminate()
                check(proc.wait(timeout=3) == 0, "supervisor termination")
                # The child inherits the pipe. A surviving paused VMM would keep
                # its writer open, even after the supervisor exited.
                check(not sock.exists(), "leaked API socket")
                check(select.select([proc.stdout], [], [], 1)[0] and proc.stdout.read(1) == b"", "leaked VM")
            finally:
                if proc.poll() is None:
                    proc.kill()
        if args.disk:
            shutil.copyfile(clone, disk)
        save = dict(snapshot_type="Full", snapshot_path=str(state), mem_file_path=str(memory))
        with supervisor(binary, sock) as p:
            api(sock, "/machine-config", dict(vcpu_count=9, mem_size_mib=256), status=400)
            api(sock, "/machine-config", dict(vcpu_count=args.vcpus, mem_size_mib=args.memory_mib))
            api(sock, "/boot-source", boot)
            if args.disk:
                api(sock, "/drives/rootfs", dict(drive_id="rootfs", path_on_host=str(disk),
                                                 is_root_device=True, is_read_only=False))
            api(sock, "/actions", dict(action_type="InstanceStart"))
            read(p, b"BB_READY\n")
            if args.prewarm:
                p.stdin.write(b"A")
                check(read(p, b"+") == b"+", "prewarm failed")
            disk_write(p, b"1")
            count(p, 1)
            before = count(p, 2)
            api(sock, "/snapshot/create", save, status=400)
            start = time.monotonic_ns()
            api(sock, "/vm", {"state": "Paused"}, "PATCH")
            pause = elapsed(start)
            api(sock, "/vm", {"state": "Paused"}, "PATCH", status=400)
            # A paused VM must leave new input in the host pipe. The original
            # guest should receive it on resume. A clone must not replay it.
            p.stdin.write(b"P" * 65)
            check(not select.select([p.stdout], [], [], .01)[0], "serial reply while paused")
            start = time.monotonic_ns()
            api(sock, "/snapshot/create", save)
            snapshot = elapsed(start)
            check(memory.stat().st_size == (args.memory_mib << 20) + 4096, "packed RAM size")
            # A collision publishing the machine file must remove only the
            # newly created RAM file. The original pair must still restore.
            unused = Path(tmp) / "unused"
            retry = dict(save, mem_file_path=str(unused))
            api(sock, "/snapshot/create", dict(retry, memory_mode="invalid"), status=400)
            api(sock, "/snapshot/create", retry, status=400)
            check(not unused.exists(), "failed save left a RAM file")
            if args.disk:
                shutil.copyfile(disk, frozen)
                shutil.copyfile(frozen, clone)
            api(sock, "/snapshot/create", save, status=400)
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            check(read(p, b"+" * 65) == b"+" * 65, "serial input lost across snapshot")
            check(count(p, 3) >= before, "clock regressed")
            disk_write(p, b"2")
            disk_write(p, b"3")
        if args.restore_with:
            files["restore_with"] = args.restore_with.resolve(strict=True)
            with guest([files["restore_with"], "restore", state, memory, *extra]) as p:
                check(count(p, 3) >= before, "cross-build restore failed")
                disk_write(p, b"2")
            if args.disk:
                shutil.copyfile(frozen, clone)
        with supervisor(binary, sock) as p:
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=True,
                mem_backend=dict(backend_type="File", backend_path=str(Path(tmp) / "missing"))), status=400)
            api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=False, drive_overrides=overrides,
                mem_backend=dict(backend_type="File", backend_path=str(memory))))
            check(api(sock, "/", method="GET", status=200)["state"] == "Paused", "unexpected state")
            active = api(sock, "/machine-config", method="GET", status=200)
            check((active["mem_size_mib"], active["vcpu_count"]) == (args.memory_mib, args.vcpus),
                  "wrong active machine size")
            api(sock, "/vm", {"state": "Resumed"}, "PATCH")
            check(count(p, 3) >= before, "clock regressed on restore")
            count(p, 4)
            disk_write(p, b"2")
        if args.disk:
            with clone.open("wb") as f:
                f.truncate(4096)
            rc = subprocess.run([binary, "restore", state, memory, clone], timeout=3,
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
            check(rc.returncode == 1, "accepted wrong disk size")
            shutil.copyfile(frozen, clone)
        bad = Path(tmp) / "bad"
        bad.write_bytes(state.read_bytes()[:32])
        for kind in ("truncated", "wrong-cpu-count", "wrong-generation", "wrong-size", "unaligned-size", "oversize"):
            if kind == "wrong-cpu-count":
                data = bytearray(state.read_bytes())
                data[12] ^= 1
                bad.write_bytes(data)
            if kind.endswith("size"):
                data = bytearray(state.read_bytes())
                sizes = {"wrong-size": (512 if args.memory_mib != 512 else 256) << 20,
                         "unaligned-size": (args.memory_mib << 20) - 4096, "oversize": 16385 << 20}
                data[16:24] = sizes[kind].to_bytes(8, "little")
                bad.write_bytes(data)
            if kind == "wrong-generation":
                data = bytearray(state.read_bytes())
                data[24] ^= 1
                bad.write_bytes(data)
            rc = subprocess.run([binary, "restore", bad, memory, *extra], timeout=3,
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
            check(rc.returncode == 1, f"accepted {kind}")
        if os.getenv("BLOODBOXER_CPU") == "intel-no-pmu":
            rc = subprocess.run([binary, "restore", state, memory, *extra], timeout=3,
                                env={**os.environ, "BLOODBOXER_CPU": "host"},
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
            check(rc.returncode == 1, "accepted mismatched CPU profile")
        samples = []
        for i in range(args.runs + 1):
            if args.disk:
                shutil.copyfile(frozen, clone)
            start = time.monotonic_ns()
            with guest([binary, "restore", state, memory, *extra]) as p:
                p.stdin.write(b"P")
                check(read(p, b"+") == b"+", "missing ping")
                launch = elapsed(start)
                rss = Path(f"/proc/{p.pid}/smaps_rollup").read_text()
                pss = next(int(line.split()[1]) for line in rss.splitlines() if line.startswith("Pss:"))
                check(count(p, 3) >= before, "clone leaked state or clock regressed")
                start = time.monotonic_ns()
                p.stdin.write(b"A")
                check(read(p, b"+") == b"+", "true failed")
                command = elapsed(start)
                disk_write(p, b"2")
                if i:
                    samples.append(dict(launch_to_ping_ms=launch, pss_kib=pss, first_true_ms=command))
            # Separate fresh clone. No inspection, ping or counter before exec.
            if args.disk:
                shutil.copyfile(frozen, clone)
            start = time.monotonic_ns()
            with guest([binary, "restore", state, memory, *extra]) as p:
                p.stdin.write(b"A")
                check(read(p, b"+") == b"+", "direct true failed")
                direct = elapsed(start)
                if i:
                    samples[-1]["launch_to_true_ms"] = direct
            if args.measure_api:
                # Reverse the order each round and restore from identical bytes.
                for prefix, baseline in supervisors:
                    if args.disk:
                        shutil.copyfile(frozen, clone)
                    start = time.monotonic_ns()
                    with supervisor(binary, sock, baseline) as p:
                        opened = time.monotonic_ns()
                        if args.settle_ms:
                            time.sleep(args.settle_ms / 1000)
                        ready = time.monotonic_ns()
                        api(sock, "/snapshot/load", dict(snapshot_path=str(state), resume_vm=True,
                            drive_overrides=overrides, mem_backend=dict(backend_type="File", backend_path=str(memory))))
                        loaded = elapsed(ready)
                        p.stdin.write(b"P")
                        check(read(p, b"+") == b"+", "supervised ping failed")
                        reply = time.monotonic_ns()
                        if i:
                            samples[-1].update({
                                prefix + "api_launch_to_ping_ms": round((reply - start) / 1e6, 3),
                                prefix + "load_resume_api_ms": loaded,
                                prefix + "api_socket_ready_ms": round((opened - start) / 1e6, 3),
                                prefix + "api_request_to_ping_ms": round((reply - ready) / 1e6, 3),
                            })
                supervisors.reverse()
        print(json.dumps(dict(supervisor="native", settle_ms=args.settle_ms, prewarm=args.prewarm, host_kernel=platform.release(), cmdline=cmdline,
            cpu_profile=os.getenv("BLOODBOXER_CPU", "host"),
            sha256={k: hashlib.sha256(p.read_bytes()).hexdigest()
                    for k, p in files.items()},
            vcpus=args.vcpus, memory_mib=args.memory_mib, disk=args.disk, state_bytes=state.stat().st_size, memory_bytes=memory.stat().st_size,
            pause_ms=pause, snapshot_ms=snapshot, samples=samples,
            median={k: statistics.median(row[k] for row in samples) for k in samples[0]}), indent=2))


if __name__ == "__main__":
    main()
