// Exercise the Linux memory protections separately from the fake device.
#include "../kvm_linux.c"
#include <assert.h>

int main(void) {
    uint64_t base = 0;
    const size_t block = 2 * 1024 * 1024;
    assert(!bb_map_ram(2 * block, 0, &base));
    // Fresh boot discard releases only the specified pages.
    uint8_t *ram = (uint8_t *)base;
    ram[0] = ram[4096] = ram[8192] = 23;
    assert(!bb_discard(base + 4096, 4096));
    assert(ram[0] == 23 && !ram[4096] && ram[8192] == 23);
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
    // A private restore mapping must never undo a block release by
    // faulting the original file page back in after a later plug.
    int fd = memfd_create("parent", 0);
    assert(fd >= 0 && !ftruncate(fd, 2 * block));
    assert(pwrite(fd, "ab", 2, 0) == 2 && pwrite(fd, "cd", 2, block) == 2);
    assert(!bb_map_file(fd, 2 * block, 0, &base));
    assert(!bb_hot_read(base, bytes, 2) && bytes[0] == 'a');
    assert(!bb_protect(base, block, 0));
    assert(bb_hot_read(base, bytes, 2) < 0);
    assert(!bb_protect(base, block, 1));
    assert(!bb_hot_read(base, bytes, 2) && !bytes[0] && !bytes[1]);
    assert(!bb_hot_read(base + block, bytes, 2) && bytes[0] == 'c');
    // A report after restore must hide both private writes and the
    // original file contents without changing another clone's backing.
    ((uint8_t *)base)[block] = 'z';
    assert(!bb_protect(base + block, block, 2));
    assert(pread(fd, bytes, 2, block) == 2 && bytes[0] == 'c');
    assert(!bb_hot_read(base + block, bytes, 2) && !bytes[0] && !bytes[1]);
    assert(pread(fd, bytes, 2, 0) == 2 && bytes[0] == 'a');
    bb_unmap(base, 2 * block);
    close(fd);
    return 0;
}
