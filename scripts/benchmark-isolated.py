#!/usr/bin/env python3
"""Measure disk-backed clones inside real single-use jails on an isolated KVM host."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import pwd
import re
import runpy
import secrets
import select
import shutil
import subprocess as sp
import sys
import tempfile
import threading
import time

import clone_disk

ROOT = Path(__file__).resolve().parents[1]
test = runpy.run_path(str(ROOT / 'scripts/test-security.py'))
api, check, peer, output = (test[k] for k in ('api', 'check', 'peer', 'output'))
MAC, GUEST, HOST, PORT = (test[k] for k in ('MAC', 'GUEST', 'HOST', 'PORT'))
elapsed = test['fixture']['elapsed']
launcher = ROOT / 'scripts/run-jailed.sh'
binaries = dict(bloodboxer=ROOT / 'bloodboxer', previous=ROOT / 'baseline', firecracker=ROOT / 'firecracker')
now = time.monotonic_ns


@contextmanager
def jail(directory, name, account, template=None):
    uid = account.pw_uid
    unit = f'bloodboxer-{uid}.service'
    sock = directory / 'api.sock'
    os.chown(directory, uid, account.pw_gid)
    cmd = [launcher]
    if template:
        cmd += ['--template', template]
    proc = sp.Popen(cmd + [binaries[name], account.pw_name, directory, '600', '200', '64', '256', MAC, GUEST, HOST])
    pid = task = group = None
    try:
        until = time.monotonic() + 40
        while True:
            try:
                api(sock, '/', None, 'GET', 200)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                check(proc.poll() is None and time.monotonic() < until, 'launcher failed')
                time.sleep(.005)
        pid = int(output('systemctl', 'show', '-p', 'MainPID', '--value', unit))
        check(pid > 1, unit)
        task = Path('/proc') / str(pid)
        test['verify'](task, uid)
        ns = (task / 'ns/net').stat().st_ino
        check(ns != Path('/proc/self/ns/net').stat().st_ino, 'shared host network')
        group = Path('/sys/fs/cgroup') / (task / 'cgroup').read_text().strip().split('::/')[-1]
        check(group.name == unit and int((group / 'memory.max').read_text()) == 600 << 20, unit)
        if template:
            check(os.path.samefile(task / 'root/vm/template', template), 'wrong template')
            check(os.statvfs(task / 'root/vm/template').f_flag & os.ST_RDONLY, 'writable template')
        with peer(pid) as udp:
            yield sock, udp, pid, ns, group
    finally:
        if proc.poll() is None and task and task.exists():
            stop = sp.run(['systemctl', 'stop', unit], timeout=30, capture_output=True)
            check(stop.returncode == 0 or not task.exists(), 'cannot stop jail')
        proc.wait(timeout=45)
        if task:
            check(not task.exists(), 'surviving process')
            deadline = time.monotonic() + 10
            while group and group.exists():
                check(time.monotonic() < deadline, 'surviving cgroup')
                time.sleep(.02)
        if name != 'firecracker':
            check(not sock.exists(), 'stale API socket')


def seed(root, name, account):
    fc = name == 'firecracker'
    directory = root / name
    directory.mkdir(mode=0o700)
    shutil.copyfile(ROOT / 'vmlinux', directory / 'kernel')
    (directory / 'kernel').chmod(0o444)
    disk = directory / 'source'
    shutil.copyfile(ROOT / 'jailed.ext4', disk)
    os.chown(disk, account.pw_uid, account.pw_gid)
    args = (ROOT / 'tests/disk-cmdline').read_text().strip() + f' init=/init -- {GUEST} {HOST} {PORT}'
    job = directory / 'job'
    snap = job / 'snapshot'
    with jail(directory, name, account) as (sock, udp, pid, _, _):
        api(sock, '/machine-config', dict(vcpu_count=1, mem_size_mib=256))
        api(sock, '/boot-source', dict(kernel_image_path='/vm/kernel', boot_args=args))
        api(sock, '/drives/rootfs', dict(drive_id='rootfs', path_on_host='/vm/source',
                                        is_root_device=True, is_read_only=False))
        api(sock, '/network-interfaces/eth0', dict(iface_id='eth0', host_dev_name='tap0', guest_mac=MAC))
        api(sock, '/mmds/config', dict(version='V2', network_interfaces=['eth0']))
        api(sock, '/mmds', {'meta-data': {'id': 'seed'}})
        api(sock, '/actions', dict(action_type='InstanceStart'))
        data, address = udp.recvfrom(32)
        check(data == b'seed' and address[0] == GUEST, 'seed network')
        udp.sendto(b'seed', address)
        time.sleep(.1)
        api(sock, '/vm', dict(state='Paused'), 'PATCH')
        if fc:
            api(sock, '/snapshot/create', dict(snapshot_type='Full', snapshot_path='/vm/state',
                                                mem_file_path='/vm/memory'))
            snap.mkdir(parents=True)
            for item in ('state', 'memory'):
                (directory / item).rename(snap / item)
            clone_disk.provision(None, True, 'reflink', disk, snap / 'disk')
        else:
            api(sock, '/snapshot/checkpoint', dict(directory='/vm/job'))
        api(sock, '/vm', dict(state='Resumed'), 'PATCH')
        udp.sendto(b'Q', address)
        for _ in range(150):
            if not Path(f'/proc/{pid}').exists():
                break
            time.sleep(.01)
    # Transfer the generation only after all template writers have exited.
    template = root / (name + '-template')
    job.rename(template)
    sp.run([ROOT / 'scripts/seal-checkpoint.sh', template], check=True)
    return template, address


def load(sock, name, batch=False):
    body = dict(network_overrides=[dict(iface_id='eth0', host_dev_name='tap0')],
                drive_overrides=[dict(drive_id='rootfs', path_on_host='/vm/clone')], resume_vm=False)
    if name == 'firecracker':
        body.update(snapshot_path='/vm/template/snapshot/state',
                    mem_backend=dict(backend_type='File', backend_path='/vm/template/snapshot/memory'))
    else:
        body.update(checkpoint_path='/vm/template')
    api(sock, '/snapshot/prepare' if name == 'bloodboxer' or (batch and name == 'previous') else '/snapshot/load', body)
    check(api(sock, '/mmds', None, 'GET', 200) == {}, 'inherited document')


def activate(sock, name, tenant):
    doc = {'meta-data': {'id': tenant}}
    if name == 'bloodboxer':
        api(sock, '/snapshot/activate', doc)
    else:
        if name == 'firecracker':
            doc['latest'] = {'bloodboxer': {'identity': secrets.token_hex(48)}}
        api(sock, '/mmds', doc)
        api(sock, '/vm', dict(state='Resumed'), 'PATCH')


def cohort(root, name, accounts, template, address, commands, preflight=False, batch=False, combined=False):
    # Start every measurement in the round on a common clock, before the
    # workers wake up. This includes client scheduling delay under load.
    released = 0
    client_setup = 0
    inputs = [None] * len(accounts)
    done = [threading.Event() for _ in accounts]
    client = reader = None
    errors = []

    def next_byte():
        check(select.select([client.stdout], [], [], 10)[0], 'activation batch timeout')
        data = client.stdout.read(1)
        check(data, 'activation batch exited early')
        return data[0]

    def completions():
        try:
            for _ in accounts:
                index = next_byte()
                check(index < len(accounts) and not done[index].is_set(), 'invalid completion')
                done[index].set()
            check(client.wait(timeout=5) == 0, 'batch client failed')
        except BaseException as e:
            errors.append(e)
            for event in done:
                event.set()
            gate.abort()

    def release():
        nonlocal released, client, reader, client_setup
        if batch and client is None and all(inputs):
            begin = now()
            mode = 'split' if name == 'firecracker' else 'claim'
            client = sp.Popen([binaries['bloodboxer'], 'activate-batch', mode, *(x[0] for x in inputs)],
                              stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0)
            for _, doc in inputs:
                raw = json.dumps(doc).encode()
                check(client.stdin.write(len(raw).to_bytes(2, 'big') + raw) == len(raw)+2, 'short frame')
            check(next_byte() == 255, 'batch startup')
            reader = threading.Thread(target=completions)
            reader.start()
            client_setup = elapsed(begin)
            released = now()
            client.stdin.write(bytes([1]))
        else:
            released = now()

    gate = threading.Barrier(len(accounts), action=release, timeout=80)
    namespaces, machines, tenants = set(), set(), set()
    lock = threading.Lock()

    def run(account):
        try:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                directory = Path(tmp)
                target = directory / 'clone'
                gate.wait()
                start = released
                if name == 'firecracker':
                    clone_disk.provision(None, True, 'reflink', template / 'snapshot/disk', target)
                    os.chown(target, account.pw_uid, account.pw_gid)
                with jail(directory, name, account, template) as (sock, udp, pid, ns, group):
                    udp.connect(address)
                    start_load = now()
                    load(sock, name, batch)
                    load_ms = elapsed(start_load)
                    prepared_ms = elapsed(start)
                    prepared_kib = int((group / 'memory.current').read_text()) // 1024
                    if preflight and name == 'bloodboxer':
                        api(sock, '/snapshot/activate', [], status=400)
                        api(sock, '/snapshot/activate', {}, status=400)
                        api(sock, '/snapshot/activate', {'large': 'x' * 51200}, status=413)
                        api(sock, '/mmds', {'meta-data': 'bad'}, status=400)
                        api(sock, '/vm', dict(state='Resumed'), 'PATCH', 400)
                        check(api(sock, '/', None, 'GET', 200)['state'] == 'Paused', 'escaped barrier')
                    with lock:
                        check(ns not in namespaces, 'shared netns')
                        namespaces.add(ns)
                    tenant = secrets.token_hex(16)
                    index = accounts.index(account)
                    if batch:
                        doc = {'meta-data': {'id': tenant}}
                        if name == 'firecracker':
                            doc['latest'] = {'bloodboxer': {'identity': secrets.token_hex(48)}}
                        inputs[index] = sock, doc
                    gate.wait()
                    start = released
                    if batch:
                        check(done[index].wait(15) and not errors, 'missing batch completion')
                    else:
                        activate(sock, name, tenant)
                    activate_ms = elapsed(start)
                    udp.send(b'F' if name == 'firecracker' else b'A' if combined and name == 'bloodboxer' else b'G')
                    machine = udp.recv(128)
                    check(re.fullmatch(b'[0-9a-f]{32}', machine), 'machine ID')
                    expected = {'id': tenant}
                    check(json.loads(udp.recv(128)) == expected, 'wrong metadata')
                    ready = elapsed(start)
                    udp.send(b'exec')
                    check(json.loads(udp.recv(128)) == expected, 'first command')
                    first = elapsed(start)
                    if preflight and name == 'bloodboxer':
                        api(sock, '/snapshot/activate', {'meta-data': 'bad'}, status=400)
                    with lock:
                        check(machine not in machines and tenant not in tenants, 'identity reuse')
                        machines.add(machine)
                        tenants.add(tenant)
                    gate.wait()
                    samples = []
                    for _ in range(commands):
                        t = now()
                        udp.send(b'exec')
                        check(json.loads(udp.recv(128)) == expected, 'persistent command')
                        samples.append(elapsed(t))
                    gate.wait()
                    udp.send(b'Q')
                    if name == 'bloodboxer' and combined:
                        check(udp.recv(32) == b'consumed', 'activation record replay')
                    for _ in range(500):
                        if not Path(f'/proc/{pid}').exists():
                            break
                        time.sleep(.01)
                storage = clone_disk.verify(target, expected)
                check(storage['shared_kib'] > 0, 'lost reflink')
                return dict(client_setup_ms=client_setup, prepare_ms=prepared_ms, prepared_kib=prepared_kib, load_ms=load_ms, activate_ms=activate_ms,
                            ready_ms=ready, first_ms=first, commands_ms=samples)
        except BaseException:
            gate.abort()
            raise

    def collect():
        with ThreadPoolExecutor(len(accounts)) as workers:
            futures = [workers.submit(run, account) for account in accounts]
            for future in futures:
                if future.exception() and not isinstance(future.exception(), threading.BrokenBarrierError):
                    raise future.exception()
            return [f.result() for f in futures]

    try:
        return collect()
    finally:
        if client:
            if reader:
                reader.join(timeout=12)
            if client.poll() is None:
                client.kill()
            client.wait()
            client.stdout.close()
            client.stdin.close()
        if errors:
            raise errors[0]


def check_disposal(root, template, account):
    # Exercise the actual foreground wrapper independently of the timed
    # harness. Race two clients, then kill the supervisor, bypassing its
    # normal unlink path. systemd must collect the entire process group.
    parent = root / 'disposable'
    parent.mkdir(mode=0o700)
    cmd = [ROOT / 'scripts/run-prepared.sh', binaries['bloodboxer'], account.pw_name,
           parent, '600', '200', '64', '256', MAC, GUEST, HOST, template]
    unit = f'bloodboxer-{account.pw_uid}.service'
    extra = template / 'unrelated'
    extra.touch()
    try:
        failed = sp.run(cmd, capture_output=True, timeout=15)
        check(failed.returncode and b'unexpected template contents' in failed.stderr, 'accepted extra file')
        check(not list(parent.iterdir()), 'failed preparation leaked storage')
    finally:
        extra.unlink()
    with sp.Popen(cmd, stdout=sp.PIPE, text=True) as ready:
        try:
            path = ready.stdout.readline().strip()
            check(path and api(path, '/', None, 'GET', 200)['state'] == 'Paused', 'not prepared')
        finally:
            ready.terminate()
            ready.wait(timeout=55)
        check(not list(parent.iterdir()), 'abandoned preparation leaked storage')
    with sp.Popen(cmd, stdout=sp.PIPE, text=True) as proc:
        try:
            path = proc.stdout.readline().strip()
            check(path and Path(path).is_socket(), 'no prepared socket')
            pid = int(output('systemctl', 'show', '-p', 'MainPID', '--value', unit))
            check(pid > 1, unit)
            child = int(output('ps', '--ppid', str(pid), '-o', 'pid='))
            check(child > 1, 'no VMM')

            def claim(tenant):
                try:
                    activate(path, 'bloodboxer', tenant)
                    return tenant
                except RuntimeError as err:
                    check(err.args[0][:2] == ('/snapshot/activate', 400), 'unexpected rejection')
                    return None

            with ThreadPoolExecutor(2) as workers:
                winners = list(filter(None, workers.map(claim, ('first', 'second'))))
            check(len(winners) == 1, 'activation race')
            check(api(path, '/mmds', None, 'GET', 200)['meta-data']['id'] == winners[0], 'claim overwritten')
            sp.run(['systemctl', 'kill', '--kill-whom=main', '--signal=KILL', unit], check=True)
            check(proc.wait(timeout=15) != 0, 'lost failure status')
            for task in (pid, child):
                check(not Path(f'/proc/{task}').exists(), 'orphan process')
            check(not list(parent.iterdir()), 'orphan scratch directory')
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=55)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users', nargs='+', required=True, help='exclusive disposable service accounts')
    parser.add_argument('--counts', type=int, nargs='+', default=[1, 10, 50])
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--commands', type=int, default=10)
    parser.add_argument('--batch', action='store_true', help='preconnect all clients and use Blood polling')
    parser.add_argument('--combined', action='store_true', help='use the one-use Bloodboxer activation record')
    parser.add_argument('--only', choices=binaries)
    args = parser.parse_args()
    accounts = [pwd.getpwnam(user) for user in args.users]
    check(os.geteuid() == 0 and min(args.counts) > 0 and max(args.counts) <= len(accounts)
          and args.rounds > 0 and args.commands > 0, 'invalid benchmark settings')
    check(len({a.pw_uid for a in accounts}) == len(accounts), 'duplicate account')
    for account in accounts:
        check(account.pw_uid and not Path(f'/sys/fs/cgroup/system.slice/bloodboxer-{account.pw_uid}.service').exists(),
              'account in use')
    if args.batch and max(args.counts) > 128:
        parser.error('batch limit is 128')
    names = [args.only] if args.only else list(binaries)
    files = [*(binaries[n] for n in names), launcher, ROOT / 'jailed.ext4', ROOT / 'vmlinux', ROOT / 'tests/disk-cmdline']
    if args.batch:
        files.append(binaries['bloodboxer'])
    result = dict(batch=args.batch, combined=args.combined, kernel=platform.release(), hashes={f.name: clone_disk.digest(f) for f in files},
                  rounds=args.rounds, commands=args.commands, samples=[])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        seeds = {}
        for name in names:
            print('Preparing', name, file=sys.stderr)
            seeds[name] = seed(root, name, accounts[0])
            if name == 'bloodboxer':
                check_disposal(root, seeds[name][0], accounts[0])
            cohort(root, name, accounts[:1], *seeds[name], 1, True, args.batch, args.combined)
        for count in args.counts:
            for i in range(args.rounds):
                for name in names:
                    print(name, count, i + 1, file=sys.stderr)
                    rows = cohort(root, name, accounts[:count], *seeds[name], args.commands, batch=args.batch, combined=args.combined)
                    result['samples'].append(dict(name=name, count=count, round=i+1, rows=rows))
                names.append(names.pop(0))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
