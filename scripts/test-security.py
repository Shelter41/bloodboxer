#!/usr/bin/env python3
"""Exercise the hardened API and two concurrent restores on a disposable Linux KVM host."""
import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import os
from pathlib import Path
import pwd
import re
import runpy
import shutil
import signal
import socket
import struct
import subprocess as sp
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / 'scripts/test-snapshot.py'))
api, check = fixture['api'], fixture['check']
MAC, GUEST, HOST, PORT = '02:00:00:11:22:44', '169.254.169.2', '169.254.169.1', 21506
PROCS = Path('/proc')


def output(*args):
    return sp.check_output(args, text=True).strip()


def status(task):
    return {k: v.strip() for k, v in (s.split(':', 1) for s in (task / 'status').read_text().splitlines())}


def verify(task, uid):
    info = status(task)
    check(int(info['Uid'].split()[1]) == uid and uid != 0, 'bad uid')
    check(info['NoNewPrivs'] == '1' and info['Seccomp'] == '2', 'no filter')
    for key in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'):
        check(int(info[key], 16) == 0, key)
    return int(info['Seccomp_filters'])


def check_child(pid, uid):
    parent = PROCS / str(pid)
    child, = output('ps', '--ppid', str(pid), '-o', 'pid=').split()
    supervisor = verify(parent, uid)
    layers = [verify(t, uid) for t in (PROCS / child / 'task').iterdir()]
    check(min(layers) > supervisor and layers.count(supervisor + 2) >= 2, (supervisor, layers))
    check((parent / 'cgroup').read_text() == (PROCS / child / 'cgroup').read_text(), 'cgroup mismatch')
    return child


@contextmanager
def peer(pid):
    # Join only long enough to create a connected socket, then return to
    # the test namespace. Binding two identical addresses tests separation.
    with open('/proc/self/ns/net', 'rb') as original, open(f'/proc/{pid}/ns/net', 'rb') as net:
        os.setns(net.fileno())
        try:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.settimeout(8)
            udp.bind((HOST, PORT))
        finally:
            os.setns(original.fileno())
    with udp:
        yield udp


def check_ingress(pid):
    # Before starting a guest, inject one local fixture frame from a
    # non-assigned IPv4 address. Require an increase in the drop counter.
    def dropped():
        stats = output('nsenter', '-t', str(pid), '-n', 'tc', '-s', 'filter', 'show', 'dev', 'tap0', 'ingress')
        return int(re.search(r'gact action drop.*?Sent \d+ bytes (\d+) pkt', stats, re.S).group(1))

    before = dropped()
    with open('/proc/self/ns/net', 'rb') as original, open(f'/proc/{pid}/ns/net', 'rb') as net:
        os.setns(net.fileno())
        try:
            with open('/dev/net/tun', 'r+b', buffering=0) as tap:
                fcntl.ioctl(tap, 0x400454ca, struct.pack('16sH22x', b'tap0', 0x1002))
                frame = bytes.fromhex('020000112245 020000112244 0800 450000140000000040110000 c0000201 a9fea901')
                tap.write(frame)
        finally:
            os.setns(original.fileno())
    check(dropped() > before, 'ingress rule did not drop invalid source')


def deny_peer(path, uid, gid):
    # Remove DAC as a reason for failure, then exercise SO_PEERCRED.
    path.chmod(0o777)
    try:
        # Open the directory before dropping credentials. Relative connect
        # still needs search permission in it, so run as its service user.
        sp.run(['python3', '-c', '''
import socket
s = socket.socket(socket.AF_UNIX)
s.settimeout(2)
s.connect("api.sock")
try:
    s.sendall(b"GET / HTTP/1.1\\r\\nHost: local\\r\\n\\r\\n")
    if s.recv(1): raise RuntimeError("unapproved API access")
except (ConnectionResetError, BrokenPipeError):
    pass
'''], cwd=path.parent, user=uid, group=gid, extra_groups=[], check=True)
    finally:
        path.chmod(0o700)


