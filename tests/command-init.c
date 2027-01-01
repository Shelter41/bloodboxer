// Trusted benchmark PID 1. Use the same fixed commands over COM1 or a persistent vsock stream.
#define _GNU_SOURCE
#include <endian.h>
#include <fcntl.h>
#include <sched.h>
#include <cpuid.h>
#include <stdatomic.h>
#include <signal.h>
#include <sys/socket.h>
#include <linux/vm_sockets.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/mount.h>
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

// One shell process for the fixed builtin benchmark only. The pipes are
// private to PID 1 and the input never comes from the host protocol.
static int worker_echo(void) {
    static int writer = -1, reader = -1;
    if (writer < 0) {
        int input[2], output[2];
        if (pipe2(input, O_CLOEXEC) || pipe2(output, O_CLOEXEC)) return -1;
        pid_t pid = fork();
        if (pid < 0) return -1;
        if (!pid) {
            if (dup2(input[0], 0) < 0 || dup2(output[1], 1) < 0) _exit(126);
            // PID 1 may have started without stdin, making input[0] already 0.
            if (fcntl(0, F_SETFD, 0)) _exit(126);
            execl("/bin/sh", "sh", "-s", NULL);
            _exit(127);
        }
        close(input[0]);
        close(output[1]);
        writer = input[1];
        reader = output[0];
    }
    char reply[6];
    if (write(writer, "echo hello\n", 11) != 11) return -1;
    size_t n = 0;
    while (n < sizeof reply) {
        ssize_t count = read(reader, reply + n, sizeof reply - n);
        if (count <= 0) return -1;
        n += count;
    }
    return memcmp(reply, "hello\n", 6) || write(1, reply, 6) != 6 ? -1 : 0;
}

