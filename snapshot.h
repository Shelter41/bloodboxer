// Native KVM ABI records for a trusted serial Linux VM. Version 3 uses
// the same offsets with a fixed CPU profile and either legacy FPU or AVX state.
// No pointers, live descriptors, host thread stacks or uninitialized
// padding in the file. A different reader layout must bump SNAP_VERSION.
#include <sys/random.h>
#include <stdlib.h>

#define MAX_MSRS 512
struct machine {
    // Preserve the v1 file offsets. Blood owns both the prefix and the
    // device record. Only the native KVM fields between them are opaque.
    uint8_t prefix[48];
    uint32_t khz, nmsrs, model, mask;
    struct kvm_regs regs;
    struct kvm_sregs sregs;
    struct kvm_debugregs debug;
    struct kvm_mp_state mp;
    struct kvm_lapic_state lapic;
    _Alignas(struct kvm_xsave) uint8_t xsave[sizeof(struct kvm_xsave)];
    struct kvm_xcrs xcrs;
    struct kvm_vcpu_events events;
    struct kvm_pit_state2 pit;
    struct kvm_clock_data clock;
    struct kvm_irqchip chips[3];
    struct kvm_msr_entry msrs[MAX_MSRS];
    uint8_t console[80];
};
_Static_assert(offsetof(struct machine, khz) == 48 && offsetof(struct machine, mask) == 60 &&
               sizeof(struct kvm_fpu) <= sizeof(struct kvm_xsave), "snapshot profile layout");
_Static_assert(sizeof(struct kvm_xsave) == 4096 &&
               offsetof(struct machine, xcrs) == offsetof(struct machine, xsave) + 4100 &&
               offsetof(struct kvm_xcrs, xcrs[0].xcr) == 8 &&
               offsetof(struct kvm_xcrs, xcrs[0].value) == 16, "portable XSAVE layout");
uint64_t bb_xsave_offset(void) { return offsetof(struct machine, xsave); }
int bb_xsave_supported(int fd) {
    int size = ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_XSAVE2);
    return size >= 0 && size <= (int)sizeof(struct kvm_xsave) &&
           ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_XSAVE) > 0 &&
           ioctl(fd, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_XCRS) > 0;
}
uint64_t bb_machine_size(void) { return sizeof(struct machine); }
uint64_t bb_device_offset(void) { return offsetof(struct machine, console); }

int bb_read_clock(int vm, uint64_t *ns) {
    struct kvm_clock_data clock;
    if (ioctl(vm, KVM_GET_CLOCK, &clock) < 0) return -errno;
    *ns = clock.clock;
    return 0;
}
int bb_set_clock(int vm, uint64_t ns) {
    struct kvm_clock_data clock = {.clock = ns};
    return result(ioctl(vm, KVM_SET_CLOCK, &clock));
}

static int tsc_offset(int cpu, unsigned long op, uint64_t *offset) {
    struct kvm_device_attr attr = {
        .group = KVM_VCPU_TSC_CTRL, .attr = KVM_VCPU_TSC_OFFSET, .addr = (uintptr_t)offset
    };
    return result(ioctl(cpu, op, &attr));
}
int bb_read_offset(int cpu, uint64_t *offset) {
    return tsc_offset(cpu, KVM_GET_DEVICE_ATTR, offset);
}
int bb_set_offset(int cpu, uint64_t offset) {
    return tsc_offset(cpu, KVM_SET_DEVICE_ATTR, &offset);
}

int bb_random(uint8_t *out, size_t n) {
    return getrandom(out, n, 0) == (ssize_t)n ? 0 : -EIO;
}

// One MSR at a time lets us reject partial ioctl results. Restore the TSC
// deadline after TSC, even when the kernel lists the deadline first.
static int msr_io(int cpu, struct kvm_msr_entry *entry, int write_msr) {
    struct { uint32_t count, pad; struct kvm_msr_entry reg; } op = {1, 0, *entry};
    int n = ioctl(cpu, write_msr ? KVM_SET_MSRS : KVM_GET_MSRS, &op);
    if (n != 1) return n < 0 ? -errno : -EIO;
    *entry = op.reg;
    return 0;
}

int bb_read_tsc(int cpu, uint64_t *ticks) {
    struct kvm_msr_entry reg = {.index = 0x10};
    int rc = msr_io(cpu, &reg, 0);
    if (!rc) *ticks = reg.data;
    return rc;
}

