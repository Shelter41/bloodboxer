// The vCPU barrier freezes device DMA and KVM writes before fork. The
// writer inherits a private copy-on-write view. Never call the Blood
// runtime, allocate, or take a userspace lock in this multithreaded fork
// child. All buffers and the write plan were built before the fork.
#include <sys/prctl.h>
#include <sys/syscall.h>

// glibc only wraps this call from 2.34. Releases build against 2.28 so that
// one binary also loads on older distributions. Linux has it since 5.9.
#ifndef SYS_close_range
#define SYS_close_range 436
#endif
static int close_fds(unsigned first, unsigned last) {
    return syscall(SYS_close_range, first, last, 0);
}

static int frozen_sync(int fd) {
    int rc;
    do { rc = fdatasync(fd); } while (rc < 0 && errno == EINTR);
    return result(rc);
}

static int frozen_write(int fd, uint64_t off, const uint8_t *src, size_t len) {
    while (len) {
        ssize_t n = pwrite(fd, src, len, off);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return n ? -errno : -EIO;
        src += n;
        off += n;
        len -= n;
    }
    return 0;
}

static int sync_dir(int fd) {
    int rc;
    do { rc = fsync(fd); } while (rc < 0 && errno == EINTR);
    return result(rc);
}

static int write_frozen(int job, uint64_t base, uint64_t bytes,
                        const uint8_t *state, size_t ns, const uint8_t *prefix, size_t np,
                        const uint64_t *ranges, size_t nr, int packed) {
    if (mkdirat(job, "pending", 0700)) return -errno;
    int dir = openat(job, "pending", O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
    if (dir < 0) return -errno;
    int flags = O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC;
    int fd = openat(dir, "memory", flags, 0600);
    if (fd < 0) return -errno;
    int rc = frozen_write(fd, 0, prefix, np);
    if (!rc && !packed) rc = result(ftruncate(fd, np + bytes));
    uint64_t dest = np;
    for (size_t i = 0; !rc && i < nr; i += 2) {
        if (ranges[i] > bytes || ranges[i+1] > bytes - ranges[i]) return -EOVERFLOW;
        rc = frozen_write(fd, packed ? dest : np + ranges[i], (const uint8_t *)base + ranges[i], ranges[i+1]);
        dest += ranges[i+1];
    }
    if (!rc) rc = frozen_sync(fd);
    if (close(fd) && !rc) rc = -errno;
    if (rc) return rc;
    fd = openat(dir, "state", flags, 0600);
    if (fd < 0) return -errno;
    rc = frozen_write(fd, 0, state, ns);
    if (!rc) rc = frozen_sync(fd);
    if (close(fd) && !rc) rc = -errno;
    if (!rc) rc = sync_dir(dir);
    if (rc) return rc;
    if (renameat2(job, "pending", job, "snapshot", RENAME_NOREPLACE)) return -errno;
    rc = sync_dir(job);
    if (rc) {
        // Do not advertise a failed durability barrier as a committed pair.
        (void)renameat2(job, "snapshot", job, "pending", RENAME_NOREPLACE);
        (void)sync_dir(job);
    }
    return rc;
}

int bb_fork_writer(int parent, int job, uint64_t base, uint64_t bytes,
                   const uint8_t *state, size_t ns, const uint8_t *prefix, size_t np,
                   const uint64_t *ranges, size_t nr, int packed) {
    // The guest process only creates persistence children. Auto-reap even
    // when the next API request comes hours after this snapshot finishes.
    struct sigaction sa = { .sa_handler = SIG_IGN };
    if (sigaction(SIGCHLD, &sa, NULL)) return -errno;
    pid_t owner = getpid(), child = fork();
    if (child) return child < 0 ? -errno : 0;
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != owner) _exit(1);
    if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &writer_filter)) _exit(1);
    // Close inherited control, vCPU, disk and stdio descriptors.
    // Keep only the job lock and its parent for directory sync.
    int low = job < parent ? job : parent, high = job > parent ? job : parent;
    if ((low && close_fds(0, low-1)) ||
        (low+1 < high && close_fds(low+1, high-1)) ||
        close_fds(high+1, UINT_MAX)) _exit(1);
    int err = sync_dir(parent);
    if (!err) err = write_frozen(job, base, bytes, state, ns, prefix, np, ranges, nr, packed);
    if (err) {
        int dir = openat(job, "pending", O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
        if (dir >= 0) {
            unlinkat(dir, "memory", 0);
            unlinkat(dir, "state", 0);
            close(dir);
            unlinkat(job, "pending", AT_REMOVEDIR);
        }
    }
    _exit(err ? 1 : 0);
}
