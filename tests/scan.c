// Force libc dispatch. Reuse an LLC-resident buffer to expose the cost of
// the guest's instruction set without measuring host DRAM bandwidth.
#include <stdio.h>
#include <string.h>
int main(void) {
    static char data[1024 * 1024];
    memset(data, 'a', sizeof data);
    data[sizeof data - 1] = '\n';
    // A direct call is pure. An optimizer can hoist it out of the loop
    // even with -fno-builtin-memchr because of the libc declaration.
    void *(*volatile search)(const void *, int, size_t) = memchr;
    for (int i = 0; i < 2048; ++i)
        if (search(data, '\n', sizeof data) != data + sizeof data - 1) return 1;
    puts(__builtin_cpu_supports("avx2") ? "avx2" : "no-avx2");
    return 0;
}
