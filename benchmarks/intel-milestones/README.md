# Intel KVM measurements

One Intel Core i7-7700, Linux 7.1.6 host, one vCPU, 256 MiB RAM, Linux
6.1.155 guests, Blood 0.0.25 and Firecracker v1.19.0. All times are host
wall-clock milliseconds. Each linked JSON includes input hashes. The system
used tmpfs for fixtures and snapshots. File caches were warm. These results
describe a single host and a single VM at a time.

**The biggest repeatable gain came from the guest.** For the disk fixture,
using the minimal kernel cut Bloodboxer launch to agent readiness by 41%.
Reusing a guest shell cut a fixed builtin from 0.479 to 0.098 ms. Both
optimizations also help Firecracker. This comparison cannot isolate language
overhead. The [earlier traces](../intel-profile/README.md) separate VMM setup
from guest initialization.

## Boot and command readiness

[Boot samples](boot.json) measure process launch through the PID 1 serial
marker. The one-second wait and shutdown follow the marker. Each variant
ran once to warm up, then 12 times in rotating order. This fixture uses the
minimal kernel, a small initramfs and ACPI off. Both use the same kernel and
arguments. Bloodboxer uses the opt-in Intel CPU profile throughout this report.

| VMM and guest memory policy | Min | Median | Max |
| --- | ---: | ---: | ---: |
| Bloodboxer, host default | 50.55 | 53.23 | 72.75 |
| Firecracker, host default | 45.23 | 52.08 | 59.01 |
| Bloodboxer, transparent huge pages | 37.52 | 41.50 | 64.22 |
| Firecracker, transparent huge pages | 36.60 | 37.61 | 63.10 |

The disk test instead waits for a command agent to connect over virtio-vsock
and send its ready message. It uses ACPI, writable Ubuntu ext4 and transparent
huge pages on both VMMs. Disk preparation precedes launch. Each configuration
ran four fresh boots. Each boot ran ten warm-ups and 100 requests per case on
a persistent stream with rotating order. The table reports median launch times
and pooled command p50. The two kernels ran in separate series.

| Guest kernel and VMM | Ready | Ping | /bin/true¹ | Fresh shell echo | Reused shell echo |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Reference kernel](vmlinux-worker.json), Bloodboxer | 68.28 | 0.094 | 0.510 | 0.645 | 0.110 |
| Reference kernel, Firecracker | 75.23 | 0.083 | 0.499 | 0.646 | 0.136 |
| [Minimal kernel](vmlinux-mini-worker.json), Bloodboxer | 40.43 | 0.089 | 0.377 | 0.479 | 0.098 |
| Minimal kernel, Firecracker | 38.77 | 0.066 | 0.355 | 0.431 | 0.077 |

¹ The short acknowledgement case verifies successful process exit. Both echo
cases check the output of the same shell builtin. The worker keeps a shell
alive across calls and sends a fixed command over private pipes. Shared shell
state makes it unsuitable for independent arbitrary commands. No external
network or client scheduling is included. Fresh exec remains above 0.3 ms.

## Full snapshots

A running test PID 1 increments a counter and reports monotonic time. The
supervisor pauses the vCPU, saves the machine state and RAM and resumes the
original. A fresh paused clone resumes from the saved count. The disk test
also syncs a file and verifies that each independent copy advances its own
counter. Negative cases include the wrong CPU profile, truncated state, mixed
generations, duplicate save paths and a mismatched disk size.

Each row uses one snapshot and 12 measured restores per endpoint after a
warm-up. These native CLI times include starting Bloodboxer. The ping is a
one-byte guest response over COM1. The command measurement starts a separate
fresh process and verifies /bin/true directly, without a preceding ping or
memory inspection. Preparing external disk copies is excluded.

| Native restore | Ping min | Ping median | Ping max | Median through /bin/true | Save once |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Initramfs](init.json) | 9.47 | 9.88 | 14.22 | 18.05 | 140.31 |
| [Writable root](disk.json) | 6.69 | 8.58 | 12.63 | 15.71 | 141.93 |
| [Initramfs with true run before save](prewarm.json) | 9.51 | 12.27 | 19.13 | 17.56 | 139.18 |

The initramfs restore used about 3.8 MiB proportional set size at ping.
The full 256 MiB RAM file still occupies storage. Private mappings defer
page faults and copies until the guest touches memory. The independent
[supervisor series](supervisor.json) measured 11.73 ms for a native ping.
Sub-10 ms restore is inconsistent and prewarming one executable shows no
clear benefit. The sample sizes do not support a claim about tail latency.

## HTTP restore with the original Python supervisor

Both supervisors load their own full snapshots of the same initramfs and
minimal kernel. Each of 12 measured trials starts a new API process. The
second column starts the timer immediately before the client sends
PUT /snapshot/load on an available socket. The last column includes process
startup and time waiting for the socket. All columns are independent medians.

| VMM | Request through guest reply | Request through HTTP response | Launch through guest reply |
| --- | ---: | ---: | ---: |
| [Bloodboxer Python supervisor](supervisor.json) | 9.73 | 8.88 | 79.88 |
| [Firecracker](fc-mini.json) | 13.96 | 10.67 | 15.32 |

The Python supervisor starts its VMM child during load. Firecracker runs its
API in the VMM process. Request-to-ping ranges overlap at 6.79–14.81 ms and
8.42–17.40 ms respectively. For a latency-sensitive caller, use direct
restore or start the single-use supervisor ahead of demand. Reducing cold
API startup has the largest measured payoff for the HTTP path.

## Reproduce

On a Docker build machine with curl, cpio, patch and gzip, run
`./scripts/prepare-milestones.sh` from the project root. The resulting
`build/boot-fixture` directory is portable to a dedicated x86-64 Intel KVM
host. From that directory, with the [kernel build dependencies](../../README.md#profile-startup-and-memory),
Python 3, e2fsprogs, GNU coreutils, tar, iproute2, unshare and permission to
create an isolated TAP namespace, run the following commands. Supply a local
Firecracker v1.19.0 executable.

```sh
./scripts/build-kernel.sh
./scripts/run-milestones.sh /path/to/firecracker ./results
```

The current build uses the [native API](../intel-api/README.md) for the
supervisor measurements. This runs both pre-boot comparisons, the isolated network check with each
kernel and the timed workloads sequentially. The network check validated
256 UDP round trips of 1,400 bytes on each kernel. It measures correctness
only. The suite uses disposable trusted guests and makes no changes to the
host kernel or global memory policy.
