// The host's UAPI headers own ioctl numbers, union layouts and register padding.
// Keep guest policy in Blood. No pointers into the Blood heap survive a call.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/kvm.h>
#include <linux/fs.h>
#include <linux/if.h>
#include <linux/if_tun.h>
#include <stdlib.h>
#include <stdio.h>
#include <sys/eventfd.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/uio.h>
#include <signal.h>
#include <sched.h>
#include <unistd.h>

#ifndef __x86_64__
#error Bloodboxer currently requires an x86-64 Linux target
#endif

struct bb_exit {
    uint32_t reason;
    uint16_t port;
    uint8_t value;
    uint8_t direction;
};

_Static_assert(sizeof(struct bb_exit) == 8 && offsetof(struct bb_exit, value) == 6,
               "Exit must match the Blood C ABI");
_Static_assert(KVM_API_VERSION == 12 && KVM_EXIT_IO == 2 && KVM_EXIT_HLT == 5,
               "unexpected KVM API constants");

static int result(int rc) { return rc < 0 ? -errno : rc; }

int bb_open(void) { return result(open("/dev/kvm", O_RDWR | O_CLOEXEC)); }
int bb_api(int fd) { return result(ioctl(fd, KVM_GET_API_VERSION, 0UL)); }
int bb_user_memory(int fd) {
    return result(ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_USER_MEMORY));
}
int bb_deadline_timer(int fd) {
    return result(ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_TSC_DEADLINE_TIMER));
}
int bb_tsc_control(int fd) {
    return result(ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_TSC_CONTROL));
}
int bb_tsc_khz(int cpu) { return result(ioctl(cpu, KVM_GET_TSC_KHZ, 0UL)); }
int bb_run_size(int fd) {
    int n = ioctl(fd, KVM_GET_VCPU_MMAP_SIZE, 0UL);
    if (n < 0) return -errno;
    return (size_t)n < sizeof(struct kvm_run) ? -EINVAL : n;
}
int bb_vm(int fd) { return result(ioctl(fd, KVM_CREATE_VM, 0UL)); }
int bb_set_tss(int vm, uint64_t address) {
    return result(ioctl(vm, KVM_SET_TSS_ADDR, address));
}
int bb_cpu(int vm, uint32_t id) { return result(ioctl(vm, KVM_CREATE_VCPU, (unsigned long)id)); }

static int map(int fd, uint64_t size, int flags, uint64_t offset, uint64_t *address) {
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, flags, fd, offset);
    if (p == MAP_FAILED) return -errno;
    *address = (uintptr_t)p;
    return 0;
}
void bb_huge_hint(uint64_t address, uint64_t size) {
    (void)madvise((void *)address, size, MADV_HUGEPAGE);
}
int bb_map_ram(uint64_t size, int thp, uint64_t *address) {
    int rc = map(-1, size, MAP_PRIVATE | MAP_ANONYMOUS, 0, address);
    // This is a hint. Hosts without THP still support ordinary anonymous RAM.
    if (!rc && thp) bb_huge_hint(*address, size);
    return rc;
}
int bb_pagemap(void) {
    return result(open("/proc/self/pagemap", O_RDONLY | O_CLOEXEC));
}
int bb_cached(uint64_t base, uint64_t bytes, uint64_t offset) {
    if (offset > bytes || bytes - offset < 4096 || base > UINTPTR_MAX - bytes) return -EINVAL;
    unsigned char state;
    if (mincore((void *)(base + offset), 4096, &state)) return -errno;
    return state & 1;
}
void bb_will_need(uint64_t base, uint64_t bytes, uint64_t offset, uint64_t length) {
    if (offset > bytes || length > bytes - offset || base > UINTPTR_MAX - bytes) return;
    (void)madvise((void *)(base + offset), length, MADV_WILLNEED);
}
int bb_map_file(int fd, uint64_t size, uint64_t offset, uint64_t *address) {
    return map(fd, size, MAP_PRIVATE, offset, address);
}
// Replace only whole pages inside our own still-unregistered RAM mapping.
// The base and all layers remain immutable across multiple private clones.
int bb_overlay(int fd, uint64_t base, uint64_t bytes, uint64_t at, uint64_t len, uint64_t offset) {
    if (!len || ((base | at | len | offset) & 4095) || at > bytes || len > bytes - at ||
        base > UINTPTR_MAX - bytes || offset > INT64_MAX - len) return -EINVAL;
    void *p = mmap((void *)(base + at), len, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_FIXED, fd, offset);
    return p == MAP_FAILED ? -errno : 0;
}
int bb_map_run(int cpu, uint64_t size, uint64_t *address) {
    return map(cpu, size, MAP_SHARED, 0, address);
}
void bb_unmap(uint64_t address, uint64_t size) { munmap((void *)address, size); }
void bb_close(int fd) { close(fd); }

