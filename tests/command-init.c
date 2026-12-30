// Trusted benchmark PID 1. Use the same fixed commands over COM1 or a persistent vsock stream.
#define _GNU_SOURCE
#include <fcntl.h>
#include <sys/socket.h>
#include <linux/vm_sockets.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

static uint64_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) _exit(2);
    return t.tv_sec * 1000000000ULL + t.tv_nsec;
}

static int command(char request) {
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (!pid) {
        switch (request) {
        case 'T': case 'A': execl("/bin/true", "true", NULL); break;
        case 'U': execl("/bin/uname", "uname", "-s", NULL); break;
        case 'S': execl("/bin/sh", "sh", "-c", "/bin/uname -s", NULL); break;
        case 'B': execl("/bin/sh", "sh", "-c", "printf '%0256d' 0", NULL); break;
        case 'E': execl("/bin/sh", "sh", "-c", "echo hello", NULL); break;
        }
        _exit(127);
    }
    int status;
    return waitpid(pid, &status, 0) == pid && status == 0 ? 0 : -1;
}

static int serial(void) {
    mkdir("/dev", 0755);
    mknod("/dev/ttyS0", S_IFCHR | 0600, makedev(4, 64));
    int tty = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    struct termios attrs;
    if (tty < 0 || tcgetattr(tty, &attrs)) return -1;
    cfmakeraw(&attrs);
    attrs.c_cflag |= CLOCAL | CREAD;
    return tcsetattr(tty, TCSAFLUSH, &attrs) ? -1 : tty;
}

static int vsock(void) {
    struct sockaddr_vm addr = {
        .svm_family = AF_VSOCK, .svm_cid = VMADDR_CID_HOST, .svm_port = 5000
    };
    int fd = socket(AF_VSOCK, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof addr)) {
        perror("vsock");
        return -1;
    }
    return fd;
}

int main(int argc, char **argv) {
    int channel = argc == 2 && !strcmp(argv[1], "vsock") ? vsock() : serial();
    if (channel < 0 || dup2(channel, 1) < 0 || dup2(channel, 2) < 0) return 1;
    if (write(1, "BB_READY\n", 9) != 9) return 1;
    char request;
    while (read(channel, &request, 1) == 1) {
        if (request == 'Q') return reboot(RB_AUTOBOOT);
        if (request == 'u') {
            // Fixed full-text case exercises multi-byte reads, including short reads.
            const char tail[] = "name -s\n";
            char input[sizeof tail - 1];
            for (size_t used = 0; used < sizeof input;) {
                ssize_t n = read(channel, input + used, sizeof input - used);
                if (n <= 0) return 2;
                used += n;
            }
            if (memcmp(input, tail, sizeof input)) return 2;
            request = 'U';
        }
        uint64_t start = now();
        if (request != 'P' && command(request)) return 3;
        uint64_t elapsed = now() - start;
        if (request == 'A' || request == 'P') {
            if (write(1, "+", 1) != 1) return 4;
        } else {
            char ack[16];
            int n = snprintf(ack, sizeof ack, "@%08x\n", (unsigned)elapsed);
            if (elapsed > UINT32_MAX || n != 10 || write(1, ack, n) != n) return 4;
        }
    }
    return 5;
}
