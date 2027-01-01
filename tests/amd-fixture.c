// Test-only KVM input for exercising Blood's AMD topology on an Intel
// runner. This does not emulate AMD execution, SVM, XSAVE or MSRs.
// Production never links this translation unit.
#include "kvm_real.h"

int bb_amd_topology(uint8_t *ids, size_t bytes) {
    struct kvm_cpuid2 *table = (struct kvm_cpuid2 *)ids;
    unsigned n = table->nent;
    size_t limit = (bytes - sizeof *table) / sizeof *table->entries;
    if (n > limit) return -EINVAL;
    int intel = 0;
    for (unsigned i = 0; i < n; ++i) {
        struct kvm_cpuid_entry2 *e = &table->entries[i];
        if (!e->function) {
            intel = e->ebx == 0x756e6547 && e->edx == 0x49656e69 && e->ecx == 0x6c65746e;
            e->ebx = 0x68747541; e->edx = 0x69746e65; e->ecx = 0x444d4163;
        }
        if (e->function == 1) e->eax = 0x00870f10;
        // Intel PMU counters are not part of this AMD test model.
        if (e->function == 10) e->eax = e->ebx = e->ecx = e->edx = 0;
        // A synthetic AMD vendor on VMX cannot promise AMD hypercalls.
        // Keep only the portable profile's pvclock feature. This fixture
        // tests CPU topology, including interrupt delivery via the APIC.
        if (e->function == 0x40000001) {
            e->eax &= 1u << 3;
            e->ebx = e->ecx = e->edx = 0;
        }
        if (e->function == 0x80000000) e->eax = 0x8000001e;
        if (e->function == 0x80000001) e->ecx &= ~(1u << 22);
        if (e->function == 0x8000001d || e->function == 0x8000001e) return -EINVAL;
    }
    if (!intel) return -ENOTSUP;
    for (unsigned i = 0; i < n; ++i) {
        struct kvm_cpuid_entry2 e = table->entries[i];
        if (e.function != 4) continue;
        if (table->nent >= limit) return -E2BIG;
        e.function = 0x8000001d;
        e.eax &= 0x03ffffff;
        table->entries[table->nent++] = e;
    }
    if (table->nent >= limit) return -E2BIG;
    table->entries[table->nent++] = (struct kvm_cpuid_entry2){.function = 0x8000001e};
    return 0;
}
