#!/usr/bin/env python3
"""Measure a cold jailed launch to the same guest UDP marker on three VMMs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import runpy
import shutil
import subprocess as sp
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
test = runpy.run_path(str(ROOT / 'scripts/test-security.py'))
api, check, peer, status = (test[k] for k in ('api', 'check', 'peer', 'status'))
MAC, GUEST, HOST, PORT = (test[k] for k in ('MAC', 'GUEST', 'HOST', 'PORT'))


def layers(pid):
    return [int(status(t)['Seccomp_filters']) for t in (Path('/proc') / str(pid) / 'task').iterdir()]


def sample(binary, root, account, launch, name):
    sock = root / 'api.sock'
    unit = f'bloodboxer-{account.pw_uid}.service'
    check(sp.run(['systemctl', 'is-active', '--quiet', unit]).returncode != 0, 'unit in use')
    cmd = (ROOT / 'tests/command-cmdline').read_text().strip() + f' -- {GUEST} {HOST} {PORT}'
    start = time.monotonic_ns()
    proc = sp.Popen([launch, binary, account.pw_name, root, '600', '200', '64', '0', MAC, GUEST, HOST])
    pid = None
    try:
        while True:
            try:
                api(sock, '/', None, 'GET', 200)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                check(proc.poll() is None and time.monotonic_ns() - start < 8e9, 'launcher failed')
                time.sleep(.0005)
        ready = time.monotonic_ns()
        pid = int(test['output']('systemctl', 'show', '-p', 'MainPID', '--value', unit))
        check(pid > 1, pid)
        with peer(pid) as udp:
            api(sock, '/machine-config', dict(vcpu_count=2, mem_size_mib=256))
            api(sock, '/boot-source', dict(kernel_image_path='/vm/vmlinux', initrd_path='/vm/clone.cpio', boot_args=cmd))
            api(sock, '/network-interfaces/eth0', dict(iface_id='eth0', host_dev_name='tap0', guest_mac=MAC))
            api(sock, '/mmds/config', dict(version='V2', network_interfaces=['eth0']))
            api(sock, '/mmds', {'meta-data': {'id': 'seed'}})
            boot = time.monotonic_ns()
            api(sock, '/actions', dict(action_type='InstanceStart'))
            payload, address = udp.recvfrom(64)
            end = time.monotonic_ns()
            check(payload == b'seed' and address[0] == GUEST, 'wrong guest')
            threads = layers(pid)
            if name != 'firecracker':
                threads += layers(test['output']('ps', '--ppid', str(pid), '-o', 'pid='))
            check(min(threads) > 0, 'unfiltered thread')
            return dict(launcher_ms=round((ready-start)/1e6, 3), boot_ms=round((end-boot)/1e6, 3),
                        total_ms=round((end-start)/1e6, 3), seccomp_layers=threads)
    finally:
        if pid and proc.poll() is None:
            # The guest is intentionally waiting for input. Its PID 1 VMM
            # can ignore SIGTERM. Bound teardown outside the timed interval.
            sp.run(['systemctl', 'stop', unit], check=True, timeout=12)
        proc.wait(timeout=10)
        # Firecracker leaves its socket behind on teardown. Only our private
        # fixture directory is reused, after the transient unit has stopped.
        sock.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', required=True, help='dedicated disposable service account')
    parser.add_argument('--rounds', type=int, default=7)
    parser.add_argument('--previous-launcher', type=Path, help='use the historical launcher for the previous binary')
    args = parser.parse_args()
    check(args.rounds > 0, 'invalid rounds')
    account = pwd.getpwnam(args.user)
    launch = ROOT / 'scripts/run-jailed.sh'
    names = ['previous', 'bloodboxer', 'firecracker']
    binaries = {name: ROOT / ('baseline' if name == 'previous' else name) for name in names}
    files = [*binaries.values(), ROOT / 'vmlinux', ROOT / 'clone.cpio', ROOT / 'tests/command-cmdline', launch]
    if args.previous_launcher:
        files.append(args.previous_launcher)
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    rows = {name: [] for name in names}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.chown(root, account.pw_uid, account.pw_gid)
        for image in ('vmlinux', 'clone.cpio'):
            shutil.copyfile(ROOT / image, root / image)
            (root / image).chmod(0o444)
        for i in range(args.rounds + 1):
            for name in names:
                launcher = args.previous_launcher.resolve() if args.previous_launcher and name == 'previous' else launch
                row = sample(binaries[name], root, account, launcher, name)
                if i:
                    rows[name].append(row)
            names.append(names.pop(0))
    # Legacy data predates Bloodboxer's filters. Hardened baselines use
    # the same supervisor filter count as the candidate.
    floor = min(min(row['seccomp_layers']) for row in rows['previous']) - 1 if args.previous_launcher else max(
        max(row['seccomp_layers']) for row in rows['previous'])
    for name in ('bloodboxer', 'firecracker'):
        check(all(min(row['seccomp_layers']) > floor for row in rows[name]), 'missing VMM seccomp layer')
    print(json.dumps(dict(host_kernel=platform.release(), systemd=test['output']('systemd-run', '--version').split()[1],
                          vcpus=2, memory_mib=256, rounds=args.rounds, sha256=hashes, samples=rows), indent=2))


if __name__ == '__main__':
    main()
