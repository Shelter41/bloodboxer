// Exercise the blocking CPU handoff without /dev/kvm. Each simulated CPU
// sees the startup retry, completes a burst of exits, then waits for a kick.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <linux/kvm.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#define EXITS 256
#include <unistd.h>

static sigset_t input_signal;
static int result(int rc) { return rc < 0 ? -errno : rc; }
static int fake_run(int cpu, unsigned long op) {
    static _Thread_local int turn;
    assert(cpu >= 0 && cpu < 8);
    if (op == KVM_SET_SIGNAL_MASK) return 0;
    assert(op == KVM_RUN);
    if (++turn == 1) { errno = EAGAIN; return -1; }
    if (turn <= EXITS + 1) return 0;
    sigset_t mask;
    sigfillset(&mask);
    sigdelset(&mask, SIGURG);
    return sigsuspend(&mask);
}
#define ioctl(fd, op, ...) fake_run(fd, op)
static int restrict_runner(void) { return 0; }
#include "../smp_linux.h"

int main(void) {
    sigemptyset(&input_signal);
    sigaddset(&input_signal, SIGUSR2);
    assert(!sigprocmask(SIG_BLOCK, &input_signal, NULL));
    for (unsigned count = 2; count <= 8; count++) {
        int exits = eventfd(0, EFD_CLOEXEC);
        assert(exits >= 0);
        int signals = bb_runners_open(exits);
        assert(signals >= 0);
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_add(i));
        assert(bb_runner_go(count) < 0);
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_go(i));
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_kick(i));
        assert(!raise(SIGUSR2));
        unsigned seen[8] = {0}, parked = 0;
        while (parked != (1u << count) - 1) {
            eventfd_t batch;
            assert(!eventfd_read(exits, &batch));
            assert(batch > 0 && (unsigned)batch < (1u << count));
            assert(!(batch & parked));
            for (unsigned id = 0; id < count; id++) {
                unsigned bit = 1u << id;
                if (!(batch & bit)) continue;
                int rc = bb_runner_result(id);
                if (seen[id] == EXITS) {
                    assert(rc == 1);
                    parked |= bit;
                } else {
                    assert(!rc);
                    seen[id]++;
                    assert(!bb_runner_go(id));
                }
            }
        }
        struct signalfd_siginfo info;
        assert(read(signals, &info, sizeof info) == sizeof info && info.ssi_signo == SIGUSR2);
        // Stop with half of the CPUs still blocked on an I/O reply.
        for (unsigned i = 0; i < count; i += 2) assert(!bb_runner_go(i));
        bb_runners_close();
        close(signals);
        close(exits);
    }
}
