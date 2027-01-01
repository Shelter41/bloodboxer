// Test translation unit only. Intercept the Linux boundary, keeping the real
// Blood code, struct layouts, RAM mappings and shared run page in the test.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/kvm.h>
#include <linux/virtio_blk.h>
#include <linux/virtio_ring.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

static int device = -1, vm = -1, cpu = -1;
static struct kvm_userspace_memory_region ram;
static struct kvm_run *page;
static size_t ip;
static int interrupted;
static int disk = -1;
static void *memory, *run_page;
static size_t memory_size;

static int fault(const char *name) {
    const char *mode = getenv("BB_TEST_FAULT");
    return mode && strcmp(mode, name) == 0;
}

// The simulator owns a second view of the run page. Only the VMM's
// mappings go through these hooks, including on partially initialized VMs.
void *fake_mmap(void *addr, size_t size, int prot, int flags, int fd, off_t offset) {
    int guest = fd == -1;
    assert(guest ? (!memory && vm == -1) : (cpu >= 0 && fd == cpu && !run_page));
    if (fault(guest ? "map-ram" : "map-run")) { errno = ENOMEM; return MAP_FAILED; }
    void *p = mmap(addr, size, prot, flags, fd, offset);
    assert(p != MAP_FAILED);
    if (guest) { memory = p; memory_size = size; }
    else run_page = p;
    return p;
}

int fake_munmap(void *addr, size_t size) {
    if (addr == run_page) {
        assert(run_page && cpu >= 0 && size == 4096);
        run_page = NULL;
    } else {
        assert(memory && addr == memory && size == memory_size && vm == -1 && device >= 0);
        memory = NULL;
    }
    int rc = munmap(addr, size);
    assert(rc == 0);
    return rc;
}

int fake_open(const char *path, int flags, ...) {
    if (!strcmp(path, "/proc/self/fd/0")) return open(path, flags);
    if (flags == (O_RDONLY | O_CLOEXEC | O_NONBLOCK)) return open(path, flags);
    if (!strcmp(path, "test-disk")) {
        disk = memfd_create("test-disk", 0);
        assert(disk >= 0 && ftruncate(disk, 4096) == 0);
        return disk;
    }
    assert(strcmp(path, "/dev/kvm") == 0 && flags == (O_RDWR | O_CLOEXEC));
    device = memfd_create("test-device", 0);
    assert(device >= 0);
    return device;
}

int fake_close(int fd) {
    if (fd == disk) {
        disk = -1;
    } else if (fd == cpu) {
        assert(!run_page);
        assert(munmap(page, 4096) == 0);
        cpu = -1;
    } else if (fd == vm) {
        assert(cpu == -1);
        vm = -1;
    } else if (fd == device) {
        assert(vm == -1 && !memory);
        device = -1;
    }
    return close(fd);
}

__attribute__((destructor)) static void check_cleanup(void) {
    assert(device == -1 && vm == -1 && cpu == -1 && disk == -1 && !memory && !run_page);
}

static int step(void) {
    if (!interrupted++) {
        errno = EINTR;
        return -1;
    }
    const uint8_t *code = (void *)ram.userspace_addr;
    assert(ip < ram.memory_size);
    if (code[ip] == 0xf4 || fault("early-halt")) {
        page->exit_reason = KVM_EXIT_HLT;
        return 0;
    }
    // Decode just MOV AL, imm8 and OUT imm8, AL from the loaded fixture.
    assert(ip + 4 <= ram.memory_size && code[ip] == 0xb0 && code[ip + 2] == 0xe6);
    page->exit_reason = KVM_EXIT_IO;
    page->io.direction = KVM_EXIT_IO_OUT;
    page->io.port = code[ip + 3];
    page->io.size = 1;
    page->io.count = 1;
    page->io.data_offset = fault("bad-offset") ? 4096 : 4095;
    ((uint8_t *)page)[4095] = code[ip + 1];
    ip += 4;
    return 0;
}

// The optional TCG test consumes only the state prepared before KVM_RUN.
// It has its own CPU and devices and cannot validate the KVM execution loop.
static struct kvm_sregs initial;
static size_t params;
static int irq4;

static void save(const char *name, size_t at, size_t size) {
    FILE *out = fopen(name, "wx");
    assert(out && at <= ram.memory_size && size <= ram.memory_size - at);
    assert(fwrite((uint8_t *)ram.userspace_addr + at, 1, size, out) == size);
    assert(fclose(out) == 0);
}

