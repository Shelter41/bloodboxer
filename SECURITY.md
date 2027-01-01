# Bloodboxer security model

**Developer alpha. Use only disposable, trusted guests on isolated test hosts.**
An independent security review is pending. Do not put customer secrets or
mutually untrusted tenants on this build. The host kernel, KVM, firmware,
Blood compiler and runtime, launcher, API controller and image staging
process are part of the trusted computing base.

## What runs by default

[Blood builds four classic BPF policies](seccomp.blood). On x86-64 Linux
the executable sets no-new-privileges and installs a filter with thread
synchronization before serving requests or opening a guest image. Failure
stops startup. Run `./build/bloodboxer security-check` to check a denied
socket family, an unknown ioctl and an allowed KVM request on an invalid
descriptor. Success exits with status zero. There is no release switch
to turn filtering off.

| Context | Filter behavior |
| --- | --- |
| API supervisor | Starts and monitors a child via the same executable. Its filter must also allow the dynamic loader and the subset inherited by the VM. |
| VM and device dispatcher | Installs a second filter when launched by the API. Blocks exec, restricts socket creation to Unix sockets, checks ioctl request numbers and limits process memory copies and signals to the VM PID. One-vCPU guests run here. |
| Dedicated SMP runners | Stack a smaller policy at pthread entry. The only allowed ioctl request is KVM_RUN. |
| Asynchronous snapshot writer | Installs a file-only policy after fork and the parent-death check. Closes inherited descriptors except its job and parent directories. |

