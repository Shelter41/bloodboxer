// Linux transport for one supervisor and one VMM process. All routing,
// request validation, configuration and lifecycle decisions live in api.blood.
#include <poll.h>
#include <time.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/wait.h>
#include <stdio.h>

static int listener = -1, signals_fd = -1, peer = -1, channel = -1;
static pid_t guest_pid = -1;
static sigset_t saved_mask;
static char socket_path[sizeof(((struct sockaddr_un *)0)->sun_path)];

int64_t bb_mono_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

int bb_listen(const uint8_t *path, size_t len) {
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    if (!len || len >= sizeof addr.sun_path || memchr(path, 0, len)) return -EINVAL;
    memcpy(addr.sun_path, path, len);
    umask(0077);
    sigset_t mask;
    sigemptyset(&mask);
    sigaddset(&mask, SIGTERM);
    sigaddset(&mask, SIGINT);
    sigaddset(&mask, SIGCHLD);
    if (sigprocmask(SIG_BLOCK, &mask, &saved_mask)) return -errno;
    signals_fd = signalfd(-1, &mask, SFD_CLOEXEC | SFD_NONBLOCK);
    if (signals_fd < 0) return -errno;
    listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (listener < 0 || bind(listener, (void *)&addr, sizeof addr)) return -errno;
    memcpy(socket_path, addr.sun_path, sizeof socket_path);
    return result(listen(listener, 16));
}

void bb_stop_child(void) {
    if (channel >= 0) close(channel);
    channel = -1;
    if (guest_pid <= 0) return;
    kill(guest_pid, SIGKILL);
    while (waitpid(guest_pid, NULL, 0) < 0 && errno == EINTR) {}
    guest_pid = -1;
}

void bb_api_cleanup(void) {
    if (peer >= 0) close(peer);
    if (listener >= 0) close(listener);
    if (signals_fd >= 0) close(signals_fd);
    if (socket_path[0]) unlink(socket_path);
}

