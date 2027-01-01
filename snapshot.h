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
