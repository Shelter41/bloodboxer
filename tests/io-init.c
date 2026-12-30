// Guest-only benchmark on a fresh ext4 test root. O_DIRECT bypasses the guest
// page cache. Host caching remains enabled on both VMMs.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <time.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); return 1; } } while (0)
#define TOTAL (8 * 1024 * 1024)
static uint8_t buffer[TOTAL] __attribute__((aligned(4096)));

static uint64_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) _exit(2);
    return t.tv_sec * 1000000000ULL + t.tv_nsec;
}

static uint8_t pattern(size_t i, size_t block) {
    return (i * 31) ^ (i >> 8) ^ (i >> 16) ^ (block >> 12);
}

int main(void) {
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) || errno == EBUSY);
    int console = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    CHECK(console >= 0);
    CHECK(dup2(console, 1) == 1 && dup2(console, 2) == 2);
    setbuf(stdout, NULL);
    for (size_t block = 4096; block <= 131072; block *= 32) {
        int fd = open("/io-test", O_CREAT | O_EXCL | O_RDWR | O_DIRECT, 0600);
        CHECK(fd >= 0);
        CHECK(!posix_fallocate(fd, 0, TOTAL));
        for (size_t i = 0; i < TOTAL; ++i) buffer[i] = pattern(i, block);
        uint64_t start = now();
        for (size_t i = 0; i < TOTAL; i += block)
            CHECK(pwrite(fd, buffer + i, block, i) == (ssize_t)block);
        CHECK(!fdatasync(fd));
        uint64_t write_ns = now() - start;
        memset(buffer, 0, TOTAL);
        start = now();
        for (size_t i = 0; i < TOTAL; i += block)
            CHECK(pread(fd, buffer + i, block, i) == (ssize_t)block);
        uint64_t read_ns = now() - start;
        for (size_t i = 0; i < TOTAL; ++i) CHECK(buffer[i] == pattern(i, block));
        CHECK(!close(fd) && !unlink("/io-test"));
        sync();
        printf("BB_IO %d %zu %lu %lu\n", TOTAL, block, write_ns, read_ns);
    }
    CHECK(!mount(NULL, "/", NULL, MS_REMOUNT | MS_RDONLY, NULL));
    puts("BB_CLEAN");
    return reboot(RB_AUTOBOOT);
}