static int linux_step(void) {
    static int n;
    assert(initial.cs.l && initial.cr0 & (1U << 31) && initial.cr4 & 32);
    assert((initial.efer & 0x500) == 0x500 && params && ip);
    assert(initial.cs.selector == 8 && initial.cs.type == 11 && initial.cs.present &&
           initial.cs.s && initial.cs.g && !initial.cs.db && initial.cs.limit == UINT32_MAX);
    assert(initial.ds.selector == 16 && initial.ds.type == 3 && initial.ds.present &&
           !initial.ds.l && initial.ds.db && initial.ds.s && initial.ds.g);
    assert(!memcmp(&initial.ds, &initial.es, sizeof initial.ds) &&
           !memcmp(&initial.ds, &initial.fs, sizeof initial.ds) &&
           !memcmp(&initial.ds, &initial.gs, sizeof initial.ds) &&
           !memcmp(&initial.ds, &initial.ss, sizeof initial.ds));
    assert(initial.gdt.limit == 23 && initial.gdt.base && initial.cr3);
    if (!n && getenv("BB_TEST_EXPORT")) {
        save("low.bin", 0, 0x9fc00);
        save("high.bin", 0x100000, ram.memory_size - 0x100000);
        FILE *out = fopen("registers", "wx");
        assert(out);
        fprintf(out, "%llu %u %llu %zu %zu %llu\n", initial.gdt.base,
                initial.gdt.limit, initial.cr3, ip, params, ram.memory_size);
        assert(fclose(out) == 0);
    }
    page->exit_reason = KVM_EXIT_IO;
    page->io.size = page->io.count = 1;
    page->io.data_offset = 4095;
    page->io.direction = KVM_EXIT_IO_OUT;
    uint8_t *byte = (uint8_t *)page + 4095;
    switch (n++) {
    case 0:
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3fd;
        break;
    case 1:
        // The initial nonblocking probe may find preloaded input.
        assert(*byte == 0x60 || (getenv("BB_TEST_STDIN") && *byte == 0x61));
        page->io.port = 0x3f9;
        *byte = 2;
        break;
    case 2:
    case 4:
        assert(irq4 == 1);
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3fa;
        break;
    case 3:
        assert(irq4 == 0 && *byte == 2);
        page->io.port = 0x3f8;
        *byte = 'X';
        break;
    case 5:
        assert(irq4 == 0 && *byte == 2);
        if (!getenv("BB_TEST_STDIN")) goto reset;
        page->io.port = 0x3f9;
        *byte = 1;
        break;
    case 6:
        // Let kvm_run drain an actual SIGIO if input arrived after startup.
        if (!irq4) { --n; errno = EINTR; return -1; }
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3fd;
        break;
    case 7:
        assert(*byte == 0x61 && irq4);
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3fa;
        break;
    case 8:
        assert(*byte == 4);
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3f8;
        break;
    case 9:
        assert(*byte == 'A');
        if (!irq4) { --n; errno = EINTR; return -1; }
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3f8;
        break;
    case 10:
        assert(*byte == 'B' && !irq4);
        page->io.direction = KVM_EXIT_IO_IN;
        page->io.port = 0x3fd;
        break;
    case 11:
        assert(*byte == 0x60 && !irq4);
    reset:
        page->io.port = 0x64;
        *byte = 0xfe;
        break;
    default: abort();
    }
    return 0;
}

// Feed real split-ring requests through Blood without a writable host disk.
// The first flush fails. The second test writes past the last sector, then
// checks both the guest status and the backing bytes before teardown.
int fake_fdatasync(int fd) {
    static int calls;
    assert(fd == disk);
    if (!calls++) { errno = EIO; return -1; }
    return 0;
}