static int command(char request) {
    if (request == 'W') return worker_echo();
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (!pid) {
        switch (request) {
        case 'g': execl("/bin/gzip", "gzip", "-t", "/bin/log.gz", NULL); break;
        case 'm': execl("/bin/scan", "scan", NULL); break;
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

// Framing fixture for command_channel.py. Echo the opaque request ID.
// Only the same fixed /bin/true and no-op as the single-byte probe are safe.
static int framed(int fd) {
    unsigned char frame[21] = {'!'};
    for (size_t used = 1; used < 14;) {
        ssize_t n = read(fd, frame + used, 14 - used);
        if (n <= 0) return -1;
        used += n;
    }
    if (memcmp(frame + 9, "\0\0\0\1", 4)) return -1;
    uint64_t start = now();
    if (frame[13] != 'P' && (frame[13] != 'T' || command('T'))) return -1;
    uint64_t elapsed = htobe64(now() - start);
    frame[12] = 8;
    memcpy(frame + 13, &elapsed, sizeof elapsed);
    return write(1, frame, sizeof frame) == sizeof frame ? 0 : -1;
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

// Each worker owns one cache line and can run only on its assigned CPU.
// Guest replies after restore prove that every pinned process made progress.
struct progress { _Alignas(64) _Atomic uint64_t ticks; };
static struct progress *load;
static pid_t workers[8];

// Mount only for the CPU budget fixture. The command workload and the
// guest helper both use the same kernel's view of possible and online CPUs.
static int present;
static int topology(void) {
    if (!present) {
        mkdir("/sys", 0755);
        if (mount("sysfs", "/sys", "sysfs", 0, NULL)) return -1;
        FILE *f = fopen("/sys/devices/system/cpu/present", "r");
        if (!f) return -1;
        int last = 0;
        int n = fscanf(f, "0-%d", &last);
        fclose(f);
        if (n < 0 || last < 0 || last >= 8) return -1;
        present = last + 1;
    }
    return dprintf(1, "%d\n", present);
}

static int resize_probe(char cmd) {
    if (!present || load) return -1;
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (!pid) {
        if (cmd == 'G' || cmd == 'K')
            execl("/bin/sh", "sh", "/bin/guest-cpus.sh", "8", "/bin/sh", "-c",
                  cmd == 'G' ? "read -r n < /sys/devices/system/cpu/online; echo $n" : "exit 17", NULL);
        else execl("/bin/sh", "sh", "/bin/guest-cpus.sh", cmd == 'J' ? "4" : "2", NULL);
        _exit(127);
    }
    int status;
    if (waitpid(pid, &status, 0) != pid || !WIFEXITED(status) ||
        WEXITSTATUS(status) != (cmd == 'K' ? 17 : 0)) return -1;
    return dprintf(1, "done\n");
}

static int amd_guest(void) {
    unsigned a, b, c, d;
    __cpuid(0, a, b, c, d);
    return b == 0x68747541 && d == 0x69746e65 && c == 0x444d4163;
}

static int check_core(unsigned id, unsigned count) {
    unsigned a, b, c, d;
    if (!amd_guest()) {
        __cpuid_count(11, 1, a, b, c, d);
        return (b & 0xffff) == count && (c >> 8) == 2 && d == id;
    }
    // Both VMMs expose one node and one thread per core. The APIC
    // address width may be wider than the minimum needed for this VM.
    __cpuid(0x80000000, a, b, c, d);
    if (a < 0x8000001e) return 0;
    __cpuid(0x80000001, a, b, c, d);
    if (!(c & (1u << 22))) return 0;
    __cpuid(0x80000008, a, b, c, d);
    if ((c & 255) + 1 != count || (1u << ((c >> 12) & 15)) < count) return 0;
    __cpuid(0x8000001e, a, b, c, d);
    return a == id && (b & 0xffff) == id && !(c & 0x7ff);
}

// Hold a distinct live YMM15 on each pinned vCPU. No calls or spills
// between the AVX2 instruction and the parent's post-resume release.
static int hold_vector(unsigned id) {
    unsigned char input[32], output[32];
    for (unsigned j = 0; j < sizeof input; j++) input[j] = 17 + 7 * id + j;
    __asm__ volatile(
        "vmovdqu %[in], %%ymm15\n"
        "vpaddb %%ymm15, %%ymm15, %%ymm15\n"
        "movq $1, (%[flag])\n"
        "1: pause\n"
        "cmpq $2, (%[flag])\n"
        "jne 1b\n"
        "vmovdqu %%ymm15, %[out]\n"
        "vzeroupper"
        : [out] "=m"(output) : [in] "m"(input), [flag] "r"(&load[id].ticks)
        : "ymm15", "memory", "cc");
    for (unsigned j = 0; j < sizeof output; j++)
        if (output[j] != 2 * input[j]) return 11;
    return 0;
}

// Opt-in scheduler diagnostic. Keep the samples in guest memory until
// after the host has timed the first ping. PID 1 is single-threaded.
static struct { uint64_t wall, cpu; } stamps[3];
static void sample_clock(unsigned i) {
    struct timespec t;
    stamps[i].wall = now();
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) _exit(80);
    stamps[i].cpu = t.tv_sec * 1000000000ULL + t.tv_nsec;
}

static int cpu_probe(char cmd) {
    cpu_set_t mask;
    if (sched_getaffinity(0, sizeof mask, &mask)) return -1;
    int n = CPU_COUNT(&mask);
    if (n < 1 || n > 8) return -1;
    if (cmd == 'O') return dprintf(1, "%d\n", n);
    if (cmd == 't') {
        // Visit every CPU once without starting the benchmark's busy loops.
        for (int i = 0; i < n; ++i) {
            cpu_set_t one;
            CPU_ZERO(&one);
            CPU_SET(i, &one);
            if (sched_setaffinity(0, sizeof one, &one) || sched_getcpu() != i) return -1;
            if (n > 1 && !check_core(i, n)) return dprintf(1, "bad core %d\n", i);
        }
        if (sched_setaffinity(0, sizeof mask, &mask)) return -1;
        return dprintf(1, "%s %d\n", amd_guest() ? "AMD" : "Intel", n);
    }
    if (cmd == 'y' && !__builtin_cpu_supports("avx2")) return -1;
    if (cmd == 'L' || cmd == 'N' || cmd == 'y') {
        if (load) return -1;
        load = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
        if (load == MAP_FAILED) return -1;
        for (int i = 0; i < n; ++i) {
            workers[i] = fork();
            if (workers[i] < 0) return -1;
            if (workers[i] == 0) {
                CPU_ZERO(&mask);
                CPU_SET(i, &mask);
                if (sched_setaffinity(0, sizeof mask, &mask) || sched_getcpu() != i) _exit(8);
                if (n > 1 && !check_core(i, present ? present : n)) _exit(9);
                if (cmd == 'y') _exit(hold_vector(i));
                // Diagnostic only. Leave the guest agent at normal priority
                // while keeping every CPU busy on the same counter loop.
                if (cmd == 'N' && nice(10) != 10) _exit(10);
                for (;;) atomic_fetch_add_explicit(&load[i].ticks, 1, memory_order_relaxed);
            }
        }
        if (cmd == 'y') {
            uint64_t deadline = now() + 3000000000ULL;
            for (int i = 0; i < n; ++i)
                while (!atomic_load(&load[i].ticks)) {
                    if (now() > deadline) return -1;
                    usleep(1000);
                }
        }
        return dprintf(1, "started\n");
    }
    if (!load) return -1;
    if (cmd == 'z') {
        for (int i = 0; i < n; ++i) atomic_store(&load[i].ticks, 2);
        for (int i = 0; i < n; ++i) {
            int status;
            if (waitpid(workers[i], &status, 0) != workers[i] || status != 0) return -1;
        }
        munmap(load, 4096);
        load = NULL;
        return dprintf(1, "vectors ok\n");
    }
    if (cmd == 'Z') {
        for (int i = 0; i < n; ++i) {
            if (kill(workers[i], SIGKILL) || waitpid(workers[i], NULL, 0) != workers[i]) return -1;
        }
        munmap(load, 4096);
        load = NULL;
        return dprintf(1, "stopped\n");
    }
    if (cmd == 'r') sample_clock(0);
    for (int i = 0; i < n; ++i) {
        uint64_t value = atomic_load_explicit(&load[i].ticks, memory_order_relaxed);
        if (dprintf(1, "%lu%c", (unsigned long)value, i + 1 == n ? '\n' : ' ') < 0) return -1;
    }
    return n;
}

int main(int argc, char **argv) {
    int channel = argc == 2 && !strcmp(argv[1], "vsock") ? vsock() : serial();
    if (channel < 0 || dup2(channel, 1) < 0 || dup2(channel, 2) < 0) return 1;
    if (write(1, "BB_READY\n", 9) != 9) return 1;
    char request;
    unsigned counter = 0;
    unsigned populated = 0;
    unsigned char pattern = 0x5a;
    unsigned char *area = NULL;
    const unsigned mib = 1024 * 1024;
    while (read(channel, &request, 1) == 1) {
        if (request == '!') {
            if (framed(channel)) return 4;
            continue;
        }
        if (request == 'P' && stamps[0].wall) sample_clock(2);
        if (request == 'p') {
            if (!stamps[2].wall) return 9;
            if (dprintf(1, "%lu %lu %lu %lu %lu %lu\n", stamps[0].wall, stamps[0].cpu,
                        stamps[1].wall, stamps[1].cpu, stamps[2].wall, stamps[2].cpu) < 0) return 9;
            continue;
        }
        if (request == 'I') {
            if (topology() < 0) return 8;
            continue;
        }
        if (request == 'G' || request == 'K' || request == 'J' || request == 'j') {
            if (resize_probe(request) < 0) return 8;
            continue;
        }
        if (request == 'y' || request == 'z' || request == 't' || request == 'O' || request == 'L' || request == 'N' || request == 'R' || request == 'r' || request == 'Z') {
            if (cpu_probe(request) < 0) return 8;
            if (request == 'r') sample_clock(1);
            continue;
        }
        // Snapshot fixture. Touch real guest pages, then verify their contents
        // in each restored process after timing the first serial response.
        if (request == 'X' || request == 'Y') {
            if (!area || populated != 64) return 7;
            pattern = request == 'X' ? 0xa5 : 0;
            uint64_t start = now();
            memset(area, pattern, 64 * mib);
            uint64_t duration = now() - start;
            if (dprintf(1, "%llu\n", (unsigned long long)duration) < 0) return 7;
            continue;
        }
        if (request == 'M' || request == 'H' || request == 'F' || request == 'V') {
            if (request == 'V') {
                for (unsigned i = 0; i < populated * mib; ++i)
                    if (area[i] != pattern) return 7;
            } else {
                if (!area) area = mmap(NULL, 208 * mib, PROT_READ | PROT_WRITE,
                                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
                if (area == MAP_FAILED) return 7;
                populated = request == 'M' ? 64 : request == 'H' ? 160 : 208;
                pattern = 0x5a;
                memset(area, pattern, populated * mib);
            }
            if (dprintf(1, "%u\n", populated) < 0) return 7;
            continue;
        }
        if (request == 'D') {
            int fd = open("/snapshot-counter", O_CREAT | O_RDWR, 0600);
            char value = '0';
            if (fd < 0 || read(fd, &value, 1) < 0) return 6;
            ++value;
            if (pwrite(fd, &value, 1, 0) != 1 || fsync(fd) || close(fd)) return 6;
            sync();
            if (write(1, &value, 1) != 1) return 6;
            continue;
        }
        if (request == 'C') {
            char line[64];
            int n = snprintf(line, sizeof line, "%u %llu\n", ++counter, (unsigned long long)now());
            if (write(1, line, n) != n) return 5;
            continue;
        }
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
