# Features and limits

What Bloodboxer supports today, with the limits that apply and a test
report where there is one. It remains a developer alpha. See the
[security model](../SECURITY.md) before running anything untrusted.

| Component | Current support |
| --- | --- |
| Host isolation | Linux seccomp filters are on by default. The [optional systemd launcher](../SECURITY.md#run-a-jailed-api) adds unprivileged execution, private namespaces, resource limits and TAP filtering. [Tests and timings](../benchmarks/intel-security/README.md). Independent review pending. |
| Machine | [1–8 vCPUs and 256 MiB to 16 GiB of RAM](guide.md#boot-linux). Tested on Intel Core i7-7700 and [AMD Ryzen 7 3700X](amd-kvm.md) with KVM. Multiple vCPUs require an SMP guest with ACPI. |
| CPU scheduling | [Opt-in host CPU bursts](guide.md#adaptive-host-cpu-budget) for a delegated cgroup with a finite ceiling, plus boot-time sizing and guest CPU hotplug. |
| Live memory resize | [Grow and shrink](guide.md#resize-guest-memory-live) Linux guests with virtio-mem. Tested [growth to 16 GiB](../benchmarks/intel-hotplug/README.md) and [8 → 4 → 2 → 8 GiB](../benchmarks/intel-memory-resize/README.md) without a reboot. |
| Free-page reporting | [Opt in](guide.md#return-free-pages-to-the-host) to let Linux return unused pages to the host while keeping the same guest RAM size. [Host PSS fell from 823 to 141 MiB](../benchmarks/intel-reclaim/README.md) after the guest freed 704 MiB. |
| Automatic hibernation | [Idle, suspend and hibernate](guide.md#automatic-hibernation) on configurable timers. Release the VM process and wake through the API or serial input pipe. Opt-in for non-jailed guests without vsock or dirty tracking. |
| Elastic reservations | [One profile](guide.md#elastic-sandbox-reservations) combines the boot guarantee, burst limit, autoscaling and free-page reporting. [Continuous growth and 50 concurrent bursts](../benchmarks/intel-bursts/README.md). |
| Host memory pool | [Share a budget](guide.md#share-a-host-memory-budget) across standalone VMs. Reserve minimums, admit bursts and reclaim idle capacity under pressure. [Four-VM comparison](../benchmarks/intel-pool/README.md). |
| Memory autoscaling | [Opt in](guide.md#optional-memory-autoscaling) to grow under pressure and release RAM after a quiet period. Requires a guest reporter. [Test results](../benchmarks/intel-autoscale/README.md). |
| Linux boot | Uncompressed ELF kernel with an [initramfs](guide.md#boot-linux) or a [writable ext4 root disk](guide.md#boot-a-writable-root-disk). |
| Storage | One virtio-block drive with read, write, flush and online capacity growth. [Copy-on-write disk clones](guide.md#copy-on-write-disks) on reflink-capable filesystems. |
| Guest I/O | Serial console or one guest-initiated [virtio-vsock stream](guide.md#persistent-virtio-vsock-stream) to host port 5000. [Optional request multiplexing](guide.md#persistent-command-channel) for trusted agents. |
| Networking | One [virtio-net interface](guide.md#guest-networking) with a host TAP, optional fixed MAC and [V2 guest metadata](guide.md#networked-clones). |
| Prepared clones | [Claim a paused jail once](guide.md#single-use-prepared-clones) with fresh V2 metadata, a private writable disk and disposable storage. Optional [combined identity and metadata delivery](guide.md#combined-activation-and-batch-clients) and batched claims. |
| Paired checkpoints | [Capture RAM and disk together](guide.md#paired-disk-and-ram-checkpoints) and restore with a fresh writable disk. [50 networked elastic clones](../benchmarks/intel-checkpoint/README.md) reached a verified reply in 141 ms median versus 166 ms on Firecracker. |
| Snapshots | [Portable Intel ↔ AMD snapshots](portable.md) (experimental), sparse full snapshots, [bounded background copy finalization](guide.md#finalizing-a-background-copy), [incremental saves](guide.md#incremental-snapshots) and private file-backed restore for paused serial guests. [Resized VMs](../benchmarks/intel-hotplug-snapshots/README.md) support synchronous saves. Networked guests support synchronous Full saves with a replacement TAP on restore. Vsock saves remain unsupported. |
