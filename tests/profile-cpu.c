// Optional fast-string MSR experiment. Never linked into the release.
#include "kvm_real.h"

int bb_fast_string(int cpu) {
    const char *mode = getenv("BB_TEST_CPU");
    if (mode && strstr(mode, "fast-string")) {
        _Alignas(struct kvm_msrs) uint8_t buf2[sizeof(struct kvm_msrs) +
                                             sizeof(struct kvm_msr_entry)] = {0};
        struct kvm_msrs *m = (void *)buf2;
        m->nmsrs = 1;
        m->entries[0].index = 0x1a0; // IA32_MISC_ENABLE, fast strings bit 0
        if (ioctl(cpu, KVM_GET_MSRS, m) != 1) return -EIO;
        m->entries[0].data |= 1;
        if (ioctl(cpu, KVM_SET_MSRS, m) != 1) return -EIO;
    }
    return 0;
}
