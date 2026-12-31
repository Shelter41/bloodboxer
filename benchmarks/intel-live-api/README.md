# Unix API latency on a running guest

An Intel Core i7-7700 running Linux 7.1.6 hosted a two-vCPU Linux 6.1.155
guest with 256 MiB RAM. Bloodboxer used Blood 0.0.25 and the host CPU
profile. Firecracker v1.19.0 used its defaults. Both booted the same
kernel, command agent and command line with `clocksource=kvm-clock`.

| GET route | Bloodboxer median | Firecracker median | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: |
| `/` | 113.1 µs | 127.0 µs | 150.0 µs | 149.5 µs |
| `/machine-config` | 86.5 µs | 111.9 µs | 115.7 µs | 153.1 µs |
| `/vm/config` | 91.8 µs | 120.0 µs | 104.9 µs | 153.3 µs |

[All samples and input hashes](live.json) come from one boot per VMM,
Bloodboxer first. Each route had an initial validation read, five warm-ups
and 100 sequential timed requests. Each measurement includes the Python
client, a new Unix connection, the HTTP exchange and JSON decoding.
The p95 is the 95th sorted sample. Bloodboxer had lower medians for all
three queries. Firecracker had a slightly lower p95 on the root route.
This exploratory run measures host queries only. It cannot establish
a speedup across boots or a change in guest command latency. The previous
Bloodboxer build lacked configuration export and the machine PATCH step.

## Functional checks

Both VMMs accepted a pre-boot vCPU change, rejected it after launch, and
rejected live metadata requests without a guest metadata interface. The
test saved a paused guest, resumed it and loaded the same snapshot twice
in new processes of the originating VMM. It checked the legacy memory
path, File backend, dirty tracking and optional advancement of kvm-clock.
The two restores happen at different times. Their clock deltas in the
JSON validate behavior and cannot be compared as restore durations.

In separate boots, the test grew a private ext4 root from 256 to 384 MiB
while running and while paused. Both guests observed the new capacity,
ran resize2fs and passed an offline e2fsck. Bloodboxer additionally
rejected an inode substitution and rebooted from exported JSON.

## Reproduce

Run `./scripts/prepare-milestones.sh` in the checkout with Docker, curl
and cpio. Run the following in the resulting `build/boot-fixture` on
an isolated Linux x86-64 KVM host with Python 3, tar, gzip, e2fsprogs and
a trusted Firecracker v1.19.0 binary.

```sh
BLOOD_THREADS=2 BLOODBOXER_CPU=host ./scripts/test-live-api.py --disk --firecracker ./firecracker > live.json
```

Omit `--disk` to skip the ext4 cases. The [test driver](../../scripts/test-live-api.py)
uses fresh temporary directories and never needs an existing guest disk.
