// One blocking KVM_RUN per OS thread. A socketpair transfers exclusive
// access to the run page back to the Blood device loop on every exit.
// Only scalar fds cross the thread boundary. No Blood runtime pointers.
#include <pthread.h>
#include <poll.h>
#include <sys/signalfd.h>

struct bb_runner {
    pthread_t thread;
    int cpu, pair[2];
};
static struct bb_runner runners[8];
static struct pollfd ready[9];
static unsigned started, cursor;

static void interrupt_run(int sig) { (void)sig; }

static void *run_thread(void *ptr) {
    struct bb_runner *r = ptr;
    int ch = r->pair[1];
    char token;
    while (recv(ch, &token, 1, 0) == 1) {
        // An AP awakened for INIT can still be waiting for SIPI.
        int rc;
        do { rc = result(ioctl(r->cpu, KVM_RUN, 0UL)); } while (rc == -EAGAIN);
        if (rc == -EINTR) {
            // KVM may restore the blocked mask before delivering the kick.
            sigset_t kick;
            sigemptyset(&kick);
            sigaddset(&kick, SIGURG);
            struct timespec zero = {0};
            (void)sigtimedwait(&kick, NULL, &zero);
        }
        if (send(ch, &rc, sizeof rc, MSG_NOSIGNAL) != sizeof rc) break;
    }
    shutdown(ch, SHUT_RDWR);
    return NULL;
}

int bb_runners_open(void) {
    sigset_t kick;
    sigemptyset(&kick);
    sigaddset(&kick, SIGURG);
    struct sigaction sa = { .sa_handler = interrupt_run };
    if (sigaction(SIGURG, &sa, NULL) || sigprocmask(SIG_BLOCK, &kick, NULL)) return -errno;
    int fd = signalfd(-1, &input_signal, SFD_CLOEXEC | SFD_NONBLOCK);
    if (fd < 0) return -errno;
    ready[0] = (struct pollfd){ .fd = fd, .events = POLLIN };
    return 0;
}

int bb_runner_add(int cpu) {
    if (started >= 8) return -EINVAL;
    // Block device signals even on CPU 0. Only the dispatcher consumes
    // them. A directed kick stays pending until this thread enters KVM.
    sigset_t blocked;
    if (sigprocmask(SIG_SETMASK, NULL, &blocked)) return -errno;
    sigdelset(&blocked, SIGURG);
    struct { uint32_t len; uint8_t mask[8]; } mask = { .len = 8 };
    memcpy(mask.mask, &blocked, sizeof mask.mask);
    if (ioctl(cpu, KVM_SET_SIGNAL_MASK, &mask)) return -errno;
    struct bb_runner *r = &runners[started];
    r->cpu = cpu;
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, r->pair)) return -errno;
    int rc = pthread_create(&r->thread, NULL, run_thread, r);
    if (rc) {
        close(r->pair[0]);
        close(r->pair[1]);
        return -rc;
    }
    ready[++started] = (struct pollfd){ .fd = r->pair[0], .events = POLLIN };
    return 0;
}

int bb_runner_go(uint32_t id) {
    if (id >= started) return -EINVAL;
    return send(runners[id].pair[0], "G", 1, MSG_NOSIGNAL) == 1 ? 0 : -EPIPE;
}

int bb_runner_kick(uint32_t id) {
    if (id >= started) return -EINVAL;
    return -pthread_kill(runners[id].thread, SIGURG);
}

void bb_runners_close(void) {
    for (unsigned i = 0; i < started; i++) {
        shutdown(runners[i].pair[0], SHUT_RDWR);
        bb_runner_kick(i);
    }
    while (started) {
        struct bb_runner *r = &runners[--started];
        pthread_join(r->thread, NULL);
        close(r->pair[0]);
        close(r->pair[1]);
    }
    close(ready[0].fd);
}

// Return zero for a device signal, or one plus the CPU index. During a
// pause barrier leave external input queued until the device loop resumes.
int bb_runner_wait(int barrier, struct bb_exit *event) {
    int first = barrier ? 1 : 0;
    for (;;) {
        int n = poll(ready + first, started + 1 - first, -1);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) return -errno;
        if (!barrier && ready[0].revents) {
            struct signalfd_siginfo info;
            if (read(ready[0].fd, &info, sizeof info) != sizeof info) return -EIO;
            device_signal(info.ssi_signo);
            *event = (struct bb_exit){ .reason = KVM_EXIT_INTR, .value = pending };
            pending = 0;
            return 0;
        }
        for (unsigned i = 0; i < started; i++) {
            cursor = cursor % started + 1;
            if (!ready[cursor].revents) continue;
            int rc;
            if (recv(ready[cursor].fd, &rc, sizeof rc, 0) != sizeof rc) return -EIO;
            if (rc == -EINTR) *event = (struct bb_exit){ .reason = KVM_EXIT_INTR };
            else if (rc < 0) return rc;
            else *event = (struct bb_exit){0};
            return (int)cursor;
        }
    }
}
