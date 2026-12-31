# Intel regression checks for AMD topology support

The new Bloodboxer build, the previous build and Firecracker v1.19.0
each booted Linux with every count from one through eight vCPUs. Pinned
workers made progress on every CPU before pause, after resume and after
a full snapshot was loaded in a fresh process. The previous and current
Bloodboxer builds also read each other's single-vCPU snapshots.

These timings are **Intel only**. All three builds used the same
Intel Core i7-7700, Linux 7.1.6 host, [Linux 6.1.155 guest](../../tests/kernel.sha256),
initramfs, 256 MiB of RAM and one thread per core. Both Bloodboxer
binaries used the Intel no-PMU profile. The previous binary is the one
from the [persistence experiment](../intel-persist/persist-256.json).
Each raw file includes hashes, timing samples and per-worker counters.

## Results

Each cell gives median milliseconds for **Bloodboxer / previous Bloodboxer /
Firecracker**. The [harness](../../scripts/benchmark-smp.py) rotated the
order, discarding one warm-up per binary. Each count has three measured
runs per binary. Separate repeats have nine runs each.

| vCPUs | Start to ready | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: |
| [1](intel-1.json) | 107.03 / 101.97 / 116.20 | 108.89 / 109.64 / 143.30 | 5.66 / 5.88 / 7.97 |
| [2](intel-2.json) | 111.38 / 113.49 / 112.33 | 110.02 / 110.04 / 142.95 | 6.82 / 6.59 / 7.42 |
| [3](intel-3.json) | 115.25 / 115.26 / 125.02 | 97.76 / 105.94 / 140.99 | 6.50 / 6.85 / 6.89 |
| [4](intel-4.json) | 160.59 / 123.61 / 125.03 | 106.14 / 117.46 / 157.63 | 5.85 / 7.57 / 8.86 |
| [5](intel-5.json) | 169.85 / 170.28 / 182.62 | 108.67 / 105.84 / 145.66 | 7.65 / 8.86 / 8.65 |
| [6](intel-6.json) | 152.18 / 162.26 / 180.36 | 119.11 / 108.96 / 147.42 | 8.14 / 7.84 / 8.55 |
| [7](intel-7.json) | 161.14 / 144.72 / 182.85 | 123.14 / 110.92 / 149.73 | 8.20 / 178.44 / 9.27 |
| [8](intel-8.json) | 196.31 / 174.24 / 174.46 | 112.57 / 110.56 / 153.66 | 9.50 / 9.87 / 10.62 |
| [4 repeat](repeat-4.json) | 149.69 / 146.19 / 143.38 | 104.38 / 108.19 / 148.72 | 6.95 / 6.92 / 7.26 |
| [8 repeat](repeat-8.json) | 160.56 / 157.87 / 184.12 | 113.60 / 115.08 / 149.56 | 8.35 / 12.58 / 9.96 |

Start runs from the API start request until the guest agent signals
readiness. Full snapshot covers the save request with all workers paused.
Resume starts after the new process has loaded the snapshot in a paused
state and ends at the first successful serial ping. It excludes load time.

Bloodboxer saved faster than Firecracker at every CPU count in this run.
Startup was mixed. At eight vCPUs the order reversed on the repeat.
At four vCPUs Firecracker started faster in both series. Variation across
runs makes small differences between Bloodboxer builds inconclusive.

## Reproduce

Run `./scripts/prepare-milestones.sh` in the source tree. On an isolated
KVM host, run the following from the prepared fixture with absolute paths
to the executables. Use a previous build that supports the host CPU, or
omit it from the first command and omit the baseline argument below.

```sh
./scripts/test-smp.sh --record results "$FIRECRACKER" "$PREVIOUS"
export BLOODBOXER_CPU=$(./scripts/detect_cpu.py) BLOOD_THREADS=2
for n in 4 8; do
    ./scripts/benchmark-smp.py --firecracker "$FIRECRACKER" --baseline "$PREVIOUS" \
        --vcpus "$n" --runs 9 > "results/repeat-$n.json"
done
```

The [synthetic AMD test](../../docs/development.md#multiple-vcpus) checks
the guest-visible CPU layout separately. [Native AMD checks](../../docs/amd-kvm.md)
cover compatibility only.
