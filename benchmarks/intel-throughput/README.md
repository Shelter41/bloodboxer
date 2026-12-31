# Portable CPU workload comparison

Does hiding AVX2 slow down real guest work? We ran two single-threaded
workloads on an Intel Core i7-7700 with Linux 7.1.6. Each cell gives
median milliseconds for **Bloodboxer portable-v2 / Bloodboxer host /
Firecracker v1.19.0**. Lower is faster. Both Bloodboxer runs used the
same executable. All three used the same Linux 6.1.155 guest, 256 MiB,
serial console, initramfs and one thread per core.

| vCPUs | gzip | Byte search | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: | ---: | ---: |
| [1](load-1.json) | 82.02 / 81.91 / 81.14 | 47.82 / 34.25 / 35.14 | 100.08 / 122.59 / 114.06 | 110.76 / 107.98 / 138.07 | 5.63 / 5.58 / 7.60 |
| [2](load-2.json) | 82.24 / 82.01 / 81.58 | 50.16 / 33.51 / 35.40 | 116.05 / 132.06 / 116.35 | 109.50 / 84.31 / 142.84 | 6.54 / 6.01 / 7.32 |
| [8](load-8.json) | 83.47 / 83.00 / 83.29 | 50.49 / 36.44 / 35.84 | 193.22 / 179.04 / 185.30 | 101.58 / 99.19 / 141.56 | 10.67 / 9.20 / 9.36 |

At two vCPUs, portable gzip time was within 1% of both other runs.
The byte search took 50% longer than native Bloodboxer and 42% longer
than Firecracker. The scan helper reported AVX2 in the native and
Firecracker guests and no AVX2 in the portable guests. The profiles
also differ in other CPU features. This comparison cannot attribute
the whole difference to a single instruction set.

The [guest](../../tests/command-init.c) measured from before fork
through process exit with its monotonic clock. Each VM ran both jobs
once before the pinned CPU workers started.

- `gzip -t` decompressed and verified the CRC of 32 MiB of repeated
  synthetic HTTP log lines. The compressed input was in the initramfs.
- The [search helper](../../tests/scan.c) used libc to find a newline at
  the end of a 1 MiB buffer 2,048 times. The 2 GiB total counts repeated
  searches of the same cache-resident bytes. A volatile function pointer
  kept the compiler from collapsing the searches into one call.

The [runner](../../scripts/benchmark-smp.py) rotated configurations and
discarded one warm-up per configuration before seven measured trials.
Host timings cover the start request through guest readiness, full
snapshot creation while paused and resume through the first serial reply
after loading paused in a new process. The JSON files include all samples,
guest CPU flags, progress counters and SHA-256 hashes. The measured
workloads ran before snapshot creation, so the timings should be compared
within this report. [Cross-host validation](../../docs/portable.md) ran separately.

## Reproduce

Run `./scripts/prepare-commands.sh` from the source tree. From
`build/boot-fixture` on an isolated Intel KVM host, set `FIRECRACKER` to
the absolute path of the reference executable. Leave machine overrides unset.

```sh
export BLOODBOXER_CPU=portable-v2 BLOOD_THREADS=2
for n in 2 1 8; do
    ./scripts/benchmark-smp.py --baseline ./bloodboxer --baseline-cpu host \
        --firecracker "$FIRECRACKER" --throughput --vcpus "$n" --runs 7 > "load-$n.json"
done
```
