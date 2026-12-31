// Exercise the blocking CPU handoff without /dev/kvm. Each simulated CPU
// sees the startup retry, completes one I/O exit, then waits for a kick.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <linux/kvm.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

struct bb_exit { uint32_t reason; uint16_t port; uint8_t value, direction; };
static sigset_t input_signal;
static int pending;
static void device_signal(int sig) { assert(sig == SIGUSR2); pending = 8; }
static int result(int rc) { return rc < 0 ? -errno : rc; }
static int fake_run(int cpu, unsigned long op) {
    static _Thread_local int turn;
    assert(cpu >= 0 && cpu < 8);
    if (op == KVM_SET_SIGNAL_MASK) return 0;
    assert(op == KVM_RUN);
    if (++turn == 1) { errno = EAGAIN; return -1; }
    if (turn == 2) return 0;
    sigset_t mask;
    sigfillset(&mask);
    sigdelset(&mask, SIGURG);
    return sigsuspend(&mask);
}
#define ioctl(fd, op, ...) fake_run(fd, op)
#include "../smp_linux.h"

int main(void) {
    sigemptyset(&input_signal);
    sigaddset(&input_signal, SIGUSR2);
    assert(!sigprocmask(SIG_BLOCK, &input_signal, NULL));
    struct bb_exit event;
    for (unsigned count = 2; count <= 8; count++) {
        assert(!bb_runners_open());
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_add(i));
        assert(bb_runner_go(count) < 0);
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_go(i));
        for (unsigned i = 0; i < count; i++) assert(!bb_runner_kick(i));
        assert(!raise(SIGUSR2));
        unsigned seen = 0, parked = 0;
        while (parked != (1u << count) - 1) {
            int id = bb_runner_wait(1, &event) - 1;
            assert(id >= 0 && (unsigned)id < count);
            unsigned bit = 1u << id;
            if (event.reason == KVM_EXIT_INTR) {
                assert((seen & bit) && !(parked & bit));
                parked |= bit;
            } else {
                assert(!(seen & bit));
                seen |= bit;
                assert(!bb_runner_go(id));
            }
        }
        assert(bb_runner_wait(0, &event) == 0 && event.value == 8);
        // Stop with half of the CPUs still blocked on an I/O reply.
        for (unsigned i = 0; i < count; i += 2) assert(!bb_runner_go(i));
        bb_runners_close();
    }
}
