#define _GNU_SOURCE
// Trusted network snapshot fixture. Accept only the fixed exec probe from
// the peer. Neither metadata nor packets can select an executable.
#include <arpa/inet.h>
#include <fcntl.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); return 1; } } while (0)
static char response[65536];

#ifdef JAILED_CLONE
static int identity;
#endif
static int request(const char *token, int expected, char **body) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in dst = {.sin_family = AF_INET, .sin_port = htons(80)};
    CHECK(fd >= 0 && inet_pton(AF_INET, "169.254.169.254", &dst.sin_addr) == 1);
    struct timeval limit = {.tv_sec = 3};
    CHECK(!setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof limit));
    CHECK(!setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof limit));
    CHECK(!connect(fd, (struct sockaddr *)&dst, sizeof dst));
    char msg[2048];
    int n = snprintf(msg, sizeof msg,
        "%s HTTP/1.1\r\nHost: 169.254.169.254\r\nAccept: application/json\r\n"
        "Connection: close\r\n%s: %s\r\n\r\n",
#ifdef JAILED_CLONE
        identity == 2 ? "GET /latest/bloodboxer/activation" :
        identity ? "GET /latest/bloodboxer/identity" :
#endif
        token ? "GET /meta-data" : "PUT /latest/api/token",
        token ? "X-metadata-token" : "X-metadata-token-ttl-seconds", token ? token : "60");
    CHECK(n > 0 && (size_t)n < sizeof msg && write(fd, msg, n) == n);
    size_t off = 0;
    while (off < sizeof response - 1) {
        ssize_t got = read(fd, response + off, sizeof response - 1 - off);
        CHECK(got > 0);
        off += got;
        response[off] = 0;
        char *end = strstr(response, "\r\n\r\n");
        if (!end) continue;
        char *len = strcasestr(response, "content-length:");
        CHECK(len && len < end);
        *body = end + 4;
        if (strlen(*body) < strtoul(len + 15, NULL, 10)) continue;
        close(fd);
        int status = 0;
        CHECK(sscanf(response, "HTTP/%*s %d", &status) == 1 && status == expected);
        return 0;
    }
    return 1;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "probe")) return 0;
    mkdir("/dev", 0755);
    mknod("/dev/ttyS0", S_IFCHR | 0600, makedev(4, 64));
    int tty = open("/dev/ttyS0", O_RDWR | O_NOCTTY);
    struct termios attrs;
    CHECK(tty >= 0 && !tcgetattr(tty, &attrs));
    cfmakeraw(&attrs);
    CHECK(!tcsetattr(tty, TCSANOW, &attrs) && dup2(tty, 2) == 2);
    CHECK(argc == 4);
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(fd >= 0);
    struct ifreq req = {.ifr_name = "eth0"};
    struct sockaddr_in addr = {.sin_family = AF_INET};
    CHECK(!ioctl(fd, SIOCGIFHWADDR, &req));
    const unsigned char mac[] = {2, 0, 0, 0x11, 0x22, 0x44};
    CHECK(!memcmp(req.ifr_hwaddr.sa_data, mac, sizeof mac));
    CHECK(inet_pton(AF_INET, argv[1], &addr.sin_addr) == 1);
    memcpy(&req.ifr_addr, &addr, sizeof addr);
    CHECK(!ioctl(fd, SIOCSIFADDR, &req));
    addr.sin_addr.s_addr = htonl(0xffffff00);
    memcpy(&req.ifr_netmask, &addr, sizeof addr);
    CHECK(!ioctl(fd, SIOCSIFNETMASK, &req));
    req.ifr_flags = IFF_UP;
    CHECK(!ioctl(fd, SIOCSIFFLAGS, &req));
    CHECK(inet_pton(AF_INET, argv[2], &addr.sin_addr) == 1);
    addr.sin_port = htons(atoi(argv[3]));
    CHECK(!connect(fd, (struct sockaddr *)&addr, sizeof addr));
    char *body, old[1024], token[1024], buf[128], action;
    CHECK(!request(NULL, 200, &body) && strlen(body) < sizeof old);
    strcpy(old, body);
#ifdef JAILED_CLONE
    // Start the trusted helper before freezing, without any tenant input.
    mkdir("/etc", 0755);
    mknod("/dev/urandom", S_IFCHR | 0600, makedev(1, 9));
    int channel[2], output[2];
    CHECK(!pipe(channel) && !pipe(output));
    pid_t helper = fork();
    CHECK(helper >= 0);
    if (!helper) {
        CHECK(!close(channel[1]) && !close(output[0]));
        CHECK(dup2(channel[0], 0) == 0 && dup2(output[1], 1) == 1);
        close(output[1]);
        close(channel[0]);
        execl("/refresh-identity", "refresh-identity", NULL);
        _exit(127);
    }
    CHECK(!close(output[1]));
#endif
    CHECK(write(fd, "seed", 4) == 4 && read(fd, buf, sizeof buf) == 4 && !memcmp(buf, "seed", 4));
    CHECK(write(tty, "READY\n", 6) == 6);
#ifdef JAILED_CLONE
    // Freeze here. No user tasks run before the clone refreshes its ID.
    CHECK(read(fd, &action, 1) == 1);
