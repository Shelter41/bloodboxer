// Test PID 1. Resolve the host through ARP and exchange UDP datagrams both ways.
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <arpa/inet.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); return 1; } } while (0)
int main(int argc, char **argv) {
    mkdir("/dev", 0755);
    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    int console = open("/dev/console", O_WRONLY);
    CHECK(console >= 0 && dup2(console, 1) == 1 && dup2(console, 2) == 2);
    CHECK(argc == 4);
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(fd >= 0);
    struct ifreq req = {.ifr_name = "eth0"};
    struct sockaddr_in addr = {.sin_family = AF_INET};
    CHECK(inet_pton(AF_INET, argv[1], &addr.sin_addr) == 1);
    memcpy(&req.ifr_addr, &addr, sizeof addr);
    CHECK(ioctl(fd, SIOCSIFADDR, &req) == 0);
    addr.sin_addr.s_addr = htonl(0xffffff00);
    memcpy(&req.ifr_netmask, &addr, sizeof addr);
    CHECK(ioctl(fd, SIOCSIFNETMASK, &req) == 0);
    req.ifr_flags = IFF_UP;
    CHECK(ioctl(fd, SIOCSIFFLAGS, &req) == 0);
    CHECK(inet_pton(AF_INET, argv[2], &addr.sin_addr) == 1);
    addr.sin_port = htons(atoi(argv[3]));
    CHECK(!connect(fd, (struct sockaddr *)&addr, sizeof addr));
    struct timeval limit = {.tv_sec = 3};
    CHECK(!setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof limit));
    for (unsigned i = 0; i < 256; ++i) {
        unsigned char data[1400], reply[1400];
        memset(data, i, sizeof data);
        CHECK(write(fd, data, sizeof data) == sizeof data);
        CHECK(read(fd, reply, sizeof reply) == sizeof reply);
        CHECK(!memcmp(data, reply, sizeof data));
    }
    puts("BB_NETWORK_OK");
    fflush(stdout);
    return reboot(RB_AUTOBOOT);
}
