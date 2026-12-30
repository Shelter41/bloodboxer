// The host's UAPI headers own ioctl numbers, union layouts and register padding.
// Keep guest policy in Blood. No pointers into the Blood heap survive a call.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/kvm.h>
#include <linux/fs.h>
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
#include <signal.h>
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
int bb_run_size(int fd) {
    int n = ioctl(fd, KVM_GET_VCPU_MMAP_SIZE, 0UL);
    if (n < 0) return -errno;
    return (size_t)n < sizeof(struct kvm_run) ? -EINVAL : n;
}
int bb_vm(int fd) { return result(ioctl(fd, KVM_CREATE_VM, 0UL)); }
int bb_set_tss(int vm, uint64_t address) {
    return result(ioctl(vm, KVM_SET_TSS_ADDR, address));
}
int bb_cpu(int vm) { return result(ioctl(vm, KVM_CREATE_VCPU, 0UL)); }

static int map(int fd, uint64_t size, int flags, uint64_t *address) {
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, flags, fd, 0);
    if (p == MAP_FAILED) return -errno;
    *address = (uintptr_t)p;
    return 0;
}
int bb_map_ram(uint64_t size, uint64_t *address) {
    return map(-1, size, MAP_PRIVATE | MAP_ANONYMOUS, address);
}
int bb_map_run(int cpu, uint64_t size, uint64_t *address) {
    return map(cpu, size, MAP_SHARED, address);
}
void bb_unmap(uint64_t address, uint64_t size) { munmap((void *)address, size); }
void bb_close(int fd) { close(fd); }

