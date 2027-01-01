// Native callbacks and fork children must not enter the Blood runtime.
// The two nested-pointer operations borrow buffers only within a call.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/kvm.h>
#include <stdlib.h>
#include <stdio.h>
#include <sys/stat.h>
#include <limits.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/uio.h>
#include <signal.h>
#include <unistd.h>

#ifndef __x86_64__
#error Bloodboxer currently requires an x86-64 Linux target
#endif

_Static_assert(KVM_API_VERSION == 12 && KVM_EXIT_IO == 2 && KVM_EXIT_HLT == 5,
               "unexpected KVM API constants");

static int result(int rc) { return rc < 0 ? -errno : rc; }

// A malicious descriptor could target a protected block or race unplug.
// Ask Linux to check access during the copy. Boot RAM keeps its memcpy path.
int bb_hot_read(uint64_t address, uint8_t *dst, size_t len) {
    struct iovec local = {dst, len}, remote = {(void *)address, len};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == (ssize_t)len ? 0 : -EFAULT;
}
int bb_hot_write(uint64_t address, const uint8_t *src, size_t len) {
    struct iovec local = {(void *)src, len}, remote = {(void *)address, len};
    return process_vm_writev(getpid(), &local, 1, &remote, 1, 0) == (ssize_t)len ? 0 : -EFAULT;
}

// KVM_SET_SIGNAL_MASK unblocks these only while running the vCPU.
// Outside KVM_RUN the vCPU thread can take the mask without racing a
// handler. Other threads inherit the blocked set. See events.blood.
_Static_assert(SIGIO > SIGUSR1 && SIGIO > SIGUSR2 && SIGIO > SIGWINCH,
               "SIGIO must be last in the device signal set");
static sigset_t input_signal;
static volatile sig_atomic_t pending;
static void device_signal(int sig) {
    if (sig == SIGIO) pending |= 1;
    if (sig == SIGUSR1) pending |= 2;
    if (sig == SIGWINCH) pending |= 4;
    if (sig == SIGUSR2) pending |= 8;
}

int bb_wake_on(int cpu, int sig) {
    sigset_t old;
    sigaddset(&input_signal, sig);
    struct sigaction sa = { .sa_handler = device_signal };
    sigfillset(&sa.sa_mask); // Serialize different device handlers during the OR.
    if (sigaction(sig, &sa, NULL) || sigprocmask(SIG_BLOCK, &input_signal, &old)) return -errno;
    for (int i = 1; i < NSIG; i++) {
        if (sigismember(&input_signal, i)) sigdelset(&old, i);
    }
    struct { uint32_t len; uint8_t mask[8]; } mask = { .len = 8 };
    memcpy(mask.mask, &old, sizeof mask.mask);
    return result(ioctl(cpu, KVM_SET_SIGNAL_MASK, &mask));
}

uint8_t bb_take_pending(void) {
    // KVM may return EINTR with the signal still blocked and pending.
    // Consume it before re-entry. Bound the drain under sustained input.
    struct timespec zero = {0};
    // Linux x86-64 dequeues the lowest pending standard signal first.
    // SIGIO is last in this set. Once seen, skip the extra empty wait.
    // Later arrivals remain blocked until the next KVM_RUN.
    for (unsigned i = 0; i < 4; i++) {
        int sig = sigtimedwait(&input_signal, NULL, &zero);
        if (sig < 0) break;
        device_signal(sig);
        if (sig == SIGIO) break;
    }
    uint8_t mask = pending;
    pending = 0;
    return mask;
}

#include "smp_linux.h"

#include "snapshot.h"
#include "api_linux.h"
#include "persist.h"
