#define _GNU_SOURCE
// Hold 64 MiB throughout. Touch, return and reuse a further 704 MiB
// without asking either VMM to change the guest's configured capacity.
#include <fcntl.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <sys/sysmacros.h>
#include <termios.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); return 1; } } while (0)
#define MIB (1024UL * 1024)
#define HELD (64 * MIB)
#define TOTAL (768 * MIB)

int main(void) {
    mkdir("/dev", 0755);
    mknod("/dev/ttyS0", S_IFCHR | 0600, makedev(4, 64));
    int tty = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    struct termios attrs;
    CHECK(tty >= 0 && !tcgetattr(tty, &attrs));
    cfmakeraw(&attrs);
    CHECK(!tcsetattr(tty, TCSANOW, &attrs) && dup2(tty, 2) == 2);
    unsigned char *p = mmap(NULL, TOTAL, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    CHECK(p != MAP_FAILED);
    int full = 0;
    for (;;) {
        struct sysinfo info;
        CHECK(!sysinfo(&info));
        CHECK(dprintf(tty, "RAM %lu\n", info.totalram * info.mem_unit) > 0);
        char op;
        CHECK(read(tty, &op, 1) == 1);
        if (op == 'Q') reboot(RB_AUTOBOOT);
        if (op == 'F' && full) {
            for (size_t i = 0; i < TOTAL; i += 4096) CHECK(p[i] == 1 + (i / 4096) % 251);
            CHECK(!madvise(p + HELD, TOTAL - HELD, MADV_DONTNEED));
            full = 0;
        } else if (op == 'G' && !full) {
            for (size_t i = 0; i < TOTAL; i += 4096) {
                unsigned char value = 1 + (i / 4096) % 251;
                CHECK(i < HELD ? (!p[i] || p[i] == value) : !p[i]);
                p[i] = value;
            }
            full = 1;
        } else {
            CHECK(op == 'V' && !full);
            for (size_t i = 0; i < HELD; i += 4096) CHECK(p[i] == 1 + (i / 4096) % 251);
        }
    }
}