int bb_register(int vm, uint64_t address, uint64_t size) {
    struct kvm_userspace_memory_region region = {
        .userspace_addr = address, .memory_size = size,
    };
    return result(ioctl(vm, KVM_SET_USER_MEMORY_REGION, &region));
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

// SIGIO wakes the vsock receiver. SIGUSR1 requests a capacity recheck.
// Only KVM_RUN unblocks these signals, avoiding a race with guest HLT.
static int stream = -1;
static int has_disk;
static sigset_t input_signal;
static volatile sig_atomic_t rescan;
static void device_signal(int sig) { if (sig == SIGUSR1) rescan = 1; }

static int wake_on(int cpu, int sig) {
    sigset_t old;
    if (!has_disk && stream < 0) sigemptyset(&input_signal);
    sigaddset(&input_signal, sig);
    struct sigaction sa = { .sa_handler = device_signal };
    if (sigaction(sig, &sa, NULL) || sigprocmask(SIG_BLOCK, &input_signal, &old)) return -errno;
    sigdelset(&old, sig);
    if (has_disk) sigdelset(&old, SIGUSR1);
    struct { uint32_t len; uint8_t mask[8]; } mask = { .len = 8 };
    memcpy(mask.mask, &old, sizeof mask.mask);
    return result(ioctl(cpu, KVM_SET_SIGNAL_MASK, &mask));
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
    has_disk = 1;
    return fd;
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

int bb_stream_open(int cpu, const uint8_t *path, size_t len) {
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    if (!len || len >= sizeof addr.sun_path || memchr(path, 0, len)) return -EINVAL;
    memcpy(addr.sun_path, path, len);
    int rc = wake_on(cpu, SIGIO);
    if (rc < 0) return rc;
    stream = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (stream < 0) return -errno;
    if (connect(stream, (struct sockaddr *)&addr, sizeof addr) ||
        fcntl(stream, F_SETOWN, getpid()) ||
        fcntl(stream, F_SETFL, O_NONBLOCK | O_ASYNC)) {
        int err = errno;
        close(stream);
        stream = -1;
        return -err;
    }
    return stream;
}

int bb_stream_send(const uint8_t *data, size_t len) {
    ssize_t sent = send(stream, data, len, MSG_NOSIGNAL);
    if (sent < 0) return -errno;
    return sent == (ssize_t)len ? 0 : -EIO;
}

int bb_stream_recv(uint8_t *data, size_t len) {
    ssize_t n = recv(stream, data, len, 0);
    if (n < 0 && errno == EAGAIN) return 0;
    return n == 0 ? -EPIPE : result(n);
}

int bb_run(int cpu, uint64_t address, uint64_t size, struct bb_exit *event) {
    struct kvm_run *run = (void *)address;
    if (size < sizeof(*run)) return -EINVAL;
    while (ioctl(cpu, KVM_RUN, 0UL) < 0) {
        if (errno != EINTR) return -errno;
        if (stream >= 0 || has_disk) {
            // KVM restores the blocked mask on exit. Drain a pending SIGIO
            // before re-entry, otherwise KVM_RUN can return EINTR forever.
            struct timespec zero = {0};
            if (sigtimedwait(&input_signal, NULL, &zero) == SIGUSR1) rescan = 1;
            *event = (struct bb_exit){ .reason = KVM_EXIT_INTR, .value = rescan };
            rescan = 0;
            return 0;
        }
    }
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

int bb_irqchip(int vm) { return result(ioctl(vm, KVM_CREATE_IRQCHIP, 0UL)); }
int bb_pit(int vm) {
    struct kvm_pit_config pit = { .flags = KVM_PIT_SPEAKER_DUMMY };
    return result(ioctl(vm, KVM_CREATE_PIT2, &pit));
}
int bb_cpuid(int fd, int cpu) {
    // The kernel supplies both feature masks and indexed subleaves.
    _Alignas(struct kvm_cpuid2) uint8_t buf[sizeof(struct kvm_cpuid2) +
                                           256 * sizeof(struct kvm_cpuid_entry2)] = {0};
    struct kvm_cpuid2 *ids = (void *)buf;
    ids->nent = 256;
    if (ioctl(fd, KVM_GET_SUPPORTED_CPUID, ids) < 0) return -errno;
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

// Optional pipe input for a single VM. poll sleeps while the vCPU is in
// KVM_RUN. Bound read-ahead and apply backpressure until the guest drains it.
#include <poll.h>
#include <pthread.h>
#include <sys/eventfd.h>

static struct {
    pthread_mutex_t lock;
    pthread_cond_t drained;
    pthread_t thread;
    int vm, wake, error, stopping, enabled, tx, level;
    uint8_t data[64];
    size_t next, end;
} rx = { .lock = PTHREAD_MUTEX_INITIALIZER, .drained = PTHREAD_COND_INITIALIZER };

// RX and TX share one line. Acknowledging one must not clear the other.
static void update_irq(void) {
    int level = rx.tx || (rx.enabled && rx.next < rx.end);
    if (level != rx.level && !rx.error) {
        rx.error = bb_irq(rx.vm, 4, level);
        rx.level = level;
    }
}

static void *receive(void *unused) {
    (void)unused;
    struct pollfd fds[] = {{STDIN_FILENO, POLLIN, 0}, {rx.wake, POLLIN, 0}};
    for (;;) {
        int rc = poll(fds, 2, -1);
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 0 || fds[1].revents || !(fds[0].revents & POLLIN)) break;
        uint8_t buf[sizeof rx.data];
        ssize_t n = read(STDIN_FILENO, buf, sizeof buf);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n <= 0) break;
        pthread_mutex_lock(&rx.lock);
        memcpy(rx.data, buf, n);
        rx.next = 0;
        rx.end = n;
        update_irq();
        while (!rx.stopping && rx.next < rx.end)
            pthread_cond_wait(&rx.drained, &rx.lock);
        int done = rx.stopping;
        pthread_mutex_unlock(&rx.lock);
        if (done) break;
    }
    return NULL;
}

int bb_rx_start(int vm) {
    rx.vm = vm;
    rx.wake = eventfd(0, EFD_CLOEXEC);
    if (rx.wake < 0) return -errno;
    int rc = pthread_create(&rx.thread, NULL, receive, NULL);
    if (rc) close(rx.wake);
    return -rc;
}

void bb_rx_stop(void) {
    pthread_mutex_lock(&rx.lock);
    rx.stopping = 1;
    pthread_cond_signal(&rx.drained);
    pthread_mutex_unlock(&rx.lock);
    while (eventfd_write(rx.wake, 1) < 0 && errno == EINTR) {}
    pthread_join(rx.thread, NULL);
    close(rx.wake);
}

// Return 0..255 or 256 for an empty receiver.
int bb_rx_byte(int consume) {
    pthread_mutex_lock(&rx.lock);
    int value = 256;
    if (rx.next < rx.end) {
        value = rx.data[rx.next];
        if (consume) {
            if (++rx.next == rx.end) pthread_cond_signal(&rx.drained);
            update_irq();
        }
    }
    if (rx.error) value = rx.error;
    pthread_mutex_unlock(&rx.lock);
    return value;
}

int bb_serial_irq(int enabled, int tx) {
    pthread_mutex_lock(&rx.lock);
    rx.enabled = enabled;
    rx.tx = tx;
    update_irq();
    int rc = rx.error;
    pthread_mutex_unlock(&rx.lock);
    return rc;
}

// The single vCPU owns the split rings. Only bounded copies cross the ABI.
int bb_fetch(uint64_t ram, uint64_t size, uint64_t offset, uint8_t *dst, size_t len) {
    if (offset > size || len > size - offset) return -EOVERFLOW;
    memcpy(dst, (uint8_t *)ram + offset, len);
    return 0;
}

int bb_mmio(uint64_t area, uint64_t *addr, uint32_t *value) {
    struct kvm_run *run = (void *)area;
    if (run->mmio.len != 4) return -EINVAL;
    *addr = run->mmio.phys_addr;
    memcpy(value, run->mmio.data, sizeof *value);
    return run->mmio.is_write;
}

void bb_mmio_reply(uint64_t area, uint32_t value) {
    struct kvm_run *run = (void *)area;
    memcpy(run->mmio.data, &value, sizeof value);
}
