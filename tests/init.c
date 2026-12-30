// Trusted PID 1 fixture. A successful boot must reach userspace with working
// console output and a kernel view of the supplied physical memory map.
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

int main(void) {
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
    sleep(1);
    return reboot(RB_AUTOBOOT);
}