static int disk_step(void) {
    static unsigned step;
    static const uint32_t writes[][2] = {
        {0x70, 1}, {0x70, 3}, {0x24, 1}, {0x20, 1}, {0x70, 11},
        {0x38, 8}, {0x80, 0x20000}, {0x90, 0x21000}, {0xa0, 0x22000},
        {0x44, 1}, {0x70, 15}, {0x50, 0}, {0x64, 1}, {0x50, 0}
    };
    uint8_t *mem = (void *)ram.userspace_addr;
    struct vring_desc *desc = (void *)(mem + 0x20000);
    struct vring_avail *avail = (void *)(mem + 0x21000);
    struct vring_used *used = (void *)(mem + 0x22000);
    struct virtio_blk_outhdr *hdr = (void *)(mem + 0x23000);
    uint8_t *status = mem + 0x24000;
    if (step == 11) {
        hdr->type = VIRTIO_BLK_T_FLUSH;
        desc[0] = (struct vring_desc){0x23000, 16, VRING_DESC_F_NEXT, 2};
        desc[2] = (struct vring_desc){0x24000, 1, VRING_DESC_F_WRITE, 0};
        avail->idx = 1;
        *status = 255;
    }
    if (step == 12 || step == 14) {
        assert(*status == VIRTIO_BLK_S_IOERR && used->idx == (step == 12 ? 1 : 2));
        assert(used->ring[used->idx - 1].len == 1);
    }
    if (step == 13) {
        hdr->type = VIRTIO_BLK_T_OUT;
        hdr->sector = 7;
        desc[0].next = 1;
        desc[1] = (struct vring_desc){0x25000, 1024, VRING_DESC_F_NEXT, 2};
        memset(mem + 0x25000, 0xab, 1024);
        *status = 255;
        avail->idx = 2;
    }
    if (step == 14) {
        uint8_t b;
        assert(pread(disk, &b, 1, 3584) == 1 && b == 0 && lseek(disk, 0, SEEK_END) == 4096);
        page->exit_reason = KVM_EXIT_IO;
        page->io.direction = KVM_EXIT_IO_OUT;
        page->io.size = page->io.count = 1;
        page->io.port = 0x64;
        page->io.data_offset = 4095;
        ((uint8_t *)page)[4095] = 0xfe;
        return 0;
    }
    page->exit_reason = KVM_EXIT_MMIO;
    page->mmio.phys_addr = 0xd0001000 + writes[step][0];
    page->mmio.is_write = 1;
    page->mmio.len = 4;
    memcpy(page->mmio.data, &writes[step++][1], 4);
    return 0;
}

