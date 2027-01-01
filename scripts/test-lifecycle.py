#!/usr/bin/env python3
"""Exercise automatic suspend, hibernation, recovery and elastic admission on KVM."""
import argparse
import fcntl
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import select
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/test-snapshot.py"))
api, read, count, check, supervisor = (fixture[k] for k in ("api", "read", "count", "check", "supervisor"))
reclaim = runpy.run_path(str(ROOT / "scripts/benchmark-reclaim.py"))
get, processes = reclaim["get"], reclaim["processes"]
LIFE = "/lifecycle"
ACT, WAKE, SAVE = (LIFE + "/" + key for key in ("activity", "wake", "hibernate"))


def plan(root, automatic=True):
    return dict(enabled=True, directory=str(root), idle_after_seconds=1,
                suspend_after_seconds=2, hibernate_after_seconds=4, wake_on_request=automatic)


def command_boot(sock, proc, disk=None, cpus=1):
    boot = dict(kernel_image_path=str(ROOT / "vmlinux"))
    if disk:
        boot["boot_args"] = (ROOT / "tests/disk-cmdline").read_text().strip()
        api(sock, "/drives/rootfs", dict(drive_id="rootfs", path_on_host=str(disk),
                                         is_root_device=True, is_read_only=False))
    else:
        boot.update(initrd_path=str(ROOT / "commands.cpio"),
                    boot_args=(ROOT / "tests/command-cmdline").read_text().strip())
    api(sock, "/machine-config", dict(vcpu_count=cpus, mem_size_mib=256))
    api(sock, "/boot-source", boot)
    api(sock, "/actions", dict(action_type="InstanceStart"))
    read(proc, b"BB_READY\n")


def wait_phase(sock, phase):
    end = time.monotonic() + 8
    while True:
        status = get(sock, LIFE)
        if status["state"] == phase:
            return
        check(not status["last_error"] and time.monotonic() < end, (phase, status))
        time.sleep(.025)


def automatic(binary, root):
    sock = root / "api"
    with supervisor(binary, sock) as p:
        check(not get(sock, LIFE)["enabled"], "enabled by default")
        for extra in (dict(hibernate_after_seconds=2), dict(wake_on_request=1),
                      dict(idle_after_seconds=0), dict(directory="relative"), dict(unknown=0)):
            api(sock, LIFE, dict(plan(root), **extra), status=400)
        api(sock, LIFE, plan(root))
        command_boot(sock, p, cpus=2)
        count(p, 1)
        api(sock, "/vm", {"state": "Paused"}, "PATCH")
        api(sock, ACT, {}, status=400)
        api(sock, WAKE, {}, status=400)
        check(get(sock, LIFE)["state"] == "Paused", "manual pause was overridden")
        api(sock, "/vm", {"state": "Resumed"}, "PATCH")
        wait_phase(sock, "Idle")
        api(sock, ACT, {})
        check(get(sock, LIFE)["state"] == "Running", "activity did not clear idle")
        wait_phase(sock, "Suspended")
        count(p, 2)  # Non-consuming serial wake
        wait_phase(sock, "Running")
        wait_phase(sock, "Suspended")
        wait_phase(sock, "Hibernated")
        check(len(processes(p.pid)) == 1, "KVM child retained")
        api(sock, "/vm", {"state": "Resumed"}, "PATCH", 400)
        api(sock, "/memory-reclamation", method="GET", status=400)
        check(get(sock, LIFE)["state"] == "Hibernated", "query caused wake")
        count(p, 3)
        check(not (root / "memory").exists(), "old memory file still linked")
        api(sock, SAVE, {})
        api(sock, SAVE, {})
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: api(sock, ACT, {}), range(8)))
        check(len(processes(p.pid)) == 2 and get(sock, LIFE)["hibernations"] == 2, "duplicate wake")
        count(p, 4)
        api(sock, LIFE, plan(root, False))
        api(sock, SAVE, {})
        api(sock, ACT, {}, status=400)
        p.stdin.write(b"C")
        check(not select.select([p.stdout], [], [], .1)[0], "automatic wake was disabled")
        api(sock, WAKE, {})
        check(read(p, b"\n").startswith(b"5 "), "lost pending input")
        api(sock, LIFE, {"enabled": False})
        count(p, 6)
        client = [ROOT / "scripts/lifecycle.py", "--socket", sock]
        subprocess.run([*client, "enable", root / "cli"], check=True)
        subprocess.run([*client, "hibernate"], check=True)
        check(json.loads(subprocess.check_output([*client, "status"]))["state"] == "Hibernated",
              "CLI hibernation failed")
        subprocess.run([*client, "activity"], check=True)
        subprocess.run([*client, "disable"], check=True)
        count(p, 7)
    print("SMP idle, suspend, non-consuming serial wake, manual pause and concurrent wake passed")


