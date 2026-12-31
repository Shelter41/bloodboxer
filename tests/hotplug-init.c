// Fixed live-resize workload. A child keeps running while PID 1 checks
// capacity and touches every page of the enlarged guest.
#define _GNU_SOURCE
#include <fcntl.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <sys/sysmacros.h>
#include <termios.h>
#include <unistd.h>

#define MIB (1024UL * 1024)

int main(void) {
    mkdir("/dev", 0755);
    mknod("/dev/ttyS0", S_IFCHR | 0600, makedev(4, 64));
    int tty = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    struct termios attrs;
    if (tty < 0 || tcgetattr(tty, &attrs)) return 1;
    cfmakeraw(&attrs);
    attrs.c_cflag |= CLOCAL | CREAD;
    if (tcsetattr(tty, TCSAFLUSH, &attrs)) return 1;
    _Atomic uint64_t *ticks = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                                  MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (ticks == MAP_FAILED) return 1;
    atomic_init(ticks, 0);
    pid_t worker = fork();
    if (worker < 0) return 1;
    if (!worker) {
        for (;;) {
            atomic_fetch_add(ticks, 1);
            usleep(1000);
        }
    }
    volatile uint8_t *pages = mmap(NULL, 6144 * MIB, PROT_READ | PROT_WRITE,
                                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (pages == MAP_FAILED) return 1;
    size_t held = 0;
    if (write(tty, "BB_READY\n", 9) != 9) return 1;
    char cmd;
    while (read(tty, &cmd, 1) == 1) {
        if (cmd == 'Q') return reboot(RB_AUTOBOOT);
        if (cmd == 'R') {
            // Drop temporary work but retain and check the live 1408 MiB.
            size_t keep = 1408 * MIB;
            if (held <= keep || madvise((void *)(pages + keep), held - keep, MADV_DONTNEED)) return 1;
            held = keep;
            cmd = 'V';
        }
        if (cmd == 'P' || cmd == 'A' || cmd == 'V' || cmd == 'H' || cmd == 'L' || cmd == 'S') {
            size_t goal = cmd == 'P' ? 1408 * MIB : cmd == 'A' ? 6144 * MIB :
                          cmd == 'H' ? 384 * MIB : cmd == 'L' ? 640 * MIB :
                          cmd == 'S' ? 16 * MIB : held;
            if (!goal || goal < held) return 1;
            for (size_t i = 0; i < goal; i += 4096) {
                uint8_t value = 1 + (i / 4096) % 251;
                if (i < held && pages[i] != value) return 1;
                if (i >= held) pages[i] = value;
            }
            held = goal;
        } else if (cmd != 'C') return 1;
        struct sysinfo info;
        if (sysinfo(&info) || kill(worker, 0)) return 1;
        dprintf(tty, "%d %lu %lu %lu\n", worker, (unsigned long)atomic_load(ticks),
                info.totalram * info.mem_unit / MIB, held / MIB);
    }
    return 1;
}