int fake_ioctl(int fd, unsigned long op, ...) {
    va_list args;
    va_start(args, op);
    int rc = 0;
    switch (op) {
    case KVM_GET_API_VERSION:
        assert(fd == device);
        rc = fault("version") ? 11 : KVM_API_VERSION;
        break;
    case KVM_CHECK_EXTENSION:
        assert(va_arg(args, unsigned long) == KVM_CAP_USER_MEMORY);
        rc = !fault("memory");
        break;
    case KVM_GET_VCPU_MMAP_SIZE: rc = fault("short-run") ? sizeof(struct kvm_run) - 1 : 4096; break;
    case KVM_CREATE_VM:
        if (fault("create-vm")) { errno = ENOMEM; rc = -1; break; }
        rc = vm = fcntl(device, F_DUPFD_CLOEXEC, 0);
        break;
    case KVM_SET_TSS_ADDR: assert(fd == vm); break;
    case KVM_SET_USER_MEMORY_REGION:
        if (fault("register")) { errno = EINVAL; rc = -1; break; }
        struct kvm_userspace_memory_region slot = *va_arg(args, struct kvm_userspace_memory_region *);
        assert(fd == vm && !slot.flags);
        if (slot.slot == 0) {
            ram = slot;
            assert(!ram.guest_phys_addr && ram.userspace_addr == (uintptr_t)memory);
            assert(ram.memory_size == (memory_size > 0xc0000000 ? 0xc0000000 : memory_size));
        } else {
            assert(slot.slot == 1 && slot.guest_phys_addr == 0x100000000ULL);
            assert(slot.userspace_addr == ram.userspace_addr + ram.memory_size);
            assert(slot.memory_size == memory_size - ram.memory_size);
            assert(slot.memory_size && ram.memory_size == 0xc0000000);
            if (fault("high-slot")) { errno = EINVAL; rc = -1; }
        }
        break;
    case KVM_CREATE_IRQCHIP: assert(fd == vm && cpu == -1); break;
    case KVM_CREATE_PIT2: {
        const struct kvm_pit_config *pit = va_arg(args, struct kvm_pit_config *);
        struct kvm_pit_config expected = {.flags = KVM_PIT_SPEAKER_DUMMY};
        assert(fd == vm && cpu == -1 && !memcmp(pit, &expected, sizeof expected));
        break;
    }
    case KVM_GET_SUPPORTED_CPUID: {
        assert(fd == device);
        struct kvm_cpuid2 *ids = va_arg(args, struct kvm_cpuid2 *);
        ids->nent = 2;
        ids->entries[0] = (struct kvm_cpuid_entry2){.ebx = 0x756e6547, .edx = 0x49656e69, .ecx = 0x6c65746e};
        ids->entries[1] = (struct kvm_cpuid_entry2){.function = 10, .eax = 3};
        break;
    }
    case KVM_SET_CPUID2: {
        assert(fd == cpu);
        struct kvm_cpuid2 *ids = va_arg(args, struct kvm_cpuid2 *);
        const char *profile = getenv("BLOODBOXER_CPU");
        int masked = profile && !strcmp(profile, "intel-no-pmu");
        assert(ids->entries[1].eax == (masked ? 0u : 3u));
        break;
    }
    case KVM_CREATE_VCPU:
        if (fault("create-cpu")) { errno = ENOMEM; rc = -1; break; }
        assert(fd == vm && ram.userspace_addr != 0);
        rc = cpu = memfd_create("test-cpu", 0);
        assert(ftruncate(cpu, 4096) == 0);
        page = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, cpu, 0);
        assert(page != MAP_FAILED);
        break;
    case KVM_GET_DEVICE_ATTR: {
        const struct kvm_device_attr *attr = va_arg(args, struct kvm_device_attr *);
        assert(fd == cpu && attr->group == KVM_VCPU_TSC_CTRL && attr->attr == KVM_VCPU_TSC_OFFSET);
        // Model a host without offset support. Explicit elapsed mode must
        // still launch a controlled guest on the same simulated host.
        errno = ENXIO;
        rc = -1;
        break;
    }
    case KVM_SET_SIGNAL_MASK: assert(fd == cpu); break;
    case KVM_GET_LAPIC:
        memset(va_arg(args, struct kvm_lapic_state *), 0, sizeof(struct kvm_lapic_state));
        break;
    case KVM_SET_LAPIC: {
        const struct kvm_lapic_state *lapic = va_arg(args, struct kvm_lapic_state *);
        assert(lapic->regs[0x351] == 7 && lapic->regs[0x361] == 4);
        break;
    }
    case KVM_IRQ_LINE: {
        const struct kvm_irq_level *line = va_arg(args, struct kvm_irq_level *);
        assert(fd == vm && line->irq == (disk < 0 ? 4 : 6));
        irq4 = line->level;
        break;
    }
    case KVM_GET_SREGS:
        memset(va_arg(args, struct kvm_sregs *), 0, sizeof(struct kvm_sregs));
        break;
    case KVM_SET_SREGS:
        initial = *va_arg(args, struct kvm_sregs *);
        assert(initial.cs.base == 0);
        break;
    case KVM_SET_REGS: {
        struct kvm_regs *regs = va_arg(args, struct kvm_regs *);
        assert(fd == cpu && regs->rflags == 2);
        ip = regs->rip;
        params = regs->rsi;
        break;
    }
    case KVM_RUN: assert(fd == cpu); rc = disk >= 0 ? disk_step() : params ? linux_step() : step(); break;
    default: abort();
    }
    va_end(args);
    return rc;
}

#define mmap fake_mmap
#define munmap fake_munmap
#define fdatasync fake_fdatasync
int fake_filter(const uint64_t *a, size_t n, const uint64_t *b, size_t m, const uint64_t *c, size_t len) {
    return a && n && b && m && c && len ? 0 : -EINVAL;
}

#define open fake_open
#define close fake_close
#define ioctl fake_ioctl
#include "../kvm_linux.c"

#ifdef CHECK_WAKEUPS
#undef close
// Run the real EINTR path with four blocked Linux signals and no live VM.
// fake_ioctl returns EINTR on the first real-mode step of each iteration.
int main(void) {
    const int signals[] = { SIGIO, SIGUSR1, SIGWINCH, SIGUSR2 };
    cpu = memfd_create("wake-test", 0);
    assert(cpu >= 0);
    for (unsigned i = 0; i < 4; ++i) assert(!bb_wake_on(cpu, signals[i]));
    for (unsigned mask = 1; mask < 16; ++mask) {
        for (unsigned i = 0; i < 4; ++i)
            if (mask & (1u << i)) assert(!raise(signals[i]));
        interrupted = 0;
        assert(fake_ioctl(cpu, KVM_RUN, 0UL) == -1 && errno == EINTR);
        assert(bb_take_pending() == mask && pending == 0);
    }
    assert(!close(cpu));
    cpu = -1;
    return 0;
}
#endif
