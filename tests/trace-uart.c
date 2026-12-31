// Diagnostic build for the single serial ping after a paused restore.
// Wrap only the three Linux calls at its boundaries. No trace in release builds.
#define bb_read_ready host_read_ready
#define bb_reply host_reply
#define bb_decode_exit host_decode_exit
#include "host.c"
#undef bb_read_ready
#undef bb_reply
#undef bb_decode_exit
#include <stdio.h>
#include <time.h>

static int64_t accepted, consumed;

static int64_t monotonic_us(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) abort();
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

int bb_read_ready(int fd, uint8_t *buf, size_t len) {
    int n = host_read_ready(fd, buf, len);
    if (n == 1 && *buf == 'P') {
        accepted = monotonic_us();
        consumed = 0;
    }
    return n;
}

void bb_reply(uint64_t address, uint8_t value) {
    if (accepted && ((struct kvm_run *)address)->io.port == 0x3f8 && value == 'P')
        consumed = monotonic_us();
    host_reply(address, value);
}

int bb_decode_exit(uint64_t address, uint64_t size, struct bb_exit *event) {
    int rc = host_decode_exit(address, size, event);
    if (accepted && !rc && event->reason == KVM_EXIT_IO && event->direction == 1 &&
        event->port == 0x3f8 && event->value == '+') {
        if (!consumed) abort();
        fprintf(stderr, "UART %ld %ld us\n", (long)(consumed - accepted), (long)(monotonic_us() - consumed));
        accepted = 0;
    }
    return rc;
}