#else
    CHECK(read(tty, &action, 1) == 1);
#endif
    if (action == 'Q') return reboot(RB_AUTOBOOT);
#if defined(DISK_CLONE) && defined(JAILED_CLONE)
    // The isolated Firecracker comparison supplies the same 48 random
    // bytes in its regular V2 document. It has no one-shot endpoint.
    int reference = action == 'F';
    CHECK(reference || action == 'G' || action == 'A');
#else
    CHECK(action == 'G');
#endif
    CHECK(!request(old, 401, &body));
    CHECK(!request(NULL, 200, &body) && strlen(body) < sizeof token && strcmp(old, body));
    strcpy(token, body);
#ifdef JAILED_CLONE
    int combined = action == 'A';
    identity = combined ? 2 : 1;
    CHECK(!request(token, 200, &body));
#ifdef DISK_CLONE
    if (reference && body[0] == '"' && strlen(body) == 98 && body[97] == '"') {
        body[97] = 0;
        body++;
    }
#endif
    size_t length = strlen(body);
    CHECK(combined ? (length > 104 && length <= 1128 && !memcmp(body, "BB01", 4)) : length == 96);
    CHECK(write(channel[1], body, length) == (ssize_t)length && !close(channel[1]));
    int result;
    CHECK(!close(channel[0]) && waitpid(helper, &result, 0) == helper && result == 0);
    int machine = open("/etc/machine-id", O_RDONLY);
    char name[64];
    CHECK(machine >= 0 && read(machine, buf, 33) == 33 && !close(machine));
    CHECK(!gethostname(name, sizeof name) && strlen(name) == 32);
    CHECK(!memcmp(buf, name, 32) && !memcmp(buf, body + (combined ? 8 : 0), 32));
    explicit_bzero(body, length);
    char metadata[1025] = {0};
    ssize_t count = read(output[0], metadata, sizeof metadata);
    CHECK(!close(output[0]) && count == (combined ? (ssize_t)length - 104 : 0));
#ifdef DISK_CLONE
    if (!reference && !combined) { CHECK(!request(token, 404, &body)); }
#else
    CHECK(!request(token, 404, &body));
#endif
    identity = 0;
    CHECK(write(fd, name, 32) == 32);
    if (combined) { body = metadata; }
    else
#endif
    { CHECK(!request(token, 200, &body)); }
    CHECK(strlen(body) < sizeof buf && write(fd, body, strlen(body)) == (ssize_t)strlen(body));
    int first = 1, status;
    pid_t pid;
    for (;;) {
        ssize_t len = read(fd, buf, sizeof buf);
        if (!first && len == 1 && buf[0] == 'Q') { action = 'Q'; break; }
        CHECK(len == 4 && !memcmp(buf, "exec", 4));
        pid = fork();
        CHECK(pid >= 0);
        if (!pid) {
#if defined(DISK_CLONE) && !defined(JAILED_CLONE)
            execl("/bin/true", "true", NULL);
#else
            execl("/init", "init", "probe", NULL);
#endif
            _exit(127);
        }
        CHECK(waitpid(pid, &status, 0) == pid && status == 0);
#ifdef DISK_CLONE
        // Persist the clone-specific identity before acknowledging the command.
        // The host reads it back independently after the VMM exits.
        if (first) {
            int id = open("/clone-id", O_WRONLY | O_CREAT | O_EXCL, 0600);
            CHECK(id >= 0 && write(id, body, strlen(body)) == (ssize_t)strlen(body));
            CHECK(!fsync(id) && !close(id));
            int root = open("/", O_DIRECTORY | O_RDONLY);
            CHECK(root >= 0 && !fsync(root) && !close(root));
        }
#endif
        CHECK(write(fd, body, strlen(body)) == (ssize_t)strlen(body));
        first = 0;
#ifndef JAILED_CLONE
        CHECK(read(tty, &action, 1) == 1);
        break;
#endif
    }
#ifdef JAILED_CLONE
    if (combined) {
        identity = 2;
        CHECK(!request(token, 404, &body));
        identity = 1;
        CHECK(!request(token, 404, &body));
        CHECK(write(fd, "consumed", 8) == 8);
    }
#endif
    if (action == 'V') {
#ifdef DISK_CLONE
        if (!access("/usr/sbin/clone-init", X_OK)) {
            pid = fork();
            CHECK(pid >= 0);
            if (!pid) { execl("/usr/sbin/init", "init", "verify", NULL); _exit(127); }
            CHECK(waitpid(pid, &status, 0) == pid && status == 0);
        }
#endif
        CHECK(!request(token, 200, &body) && strlen(body) > 4096);
        CHECK(strstr(body, "verified-end") && write(tty, "VERIFIED\n", 9) == 9);
        CHECK(read(tty, &action, 1) == 1);
    }
    CHECK(action == 'Q');
#ifdef DISK_CLONE
    // debugfs reads the main filesystem without replaying the ext4 journal.
    // Checkpoint it after the timed command, before the hardware reset.
    sync();
    CHECK(!mount(NULL, "/", NULL, MS_REMOUNT | MS_RDONLY, NULL));
#endif
    return reboot(RB_AUTOBOOT);
}
