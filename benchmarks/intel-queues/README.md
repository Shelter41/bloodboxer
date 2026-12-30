# Virtio queue allocation checks

The [queue tests](../../queue_tests.blood) run Bloodboxer's production
block, vsock and network handlers over in-memory Blood services. Scratch
buffers, descriptor lists and ring storage have fixed capacities. Test
wrappers set a zero heap allocation budget. The tests also compare Blood
allocation counters before and after the operations.

All six new tests passed on macOS arm64 and Linux x86-64 with Blood 0.0.25.
As a negative control, restoring the old two-byte heap vector in the queue
head reader in a disposable source copy caused all six tests to fail.
Five hit the budget trap and one caught the counter change. The checks cover
the exercised Blood paths. They exclude fixture setup, host allocation inside
native calls and unrelated VM exits.

## Hardware comparison

Intel Core i7-7700, Linux 7.1.6 host, KVM, one vCPU, 256 MiB, Linux 6.1.155
guest with a writable Ubuntu ext4 root. Both Bloodboxer versions used the
default CPU and memory profiles. The baseline is the native API build
identified in [the previous report](../intel-api/paired.json). Firecracker
v1.19.0 ran as a reference with the same guest inputs. The scripts rotated
the three binaries' order. Input hashes are in the JSON files.

[Disk throughput](block.json) is the median MiB/s from 12 measured boots per
binary after one warm-up. Each pass transfers 8 MiB at one request at a time
using guest O_DIRECT. Writes include one fdatasync at the end of the pass.
The backing image was in tmpfs. These results describe the virtual I/O path
with host caching and do not measure physical storage durability.

| Transfer | Previous | Fixed buffers | Firecracker |
| --- | ---: | ---: | ---: |
| 4 KiB write | 89.83 | 90.29 | 80.20 |
| 4 KiB read | 105.31 | 106.09 | 91.71 |
| 128 KiB write | 1948.94 | 1948.61 | 1849.05 |
| 128 KiB read | 2285.41 | 2289.22 | 2108.55 |

[Warm vsock commands](commands.json) are pooled median round trips in
microseconds. Each binary ran six boots and 200 measured requests per case
per boot after ten warm-ups. The host verifies output for the fixed builtin.

| Request | Previous | Fixed buffers | Firecracker |
| --- | ---: | ---: | ---: |
| Ping | 92.94 | 91.72 | 82.88 |
| /bin/true with short acknowledgement | 511.66 | 510.67 | 502.67 |
| Fresh shell echo | 646.56 | 645.70 | 651.77 |
| Reused shell echo | 109.14 | 107.88 | 135.62 |

Disk medians moved by less than 1%. Ping fell by 1.22 µs, less than the
variation between boots. There is no clear end-to-end speedup here. The
demonstrated benefit is a testable allocation limit for the device code.
Two isolated TAP tests also verified 256 UDP round trips each, and the vsock
test completed 65,537 exchanges to exercise ring index wrap.

## Reproduce

Run `./scripts/test.sh` for the allocation checks. For the hardware tests,
use `./scripts/prepare-milestones.sh` and the [KVM test prerequisites](../intel-milestones/README.md#reproduce).
From the prepared directory on the test host, supply a previous Bloodboxer
binary with the same device CLI and a local Firecracker v1.19.0 executable.

```sh
./scripts/benchmark-block.py --baseline ./before --firecracker ./firecracker --runs 12
./scripts/benchmark-commands.py --baseline ./before --transport vsock --disk \
    --firecracker ./firecracker --boots 6 --count 200 --worker
./scripts/benchmark-commands.py --transport vsock --firecracker ./firecracker \
    --wrap-test --boots 1 --count 1
```