// All vCPUs in this process use the same Blood-supplied register order.
// Copy the borrowed slice and verify the selected TSC rate before any run.
struct msr_indices { uint32_t count; uint32_t index[MAX_MSRS]; };
// KVM_GET_MSR_INDEX_LIST needs count and indices packed together.
static int portable_xsave;
static struct msr_indices fixed_msrs;
int bb_portable(int cpu, uint32_t khz, const uint32_t *indices, size_t count, int extended) {
    if (!count || count > MAX_MSRS || khz > INT_MAX) return -EINVAL;
    int native = ioctl(cpu, KVM_GET_TSC_KHZ, 0UL);
    if (native <= 0) return -ENOTSUP;
    if (khz && khz != (uint32_t)native) {
        if (ioctl(cpu, KVM_SET_TSC_KHZ, (unsigned long)khz) < 0) return -errno;
        if (ioctl(cpu, KVM_GET_TSC_KHZ, 0UL) != (int)khz) return -ENOTSUP;
    }
    for (size_t i = 0; i < count; ++i) {
        struct kvm_msr_entry reg = {.index = indices[i]};
        int rc = msr_io(cpu, &reg, 0);
        if (rc) return rc;
    }
    memcpy(fixed_msrs.index, indices, count * sizeof(*indices));
    fixed_msrs.count = count;
    portable_xsave = extended;
    return 0;
}

#define CHECK_IOCTL(fd, op, arg) do { if (ioctl(fd, op, arg) < 0) return -errno; } while (0)
static int machine_io(int kvm, int vm, int cpu, struct machine *s, int load, uint32_t id) {
    struct msr_indices list = {MAX_MSRS, {0}};
    int portable = fixed_msrs.count != 0;
    if (portable) list = fixed_msrs;
    else CHECK_IOCTL(kvm, KVM_GET_MSR_INDEX_LIST, &list);
    int khz = ioctl(cpu, KVM_GET_TSC_KHZ, 0UL);
    if (khz <= 0 || !list.count || list.count > MAX_MSRS) return -ENOTSUP;
    // This layout covers the original 4 KiB XSAVE ABI only.
    int legacy = portable && !portable_xsave;
    if (!legacy && ioctl(kvm, KVM_CHECK_EXTENSION, (unsigned long)KVM_CAP_XSAVE2) > (int)sizeof s->xsave)
        return -ENOTSUP;
    if (!load) {
        s->khz = khz;
        s->mask = cpu_mask;
        s->model = cpu_model;
        CHECK_IOCTL(cpu, KVM_GET_REGS, &s->regs);
        CHECK_IOCTL(cpu, KVM_GET_SREGS, &s->sregs);
        CHECK_IOCTL(cpu, KVM_GET_MP_STATE, &s->mp);
        // The original portable CPUs expose x87 and SSE only. Keep the rest of the
        // zero-initialized XSAVE slot empty, independent of host XCR0.
        if (legacy) CHECK_IOCTL(cpu, KVM_GET_FPU, &s->xsave);
        else {
            CHECK_IOCTL(cpu, KVM_GET_XSAVE, &s->xsave);
            CHECK_IOCTL(cpu, KVM_GET_XCRS, &s->xcrs);
        }
        CHECK_IOCTL(cpu, KVM_GET_DEBUGREGS, &s->debug);
        CHECK_IOCTL(cpu, KVM_GET_LAPIC, &s->lapic);
        CHECK_IOCTL(cpu, KVM_GET_VCPU_EVENTS, &s->events);
        if (!id) {
            CHECK_IOCTL(vm, KVM_GET_PIT2, &s->pit);
            CHECK_IOCTL(vm, KVM_GET_CLOCK, &s->clock);
            for (unsigned i = 0; i < 3; i++) {
                s->chips[i].chip_id = i;
                CHECK_IOCTL(vm, KVM_GET_IRQCHIP, &s->chips[i]);
            }
        }
        for (unsigned i = 0; i < list.count; i++) {
            uint32_t index = list.index[i];
            // The TSC adjustment is restored before the TSC itself.
            struct kvm_msr_entry reg = {.index = index};
            int rc = msr_io(cpu, &reg, 0);
            if (rc) return rc;
            s->msrs[s->nmsrs++] = reg;
        }
        return 0;
    }
    if (s->model != cpu_model || s->mask != cpu_mask) return -EXDEV;
    if (s->khz != (uint32_t)khz || list.count != s->nmsrs) return -EXDEV;
    for (unsigned i = 0; i < list.count; i++)
        if (list.index[i] != s->msrs[i].index) return -EXDEV;
    if (!id) {
        CHECK_IOCTL(vm, KVM_SET_PIT2, &s->pit);
        CHECK_IOCTL(vm, KVM_SET_CLOCK, &s->clock);
        for (unsigned i = 0; i < 3; i++) CHECK_IOCTL(vm, KVM_SET_IRQCHIP, &s->chips[i]);
    }
    CHECK_IOCTL(cpu, KVM_SET_SREGS, &s->sregs);
    CHECK_IOCTL(cpu, KVM_SET_REGS, &s->regs);
    if (legacy) CHECK_IOCTL(cpu, KVM_SET_FPU, &s->xsave);
    else {
        CHECK_IOCTL(cpu, KVM_SET_XCRS, &s->xcrs);
        CHECK_IOCTL(cpu, KVM_SET_XSAVE, &s->xsave);
    }
    CHECK_IOCTL(cpu, KVM_SET_DEBUGREGS, &s->debug);
    CHECK_IOCTL(cpu, KVM_SET_LAPIC, &s->lapic);
    for (unsigned pass = 0; pass < 3; pass++) {
        for (unsigned i = 0; i < s->nmsrs; i++) {
            uint32_t id = s->msrs[i].index;
            if (pass != (id == 0x10 ? 1U : id == 0x6e0 ? 2U : 0U)) continue;
            int rc = msr_io(cpu, &s->msrs[i], 1);
            if (rc) return rc;
        }
    }
    CHECK_IOCTL(cpu, KVM_SET_MP_STATE, &s->mp);
    CHECK_IOCTL(cpu, KVM_SET_VCPU_EVENTS, &s->events);
    return 0;
}
#undef CHECK_IOCTL

