// Feed a repeatable 32 MiB log stream to a fresh gzip process. Keep the
// sandbox's existing allocation live through fork, exec and verification.
static int compress_logs(void) {
    int channel[2];
    if (pipe(channel)) return -1;
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (!pid) {
        close(channel[1]);
        int sink = open("/dev/null", O_WRONLY);
        if (sink < 0 || dup2(channel[0], 0) < 0 || dup2(sink, 1) < 0) _exit(1);
        execl("/gzip", "gzip", "-1c", NULL);
        _exit(1);
    }
    close(channel[0]);
    char line[128];
    for (unsigned i = 0; i < 128; i++) line[i] = ' ';
    char chunk[65536];
    for (unsigned i = 0; i < sizeof chunk / sizeof line; i++) {
        int n = snprintf(line, sizeof line, "request=%06u stage=build step=%u status=ok duration_us=%u",
                         i, i % 23, 100 + i * 31);
        if (n <= 0 || n >= 127) return -1;
        line[n] = ' ';
        line[127] = '\n';
        for (unsigned j = 0; j < sizeof line; j++) chunk[i * sizeof line + j] = line[j];
    }
    for (int i = 0; i < 512; i++) {
        size_t off = 0;
        while (off < sizeof chunk) {
            ssize_t n = write(channel[1], chunk + off, sizeof chunk - off);
            if (n <= 0) return -1;
            off += n;
        }
    }
    close(channel[1]);
    int status;
    return waitpid(pid, &status, 0) == pid && !status ? 0 : -1;
}
