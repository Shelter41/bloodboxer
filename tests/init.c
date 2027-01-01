// Trusted PID 1 fixture. A successful boot must reach userspace with working
// console output and a kernel view of the supplied physical memory map.
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/klog.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#ifdef BENCH_EXIT
#include <sys/io.h>
#include <time.h>
// Guest only. Read COM1 line status without consuming input or emitting
// output. Measure a batch to amortize the guest clock and console costs.
static int measure_exits(int console) {
    if (getpid() != 1 || ioperm(0x3fd, 1, 1)) return 1;
    struct timespec begin, end;
    unsigned count = 50000, ready = 0;
    for (unsigned i = 0; i < 1000; i++) (void)inb(0x3fd);
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &begin)) return 1;
    for (unsigned i = 0; i < count; i++) ready += !!(inb(0x3fd) & 32);
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &end) || !ready) return 1;
    long ns = (end.tv_sec - begin.tv_sec) * 1000000000L + end.tv_nsec - begin.tv_nsec;
    dprintf(console, "BB_PIO %u %ld\n", count, ns);
    return 0;
}
#endif

// Keep verbose initcall instrumentation off the serial path until after
// the readiness marker. Printing during the boot would dominate the timing.
static int report_calls(int console) {
    static char log[1024 * 1024];
    int n = klogctl(3, log, sizeof log - 1);
    if (n <= 0) return 1;
    log[n] = 0;
    int count = 0;
    for (char *line = strtok(log, "\n"); line; line = strtok(NULL, "\n")) {
        const char *call = strstr(line, "initcall ");
        if (!call || !strstr(call, " returned ")) continue;
        const char *duration = strstr(call, " after ");
        unsigned us;
        char name[128];
        if (duration && sscanf(duration, " after %u", &us) == 1 &&
            sscanf(call, "initcall %127[^+ ]", name) == 1) {
            if (us >= 100) dprintf(console, "BB_CALL %s %u\n", name, us);
            count++;
        }
    }
    dprintf(console, "BB_COUNT %d\n", count);
    return !count;
}

int main(int argc, char **argv) {
    mkdir("/dev", 0755);
    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    int console = open("/dev/console", O_WRONLY);
    if (console < 0) return 1;
    mkdir("/proc", 0755);
    if (mount("proc", "/proc", "proc", 0, NULL)) return 2;
    FILE *map = fopen("/proc/iomem", "r");
    if (!map) return 3;
    char line[256];
    while (fgets(line, sizeof(line), map)) {
        if (!strstr(line, "System RAM")) continue;
        size_t n = strlen(line);
        if (write(console, line, n) != (ssize_t)n) return 4;
    }
    fclose(map);
    const char ready[] = "Bloodboxer: init reached userspace\n";
    if (write(console, ready, sizeof(ready) - 1) != sizeof(ready) - 1) return 5;
    if (argc == 2 && !strcmp(argv[1], "initcalls") && report_calls(console)) return 6;
#ifdef BENCH_EXIT
    if (measure_exits(console)) return 7;
#else
    sleep(1);
#endif
    return reboot(RB_AUTOBOOT);
}