@contextmanager
def jailed(root, user, io):
    account = pwd.getpwnam(user)
    uid = account.pw_uid
    unit = f'bloodboxer-{uid}.service'
    check(sp.run(['systemctl', 'is-active', '--quiet', unit]).returncode != 0, 'unit in use')
    root.mkdir(mode=0o700, exist_ok=True)
    os.chown(root, uid, account.pw_gid)
    path = root / 'api.sock'
    start = time.monotonic()
    proc = sp.Popen([ROOT / 'scripts/run-jailed.sh', ROOT / 'bloodboxer', user, root,
                     '600', '120', '48', str(io), MAC, GUEST, HOST])
    pid = None
    try:
        while not path.exists():
            check(proc.poll() is None and time.monotonic() - start < 8, 'jailed launcher failed')
            time.sleep(.005)
        pid = int(output('systemctl', 'show', '-p', 'MainPID', '--value', unit))
        check(pid > 1, pid)
        task = PROCS / str(pid)
        verify(task, uid)
        for ns in ('pid', 'mnt', 'ipc', 'uts', 'net'):
            check(not os.path.samefile(task / 'ns' / ns, PROCS / 'self/ns' / ns), ns)
        check(not (task / 'root/etc/passwd').exists() and (task / 'root/dev/kvm').is_char_device(), 'jail root')
        check(not (task / 'root/dev/mem').exists(), 'unexpected device')
        limits = (task / 'limits').read_text()
        check(re.search(r'Max open files\s+256\s+256', limits) and re.search(r'Max core file size\s+0\s+0', limits), limits)
        group = Path('/sys/fs/cgroup') / output('systemctl', 'show', '-p', 'ControlGroup', '--value', unit).lstrip('/')
        for name, value in [('pids.max', 48), ('memory.max', 600 << 20), ('memory.swap.max', 0)]:
            check(int((group / name).read_text()) == value, name)
        quota, period = map(int, (group / 'cpu.max').read_text().split())
        check(quota * 100 == 120 * period, 'cpu quota')
        if io:
            policy = (group / 'io.max').read_text()
            check(all(f'{key}={io * 1000000}' in policy for key in ('rbps', 'wbps')), policy)
        routes = output('nsenter', '-t', str(pid), '-n', 'ip', 'route')
        check('default' not in routes and 'tap0' in routes, routes)
        filters = output('nsenter', '-t', str(pid), '-n', 'tc', 'filter', 'show', 'dev', 'tap0', 'ingress')
        check('drop' in filters and filters.count('gact action pass') == 2, filters)
        check_ingress(pid)
        deny_peer(path, uid, account.pw_gid)
        check(api(path, '/', None, 'GET', 200)['id'] == user, 'root API')
        for bad in ('/vm/../dev/kvm', '/proc/self/exe', '/vm/sub/file'):
            api(path, '/boot-source', dict(kernel_image_path=bad), status=400)
        with peer(pid) as udp:
            yield path, udp, pid, uid
    finally:
        if proc.poll() is None and pid and path.exists():
            sp.run(['systemctl', 'stop', unit], check=True)
        proc.wait(timeout=10)
        check(not path.exists(), 'socket survived teardown')
        if pid:
            check(not (PROCS / str(pid)).exists(), 'supervisor survived teardown')


def seed(root, user, io):
    root.mkdir()
    root.chmod(0o700)
    for name in ('vmlinux', 'jailed.cpio'):
        shutil.copyfile(ROOT / name, root / name)
        (root / name).chmod(0o644)
    with jailed(root, user, io) as (sock, udp, pid, uid):
        cmd = (ROOT / 'tests/command-cmdline').read_text().strip() + f' -- {GUEST} {HOST} {PORT}'
        api(sock, '/machine-config', dict(vcpu_count=2, mem_size_mib=256))
        api(sock, '/boot-source', dict(kernel_image_path='/vm/vmlinux', initrd_path='/vm/jailed.cpio', boot_args=cmd))
        api(sock, '/network-interfaces/eth0', dict(iface_id='eth0', host_dev_name='tap0', guest_mac=MAC))
        api(sock, '/mmds/config', dict(version='V2', network_interfaces=['eth0']))
        api(sock, '/mmds', {'meta-data': {'id': 'seed'}})
        api(sock, '/actions', dict(action_type='InstanceStart'))
        data, address = udp.recvfrom(32)
        check(data == b'seed' and address[0] == GUEST, 'seed network')
        udp.connect(address)
        udp.send(b'seed')
        time.sleep(.1)
        check_child(pid, uid)
        api(sock, '/vm', dict(state='Paused'), 'PATCH')
        api(sock, '/snapshot/create', dict(snapshot_path='/vm/state', mem_file_path='/vm/ram'))
        return address