// Single-VM process. The serial dispatch thread is the sole device
// writer when logging is enabled. Offsets refer to packed RAM.
static uint8_t device_bits[1U << 19]; // one bit per 4 KiB, up to 16 GiB
// Boot slots 0 and 1 followed by at most 128 hotplug slots. A guest
// below 3 GiB skips slot 1, so index by accumulated bytes, not slot ID.
static size_t log_size[130], log_start[130];

void bb_mark_dirty(uint64_t offset, uint64_t length) {
    if (!length) return;
    uint64_t first = offset / 4096, last = (offset + length - 1) / 4096;
    if (last >= sizeof device_bits * 8 || last < first) abort();
    for (uint64_t i = first; i <= last; i++) device_bits[i / 8] |= 1U << (i % 8);
}

int bb_dirty_log(int vm, uint32_t slot, uint8_t *bits, size_t len) {
    // KVM infers the output size from the registered slot, not the slice.
    if (slot >= 130 || !len || len != log_size[slot]) return -EINVAL;
    struct kvm_dirty_log log = { .slot = slot, .dirty_bitmap = bits };
    if (ioctl(vm, KVM_GET_DIRTY_LOG, &log)) return -errno;
    uint8_t *dma = device_bits + log_start[slot];
    for (size_t i = 0; i < len; i++) bits[i] |= dma[i];
    memset(dma, 0, len);
    return 0;
}

int bb_register(int vm, uint32_t slot, uint64_t gpa, uint64_t address, uint64_t size, int dirty) {
    if (size % (4096 * 64) || slot >= 130) return -EINVAL;
    size_t bytes = size / (4096 * 8), start = 0;
    for (uint32_t i = 0; i < slot; i++) start += log_size[i];
    if (start > sizeof device_bits || bytes > sizeof device_bits - start) return -EINVAL;
    log_start[slot] = start;
    log_size[slot] = dirty ? bytes : 0;
    struct kvm_userspace_memory_region region = {
        .slot = slot, .guest_phys_addr = gpa, .flags = dirty ? KVM_MEM_LOG_DIRTY_PAGES : 0,
        .userspace_addr = address, .memory_size = size,
    };
    return result(ioctl(vm, KVM_SET_USER_MEMORY_REGION, &region));
}
int bb_discard(uint64_t address, uint64_t size) {
    return result(madvise((void *)address, size, MADV_DONTNEED));
}
int bb_protect(uint64_t address, uint64_t size, int enable) {
    void *p = (void *)address;
    if (enable == 1) return result(mprotect(p, size, PROT_READ | PROT_WRITE));
    // DONTNEED on MAP_PRIVATE would resurrect old snapshot data. Replace
    // the validated range with zero-filled pages, writable for
    // incremental replay and guest free-page reports.
    int prot = enable == 2 ? PROT_READ | PROT_WRITE : PROT_NONE;
    return mmap(p, size, prot, MAP_FIXED | MAP_ANONYMOUS | MAP_PRIVATE, -1, 0) == MAP_FAILED ? -errno : 0;
}

// A malicious descriptor could target a protected block or race unplug.
// Ask Linux to check access during the copy. Boot RAM keeps its memcpy path.
int bb_hot_read(uint64_t address, uint8_t *dst, size_t len) {
    struct iovec local = {dst, len}, remote = {(void *)address, len};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == (ssize_t)len ? 0 : -EFAULT;
}
int bb_hot_write(uint64_t address, const uint8_t *src, size_t len) {
    struct iovec local = {(void *)src, len}, remote = {(void *)address, len};
    return process_vm_writev(getpid(), &local, 1, &remote, 1, 0) == (ssize_t)len ? 0 : -EFAULT;
}

