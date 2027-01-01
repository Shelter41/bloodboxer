# Firecracker API compatibility

Bloodboxer targets the [Firecracker v1.19.0 Unix HTTP API](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/firecracker/swagger/firecracker.yaml).
It cannot yet replace Firecracker for arbitrary clients. Check the operations
and limits below before pointing a client at the [control socket](guide.md#snapshots-and-the-control-api).
Snapshot files are specific to each VMM. This table describes direct API
use. The [optional jail](../SECURITY.md) further restricts peer credentials,
host paths, TAP configuration and restore ordering. The jailed
[prepare and activate endpoints](guide.md#single-use-prepared-clones)
are Bloodboxer extensions outside the 45-operation compatibility count.

**Supported** means the operation works for Bloodboxer instances.
**Partial** means a real operation works with the restrictions listed.
**Missing** includes endpoints that only return the expected error for
absent devices. A response match on an error path never counts as support.

| Method and path | Status | Behavior or gap |
| --- | --- | --- |
| `GET /` | Supported | ID, implementation, build version and current state. |
| `GET /version` | Supported | Reports the Firecracker API target. Use GET / or --version for Bloodboxer's identity. |
| `GET /vm/config` | Partial | Exports configured boot resources. Restore lacks the original boot paths and device settings. |
| `PUT /actions` | Partial | InstanceStart only. No SendCtrlAltDel or FlushMetrics. |
| `PATCH /vm` | Partial | Running to Paused and Paused to Resumed. Repeated transitions can fail. |
| `GET /machine-config` | Partial | Current vCPUs, memory, dirty logging, page hint and fixed topology defaults. |
| `PUT /machine-config` | Partial | 1–8 vCPUs, 256–16384 MiB, no SMT or hotplug ports. None or Transparent pages. |
| `PATCH /machine-config` | Partial | Same limits. Pre-boot changes preserve omitted settings. |
| `PUT /boot-source` | Partial | Linux ELF kernel, optional boot arguments. Choose one initrd or one root drive at launch. |
| `PUT /cpu-config` | Missing | No custom CPUID or MSR templates via HTTP. |
| `PUT /drives/{drive_id}` | Partial | One writable synchronous root drive. Unsafe and Writeback are accepted, both expose flush. No queue or rate tuning. |
| `PATCH /drives/{drive_id}` | Partial | Refresh capacity on the same path and inode while running or paused. No replacement or rate updates. |
| `DELETE /drives/{drive_id}` | Missing | No hot removal. |
| `PUT /network-interfaces/{iface_id}` | Partial | One TAP and an optional fixed unicast MAC. No custom MTU or rate limiters. |
| `PATCH /network-interfaces/{iface_id}` | Missing | No network rate updates. |
| `DELETE /network-interfaces/{iface_id}` | Missing | No hot removal. |
| `PUT /vsock` | Partial | CID 3 and one guest-initiated stream on port 5000. |
| `GET /mmds` | Partial | Host store before boot and during operation with MMDS enabled. |
| `PUT /mmds` | Partial | JSON replacement before boot or with MMDS enabled. 51,200-byte serialized limit. |
| `PATCH /mmds` | Partial | JSON merge patch after initial PUT, including while paused or running with MMDS enabled. |
| `PUT /mmds/config` | Partial | [V2](guide.md#networked-clones), one configured interface, default IPv4 address, one token and one bootstrap client at a time. JSON reads only. |
| `PUT /snapshot/create` | Partial | Paused serial guests, Full or dirty-tracked Diff. Includes memory hotplug. TAP requires synchronous Full. No vsock saves. |
| `PUT /snapshot/load` | Partial | Bloodboxer File backend or legacy mem_file_path. One disk override. A networked snapshot requires one matching network override. No UFFD or pmem overrides. |
| `PUT /logger` | Missing | No configurable log sink. |
| `PUT /metrics` | Missing | No Firecracker metrics sink. |
| `PUT /serial` | Missing | Built-in UART only. |
| `PUT /entropy` | Missing | No virtio-rng. |
| `PUT /hotplug/memory` | Partial | [Configure a pool](guide.md#resize-guest-memory-live) before boot. 2 MiB blocks, 128 MiB slots, 16 GiB combined ceiling. |
| `GET /hotplug/memory` | Supported | Reports block, slot, pool, requested and plugged sizes while running or paused. |
| `PATCH /hotplug/memory` | Partial | Set the pool target in 2 MiB steps. Lower targets request best-effort unplug down to boot RAM. Disable autoscaling before manual changes. |
| `PUT /balloon` | Partial | [Free-page reporting](guide.md#return-free-pages-to-the-host) at a zero target only. Configure before boot. |
| `GET /balloon` | Partial | Returns the reporting configuration before and after boot and on restore. |
| `PATCH /balloon` | Missing | No balloon target changes. |
| `GET /balloon/statistics` | Missing | No statistics. |
| `PATCH /balloon/statistics` | Missing | No polling interval. |
| `PATCH /balloon/hinting/start` | Missing | No free page hinting. |
| `GET /balloon/hinting/status` | Missing | No hinting status. |
| `PATCH /balloon/hinting/stop` | Missing | No hinting control. |
| `PUT /pmem/{id}` | Missing | No persistent memory devices. |
| `PATCH /pmem/{id}` | Missing | No persistent memory updates. |
| `DELETE /pmem/{id}` | Missing | No persistent memory removal. |
| `PUT /device-passthrough/{id}` | Missing | No device passthrough. |
| `DELETE /device-passthrough/{id}` | Missing | No passthrough removal. |
| `PUT /enclave` | Missing | No enclave configuration. |
| `GET /enclave` | Missing | No enclave state. |

## How to verify

- Run `./scripts/check-api-coverage.py` to check the operation inventory offline.
  Add `--schema /path/to/firecracker.yaml` to verify it against the pinned
  upstream file. This checks method and path coverage of this document only.
- [Pre-boot tests](../scripts/check-reference.py) compare HTTP status and parsed
  JSON on two clean processes per binary. They normalize the implementation
  name and build version, retaining instance ID and state.
- [Clone tests](../benchmarks/intel-clones/README.md) check replacement TAPs, token invalidation, guest metadata, fixed MAC and per-clone command replies.
- [Live tests](../scripts/test-live-api.py) exercise two-vCPU Linux guests,
  pause, restore, disk growth and selected error paths. See the
  [measurements and reproduction steps](../benchmarks/intel-live-api/README.md).

The supervisor closes each connection after one request. Request limits and
some validation errors differ. Bloodboxer-specific
[automatic hibernation and wake](guide.md#automatic-hibernation),
[GET and PUT /memory-reservation](guide.md#elastic-sandbox-reservations),
[GET /memory-reclamation](guide.md#return-free-pages-to-the-host),
[GET and PUT /memory-autoscaling](guide.md#optional-memory-autoscaling),
[paired disk and RAM checkpoints](guide.md#paired-disk-and-ram-checkpoints),
[paused disk capture via PUT /snapshot/disk](guide.md#copy-on-write-disks),
asynchronous snapshots,
working set profiles and incremental restore options are outside this inventory.
