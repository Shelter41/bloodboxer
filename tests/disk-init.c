// PID 1 for a disposable Ubuntu root. No initramfs or host network.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdint.h>
#include <termios.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/statfs.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHECK(expr) do { if (!(expr)) { perror(#expr); return 1; } } while (0)

static uint64_t capacity(int fd) {
    uint64_t n = 0;
    return ioctl(fd, BLKGETSIZE64, &n) ? 0 : n;
}

int main(void) {
    if (mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) && errno != EBUSY) return 1;
    int console = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    CHECK(console >= 0);
    for (int i = 0; i < 3; ++i) CHECK(dup2(console, i) == i);
    struct termios attrs;
    CHECK(tcgetattr(console, &attrs) == 0);
    cfmakeraw(&attrs);
    attrs.c_cflag |= CLOCAL | CREAD;
    CHECK(tcsetattr(console, TCSAFLUSH, &attrs) == 0);
    setbuf(stdout, NULL);
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));
    int disk = open("/dev/vda", O_RDONLY | O_CLOEXEC);
    CHECK(disk >= 0);
    uint64_t initial = capacity(disk);
    CHECK(initial > 0);
    struct statfs fs;
    CHECK(!statfs("/", &fs) && fs.f_type == 0xef53);
    printf("BB_ROOT %llu\n", (unsigned long long)initial);
    int first = access("/disk-check", F_OK) != 0;
    int fd = open("/disk-check", first ? O_CREAT | O_EXCL | O_RDWR : O_RDONLY, 0600);
    CHECK(fd >= 0);
    uint8_t pattern[65536], data[sizeof pattern];
    for (size_t i = 0; i < sizeof pattern; i++) pattern[i] = (i * 31) ^ (i >> 8);
    if (first) {
        CHECK(write(fd, pattern, sizeof pattern) == sizeof pattern);
        CHECK(!fsync(fd));
        sync();
        unsigned long old_blocks = fs.f_blocks;
        printf("BB_GROW\n");
        for (int i = 0; i < 300 && capacity(disk) == initial; i++) usleep(100000);
        CHECK(capacity(disk) > initial);
        pid_t child = fork();
        CHECK(child >= 0);
        if (!child) {
            execl("/sbin/resize2fs", "resize2fs", "/dev/vda", NULL);
            _exit(127);
        }
        int status;
        CHECK(waitpid(child, &status, 0) == child && !status);
        CHECK(!statfs("/", &fs) && fs.f_blocks > old_blocks);
        printf("BB_RESIZED %llu\n", (unsigned long long)capacity(disk));
    }
    CHECK(pread(fd, data, sizeof data, 0) == sizeof data);
    CHECK(!memcmp(pattern, data, sizeof pattern));
    CHECK(!close(fd));
    if (!first) puts("BB_PERSISTED");
    sync();
    CHECK(!mount(NULL, "/", NULL, MS_REMOUNT | MS_RDONLY, NULL));
    puts("BB_CLEAN");
    return reboot(RB_AUTOBOOT);
}