// Return 1 for a client, 0 for shutdown, negative errno for server failure.
int bb_accept(int *status) {
    if (peer >= 0) { close(peer); peer = -1; }
    for (;;) {
        struct pollfd fds[] = {{listener, POLLIN, 0}, {signals_fd, POLLIN, 0}};
        if (poll(fds, 2, -1) < 0) {
            if (errno == EINTR) continue;
            return -errno;
        }
        if (fds[1].revents) {
            struct signalfd_siginfo info;
            if (read(signals_fd, &info, sizeof info) != sizeof info) return -EIO;
            if (info.ssi_signo != SIGCHLD) return 0;
            // An unsuccessful launch may already have been reaped for retry.
            int rc;
            if (guest_pid <= 0 || waitpid(guest_pid, &rc, WNOHANG) <= 0) continue;
            guest_pid = -1;
            *status = WIFEXITED(rc) ? WEXITSTATUS(rc) : 1;
            return 0;
        }
        peer = accept4(listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
        if (peer >= 0) return 1;
        if (errno != EAGAIN && errno != EINTR) return -errno;
    }
}

// The caller supplies the remaining time for this poll. A signal wakes
// blocked I/O so shutdown does not wait for a stalled HTTP client.
static int wait_peer(short events, int timeout) {
    struct pollfd fds[] = {{peer, events, 0}, {signals_fd, POLLIN, 0}};
    return timeout > 0 && poll(fds, 2, timeout) > 0 && !fds[1].revents;
}

int bb_receive(uint8_t *dst, size_t len, int timeout) {
    if (!wait_peer(POLLIN, timeout)) return -ETIMEDOUT;
    return result(recv(peer, dst, len, 0));
}

int bb_respond(const uint8_t *data, size_t len, int timeout) {
    ssize_t n = send(peer, data, len, MSG_NOSIGNAL);
    if (n < 0 && errno == EAGAIN && wait_peer(POLLOUT, timeout))
        n = send(peer, data, len, MSG_NOSIGNAL);
    return result(n);
}

// A negative guest response is distinct from losing the channel.
int bb_wait_ack(int timeout, int *status) {
    struct pollfd fds[] = {{channel, POLLIN, 0}, {signals_fd, POLLIN, 0}};
    if (poll(fds, 2, timeout) > 0 && fds[0].revents &&
        recv(channel, status, sizeof *status, MSG_TRUNC) == sizeof *status) return 0;
    return -EPIPE;
}

int bb_launch(const uint8_t *args, size_t len, const uint8_t *tap, size_t ntap,
              int paused, int thp, uint32_t mib, uint32_t cpus, int dirty, int realtime, uint32_t hot_mib,
              const uint8_t *profile, size_t nprofile, const uint8_t *iface, size_t nid, int mmds, const uint8_t *mac, size_t nmac, int reporting) {
    if (guest_pid > 0 || !len || len > 65536 || args[len-1] ||
        nprofile >= PATH_MAX || (nprofile && memchr(profile, 0, nprofile)) ||
        nmac > 17 || (nmac && memchr(mac, 0, nmac)) ||
        nid > 64 || (nid && memchr(iface, 0, nid)) ||
        ntap >= IFNAMSIZ || (ntap && memchr(tap, 0, ntap))) return -EINVAL;
    char name[IFNAMSIZ] = {0}, packed[65536];
    char id[65] = {0}, address[18] = {0};
    if (nmac) memcpy(address, mac, nmac);
    if (nid) memcpy(id, iface, nid);
    if (ntap) memcpy(name, tap, ntap);
    memcpy(packed, args, len);
    char *argv[70] = {"bloodboxer"};
    size_t argc = 1;
    for (size_t i = 0; i < len; i += strlen(packed + i) + 1) {
        if (argc >= 69) return -EINVAL;
        argv[argc++] = packed + i;
    }
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) return -errno;
    pid_t parent = getpid();
    pid_t pid = fork();
    if (!pid) {
        // The supervisor is single threaded. Only the control socket and
        // standard streams are needed after exec. Keep the VMM tied to us.
        char number[32], hot[16], memory[16], count[16], path[PATH_MAX] = {0};
        if (nprofile) memcpy(path, profile, nprofile);
        snprintf(hot, sizeof hot, "%u", hot_mib);
        snprintf(count, sizeof count, "%u", cpus);
        snprintf(memory, sizeof memory, "%u", mib);
        snprintf(number, sizeof number, "%d", pair[1]);
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
            sigprocmask(SIG_SETMASK, &saved_mask, NULL) ||
            fcntl(pair[1], F_SETFD, 0) ||
            setenv("BLOODBOXER_CONTROL_FD", number, 1) ||
            setenv("BLOODBOXER_MAC", address, 1) ||
            setenv("BLOODBOXER_IFACE", id, 1) ||
            setenv("BLOODBOXER_FREE_PAGE_REPORTING", reporting ? "1" : "0", 1) ||
            setenv("BLOODBOXER_MMDS", mmds ? "V2" : "", 1) ||
            setenv("BLOODBOXER_TAP", name, 1) ||
            setenv("BLOODBOXER_VCPUS", count, 1) ||
            setenv("BLOODBOXER_HOTPLUG_MIB", hot, 1) ||
            setenv("BLOODBOXER_MEMORY_MIB", memory, 1) ||
            setenv("BLOODBOXER_TRACK_DIRTY", dirty ? "1" : "0", 1) ||
            setenv("BLOODBOXER_CLOCK_REALTIME", realtime ? "1" : "0", 1) ||
            setenv("BLOODBOXER_PREFETCH", path, 1) ||
            setenv("BLOODBOXER_THP", thp ? "1" : "0", 1) ||
            (paused ? setenv("BLOODBOXER_PAUSED", "1", 1) : unsetenv("BLOODBOXER_PAUSED")))
            _exit(126);
        execv("/proc/self/exe", argv);
        _exit(127);
    }
    int err = errno;
    close(pair[1]);
    if (pid < 0) { close(pair[0]); return -err; }
    channel = pair[0];
    guest_pid = pid;
    return 0;
}

int bb_interrupt_child(void) {
    return guest_pid <= 0 ? -EINVAL : result(kill(guest_pid, SIGUSR2));
}

int bb_request(const uint8_t *msg, size_t len) {
    return send(channel, msg, len, MSG_NOSIGNAL) == (ssize_t)len ? 0 : -EPIPE;
}