int bb_load(uint64_t address, uint64_t size, uint64_t offset,
            const uint8_t *code, size_t len) {
    if (offset > size || len > size - offset) return -E2BIG;
    if (len) memcpy((uint8_t *)address + offset, code, len);
    return 0;
}
int bb_set_cs(int cpu, uint16_t selector, uint64_t base) {
    struct kvm_sregs s;
    if (ioctl(cpu, KVM_GET_SREGS, &s) < 0) return -errno;
    s.cs.selector = selector;
    s.cs.base = base;
    return result(ioctl(cpu, KVM_SET_SREGS, &s));
}
int bb_set_regs(int cpu, uint64_t ip, uint64_t flags) {
    struct kvm_regs regs = { .rip = ip, .rflags = flags };
    return result(ioctl(cpu, KVM_SET_REGS, &regs));
}

// KVM_SET_SIGNAL_MASK unblocks these only while running the vCPU.
// Outside KVM_RUN the vCPU thread can take the mask without racing a
// handler. Other threads inherit the blocked set. See events.blood.
static uint32_t cpu_model, cpu_mask;
static int host_kvm, host_vm;
_Static_assert(SIGIO > SIGUSR1 && SIGIO > SIGUSR2 && SIGIO > SIGWINCH,
               "SIGIO must be last in the device signal set");
static sigset_t input_signal;
static volatile sig_atomic_t pending;
static void device_signal(int sig) {
    if (sig == SIGIO) pending |= 1;
    if (sig == SIGUSR1) pending |= 2;
    if (sig == SIGWINCH) pending |= 4;
    if (sig == SIGUSR2) pending |= 8;
}

int bb_block_wakes(void) {
    sigset_t mask;
    sigemptyset(&mask);
    sigaddset(&mask, SIGIO);
    sigaddset(&mask, SIGUSR1);
    sigaddset(&mask, SIGUSR2);
    sigaddset(&mask, SIGWINCH);
    return result(sigprocmask(SIG_BLOCK, &mask, NULL));
}

static int wake_on(int cpu, int sig) {
    sigset_t old;
    sigaddset(&input_signal, sig);
    struct sigaction sa = { .sa_handler = device_signal };
    sigfillset(&sa.sa_mask); // Serialize different device handlers during the OR.
    if (sigaction(sig, &sa, NULL) || sigprocmask(SIG_BLOCK, &input_signal, &old)) return -errno;
    for (int i = 1; i < NSIG; i++) {
        if (sigismember(&input_signal, i)) sigdelset(&old, i);
    }
    struct { uint32_t len; uint8_t mask[8]; } mask = { .len = 8 };
    memcpy(mask.mask, &old, sizeof mask.mask);
    return result(ioctl(cpu, KVM_SET_SIGNAL_MASK, &mask));
}

// A pathname may have been replaced while the guest held the file open.
// Refresh must never claim success for a different backing file.
int bb_disk_matches(int fd, const uint8_t *path, size_t len) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    struct stat current, requested;
    if (fstat(fd, &current) || stat(name, &requested)) return -errno;
    return current.st_dev == requested.st_dev && current.st_ino == requested.st_ino ? 0 : -ESTALE;
}

int bb_disk_size(int fd, uint64_t *bytes) {
    struct stat st;
    if (fstat(fd, &st)) return -errno;
    if (S_ISBLK(st.st_mode)) {
        if (ioctl(fd, BLKGETSIZE64, bytes)) return -errno;
    } else if (S_ISREG(st.st_mode)) {
        *bytes = st.st_size;
    } else return -ENOTBLK;
    return !*bytes || *bytes % 512 || *bytes > INT64_MAX ? -EINVAL : 0;
}

int bb_disk_open(int cpu, const uint8_t *path, size_t len) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    // O_EXCL refuses mounted block devices. flock prevents two cooperating
    // VMMs from sharing a writable regular image, including via symlinks.
    int fd = open(name, O_RDWR | O_CLOEXEC | O_EXCL | O_NONBLOCK);
    if (fd < 0) return -errno;
    uint64_t bytes;
    int rc = bb_disk_size(fd, &bytes);
    if (!rc && flock(fd, LOCK_EX | LOCK_NB)) rc = -errno;
    if (!rc) rc = wake_on(cpu, SIGUSR1);
    if (rc < 0) { close(fd); return rc; }
    return fd;
}

