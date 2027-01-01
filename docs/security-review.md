# Independent review brief

**Status — awaiting an independent reviewer.** The current evidence comes
from implementation tests on disposable machines. It does not certify
isolation. Keep customer workloads off this build.

Start with the [security model](../SECURITY.md), [host ABI boundary](development.md#linux-abi-checks-and-remaining-native-code)
and [hardware results](../benchmarks/intel-security/README.md).
Review the changes from [f30ac19](https://github.com/Shelter41/bloodboxer/commit/f30ac19c943d177f4ddf035a191fceaebb0561c7)
and the existing code they call. Use synthetic fixtures on an isolated
Linux x86-64 KVM machine. Treat images, host identifiers, credentials,
tokens, seeds and memory dumps as confidential.

## Questions to resolve

| Boundary | Code and evidence | Review decision |
| --- | --- | --- |
| Filter lifecycle | [Policy](../seccomp.blood), [ABI](../kvm_linux.c), [workers](../smp_linux.h), [writer](../persist.h), [filter tests](../security_tests.blood) | Check ABI checks, jump targets, inheritance, TSYNC, per-thread coverage, errno handling and whether each allowed operation is needed. The supervisor must allow its future child to initialize. |
| Host containment | [Launcher](../scripts/run-jailed.sh), [checks](../jail.blood) | Verify trusted staging, private mounts, device rules, inherited descriptors, environment, process credentials, UID reuse, reboot cleanup and controller availability. Review both clean and abnormal shutdown. |
| Guest I/O | [Virtio](../virtio.blood), [disk](../block.blood), [network](../net.blood), [vsock](../vsock.blood), [queue tests](../queue_tests.blood) | Review range arithmetic, DMA under hot-unplug, synchronization, completion ordering, coverage and bounded resource use. Include the fast path and the native memory copy boundary. |
| Control plane | [Peer validation](../supervisor.blood), [HTTP](../api.blood), [configuration](../api_config.blood) | Review who can connect, path validation across nested inputs, request limits, configuration rollback, and cleanup when one process exits. |
| Snapshots | [State](../snapshot.blood), [finalization](../precopy.blood), [checkpoints](../checkpoint.blood), [disk clones](../cow.blood) | Verify trusted provenance, matching generations, exclusive writers, isolation of mutable storage and RAM, crash consistency, upgrades and rollback. Validate storage quotas separately. |
| Clone bootstrap | [Batch client](../activation.blood), [V2 metadata](../mmds.blood), [network state](../network_snapshot.blood), [guest helper](../guest/identity/main.blood) | Verify token renewal, one-time secret delivery, guest reseed, machine ID changes, credential lifecycle and the guest readiness barrier. Require application-specific key and PRNG handling. |
| Operations | [Native tests](../scripts/test.sh), [isolation tests](../scripts/test-security.py), [I/O test](../scripts/test-jail-io.sh) | Repeat on each proposed kernel, toolchain, storage stack and CPU vendor. Check actual cgroup enforcement under pressure, independent network controls and cleanup of stale resources. |

### Follow-up scope for single-use jails

Review the [prepared clone lifecycle](guide.md#single-use-prepared-clones)
and [hardware evidence](../benchmarks/intel-isolated/README.md) separately
from the original isolation candidate. Check offline generation ownership,
the read-only bind, path validation, activation races, failure between
resume and acknowledgement, and cleanup when the controller itself dies.
The original review archive predates these changes.

## Evidence and open risks

- The automated suite includes a deterministic 2,048-case descriptor
  mutation test against in-memory disk, network and vsock services.
  This is bounded regression coverage. Continuous coverage-guided fuzzing,
  compiler assurance and a side-channel review remain open.
- No production orchestrator, hostile tenant traffic, production data,
  production workers or public routes are needed. Check boot, failure,
  save, restore, previous-version compatibility and teardown separately.
- Hardware testing covers one Intel machine. AMD validation of these
  changes, power-loss durability, storage exhaustion beyond the existing
  ENOSPC tests, and an external review remain outstanding.
- The guest must cooperate before secrets can be issued safely. A compromised
  host, API controller, staging process or template is outside the tested
  trust model. A checkpoint generation check is not a signature.

For each finding record the exact revision and binary hash, host and guest
versions, affected boundary, assumptions, impact, severity, a sanitized
reproduction, fix and regression result. List untested cases and residual
risks. Return the report privately to the maintainer. Record the reviewer's
sign-off separately from the implementation team's test record. Resolve
release-blocking findings and repeat affected checks before considering
multi-tenant use.
