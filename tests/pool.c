// Exercise the Linux ABI using independent open descriptions on the same
// read-only file. Linux may merge adjacent locks from the same owner.
#include "../kvm_linux.c"
#include <assert.h>

int main(void) {
    char path[] = "/tmp/bloodboxer-pool.XXXXXX";
    int tmp = mkstemp(path);
    assert(tmp >= 0);
    int a = open(path, O_RDONLY), b = open(path, O_RDONLY);
    assert(a >= 0 && b >= 0 && !unlink(path));
    close(tmp);
    assert(!bb_pool_lock(a, 1));
    assert(bb_pool_lock(b, 2) == -EWOULDBLOCK);
    assert(!bb_lease(a, 0, 640, 1));
    assert(!bb_pool_lock(a, 0));
    assert(bb_lease_size(a, 0, 65536) == 0);
    assert(bb_lease_size(b, 0, 65536) == 640);
    assert(!bb_lease(a, 0, 1152, 1));
    assert(bb_lease_size(b, 0, 65536) == 1152);
    assert(!bb_lease(a, 640, 512, 0));
    assert(bb_lease_size(b, 0, 65536) == 640);
    assert(!bb_lease(b, 65536, 640, 1));
    assert(bb_lease_size(a, 65536, 65536) == 640);
    close(a);
    assert(bb_lease_size(b, 0, 65536) == 0);
    close(b);
    return 0;
}