// flock serializes admission. OFD record locks survive independent closes
// within the process and disappear when the owning description is closed.
int bb_pool_lock(int fd, int mode) {
    return result(flock(fd, mode == 0 ? LOCK_UN : LOCK_EX | (mode == 2 ? LOCK_NB : 0)));
}
int bb_lease(int fd, uint64_t start, uint64_t length, int take) {
    struct flock lock = {.l_type = take ? F_RDLCK : F_UNLCK, .l_whence = SEEK_SET,
                         .l_start = start, .l_len = length};
    return result(fcntl(fd, F_OFD_SETLK, &lock));
}
int bb_lease_size(int fd, uint64_t start, uint64_t length) {
    struct flock lock = {.l_type = F_WRLCK, .l_whence = SEEK_SET,
                         .l_start = start, .l_len = length};
    if (fcntl(fd, F_OFD_GETLK, &lock)) return -errno;
    if (lock.l_type == F_UNLCK) return 0;
    if (lock.l_type != F_RDLCK || lock.l_pid != -1 || lock.l_start != (off_t)start ||
        lock.l_len <= 0 || lock.l_len >= (off_t)length || lock.l_len > INT_MAX) return -EINVAL;
    return (int)lock.l_len;
}

int bb_shared_lock(int fd) { return result(flock(fd, LOCK_SH | LOCK_NB)); }

int bb_clone_dir(const uint8_t *path, size_t len) {
    char dir[PATH_MAX];
    if (len >= sizeof dir || (len && memchr(path, 0, len))) return -EINVAL;
    if (len) memcpy(dir, path, len);
    dir[len] = 0;
    return result(open(len ? dir : ".", O_DIRECTORY | O_RDONLY | O_CLOEXEC));
}

int bb_clone_tmp(int dir) {
    return result(openat(dir, ".", O_RDWR | O_TMPFILE | O_CLOEXEC, 0600));
}

int bb_reflink(int source, int target) {
    struct stat st;
    if (fstat(source, &st)) return -errno;
    if (!S_ISREG(st.st_mode)) return -EINVAL;
    return result(ioctl(target, FICLONE, source));
}

int bb_clone_link(int dir, int target, const uint8_t *leaf, size_t len) {
    char name[NAME_MAX + 1];
    if (!len || len > NAME_MAX || memchr(leaf, '/', len) || memchr(leaf, 0, len)) return -EINVAL;
    memcpy(name, leaf, len);
    name[len] = 0;
    if (linkat(target, "", dir, name, AT_EMPTY_PATH)) {
        // Unprivileged callers on older kernels need the procfs spelling.
        if (errno != ENOENT && errno != EPERM) return -errno;
        char path[64];
        snprintf(path, sizeof path, "/proc/self/fd/%d", target);
        if (linkat(AT_FDCWD, path, dir, name, AT_SYMLINK_FOLLOW)) return -errno;
    }
    return result(fsync(dir));
}

int bb_disk_sync(int fd) {
    int rc;
    do { rc = fdatasync(fd); } while (rc < 0 && errno == EINTR);
    return result(rc);
}

// The single vCPU stays stopped while the kernel accesses the validated
// segment. No intermediate payload copy and no retained guest pointers.
int bb_disk_io(int fd, uint64_t ram, uint64_t size, uint64_t addr, uint64_t len,
               uint64_t offset, int writing) {
    if (addr > size || len > size - addr || offset > INT64_MAX || len > INT64_MAX - offset)
        return -EOVERFLOW;
    uint8_t *ptr = (uint8_t *)ram + addr;
    while (len) {
        ssize_t n = writing ? pwrite(fd, ptr, len, offset) : pread(fd, ptr, len, offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return n ? -errno : -EIO;
        ptr += n;
        offset += n;
        len -= n;
    }
    return 0;
}

int bb_affinity(void) {
    cpu_set_t set;
    if (sched_getaffinity(0, sizeof set, &set)) return -errno;
    return CPU_COUNT(&set);
}

// procfs and cgroupfs do not report the size of their text via fstat.
int bb_cpu_file(const uint8_t *path, size_t len, uint8_t *buf, size_t size) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -errno;
    size_t used = 0;
    while (used < size) {
        ssize_t n = read(fd, buf + used, size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) { int err = errno; close(fd); return -err; }
        if (!n) break;
        used += n;
    }
    close(fd);
    return used == size ? -EOVERFLOW : (int)used;
}

