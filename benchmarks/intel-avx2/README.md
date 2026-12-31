# Portable AVX2 on Intel KVM

The [runner](../../scripts/benchmark-smp.py) rotated four configurations
on an Intel Core i7-7700 with Linux 7.1.6. All three Bloodboxer profiles
used the same executable built with Blood 0.0.25. Firecracker v1.19.0
served as the reference. Each fresh VM booted the same Linux 6.1.155
guest with 256 MiB, one thread per core and a serial initramfs.

Each row reports median milliseconds across seven trials per configuration
after discarding a warm-up. Lower is faster. The JSON files contain
per-trial values, binary hashes and vCPU progress checks.

Compared with portable v2, portable AVX2 reduced byte search time by
26–29% across the three VM sizes. At two vCPUs it finished within
0.5 ms of Firecracker and 2.5 ms behind native Bloodboxer. The gzip
medians differed by less than 1 ms at each size.

Eight-vCPU resume was inconsistent. Two AVX2 replies and four v2
replies exceeded 180 ms. Native Bloodboxer had one 179 ms reply.
All seven Firecracker replies were below 14 ms. Seven runs are too
few to estimate tail percentiles or attribute those delays to AVX2.

## [1 vCPU](load-1.json)

| Configuration | Byte search | gzip | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Portable AVX2 | 35.51 | 82.10 | 100.79 | 108.57 | 5.57 |
| Portable v2 | 47.82 | 81.94 | 99.86 | 108.19 | 5.59 |
| Native | 33.15 | 81.99 | 127.99 | 109.60 | 5.43 |
| Firecracker | 32.67 | 81.14 | 115.98 | 135.04 | 7.37 |

## [2 vCPUs](load-2.json)

| Configuration | Byte search | gzip | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Portable AVX2 | 35.98 | 82.30 | 116.56 | 84.90 | 6.68 |
| Portable v2 | 48.82 | 82.18 | 115.31 | 107.20 | 6.33 |
| Native | 33.48 | 81.98 | 137.36 | 109.41 | 6.36 |
| Firecracker | 35.52 | 81.65 | 117.00 | 134.95 | 7.89 |

## [8 vCPUs](load-8.json)

| Configuration | Byte search | gzip | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Portable AVX2 | 36.13 | 83.39 | 214.56 | 95.98 | 8.88 |
| Portable v2 | 50.75 | 83.39 | 207.76 | 101.00 | 180.41 |
| Native | 34.05 | 82.78 | 196.42 | 98.41 | 11.05 |
| Firecracker | 33.08 | 82.90 | 191.12 | 140.79 | 11.30 |

## Measurement boundaries

The guest measured two single-threaded jobs from fork to exit. It
verified a 32 MiB synthetic log with `gzip -t`, then searched 2 GiB
with libc `memchr` using 2,048 passes over a 1 MiB buffer. Each search
had to find the last byte. The [helper](../../tests/scan.c) detected
AVX2 on all configurations except portable v2. Several features change
together, including BMI2. These timings do not isolate one instruction.

Start covers the API start request through guest readiness. After the
two jobs, pinned workers ran on all vCPUs. Save covers full snapshot
creation while paused. Resume covers the resume request through the
first serial reply after a fresh process loaded the snapshot paused.
These timings exclude file transfer and disk copying. See the separate
[register and disk tests](../../docs/portable.md) for cross-vendor validation.

## Reproduce

Run `./scripts/prepare-commands.sh` from the source directory. Use the
resulting `build/boot-fixture` on a dedicated Intel KVM host. Set
`FIRECRACKER` to the absolute path of the reference executable and
leave other machine settings unset.

```sh
export BLOODBOXER_CPU=portable-avx2 BLOOD_THREADS=2
for n in 2 1 8; do
    ./scripts/benchmark-smp.py --baseline ./bloodboxer --baseline-cpu host \
        --compare-cpu portable-v2 --firecracker "$FIRECRACKER" --throughput \
        --vcpus "$n" --runs 7 > "load-$n.json"
done
```