// Use aligned stack storage for the native ioctl structures. Blood slices
// are byte-aligned and valid only for the duration of the call.
int bb_capture(int cpu, uint32_t id, uint8_t *data, size_t len,
               int frozen, uint64_t ns, uint64_t ticks) {
    struct machine image;
    if (len != sizeof image) return -EINVAL;
    memset(&image, 0, sizeof image);
    int rc = machine_io(host_kvm, host_vm, cpu, &image, 0, id);
    if (!rc && frozen) {
        // Serialize the pause boundary without changing the source VM
        // during repeated saves, including failed file transactions.
        // Preserve the host realtime sample from capture for opt-in
        // wall-time advancement on restore. Default restores ignore it.
        if (!id) image.clock.clock = ns;
        unsigned i = 0;
        while (i < image.nmsrs && image.msrs[i].index != 0x10) ++i;
        if (i == image.nmsrs) return -ENOTSUP;
        image.msrs[i].data = ticks;
    }
    if (!rc) memcpy(data, &image, len);
    return rc;
}

int bb_apply(int cpu, uint32_t id, const uint8_t *data, size_t len, int realtime) {
    struct machine image;
    if (len != sizeof image) return -EINVAL;
    memcpy(&image, data, len);
    if (!id) {
        if (realtime && (!(image.clock.flags & KVM_CLOCK_REALTIME) || !image.clock.realtime))
            return -ENOTSUP;
        image.clock.flags = realtime ? KVM_CLOCK_REALTIME : 0;
    }
    return machine_io(host_kvm, host_vm, cpu, &image, 1, id);
}

int bb_image_write(int fd, uint64_t offset, const uint8_t *src, size_t len) {
    return bb_disk_io(fd, (uintptr_t)src, len, 0, len, offset, 1);
}

int bb_exclusive(const uint8_t *path, size_t len) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    return result(openat(AT_FDCWD, name, O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0600));
}

int bb_resize_file(int fd, uint64_t bytes) {
    if (bytes > INT64_MAX) return -EOVERFLOW;
    return result(ftruncate(fd, bytes));
}

int bb_remove_file(const uint8_t *path, size_t len) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    return result(unlink(name));
}

int bb_close_file(int fd) { return result(close(fd)); }

static int control = -1;
static int restoring;
int bb_control_mode(void) {
    if (control < 0) return 0;
    return (restoring || (getenv("BLOODBOXER_MMDS") && *getenv("BLOODBOXER_MMDS"))) && getenv("BLOODBOXER_PAUSED") ? 2 : 1;
}

int bb_ack(int rc) {
    return send(control, &rc, sizeof rc, MSG_NOSIGNAL) == sizeof rc ? 0 : -EPIPE;
}

// SIGUSR2 with no queued command still means pause.
int bb_control_try(uint8_t *msg, size_t len) {
    ssize_t n = recv(control, msg, len, MSG_DONTWAIT | MSG_TRUNC);
    if (n < 0 && errno == EAGAIN) return 0;
    return n <= 0 || (size_t)n > len ? -EPIPE : (int)n;
}

int bb_control_recv(uint8_t *msg, size_t len) {
    ssize_t n = recv(control, msg, len, MSG_TRUNC);
    return n <= 0 || (size_t)n > len ? -EPIPE : (int)n;
}

int bb_control_open(int kvm, int vm, int cpu, int restore) {
    restoring = restore;
    host_kvm = kvm;
    host_vm = vm;
    const char *raw = getenv("BLOODBOXER_CONTROL_FD");
    if (raw) {
        char *end;
        long fd = strtol(raw, &end, 10);
        int type;
        socklen_t n = sizeof type;
        if (*end || fd < 3 || fd > INT_MAX ||
            getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &n) || type != SOCK_SEQPACKET)
            return -EINVAL;
        control = fd;
        int rc = wake_on(cpu, SIGUSR2);
        if (rc) return rc;
    }
    return 0;
}
