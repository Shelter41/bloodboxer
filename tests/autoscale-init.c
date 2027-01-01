// Synthetic no-swap guest. Keep the allocator in a child so PID 1 can
// report a killed workload without terminating the whole test VM.
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

#define MIB (1024UL * 1024)

#ifdef ELASTIC_WORKLOAD
#include "elastic-workload.h"
#define WORKSPACE_MIB 3072
#else
#define WORKSPACE_MIB 704
#endif

static int workload(int fd) {
    volatile uint8_t *mem = mmap(NULL, WORKSPACE_MIB * MIB, PROT_READ | PROT_WRITE,
                                  MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (mem == MAP_FAILED) return 2;
    size_t held = 0;
    char c;
    while (read(fd, &c, 1) == 1) {
        if (c == 'Q') return 0;
#ifdef ELASTIC_WORKLOAD
        if (c == 'Z') {
            FILE *zones = fopen("/proc/zoneinfo", "r");
            if (!zones) return 8;
            char line[256], name[32];
            unsigned long pages, kernel = 0, movable = 0;
            int hot = 0;
            while (fgets(line, sizeof line, zones)) {
                if (sscanf(line, "Node %*d, zone %31s", name) == 1) hot = name[0] == 'M';
                if (sscanf(line, " pages free %lu", &pages) == 1) {
                    if (hot) movable += pages;
                    else kernel += pages;
                }
            }
            fclose(zones);
            dprintf(fd, "%lu %lu\n", kernel * 4, movable * 4);
            continue;
        }
#endif
        size_t goal = c == 'A' ? 416 : c == 'B' ? 656 : c == 'C' ? 704 : c == 'D' ? 64 : held;
#ifdef ELASTIC_WORKLOAD
        if (c == 'G' && compress_logs()) return 7;
        if (c == 'E') goal = 992;
        if (c == 'F') goal = 1552;
        if (c == 'H') goal = 2336;
        if (c == 'I') goal = 3072;
#endif
        for (size_t i = 0; i < (goal > held ? goal : held) * MIB; i += 4096) {
            uint8_t v = 1 + (i / 4096) % 251;
            if (i < held * MIB && mem[i] != v) return 3;
            if (i >= held * MIB) mem[i] = v;
        }
        if (goal < held && madvise((void *)(mem + goal * MIB), (held - goal) * MIB, MADV_DONTNEED)) return 4;
        held = goal;
        struct sysinfo info;
        if (sysinfo(&info)) return 5;
        dprintf(fd, "%d %lu %lu\n", getpid(), held, info.totalram * info.mem_unit / MIB);
    }
    return 6;
}

int main(void) {
    mkdir("/proc", 0555);
    mkdir("/dev", 0755);
    if (mount("proc", "/proc", "proc", 0, NULL)) return 1;
    mknod("/dev/ttyS0", S_IFCHR | 0600, makedev(4, 64));
#ifdef ELASTIC_WORKLOAD
    mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
#endif
    int fd = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    struct termios attrs;
    if (fd < 0 || tcgetattr(fd, &attrs)) return 1;
    cfmakeraw(&attrs);
    attrs.c_cflag |= CLOCAL | CREAD;
    if (tcsetattr(fd, TCSAFLUSH, &attrs)) return 1;
    pid_t reporter = fork();
    if (!reporter) {
        execl("/memory-reporter", "memory-reporter", NULL);
        return 2;
    }
    if (reporter < 0) return 1;
    pid_t worker = fork();
    if (!worker) return workload(fd);
    if (worker < 0) return 1;
    dprintf(fd, "PSI %d\nBB_READY\n", access("/proc/pressure/memory", R_OK) == 0);
    int status;
    if (waitpid(worker, &status, 0) != worker) return 1;
    if (status) {
        dprintf(fd, "EXIT %d\n", status);
        char c;
        while (read(fd, &c, 1) == 1 && c != 'Q') {}
    }
    return reboot(RB_AUTOBOOT);
}
