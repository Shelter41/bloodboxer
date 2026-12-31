"""Exercise the actual API child launch path without KVM offset support."""
import os
import socket
import subprocess
import sys

binary, kernel, init, cmdline = sys.argv[1:]
for mode in (None, "freeze", "elapsed", "invalid"):
    parent, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with parent, child:
        env = dict(os.environ, BLOODBOXER_CONTROL_FD=str(child.fileno()))
        env.pop("BLOODBOXER_PAUSE_CLOCK", None)
        if mode is not None:
            env["BLOODBOXER_PAUSE_CLOCK"] = mode
        result = subprocess.run([binary, "linux", kernel, init, cmdline], env=env,
                                pass_fds=(child.fileno(),), capture_output=True, timeout=10)
        if mode == "elapsed":
            assert result.returncode == 0 and result.stdout == b"X", result
        else:
            error = b"invalid BLOODBOXER_PAUSE_CLOCK" if mode == "invalid" else b"KVM TSC offset unavailable"
            assert result.returncode == 1 and error in result.stderr, result
print("Default freeze, explicit opt-out and invalid clock mode passed")
