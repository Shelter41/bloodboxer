// KVM_RUN owns a run page until it publishes its exit. Only the Blood
// dispatcher can hand it back with sem_post. No runtime pointers cross
// threads and idle workers sleep without polling.
#include <semaphore.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <pthread.h>
#include <poll.h>
#include <sys/signalfd.h>

struct bb_runner {
    pthread_t thread;
    int cpu;
    unsigned bit;
    sem_t go;
    _Atomic int stop, rc;
};
static struct bb_runner runners[8];
static struct pollfd ready[2];
static unsigned started;

static void interrupt_run(int sig) { (void)sig; }

static void *run_thread(void *ptr) {
    struct bb_runner *r = ptr;
    for (;;) {
        // The semaphore and eventfd outlive every thread. A broken
        // handoff cannot safely continue or leave the dispatcher asleep.
        while (sem_wait(&r->go)) if (errno != EINTR) abort();
        if (atomic_load(&r->stop)) break;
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
        // There is at most one outstanding exit per worker, so eventfd
        // addition unions distinct bits and cannot overflow (sum <= 255).
        atomic_store_explicit(&r->rc, rc, memory_order_release);
        while (eventfd_write(ready[1].fd, r->bit)) if (errno != EINTR) abort();
    }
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
    int exits = eventfd(0, EFD_CLOEXEC);
    if (exits < 0) { int err = errno; close(fd); return -err; }
    ready[1] = (struct pollfd){ .fd = exits, .events = POLLIN };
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
    r->bit = 1u << started;
    atomic_init(&r->stop, 0);
    atomic_init(&r->rc, 0);
    if (sem_init(&r->go, 0, 0)) return -errno;
    int rc = pthread_create(&r->thread, NULL, run_thread, r);
    if (rc) {
        sem_destroy(&r->go);
        return -rc;
    }
    started++;
    return 0;
}

int bb_runner_go(uint32_t id) {
    if (id >= started) return -EINVAL;
    return result(sem_post(&runners[id].go));
}

int bb_runner_result(uint32_t id) {
    if (id >= started) return -EINVAL;
    int rc = atomic_load_explicit(&runners[id].rc, memory_order_acquire);
    return rc == -EINTR ? 1 : rc;
}

int bb_runner_kick(uint32_t id) {
    if (id >= started) return -EINVAL;
    return -pthread_kill(runners[id].thread, SIGURG);
}

void bb_runners_close(void) {
    for (unsigned i = 0; i < started; i++) {
        atomic_store(&runners[i].stop, 1);
        sem_post(&runners[i].go);
        bb_runner_kick(i);
    }
    while (started) {
        struct bb_runner *r = &runners[--started];
        pthread_join(r->thread, NULL);
        sem_destroy(&r->go);
    }
    close(ready[0].fd);
    close(ready[1].fd);
}

// Return zero for a device signal, or a batch of ready CPUs. During a
// pause barrier leave external input queued until the device loop resumes.
int bb_runner_wait(int barrier, struct bb_exit *event) {
    int first = barrier ? 1 : 0;
    for (;;) {
        int n = poll(ready + first, 2 - first, -1);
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
        eventfd_t batch;
        if (eventfd_read(ready[1].fd, &batch)) {
            if (errno == EINTR) continue;
            return -errno;
        }
        return (int)batch;
    }
}
