# Network restore to first command reply

![Median launch to first command reply for one, ten and twenty-five simultaneous restores](../../.github/assets/intel-clones.png)

Each VMM restored its own template **432 times** across 12 rounds per group
size. At 25 simultaneous restores, Bloodboxer took **29.0% less time** to
return the first command result. Most of the difference appeared before
the command was sent. Firecracker ran the command itself slightly faster
at both 10 and 25 clones.

## One vCPU per guest

Time from VMM launch to verified command reply in milliseconds.
Each sample represents one clone. The p95 is the nearest rank, which is the
maximum for the 12 single-clone samples. Guests in a group share host load.

| Concurrent clones | Samples per VMM | Bloodboxer median | Firecracker median | Bloodboxer p95 | Firecracker p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 12 | 30.57 | 39.10 | 31.72 | 46.35 |
| 10 | 120 | 47.20 | 66.01 | 58.87 | 81.40 |
| 25 | 300 | 51.33 | 72.29 | 69.18 | 97.48 |

The other medians below use milliseconds except for proportional set size (PSS).
The API and network columns start at process launch. Load and command measure
individual operations. The columns overlap.

| Clones | VMM | API ready | Load paused | Network ready | Command | PSS per clone (KiB) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Bloodboxer | 3.08 | 11.07 | 25.78 | 4.58 | 15,718 |
| 1 | Firecracker | 3.14 | 12.13 | 33.98 | 4.65 | 22,512 |
| 10 | Bloodboxer | 5.09 | 15.63 | 40.74 | 6.51 | 3,447 |
| 10 | Firecracker | 5.64 | 18.84 | 59.72 | 6.05 | 4,843 |
| 25 | Bloodboxer | 5.97 | 26.66 | 47.62 | 2.87 | 2,414 |
| 25 | Firecracker | 7.80 | 30.90 | 68.92 | 2.68 | 3,653 |

A smaller [two-vCPU check](smp.json) ran two rounds. With four concurrent
clones, Bloodboxer took 41.00 ms and Firecracker 40.47 ms to first reply.
That sample is too small to rank the VMMs.

## Method

The [harness](../../scripts/benchmark-clones.py) ran on an Intel Core
i7-7700 with 62 GiB available to Linux 7.1.6, KVM, tmpfs and warm files.
Both VMMs used the same Linux 6.1.155 guest, static [test init](../../tests/clone-init.c),
256 MiB, boot arguments, fixed MAC and unrouted TAP setup. Bloodboxer used
Blood 0.0.25, two runtime threads and the intel-no-pmu profile. The reference
was unmodified Firecracker v1.19.0. [Raw samples](paired.json) include binary,
guest and kernel SHA-256 hashes. The single template save per VMM is a setup
measurement only.

1. Boot each template, obtain a V2 token and exchange UDP packets to exercise
   both queues. Pause, save a Full snapshot, then resume and stop the source.
2. Run an untimed restore for each VMM, including a live metadata patch
   larger than one TCP segment. Bloodboxer also rejects a missing TAP override
   and an incorrect interface ID before retrying on the same socket.
3. Alternate VMM order by round. Prepare independent network namespaces and
   TAPs before the timer. Release all workers together. Each worker times
   its own VMM launch through the first successful GET / and loads paused.
4. Verify an empty metadata store, put a unique identity, resume and signal
   the guest over serial. The guest checks that the template token gets HTTP
   401, obtains a new token and reads /meta-data. Its first UDP datagram
   establishes network readiness. The host checks the identity.
5. The host sends a fixed UDP command. PID 1 forks, executes a fixed probe,
   waits for exit zero and replies with the identity. The timer stops at reply
   receipt. The host verifies the peer and identity before accepting the sample.
6. Keep the whole group alive while reading smaps_rollup for each VMM and
   its child processes. PSS apportions shared mappings. It excludes kernel
   allocations, network namespaces and the test harness. It cannot predict
   total host capacity or memory after a guest starts writing private pages.

These times exclude provisioning, real storage, external routing and a
production agent. Separate namespaces isolate the test networks. This test
does not establish tenant security or continuity of open connections.

## Reproduce

Run `./scripts/prepare-net.sh` in the source checkout. Copy the generated
`build/boot-fixture` to an isolated Linux x86-64 KVM machine with Python
3.11+, iproute2, /dev/net/tun and permission to create network namespaces
and TAPs. From that directory, point FIRECRACKER at the reference executable.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=intel-no-pmu
./scripts/benchmark-clones.py --firecracker "$FIRECRACKER" --rounds 12 > paired.json
./scripts/benchmark-clones.py --firecracker "$FIRECRACKER" --vcpus 2 --counts 1 4 --rounds 2 > smp.json
```

Add `--check-config` for a separate, untimed Bloodboxer boot and restore
using a configuration file with the network device and a 128 MiB memory pool.
