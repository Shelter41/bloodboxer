# Native AMD KVM validation

Bloodboxer and Firecracker v1.19.0 each passed at **every vCPU count
from 1 through 8** on an AMD Ryzen 7 3700X with Linux 6.8.0-149-generic.
This was a functional check on a single host. It does not measure
throughput or establish compatibility between hosts.

| Check | Bloodboxer | Firecracker |
| --- | --- | --- |
| Linux boot and per-CPU affinity | 8/8 | 8/8 |
| Live pause and resume | 8/8 | 8/8 |
| Full snapshot and same-host restore | 8/8 | 8/8 |

Both used the same Linux 6.1.155 guest, 256 MiB of RAM, a serial console
and an initramfs. SMT was disabled. Bloodboxer used its host CPU profile.
Each VMM ran separately under a quota of 1.5 host CPUs and a 1 GiB memory
limit with no swap, guest networking or block devices. Bloodboxer's
real-mode guest also passed.

The [guest](../tests/command-init.c) visited every online CPU by setting
its own affinity and checking the CPU it actually ran on. For multiple
vCPUs it also checked AMD topology extensions, core count, APIC ID width,
per-core IDs and the single-node layout. It repeated these checks after
live resume and after a fresh process loaded the paused snapshot.
The restored counter had to match the saved value, before the original
guest's next increment. Each VMM read its own snapshots.

## Reproduce

Run `./scripts/prepare-commands.sh` from the source tree. On an isolated
x86-64 KVM host run the [compatibility test](../scripts/test-smp-compat.py)
from the prepared fixture directory with a local Firecracker executable.

```sh
./scripts/test-smp-compat.py --firecracker /path/to/firecracker
```

## Tested files

SHA-256 hashes identify the exact inputs used. Rebuilding the initramfs
can change archive metadata.

```text
d78cc23f8ddb4c453fa46080685c3a8f1152c6d48ef4b4b5c12fa8bda4133450  bloodboxer
2f356bb4eeb6b2a2d7985825f68d88025a15d61b3018143c641c692de9da7c7a  firecracker
e20e46d0c36c55c0d1014eb20576171b3f3d922260d9f792017aeff53af3d4f2  vmlinux
2d22cfdecbd713c009ed4857719922e2637dd9ece7df935e62459659887dab9c  commands.cpio
d8ab152105afc8f892ff5b228fc4785d4611a98cccc4b069066bd66b74eec4cc  scripts/detect_cpu.py
67aef50f38d8461227fdca16a70fab1bbaa47b28eead286cb2d72ff6bbd8241d  scripts/test-smp-compat.py
9bd5407638da51e3810a29a9e6daeafbd2655cedac1e6be885db4371e810a1ef  scripts/test-snapshot.py
bc232df0b3fffed4f295192a016cf737162f9897ae918bade92cf6e2b6b458f4  tests/command-cmdline
```