// Read a stable descriptor throughout validation and load. Reject special
// files before treating their size as the bound for ELF offsets.
int bb_image_open(const uint8_t *path, size_t len, uint64_t *bytes) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return -errno;
    struct stat st;
    int rc = fstat(fd, &st) ? -errno : 0;
    if (!rc && (!S_ISREG(st.st_mode) || st.st_size <= 0)) rc = -EINVAL;
    if (rc) { close(fd); return rc; }
    *bytes = st.st_size;
    return fd;
}

int bb_image_read(int fd, uint64_t offset, uint8_t *dst, size_t len) {
    return bb_disk_io(fd, (uintptr_t)dst, len, 0, len, offset, 0);
}

int bb_tap_open(int cpu, const uint8_t *name, size_t len) {
    if (!len || len >= IFNAMSIZ || memchr(name, 0, len)) return -EINVAL;
    struct ifreq req = {.ifr_flags = IFF_TAP | IFF_NO_PI};
    memcpy(req.ifr_name, name, len);
    int rc = wake_on(cpu, SIGWINCH);
    if (rc) return rc;
    int fd = open("/dev/net/tun", O_RDWR | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return -errno;
    if (ioctl(fd, TUNSETIFF, &req) || fcntl(fd, F_SETOWN, getpid()) ||
        fcntl(fd, F_SETSIG, SIGWINCH) || fcntl(fd, F_SETFL, O_ASYNC | O_NONBLOCK)) {
        rc = -errno;
        close(fd);
        return rc;
    }
    return fd;
}

int bb_read_ready(int fd, uint8_t *buf, size_t len) {
    ssize_t n;
    do { n = read(fd, buf, len); } while (n < 0 && errno == EINTR);
    if (n < 0 && errno == EAGAIN) return 0;
    return result(n);
}

int bb_tap_write(int tap_fd, const uint8_t *buf, size_t len) {
    ssize_t n = write(tap_fd, buf, len);
    // Drop frames on backpressure. TX completion never blocks the vCPU.
    if (n < 0 && errno == EAGAIN) return 0;
    return n == (ssize_t)len ? 0 : -EIO;
}

// Stdin and vsock are mutually exclusive. Both use the same SIGIO wake.
// A separate open file description keeps O_ASYNC, O_NONBLOCK and F_SETOWN
// off the supervisor's inherited pipe, including after abrupt VM teardown.
static int async_input(int fd) {
    if (fcntl(fd, F_SETOWN, getpid()) || fcntl(fd, F_SETFL, O_NONBLOCK | O_ASYNC)) {
        int err = errno;
        close(fd);
        return -err;
    }
    return fd;
}

int bb_stdin_open(int cpu) {
    int rc = wake_on(cpu, SIGIO);
    if (rc < 0) return rc;
    int fd = open("/proc/self/fd/0", O_RDONLY | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    return fd < 0 ? -errno : async_input(fd);
}

int bb_stream_open(int cpu, int asynchronous, const uint8_t *path, size_t len) {
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    if (!len || len >= sizeof addr.sun_path || memchr(path, 0, len)) return -EINVAL;
    memcpy(addr.sun_path, path, len);
    int rc = wake_on(cpu, SIGIO);
    if (rc < 0) return rc;
    int stream = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (stream < 0) return -errno;
    if (connect(stream, (struct sockaddr *)&addr, sizeof addr)) {
        int err = errno;
        close(stream);
        return -err;
    }
    return asynchronous ? stream : async_input(stream);
}

int bb_event(void) { return result(eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK)); }
int bb_signal_event(int fd) { return result(eventfd_write(fd, 1)); }
int bb_consume_event(int fd) {
    eventfd_t count;
    return result(eventfd_read(fd, &count));
}

int bb_worker_thread(void) { return gettid() != getpid(); }

void bb_worker_failed(void) {
    // Only the main thread unblocks SIGIO, during KVM_RUN.
    kill(getpid(), SIGIO);
}

int bb_irqfd(int vm, int fd, uint32_t line, int remove) {
    struct kvm_irqfd op = { .fd = fd, .gsi = line,
        .flags = remove ? KVM_IRQFD_FLAG_DEASSIGN : 0 };
    return result(ioctl(vm, KVM_IRQFD, &op));
}

int bb_ioeventfd(int vm, int fd, uint64_t address, uint32_t queue, int remove) {
    struct kvm_ioeventfd op = { .fd = fd, .addr = address, .len = 4, .datamatch = queue,
        .flags = KVM_IOEVENTFD_FLAG_DATAMATCH | (remove ? KVM_IOEVENTFD_FLAG_DEASSIGN : 0) };
    return result(ioctl(vm, KVM_IOEVENTFD, &op));
}

int bb_stream_send(int stream, const uint8_t *data, size_t len) {
    ssize_t sent = send(stream, data, len, MSG_NOSIGNAL);
    if (sent < 0) return -errno;
    return sent == (ssize_t)len ? 0 : -EIO;
}

int bb_stream_recv(int stream, uint8_t *data, size_t len) {
    ssize_t n = recv(stream, data, len, 0);
    if (n < 0 && errno == EAGAIN) return 0;
    return n == 0 ? -EPIPE : result(n);
}

int bb_decode_exit(uint64_t address, uint64_t size, struct bb_exit *event) {
    struct kvm_run *run = (void *)address;
    if (size < sizeof(*run)) return -EINVAL;
    *event = (struct bb_exit){ .reason = run->exit_reason };
    if (run->exit_reason == KVM_EXIT_IO && run->io.count == 1) {
        if (run->io.size == 2 || run->io.size == 4) {
            // A wider probe of an absent legacy device reads an idle bus.
            if (run->io.data_offset > size - run->io.size) return -EOVERFLOW;
            if (run->io.direction == KVM_EXIT_IO_IN)
                memset((uint8_t *)run + run->io.data_offset, 0xff, run->io.size);
            event->direction = 3;
            return 0;
        }
        if (run->io.size != 1) return -EINVAL;
        if (run->io.data_offset >= size) return -EOVERFLOW;
        event->port = run->io.port;
        if (run->io.direction == KVM_EXIT_IO_OUT) {
            event->value = ((uint8_t *)run)[run->io.data_offset];
            event->direction = 1;
        } else {
            event->direction = 2;
        }
    }
    return 0;
}

int bb_run(int cpu, uint64_t address, uint64_t size, struct bb_exit *event) {
    struct kvm_run *run = (void *)address;
    if (size < sizeof(*run)) return -EINVAL;
    while (ioctl(cpu, KVM_RUN, 0UL) < 0) {
        if (errno != EINTR) return -errno;
        // KVM may return EINTR with the signal still blocked and pending.
        // Consume it before re-entry. Bound the drain under sustained input.
        struct timespec zero = {0};
        // Linux x86-64 dequeues the lowest pending standard signal first.
        // SIGIO is last in this set. Once seen, skip the extra empty wait.
        // Later arrivals remain blocked until the next KVM_RUN.
        for (unsigned i = 0; i < 4; i++) {
            int sig = sigtimedwait(&input_signal, NULL, &zero);
            if (sig < 0) break;
            device_signal(sig);
            if (sig == SIGIO) break;
        }
        if (!pending) continue;
        *event = (struct bb_exit){ .reason = KVM_EXIT_INTR, .value = pending };
        pending = 0;
        return 0;
    }
    return bb_decode_exit(address, size, event);
}

#include "smp_linux.h"

int bb_irqchip(int vm) { return result(ioctl(vm, KVM_CREATE_IRQCHIP, 0UL)); }
int bb_pit(int vm) {
    struct kvm_pit_config pit = { .flags = KVM_PIT_SPEAKER_DUMMY };
    return result(ioctl(vm, KVM_CREATE_PIT2, &pit));
}
_Static_assert(sizeof(struct kvm_cpuid2) == 8 && sizeof(struct kvm_cpuid_entry2) == 40 &&
               offsetof(struct kvm_cpuid_entry2, eax) == 12 &&
               offsetof(struct kvm_cpuid_entry2, edx) == 24, "CPUID2 layout changed");
static int valid_cpuid(const uint8_t *buf, size_t bytes) {
    uint32_t count;
    if (bytes < sizeof(struct kvm_cpuid2)) return 0;
    memcpy(&count, buf, sizeof count);
    return count <= (bytes - sizeof(struct kvm_cpuid2)) / sizeof(struct kvm_cpuid_entry2);
}
int bb_get_cpuid(int fd, uint8_t *ids, size_t bytes) {
    if (!valid_cpuid(ids, bytes)) return -EINVAL;
    return result(ioctl(fd, KVM_GET_SUPPORTED_CPUID, ids));
}
int bb_set_cpuid(int cpu, const uint8_t *ids, size_t bytes, uint32_t model, uint32_t mask) {
    if (!valid_cpuid(ids, bytes)) return -EINVAL;
    cpu_model = model;
    cpu_mask = mask;
    return result(ioctl(cpu, KVM_SET_CPUID2, ids));
}

int bb_long_mode(int cpu, uint64_t gdt, uint64_t root, uint64_t entry, uint64_t params) {
    struct kvm_sregs s;
    if (ioctl(cpu, KVM_GET_SREGS, &s) < 0) return -errno;
    s.gdt.base = gdt;
    s.gdt.limit = 23;
    s.cs = (struct kvm_segment){
        .selector = 8, .limit = UINT32_MAX, .type = 11, .present = 1, .s = 1, .l = 1, .g = 1
    };
    s.ds = s.es = s.fs = s.gs = s.ss = (struct kvm_segment){
        .selector = 16, .limit = UINT32_MAX, .type = 3, .present = 1, .s = 1, .db = 1, .g = 1
    };
    s.cr3 = root;
    s.cr4 = 1U << 5; // PAE
    s.cr0 = (1U << 31) | 0x11; // PG, ET, PE
    s.efer = (1U << 8) | (1U << 10); // LME, LMA
    if (ioctl(cpu, KVM_SET_SREGS, &s) < 0) return -errno;
    struct kvm_regs regs = { .rip = entry, .rsi = params, .rflags = 2 };
    return result(ioctl(cpu, KVM_SET_REGS, &regs));
}

void bb_reply(uint64_t address, uint8_t value) {
    // bb_run validated the pending byte input. Its offset stays valid up to reentry.
    struct kvm_run *run = (void *)address;
    ((uint8_t *)run)[run->io.data_offset] = value;
}

int bb_lapic(int cpu, uint32_t spurious, uint32_t lint0, uint32_t lint1) {
    struct kvm_lapic_state lapic;
    if (ioctl(cpu, KVM_GET_LAPIC, &lapic) < 0) return -errno;
    memcpy(lapic.regs + 0xf0, &spurious, sizeof(spurious));
    memcpy(lapic.regs + 0x350, &lint0, sizeof(lint0));
    memcpy(lapic.regs + 0x360, &lint1, sizeof(lint1));
    return result(ioctl(cpu, KVM_SET_LAPIC, &lapic));
}

int bb_irq(int vm, uint32_t irq, uint32_t level) {
    struct kvm_irq_level line = { .irq = irq, .level = level };
    return result(ioctl(vm, KVM_IRQ_LINE, &line));
}

// Never retain guest pointers across ABI calls, including on the I/O task.
int bb_fetch(uint64_t ram, uint64_t size, uint64_t offset, uint8_t *dst, size_t len) {
    if (offset > size || len > size - offset) return -EOVERFLOW;
    memcpy(dst, (uint8_t *)ram + offset, len);
    return 0;
}

int bb_mmio(uint64_t area, uint64_t *addr, uint32_t *value) {
    struct kvm_run *run = (void *)area;
    *addr = run->mmio.phys_addr;
    if (run->mmio.len != 4) {
        if (run->mmio.is_write || (run->mmio.len != 1 && run->mmio.len != 2 && run->mmio.len != 8))
            return -EINVAL;
        *value = run->mmio.len;
        return 2;
    }
    memcpy(value, run->mmio.data, sizeof *value);
    return run->mmio.is_write;
}

void bb_config_reply(uint64_t area, uint64_t value) {
    struct kvm_run *run = (void *)area;
    memcpy(run->mmio.data, &value, sizeof value);
}

void bb_mmio_reply(uint64_t area, uint32_t value) {
    struct kvm_run *run = (void *)area;
    memcpy(run->mmio.data, &value, sizeof value);
}

#include "snapshot.h"
#include "api_linux.h"
#include "persist.h"
