// Exercise the Linux memory protections separately from the fake device.
#include "../kvm_linux.c"
#include <assert.h>

int main(void) {
    uint64_t base = 0;
    const size_t block = 2 * 1024 * 1024;
    assert(!bb_map_ram(2 * block, 0, &base));
    assert(!bb_protect(base, 2 * block, 0));
    uint8_t bytes[2] = {23, 42};
    assert(bb_hot_read(base, bytes, 2) < 0);
    assert(bb_hot_write(base, bytes, 2) < 0);
    assert(!bb_protect(base, block, 1));
    assert(!bb_hot_write(base, bytes, 2));
    assert(!bb_hot_read(base, bytes, 2) && bytes[0] == 23 && bytes[1] == 42);
    assert(bb_hot_read(base + block - 1, bytes, 2) < 0);
    assert(bb_hot_write(base + block, bytes, 2) < 0);
    assert(!bb_protect(base, block, 0));
    assert(!bb_protect(base, block, 1));
    assert(!bb_hot_read(base, bytes, 2) && !bytes[0] && !bytes[1]);
    bb_unmap(base, 2 * block);
    return 0;
}
