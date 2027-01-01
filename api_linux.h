// Build the two NULL-terminated pointer vectors while still in the parent.
// The Blood strings remain borrowed only through fork. The child has a
// private copy and never re-enters the runtime or mutates libc's environ.
#include <sys/prctl.h>

int bb_spawn(const char *args, size_t len, const char *env, size_t nenv,
             int child, uint64_t mask) {
    if (!len || args[len-1] || !nenv || env[nenv-1]) return -EINVAL;
    char *argv[70] = {"bloodboxer"};
    size_t argc = 1, inherited = 0, count = 0;
    for (size_t i = 0; i < len; i += strlen(args+i)+1) {
        if (argc >= 69) return -EINVAL;
        argv[argc++] = (char *)args+i;
    }
    while (environ[inherited]) inherited++;
    char **vars = calloc(inherited + 17, sizeof *vars);
    if (!vars) return -ENOMEM;
    for (size_t i = 0; i < nenv; i += strlen(env+i)+1) {
        if (count == 16 || !strchr(env+i, '=')) { free(vars); return -EINVAL; }
        vars[count++] = (char *)env+i;
    }
    size_t overrides = count;
    for (size_t i = 0; i < inherited; i++) {
        size_t j = 0;
        for (; j < overrides; j++)
            if (!strncmp(environ[i], vars[j], strcspn(vars[j], "=")+1)) break;
        if (j == overrides) vars[count++] = environ[i];
    }
    sigset_t saved = {0};
    memcpy(&saved, &mask, sizeof mask);
    pid_t parent = getpid(), pid = fork();
    if (!pid) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
            sigprocmask(SIG_SETMASK, &saved, NULL) || fcntl(child, F_SETFD, 0)) _exit(126);
        execve("/proc/self/exe", argv, vars);
        _exit(127);
    }
    int rc = result(pid);
    free(vars);
    return rc;
}
