"""The test peer uses no host routes or external network access."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

guest, host, port = sys.argv[1:]
cmdline = (Path("tests/command-cmdline").read_text().strip() + f" -- {guest} {host} {port}")
vmm = os.getenv("VMM", "./bloodboxer")
kernel = os.getenv("KERNEL", "vmlinux")
with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.bind((host, int(port)))
    sock.settimeout(6)
    argv = [vmm, "linux", kernel, "net.cpio", cmdline]
    if os.getenv("TEST_API") == "1":
        config = Path(tmp) / "boot.json"
        config.write_text(json.dumps({
            "boot-source": dict(kernel_image_path=kernel, initrd_path="net.cpio", boot_args=cmdline),
            "network-interfaces": [dict(iface_id="eth0", host_dev_name=os.environ.pop("BLOODBOXER_TAP"))],
        }))
        argv = [vmm, "--api-sock", Path(tmp) / "api", "--config-file", config]
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stdin=subprocess.PIPE) as proc:
        try:
            for i in range(256):
                data, addr = sock.recvfrom(2048)
                if addr[0] != guest or data != bytes([i]) * 1400:
                    raise RuntimeError("unexpected datagram")
                sock.sendto(data, addr)
            out, _ = proc.communicate(timeout=5)
            if proc.returncode or b"BB_NETWORK_OK" not in out:
                raise RuntimeError(out[-400:])
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            print(proc.communicate()[0][-400:], file=sys.stderr)
            raise
print("TAP passed 256 verified UDP exchanges")
