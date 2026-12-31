# Optional guest memory autoscaling on Intel KVM

Bloodboxer ran a 704 MiB workload from a 512 MiB boot, grew to 1 GiB
and returned to 512 MiB without a host resize request. After release,
its median resident memory was **474 MiB**, about **38% lower** than
the fixed 1 GiB Firecracker control. Both manually resized VMMs released
more resident memory and reached the floor sooner.

## Paired runs

Medians from [four rounds](paired.json), reversing the order each round.
All guests used two vCPUs, the same Linux 6.1.155 kernel, no swap, the same
reporter and initramfs, and `memhp_default_state=online_movable psi=1`.
The host was an Intel Core i7-7700 running Linux 7.1.6. Bloodboxer used
Blood 0.0.25, the native host CPU profile and two Blood threads.

| VMM and memory policy | Workload | Loaded RSS | RSS after release | Device at floor | Guest at floor |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bloodboxer automatic | 2,317 ms | 762 MiB | 474 MiB | 4,167 ms | 4,169 ms |
| Bloodboxer fixed 1 GiB | 2,309 ms | 763 MiB | 763 MiB | — | — |
| Bloodboxer manual | 2,361 ms | 762 MiB | 253 MiB | 95 ms | 100 ms |
| Firecracker fixed 1 GiB | 2,300 ms | 762 MiB | 762 MiB | — | — |
| Firecracker manual | 2,351 ms | 763 MiB | 254 MiB | 179 ms | 211 ms |

Fixed Firecracker guests used the v1.19.0 release. Manual Firecracker
used the [patched v1.19.0 reference](../intel-hotplug/README.md#comparison)
to fit the pool within this host's 39-bit physical address space. The
reference uses the GNU target, thin LTO and an empty seccomp policy.
Firecracker supplied fixed and explicit resize controls. All binary and
fixture hashes are recorded with the samples.

## What the timers include

The [guest workload](../../tests/autoscale-init.c) writes one byte per
4 KiB page and rechecks previous pages as its allocation grows to 416,
656 and 704 MiB. The workload timer starts before any manual growth
request and ends at the final allocation reply. It includes two 750 ms
intervals for demand to build. It excludes boot and subsequent verification.
These small timing differences on a paced workload cannot establish
a general CPU or throughput advantage.

In every automatic trial capacity reached 768 MiB after the first interval
and 1,024 MiB after the second. Growth started at 85% usage, or 70% with
pressure. Below 40% the test used a **one-second delay per reduction**
to exercise repeated shrink decisions. The [example policy](../../examples/memory-autoscaling.json)
uses 30 seconds. Manual controls grew before allocation and requested
the floor immediately after release. They had advance knowledge of both
transitions.

Release timing starts after the guest discards all but 64 MiB with
`MADV_DONTNEED`. Device time includes polling every 25 ms. Guest time
also checks the worker PID, data and Linux memory capacity. RSS sums
`smaps_rollup` for the VMM and direct children. Loaded RSS is measured
after verification. Post-release RSS is sampled at the return to the
floor or immediately after discard in the fixed controls. Logical
capacity and resident memory differ. In particular automatic and manual
growth can touch different amounts of boot RAM before extra blocks are
available. This test does not measure total RAM saved over a VM lifetime.

## Limits and failure tests

Both fixed 512 MiB controls lost the workload to SIGKILL during the
656 MiB stage in all four no-swap trials. All automatic runs finished
with the same worker. A faster allocation can still outrun reporting and
hotplug. Leave headroom for bursts.

Additional checks on Intel verified the following.

- A 640 MiB host cgroup cap blocked growth to 768 MiB. The guest retained
  and verified its 416 MiB working set.
- With no reporter, an enabled policy left a 768 MiB VM unchanged beyond
  the configured idle delay and reported a null sample.
- Native one- and two-vCPU guests and a two-vCPU portable-v2 guest
  preserved the policy on Full and Diff restore. A paused restore had no
  stale sample. Manual resize worked after disable and re-enabling resumed
  automatic control.

## Reproduce

Run `./scripts/prepare-autoscale.sh` in the checkout. Supply the release
and [manual reference](../intel-hotplug/README.md#reproduce) binaries on
an isolated x86-64 KVM host. Run from `build/boot-fixture` with Python 3
and readable process memory statistics. The last check requires systemd
and permission to run a transient unit with a memory limit.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-autoscale.py --firecracker ./firecracker --manual-reference ./firecracker-384 --oom --runs 4 >paired.json
./scripts/test-autoscale.py --check
./scripts/test-autoscale.py --check --vcpus 1
BLOODBOXER_CPU=portable-v2 BLOODBOXER_TSC_KHZ=3600000 ./scripts/test-autoscale.py --check
systemd-run --quiet --collect --wait --pipe --working-directory="$PWD" \
  --setenv=BLOOD_THREADS=2 --setenv=BLOODBOXER_CPU=host -p MemoryMax=640M -p MemorySwapMax=0 \
  "$PWD/scripts/test-autoscale.py" --check-budget
```

See the [setup guide](../../docs/guide.md#optional-memory-autoscaling)
and [benchmark driver](../../scripts/test-autoscale.py).
