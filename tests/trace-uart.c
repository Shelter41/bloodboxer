// Diagnostic build only. Timestamp the three UART events in the dispatcher.
#include "host.c"
#include <stdio.h>
#include <time.h>

static int64_t accepted, consumed;

static int64_t monotonic_us(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) abort();
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

void bb_trace_byte(int step) {
    if (step == 0) {
        accepted = monotonic_us();
        consumed = 0;
    } else if (accepted && step == 1) {
        consumed = monotonic_us();
    } else if (accepted && step == 2) {
        if (!consumed) abort();
        fprintf(stderr, "UART %ld %ld us\n", (long)(consumed - accepted), (long)(monotonic_us() - consumed));
        accepted = 0;
    }
}
