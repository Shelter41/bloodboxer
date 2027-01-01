// Linux x86-64 guest helper. The host owns the policy and treats every
// report as untrusted. No guest paths or host control socket cross the VM.
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <sys/io.h>
#include <sys/sysinfo.h>
#include <time.h>
#include <unistd.h>

#define REPORT_PORT 0x5b0

static int utilization(void) {
    FILE *f = fopen("/proc/meminfo", "r");
    if (!f) return -1;
    unsigned long total = 0, available = 0;
    char line[256];
    int found = 0;
    while (fgets(line, sizeof line, f)) {
        if (sscanf(line, "MemTotal: %lu", &total) == 1) continue;
        if (sscanf(line, "MemAvailable: %lu", &available) == 1) {
            found = 1;
            break;
        }
    }
    fclose(f);
    if (!found || !total || available > total) return -1;
    return 100 - (int)(available * 100 / total);
}

// "some" measures time with at least one task stalled on memory. Use the
// interval delta so we don't carry old pressure through a quiet period.
static int stalled(void) {
    static unsigned long long previous, previous_us;
    FILE *f = fopen("/proc/pressure/memory", "r");
    if (!f) return 0; // Linux can be built without PSI.
    unsigned long long counter;
    int ok = fscanf(f, "some avg10=%*s avg60=%*s avg300=%*s total=%llu", &counter);
    fclose(f);
    struct timespec now;
    if (ok != 1 || clock_gettime(CLOCK_MONOTONIC, &now)) return 0;
    unsigned long long us = now.tv_sec * 1000000ULL + now.tv_nsec / 1000;
    int pressure = previous_us && us > previous_us && counter >= previous &&
                   (counter - previous) * 100 >= us - previous_us;
    previous = counter;
    previous_us = us;
    return pressure;
}

int main(void) {
    if (ioperm(REPORT_PORT, 1, 1)) {
        perror("memory-reporter: ioperm");
        return 1;
    }
    for (;;) {
        int percent = utilization();
        if (percent >= 0) outb(percent | (stalled() ? 128 : 0), REPORT_PORT);
        // Avoid frequent wakeups in lightly loaded guests. During a fill,
        // check free pages between reports until the early growth threshold.
        // Confirm demand with MemAvailable before notifying the host.
        struct sysinfo info;
        if (percent < 25 || percent >= 70 || sysinfo(&info) ||
            info.totalram * info.mem_unit > 768UL * 1024 * 1024) {
            usleep(250000);
            continue;
        }
        unsigned long start = info.freeram;
        for (int i = 0; i < 10; i++) {
            usleep(25000);
            if (sysinfo(&info)) break;
            if (info.freeram * 100 <= info.totalram * 30 &&
                info.freeram + info.totalram / 100 < start) break;
        }
    }
}
