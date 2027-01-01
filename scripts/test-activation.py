#!/usr/bin/env python3
"""Exercise the polling client with local Unix peers and fragmented replies."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


def trial(binary, root, split, fail):
    paths = [root / str(i) for i in range(2)]
    peers = []
    try:
        for path in paths:
            sock = socket.socket(socket.AF_UNIX)
            peers.append(sock)
            sock.settimeout(4)
            sock.bind(str(path))
            sock.listen()
        with subprocess.Popen([binary, 'activate-batch', 'split' if split else 'claim', *paths],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as client:
            for i in range(2):
                body = json.dumps({'meta-data': {'id': i}}).encode()
                client.stdin.write(len(body).to_bytes(2, 'big') + body)
            client.stdin.flush()
            assert client.stdout.read(1) == bytes([255])
            client.stdin.write(bytes([1]))
            client.stdin.flush()
            for i in [1, 0]:
                for route in (['PUT /mmds', 'PATCH /vm'] if split else ['PUT /snapshot/activate']):
                    with peers[i].accept()[0] as conn:
                        conn.settimeout(3)
                        data = conn.recv(4096)
                        assert data.startswith(route.encode() + b' HTTP/1.1')
                        head, payload = data.split(b'\r\n\r\n')
                        assert int(head.split(b'Content-Length: ')[1]) == len(payload)
                        assert json.loads(payload) == ({'state': 'Resumed'} if route.startswith('PATCH')
                                                       else {'meta-data': {'id': i}})
                        if fail:
                            conn.sendall(b'HTTP/1.1 400 Bad Request\r\n\r\n')
                            assert client.wait(timeout=3) != 0
                            return
                        conn.sendall(b'HTTP/1.1 204 No Content\r\n')
                        conn.sendall(b'\r\n')
                assert client.stdout.read(1) == bytes([i])
            assert client.wait(timeout=3) == 0
    finally:
        for peer, path in zip(peers, paths):
            peer.close()
            path.unlink(missing_ok=True)


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] == '--help':
        print('Usage: test-activation.py BINARY')
        sys.exit(0 if len(sys.argv) == 2 else 2)
    with tempfile.TemporaryDirectory() as work:
        for split in [False, True]:
            for fail in [False, True]:
                trial(sys.argv[1], Path(work), split, fail)
    print('Activation client checks passed')
