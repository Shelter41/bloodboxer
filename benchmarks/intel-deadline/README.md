# Portable guest startup with the deadline timer

On an Intel Core i7-7700, enabling the TSC deadline timer in
`portable-v2` cut median two-vCPU startup by 48% compared with
`portable-v1`. Firecracker still reached readiness 3.6 ms sooner at
two vCPUs and 11.7 ms sooner in the eight-vCPU repeat.

Each cell shows median milliseconds for **Bloodboxer portable-v2 /
Bloodboxer portable-v1 / Firecracker v1.19.0**. Both Bloodboxer profiles
used the same executable. The host ran Linux 7.1.6. Each VM used Linux
6.1.155, 256 MiB, a serial console, an initramfs and one thread per core.
The [benchmark](../../scripts/benchmark-smp.py) rotated the order,
discarded one warm-up per configuration and measured five runs each.
The separate eight-vCPU repeat used twelve measured runs per configuration.
The linked JSON files include hashes, individual timings and per-CPU counters.

| vCPUs | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: |
| [1](load-1.json) | 99.34 / 99.51 / 116.39 | 107.08 / 110.07 / 136.04 | 6.08 / 5.74 / 7.78 |
| [2](load-2.json) | 115.67 / 223.06 / 112.03 | 106.50 / 105.17 / 140.66 | 7.06 / 6.72 / 7.95 |
| [8](load-8.json) | 217.53 / 298.87 / 190.78 | 115.66 / 105.87 / 149.08 | 22.91 / 10.59 / 13.90 |
| [8 repeat](repeat-8.json) | 196.27 / 295.56 / 184.60 | 113.93 / 101.27 / 149.49 | 10.82 / 11.65 / 11.08 |

Start covers the API start request through guest readiness. Each vCPU
then ran a pinned counter loop. Snapshot covers the full save request
while paused. Resume starts after a fresh process has loaded the
snapshot paused and ends at the first successful serial ping. These
intervals exclude disk copies and transfer time. See the separate
[hardware transfer checks](../../docs/portable.md) for writable disks
and Intel ↔ AMD restores.

The eight-vCPU median hides slow replies. In the repeat, three v2
replies took 179–187 ms, one v1 reply took 194 ms and the slowest
Firecracker reply took 25 ms. The sample size is too small to estimate
a reliable tail percentile.

## Reproduce

Run `./scripts/prepare-milestones.sh` in the source tree. From the
resulting `build/boot-fixture` directory on a dedicated Intel KVM host,
set `FIRECRACKER` to the absolute path of the reference executable and
leave other machine settings unset.

```sh
export BLOODBOXER_CPU=portable-v2 BLOOD_THREADS=2
for n in 2 8 1; do
    ./scripts/benchmark-smp.py --baseline ./bloodboxer --baseline-cpu portable-v1 \
        --firecracker "$FIRECRACKER" --vcpus "$n" --runs 5 > "load-$n.json"
done
./scripts/benchmark-smp.py --baseline ./bloodboxer --baseline-cpu portable-v1 \
    --firecracker "$FIRECRACKER" --vcpus 8 --runs 12 > repeat-8.json
```