def restore(root, user, io, stack, address):
    dest = root / f'clone-{pwd.getpwnam(user).pw_uid}'
    dest.mkdir(mode=0o700)
    for item in ('state', 'ram'):
        shutil.copyfile(root / 'seed' / item, dest / item)
        (dest / item).chmod(0o444)
    sock, udp, pid, uid = stack.enter_context(jailed(dest, user, io))
    load = dict(snapshot_path='/vm/state', mem_file_path='/vm/ram',
                network_overrides=[dict(iface_id='eth0', host_dev_name='tap0')])
    api(sock, '/snapshot/load', dict(load, resume_vm=True), status=400)
    api(sock, '/snapshot/load', load)
    child = check_child(pid, uid)
    check(api(sock, '/mmds', None, 'GET', 200) == {}, 'inherited metadata')
    api(sock, '/vm', dict(state='Resumed'), 'PATCH', 400)
    api(sock, '/mmds', {'meta-data': user})
    api(sock, '/vm', dict(state='Resumed'), 'PATCH')
    udp.connect(address)
    udp.send(b'G')
    identity = udp.recv(128)
    check(re.fullmatch(b'[0-9a-f]{32}', identity), 'machine id')
    expected = f'"{user}"'.encode()
    check(udp.recv(128) == expected, 'wrong metadata')
    udp.send(b'exec')
    check(udp.recv(128) == expected, 'command or tenant mismatch')
    return pid, identity, int(child), sock


def offline(root, user, io):
    account = pwd.getpwnam(user)
    unit = f'bloodboxer-{account.pw_uid}.service'
    check(sp.run(['systemctl', 'is-active', '--quiet', unit]).returncode != 0, 'unit in use')
    root.mkdir(mode=0o700)
    os.chown(root, account.pw_uid, account.pw_gid)
    path = root / 'api.sock'
    proc = sp.Popen([ROOT / 'scripts/run-jailed.sh', ROOT / 'bloodboxer', user, root,
                     '600', '120', '48', str(io)])
    try:
        until = time.monotonic() + 8
        while not path.exists():
            check(proc.poll() is None and time.monotonic() < until, 'offline API')
            time.sleep(.01)
        pid = output('systemctl', 'show', '-p', 'MainPID', '--value', unit)
        check(not (PROCS / pid / 'root/dev/net/tun').exists(), 'unexpected TAP device')
        check(output('nsenter', '-t', pid, '-n', 'ip', 'route') == '', 'unexpected route')
        api(path, '/network-interfaces/eth0', dict(iface_id='eth0', host_dev_name='host0'), status=400)
    finally:
        if path.exists() and proc.poll() is None:
            sp.run(['systemctl', 'stop', unit], check=True)
        proc.wait(timeout=10)
        check(not path.exists(), 'offline socket remained')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users', nargs=2, required=True, help='two dedicated disposable system accounts')
    parser.add_argument('--io', type=int, default=0, help='MB/s per direction on a block-backed TMPDIR, 0 on tmpfs')
    args = parser.parse_args()
    check(os.geteuid() == 0 and hasattr(os, 'setns'), 'requires root and Python 3.12+')
    check(len({pwd.getpwnam(user).pw_uid for user in args.users}) == 2, 'distinct accounts required')
    sp.run([ROOT / 'bloodboxer', 'security-check'], check=True)
    denied = sp.run(['systemd-run', '--quiet', '--collect', '--wait', '--pipe',
                     '-p', 'SystemCallFilter=~seccomp', '-p', 'SystemCallErrorNumber=EPERM',
                     ROOT / 'bloodboxer', 'hello'], capture_output=True, timeout=10)
    check(denied.returncode == 1 and b'install seccomp failed' in denied.stderr
          and b'Hello from' not in denied.stdout, 'filter installation must fail closed')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # A symlink in the private storage tree must fail before launch.
        invalid = root / 'invalid'
        invalid.mkdir(mode=0o700)
        os.chown(invalid, pwd.getpwnam(args.users[0]).pw_uid, -1)
        (invalid / 'state').symlink_to('/proc/self/exe')
        bad = sp.run([ROOT / 'scripts/run-jailed.sh', ROOT / 'bloodboxer', args.users[0], invalid,
                      '600', '120', '48', str(args.io)], capture_output=True, timeout=5)
        check(bad.returncode and b'link or special file' in bad.stderr, 'accepted link')
        offline(root / 'offline', args.users[0], args.io)
        address = seed(root / 'seed', args.users[0], args.io)
        with ExitStack() as stack:
            (p, a, child, first), (q, b, _, second) = [restore(root, u, args.io, stack, address) for u in args.users]
            check(a != b and not os.path.samefile(f'/proc/{p}/ns/net', f'/proc/{q}/ns/net'), 'identity collision')
            fd = os.pidfd_open(child)
            try:
                check(int(status(PROCS / str(child))['PPid']) == p, 'child changed')
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
            end = time.monotonic() + 5
            while first.exists():
                check(time.monotonic() < end, 'lost child was not reaped')
                time.sleep(.01)
            check(api(second, '/', None, 'GET', 200)['state'] == 'Running', 'other tenant affected')
    print('Jail, seccomp, resources, peer credentials and concurrent fresh identities passed')


if __name__ == '__main__':
    main()