def disk_test(binary, root):
    sock, disk = root / "disk.sock", root / "root.ext4"
    source = root / "files"
    source.mkdir()
    (source / "dev").mkdir()
    (source / "sbin").mkdir()
    subprocess.run(["install", "-m755", ROOT / "disk-agent", source / "sbin/init"], check=True)
    subprocess.run(["mkfs.ext4", "-q", "-F", "-d", source, disk, "64M"], check=True)
    with runpy.run_path(str(ROOT / "scripts/test-memory-pool.py"))["server"](binary, sock, "") as p:
        command_boot(sock, p, disk)
        api(sock, LIFE, plan(root))
        p.stdin.write(b"D")
        check(read(p, b"1") == b"1", "disk before sleep")
        count(p, 1)
        state = root / "state"
        state.write_bytes(b"existing")
        api(sock, SAVE, {}, status=400)
        check(state.read_bytes() == b"existing" and not (root / "memory").exists(), "overwrote state")
        count(p, 2)
        state.unlink()
        api(sock, SAVE, {})
        with disk.open("rb") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise RuntimeError("root disk left unlocked while hibernated")
        # Replacing a saved file must never silently cold-boot.
        memory = root / "memory"
        replacement = root / "other"
        replacement.write_bytes(b"unrelated")
        memory.rename(root / "hidden")
        replacement.rename(memory)
        api(sock, WAKE, {}, status=400)
        check(get(sock, LIFE)["state"] == "Hibernated", "bad restore lost state")
        check(memory.read_bytes() == b"unrelated", "removed a foreign file")
        # A rename changes ctime. Recover the preserved snapshot explicitly
        # through a new supervisor instead of bypassing identity checks.


def disk_cycle(binary, root):
    sock = root / "recovery.sock"
    disk = root / "root.ext4"
    saved = root / "recovery"
    saved.mkdir(mode=0o700)
    with supervisor(binary, sock) as p:
        api(sock, "/snapshot/load", dict(snapshot_path=str(root / "state"),
            mem_file_path=str(root / "hidden"), resume_vm=True,
            drive_overrides=[dict(drive_id="rootfs", path_on_host=str(disk))]))
        count(p, 3)
        api(sock, LIFE, plan(saved))
        for i in [2, 3]:
            api(sock, SAVE, {})
            api(sock, WAKE, {})
            count(p, i + 2)
            p.stdin.write(b"D")
            expected = str(i).encode()
            check(read(p, expected) == expected, "disk counter after wake")
    print("Full save collision, file substitution, recovery and writable disk cycles passed")


def elastic(binary, root):
    r = runpy.run_path(str(ROOT / "scripts/benchmark-reservation.py"))
    tools, route = r["tools"], r["ROUTE"]
    status, server, work, until = (tools[k] for k in ("status", "server", "work", "until"))
    pool = tools["budget"](root, 1152)
    sock = root / "elastic"
    with server(binary, sock, pool) as p:
        api(sock, route, dict(r["PROFILE"], shrink_delay_seconds=60))
        api(sock, "/boot-source", r["source"]())
        api(sock, "/actions", dict(action_type="InstanceStart"))
        r["auto"]["ready"](p)
        work(p, b"A", 416)
        until(lambda: r["capacity"](sock) == 768)
        api(sock, LIFE, dict(plan(root), suspend_after_seconds=12, hibernate_after_seconds=20))
        api(sock, SAVE, {})
        check(status(binary, pool)["charged_mib"] == 0, "sleep retained pool reservation")
        check(get(sock, route)["allocation"] is None, "stale allocation")
        other = root / "other.sock"
        with server(binary, other, pool) as q:
            command_boot(other, q)
            api(sock, ACT, {}, status=400)
            check(get(sock, LIFE)["state"] == "Hibernated", "failed admission lost image")
            count(q, 1)
        until(lambda: status(binary, pool)["charged_mib"] == 0)
        api(sock, ACT, {})
        check(get(sock, route)["allocation"]["charged_mib"] == 896, "lost elastic grant")
        work(p, b"V", 416)
        work(p, b"D", 64)
        until(lambda: r["capacity"](sock) == 512, 8)
        work(p, b"V", 64)
    print("Elastic release, denied admission, retry, data verification and idle shrink passed")


def boot_policy(binary, root):
    sock = root / "start.sock"
    config = root / "config.json"
    cfg = {"lifecycle": plan(root), "machine-config": dict(mem_size_mib=256, vcpu_count=1),
           "boot-source": dict(kernel_image_path=str(ROOT / "vmlinux"), initrd_path=str(ROOT / "commands.cpio"),
                               boot_args=(ROOT / "tests/command-cmdline").read_text().strip())}
    config.write_text(json.dumps(cfg))
    with fixture["guest"]([binary, "--api-sock", sock, "--config-file", config]) as p:
        read(p, b"BB_READY\n")
        check(get(sock, LIFE)["enabled"], "boot policy ignored")
        check(get(sock, "/vm/config")["lifecycle"] == cfg["lifecycle"], "missing lifecycle config")
        for i in range(1, 7):
            count(p, i)
            time.sleep(.5)
        check(get(sock, LIFE)["hibernations"] == 0, "active VM retired")
        # Poll status continuously. A timer-driven failed save must leave
        # the guest running, preserve the collision and avoid a retry loop.
        (root / "memory").write_bytes(b"owned")
        wait_phase(sock, "Suspended")
        end = time.monotonic() + 6
        while get(sock, LIFE)["enabled"]:
            check(time.monotonic() < end, "automatic failure not reported")
            time.sleep(.02)
        check(get(sock, LIFE)["last_error"] != 0, "missing failure")
        check((root / "memory").read_bytes() == b"owned", "removed colliding memory file")
        count(p, 7)
    print("Boot policy, serial activity and failed automatic save passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodboxer")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        boot_policy(binary, Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        automatic(binary, Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        disk_test(binary, Path(tmp))
        disk_cycle(binary, Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        elastic(binary, Path(tmp))


if __name__ == "__main__":
    main()
