// The vCPU barrier freezes device DMA and KVM writes before fork. The
// writer inherits a private copy-on-write view. Never call the Blood
// runtime, allocate, or take a userspace lock in this multithreaded fork
// child. All buffers and the write plan were built before the fork.
#include <sys/prctl.h>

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
    int rc = bb_image_write(fd, 0, prefix, np);
    if (!rc && !packed) rc = bb_resize_file(fd, np + bytes);
    uint64_t dest = np;
    for (size_t i = 0; !rc && i < nr; i += 2) {
        rc = bb_disk_io(fd, base, bytes, ranges[i], ranges[i+1], packed ? dest : np + ranges[i], 1);
        dest += ranges[i+1];
    }
    if (!rc) rc = bb_disk_sync(fd);
    if (close(fd) && !rc) rc = -errno;
    if (rc) return rc;
    fd = openat(dir, "state", flags, 0600);
    if (fd < 0) return -errno;
    rc = bb_image_write(fd, 0, state, ns);
    if (!rc) rc = bb_disk_sync(fd);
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

// The parent directory must already exist. Never reuse a generation
// directory, even if an earlier writer died without publishing.
int bb_persist(const uint8_t *path, size_t len, uint64_t base, uint64_t bytes,
               const uint8_t *state, size_t ns, const uint8_t *prefix, size_t np,
               const uint64_t *ranges, size_t nr, int packed) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len) || nr % 2 || !np || ns < 40) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    char *slash = strrchr(name, '/'), *leaf = slash ? slash + 1 : name;
    if (!*leaf) return -EINVAL;
    if (slash) *slash = 0;
    int parent = open(slash ? (slash == name ? "/" : name) : ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (parent < 0) return -errno;
    int rc = result(mkdirat(parent, leaf, 0700));
    if (rc) { close(parent); return rc; }
    int job = openat(parent, leaf, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
    if (job < 0) { rc = -errno; close(parent); return rc; }
    rc = result(flock(job, LOCK_EX | LOCK_NB));
    // The guest process only creates persistence children. Auto-reap even
    // when the next API request comes hours after this snapshot finishes.
    struct sigaction sa = { .sa_handler = SIG_IGN };
    if (!rc) rc = result(sigaction(SIGCHLD, &sa, NULL));
    pid_t owner = getpid();
    if (!rc) {
        pid_t child = fork();
        if (child < 0) rc = -errno;
        if (!child) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != owner) _exit(1);
            // Close inherited control, vCPU, disk and stdio descriptors.
            // Keep only the job lock and its parent for directory sync.
            int low = job < parent ? job : parent, high = job > parent ? job : parent;
            if ((low && close_range(0, low-1, 0)) ||
                (low+1 < high && close_range(low+1, high-1, 0)) ||
                close_range(high+1, UINT_MAX, 0)) _exit(1);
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
    }
    close(parent);
    close(job);
    return rc;
}

// The writer owns the lock through publication. A crash drops the lock.
// Re-sync a visible rename before reporting success, including after a
// crash between rename and the directory barrier. Do not remove any files.
int bb_persist_status(const uint8_t *path, size_t len) {
    char name[PATH_MAX];
    if (!len || len >= sizeof name || memchr(path, 0, len)) return -EINVAL;
    memcpy(name, path, len);
    name[len] = 0;
    int job = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (job < 0) return -errno;
    int rc = result(flock(job, LOCK_SH | LOCK_NB));
    if (!rc) {
        int dir = openat(job, "snapshot", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (dir < 0) rc = errno == ENOENT ? -ECANCELED : -errno;
        else {
            close(dir);
            rc = sync_dir(job);
        }
    }
    close(job);
    return rc;
}
