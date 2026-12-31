# Portable CPU profile on Intel KVM

This measures the cost of choosing the portable profile on a single Intel
Core i7-7700 with Linux 7.1.6. The [cross-host tests](../../docs/portable.md)
separately check whether a guest actually resumes on a different CPU.
No AMD timings or network transfer times are included.

Each cell gives median milliseconds for **Bloodboxer portable-v1 /
previous Bloodboxer intel-no-pmu / Firecracker v1.19.0**. All three used
the same Linux 6.1.155 guest, 256 MiB, serial initramfs and one thread
per virtual core. The previous build is `ec1fb7b`. The test rotated the
order and discarded one warm-up per binary before five measured trials.
The JSON files contain hashes, individual samples and per-CPU counters.

| vCPUs | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: |
| [1](load-1.json) | 99.91 / 102.11 / 122.30 | 108.87 / 109.20 / 135.29 | 5.90 / 5.61 / 7.89 |
| [2](load-2.json) | 226.32 / 115.00 / 125.89 | 107.39 / 109.40 / 141.01 | 6.71 / 6.80 / 6.80 |
| [8](load-8.json) | 293.17 / 167.19 / 181.35 | 103.86 / 114.07 / 149.74 | 11.61 / 10.16 / 10.87 |

The start interval covers the API start request through guest readiness.
The portable profile started faster at one vCPU and slower at two and
eight. The extra SMP boot time was consistent across the five trials.
A [follow-up comparison](../intel-deadline/README.md) shows how the
deadline timer in `portable-v2` reduced this cost.

Each vCPU ran a pinned counter loop. Full snapshot covers the API save
while paused. Resume starts after a fresh process has already loaded
the snapshot paused and ends at the first successful serial ping. At
eight vCPUs two portable replies took over 180 ms, as did one native
reply. Five samples cannot characterize tail latency.

## Reproduce

Run `./scripts/prepare-milestones.sh` in the source tree. On a dedicated
Intel KVM host run the following from the fixture directory with paths
to the previous and reference binaries. Leave other machine settings unset.

```sh
export BLOODBOXER_CPU=portable-v1 BLOOD_THREADS=2
for n in 1 2 8; do
    ./scripts/benchmark-smp.py --baseline "$PREVIOUS" --baseline-cpu intel-no-pmu \
        --firecracker "$FIRECRACKER" --vcpus "$n" --runs 5 > "load-$n.json"
done
```