Filters reject foreign architectures and unknown calls. The ioctl rules check
request numbers, not pointed-to data or the type of the file descriptor.
The [Linux seccomp interface](https://man7.org/linux/man-pages/man2/seccomp.2.html)
cannot express a filesystem policy. The direct CLI retains the invoking
user's permissions. Its API accepts the same effective UID or host root
via [SO_PEERCRED](https://man7.org/linux/man-pages/man7/unix.7.html).
Keep client access private. Clients select paths and control guest execution.

Keep the optional [CPU budget controller](docs/guide.md#adaptive-host-cpu-budget)
outside the VM jail with access only to its delegated cgroup. Never accept
its path or budget from a guest. The [command channel](docs/guide.md#persistent-command-channel)
requires a trusted peer and application-level authorization. Request IDs
provide no authentication or protection against replay.

## Run a jailed API

The [optional launcher](scripts/run-jailed.sh) uses systemd 257 or newer,
cgroup v2 with CPU, memory, pids and block I/O controllers, util-linux,
Bash, GNU coreutils and findutils, and iproute2 with tc for networking.
Tested on Debian 13 x86-64 with glibc. It binds the Debian x86-64 loader
and libc paths and requires a host kvm group with access to /dev/kvm.
Use a trusted root-owned copy of the binary and script in protected parent
directories. Never execute a script from the writable VM directory as root.

Provide a dedicated non-root service account per running VM, a private
primary group, no other groups, and a 0700 directory owned by that account.
The host operator must reserve that UID exclusively for the sandbox.
Stage only trusted regular files and directories there. Exclude concurrent
writers, nested mounts, symlinks, hard links and device nodes. Use separate
storage per VM with a size quota. Rate limits alone cannot prevent a full disk.
Keep root access to this directory and the socket restricted to the controller.

For example, given an existing account `box01` and a private directory on
a block filesystem, run the launcher as root on the isolated host.

```sh
./scripts/run-jailed.sh /opt/bloodboxer/bloodboxer box01 /srv/vms/box01 768 150 64 100 02:00:00:11:22:44 169.254.169.2 169.254.169.1
```

This sets 768 MiB of host memory including overhead, no swap, 150% of
one CPU, 64 tasks and 100 decimal MB/s each way on the backing device.
Use 0 for I/O only on tmpfs. Set memory high enough for the guest maximum
and host overhead. [Blood checks the effective limits](jail.blood) before
opening the socket. See the [kernel cgroup documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html).
Resource exhaustion can still terminate a VM.

The transient service drops capabilities and creates private PID, mount,
IPC, UTS and network namespaces. Its root is a read-only tmpfs with the
executable, loader, libc, private devices, restricted kernel filesystems
and the writable VM directory mounted at `/vm`. The latter is non-executable.
There is no interactive serial console. To stop the service use
`systemctl stop "bloodboxer-$(id -u box01)"`. The systemd unit owns the
process lifetime. Killing the client that submitted it is insufficient.
Use the unit state to check cleanup before reusing a UID. Remove stale
sockets only after verifying that the unit has stopped. Persistent images
and snapshots need a separate retention and deletion policy.

- Host root connects to `/srv/vms/box01/api.sock`. The jailed API requires
  a root peer, uses the account name as instance ID, rejects config-file
  startup and accepts only single filenames such as `/vm/vmlinux`.
- Omit the last three arguments to boot offline. With networking, use
  `tap0`, the configured lowercase unicast MAC and a static guest address.
  The launcher creates an isolated /24 without an external route or bridge.
  The host-side endpoint is inside that namespace. Ingress permits only the
  configured source MAC and IPv4 or matching ARP. Other traffic is dropped.
  Blood also checks the configured source MAC before handling local metadata.
- No Kubernetes integration, host routing, external egress policy, storage
  encryption, snapshot authentication or protection against a malicious host
  is supplied. The jail is an additional containment layer. It does not
  remove the host kernel or KVM from the attack surface.

## Restore a clone

Jailed restore currently requires an isolated TAP, a matching saved MAC
and V2 metadata. Boot offline guests normally. Use the trusted host to stage
a clean template and unique writable storage. Follow the [restore API](docs/guide.md#networked-clones)
with jail-relative paths, a `tap0` override and `resume_vm: false`. Put
new instance metadata **after** load and explicitly resume. The controller
must choose unique values. A preloaded document or automatic resume is rejected.

For a cooperating Linux image, build the static [Blood guest helper](guest/identity/main.blood)
with `./scripts/build-identity.sh`. Guest init must wait at a barrier before
the template is saved. After restore, while still the only trusted guest
workload, acquire a fresh V2 token and GET `/latest/bloodboxer/identity`
at the metadata address. Send the exact 96 ASCII hex bytes to
`refresh-identity` on a private stdin pipe and close the pipe. Never log the
response. The first 16 decoded bytes identify the clone. The next 32 come
from host getrandom for the guest kernel. This endpoint is consumed once,
outside the saved metadata document. On any failure discard the clone.

The [combined activation record](docs/guide.md#combined-activation-and-batch-clients)
is an alternative for prepared guests. Its seed shares the same one-use
gate. Treat both helper pipes as sensitive. The guest must trust the
controller, validate the returned metadata and finish initialization
before yielding to users. Batch activation is a group of independent
claims. On partial failure reconcile every socket and discard uncertain
guests. Use only trusted, stable Unix socket paths.

The helper needs guest root with permission to reseed via /dev/urandom,
write /etc/machine-id and set the hostname. It must run before software
caches the new identity. The [test guest](tests/clone-init.c) exercises
this contract. The VMM cannot force arbitrary images to run the helper.
Guest RAM, disk, process-local PRNG state, cached tokens and SSH keys can
survive a snapshot. Do not snapshot secrets. Restart or reinitialize
applications and issue credentials only after successful guest initialization.
No attestation of guest compliance is provided.

### Prepared jails

[Prepared clones](docs/guide.md#single-use-prepared-clones) add a trusted
offline sealing step and an optional foreground controller. The
read-only bind exposes a single checkpoint to each participating VMM.
Only share a clean template with guests allowed to see its entire
contents. Keep the 0700 parent private, reject concurrent writers and
exclude nested mounts. Permissions cannot invalidate existing writable
handles. Each controller must use an exclusive service account and a new
directory. Do not put keys or tenant data in the template.

Preparation stops before any guest instruction. A root peer supplies
fresh metadata and resumes the guest in one request. The supervisor
rejects competing claims and shuts down on lost guest acknowledgement.
Only the optional foreground wrapper owns and removes its scratch
directory. If it is killed or cannot verify teardown, the operator
must check the transient service, cgroup and scratch directory.

## Verification and release gate

See the [hardware runs and reproducible scripts](benchmarks/intel-security/README.md)
and [review checklist](docs/security-review.md). Treat the findings, test
artifacts and any guest images containing private data as sensitive.
