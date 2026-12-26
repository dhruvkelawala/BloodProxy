// The keeper: a small process in front of the proxy that holds its port. It starts the proxy, starts it again after a
// crash, and on SIGHUP puts a new version in its place. Both versions run side by side until the old one has finished
// every answer, and the port is open all the while, so nobody is cut off and nobody is refused.
//
// It never sees a request, an account or a key. The proxy it started is called its worker here.
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif

// What a worker gets from its keeper: the port's socket, a pipe that ends when the keeper does, and one to say on that
// it's ready.
#define WORKER_ENV "BLOOD_PROXY_DOOR"
// What a keeper leaves for the version of itself that it turns into: the socket, both ends of that pipe, the worker,
// and older workers that haven't finished yet.
#define KEEPER_ENV "BLOOD_PROXY_KEPT"

#define MOST_OLD 32
#define READY_MS 30000
#define STEADY_S 10

typedef struct {
    int door, life[2];
    pid_t worker, old[MOST_OLD];
    int olds;
    const char *exe, *config;
} keeper;

static void say(const char *level, const char *text) {
    char line[1024], when[32]; time_t t = time(NULL); struct tm tm;
    localtime_r(&t, &tm); strftime(when, sizeof when, "%Y-%m-%d %H:%M:%S", &tm);
    int n = snprintf(line, sizeof line, "[%s] [--------] [%-5s] %s\n", when, level, text);
    if (n > 0) (void)!write(STDOUT_FILENO, line, (size_t)n < sizeof line ? (size_t)n : sizeof line - 1);
}

static void inherit(int fd, bool yes) { int f = fcntl(fd, F_GETFD); if (f >= 0) fcntl(fd, F_SETFD, yes ? f & ~FD_CLOEXEC : f | FD_CLOEXEC); }
static int64_t now_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000; }

// ---- signals: each writes its letter into a pipe, which the keeper waits on

static int calls[2] = { -1, -1 };
static void on_call(int s) { int e = errno; char c = s == SIGHUP ? 'h' : s == SIGCHLD ? 'c' : 't'; (void)!write(calls[1], &c, 1); errno = e; }
static bool listen_to(bool yes) {
    sigset_t s; sigemptyset(&s); sigaddset(&s, SIGHUP); sigaddset(&s, SIGCHLD); sigaddset(&s, SIGTERM); sigaddset(&s, SIGINT);
    return !pthread_sigmask(yes ? SIG_UNBLOCK : SIG_BLOCK, &s, NULL);
}
static bool hear(void) {
    if (pipe(calls)) return false;
    for (int i = 0; i < 2; i++) { inherit(calls[i], false); fcntl(calls[i], F_SETFL, O_NONBLOCK); }
    struct sigaction a = { .sa_handler = on_call, .sa_flags = SA_RESTART };
    sigemptyset(&a.sa_mask);
    int s[] = { SIGHUP, SIGCHLD, SIGTERM, SIGINT };
    for (int i = 0; i < 4; i++) sigaction(s[i], &a, NULL);
    return listen_to(true);
}

// ---- processes

// Starts `argv`, with `name=value` added to what this process has around it. The three files stay open in it.
static pid_t start(char *const argv[], const char *added, const int keep[3]) {
    extern char **environ;
    size_t n = 0; while (environ[n]) n++;
    char **env = calloc(n + 2, sizeof *env);
    if (!env) return -1;
    size_t to = 0;
    for (size_t i = 0; i < n; i++) if (strncmp(environ[i], WORKER_ENV "=", sizeof WORKER_ENV) && strncmp(environ[i], KEEPER_ENV "=", sizeof KEEPER_ENV)) env[to++] = environ[i];
    if (added) env[to++] = (char *)added;
    // Only calls that are safe in the child of a process with threads.
    pid_t pid = fork();
    if (pid == 0) {
        // Out of the keeper's group: whoever ends the group, a Ctrl-C or launchd, tells the keeper, and it tells the worker.
        setpgid(0, 0);
        struct sigaction a = { .sa_handler = SIG_DFL }; sigemptyset(&a.sa_mask);
        sigaction(SIGHUP, &a, NULL); sigaction(SIGCHLD, &a, NULL); sigaction(SIGTERM, &a, NULL); sigaction(SIGINT, &a, NULL);
        for (int i = 0; keep && i < 3; i++) inherit(keep[i], true);
        execve(argv[0], argv, env);
        _exit(127);
    }
    free(env);
    return pid;
}

// Starts a worker and waits until it's ready to serve. 0 when it never was, with its status in `why`.
static pid_t hire(keeper *k, int *why) {
    int ready[2]; char added[128];
    *why = 1 << 8;
    if (pipe(ready)) return 0;
    inherit(ready[0], false); inherit(ready[1], false);
    snprintf(added, sizeof added, WORKER_ENV "=%d,%d,%d", k->door, k->life[0], ready[1]);
    char *argv[] = { (char *)k->exe, "--config", (char *)k->config, NULL };
    pid_t pid = start(argv, added, (int[]){ k->door, k->life[0], ready[1] });
    close(ready[1]);
    if (pid < 0) { close(ready[0]); return 0; }
    int64_t end = now_ms() + READY_MS;
    char c = 0; ssize_t n = 0;
    for (;;) {
        int64_t left = end - now_ms();
        struct pollfd p = { .fd = ready[0], .events = POLLIN };
        int r = left > 0 ? poll(&p, 1, (int)left) : 0;
        if (r < 0 && errno == EINTR) continue;
        if (r > 0) do n = read(ready[0], &c, 1); while (n < 0 && errno == EINTR);
        break;
    }
    close(ready[0]);
    if (n == 1) return pid;
    kill(pid, SIGKILL);
    while (waitpid(pid, why, 0) < 0 && errno == EINTR) {}
    return 0;
}

// Whether the version that is on the disk now can do what this one does with the config: a keeper that turned into one
// that can't would be gone, and the port with it.
static bool fit(const keeper *k) {
    char *argv[] = { (char *)k->exe, "--keep", "--check", "--config", (char *)k->config, NULL };
    pid_t pid = start(argv, NULL, NULL);
    int status = 1;
    if (pid < 0) return false;
    for (int64_t end = now_ms() + READY_MS;;) {
        pid_t got = waitpid(pid, &status, WNOHANG);
        if (got == pid) return WIFEXITED(status) && WEXITSTATUS(status) == 0;
        if (got < 0 && errno != EINTR) return false;
        if (now_ms() > end) { kill(pid, SIGKILL); while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {} return false; }
        usleep(5000);
    }
}

// Turns into the version on the disk, which keeps this process's number, its socket and its workers.
static void renew(keeper *k) {
    char text[1024]; int n = snprintf(text, sizeof text, "%d,%d,%d,%d", k->door, k->life[0], k->life[1], (int)k->worker);
    for (int i = 0; i < k->olds; i++) n += snprintf(text + n, sizeof text - (size_t)n, ",%d", (int)k->old[i]);
    char *argv[] = { (char *)k->exe, "--keep", "--config", (char *)k->config, NULL };
    if (setenv(KEEPER_ENV, text, 1)) return;
    inherit(k->door, true); inherit(k->life[0], true); inherit(k->life[1], true);
    // A signal that comes while there's nobody to hear it waits until there is.
    listen_to(false);
    execv(k->exe, argv);
    listen_to(true);
    inherit(k->door, false); inherit(k->life[0], false); inherit(k->life[1], false);
    unsetenv(KEEPER_ENV);
}

static int leave_with(int status) { return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status); }

// The socket and the workers of the keeper this process was before, or -1.
static keeper before = { .door = -1, .life = { -1, -1 } };
int32_t bp_kept_door(void) {
    const char *s = getenv(KEEPER_ENV);
    if (!s || before.door >= 0) return before.door;
    int v[4 + MOST_OLD], n = 0; char *end;
    while (n < 4 + MOST_OLD) { long x = strtol(s, &end, 10); if (end == s || x < 0 || x > INT32_MAX) break; v[n++] = (int)x; if (*end != ',') break; s = end + 1; }
    unsetenv(KEEPER_ENV);
    if (n < 4) return -1;
    before.door = v[0]; before.life[0] = v[1]; before.life[1] = v[2]; before.worker = v[3];
    for (int i = 4; i < n; i++) before.old[before.olds++] = v[i];
    for (int i = 0; i < 3; i++) inherit(v[i], false);
    return before.door;
}
// The port a socket listens on.
int32_t bp_port_of(int32_t fd) {
    struct sockaddr_storage a; socklen_t n = sizeof a;
    if (getsockname(fd, (struct sockaddr *)&a, &n)) return 0;
    return ntohs(a.ss_family == AF_INET6 ? ((struct sockaddr_in6 *)&a)->sin6_port : ((struct sockaddr_in *)&a)->sin_port);
}

// Where this program was started from. A link is left as it is, since it may lead to another version later.
uint32_t bp_own_path(uint8_t *out, size_t cap) {
    char path[4096] = "";
#ifdef __APPLE__
    uint32_t size = sizeof path;
    if (_NSGetExecutablePath(path, &size)) return 0;
#else
    int fd = open("/proc/self/cmdline", O_RDONLY | O_CLOEXEC);
    ssize_t n = fd < 0 ? -1 : read(fd, path, sizeof path - 1);
    if (fd >= 0) close(fd);
    path[n > 0 ? n : 0] = 0;
    // Found through PATH, it has no folder in its name.
    if (!strchr(path, '/')) { n = readlink("/proc/self/exe", path, sizeof path - 1); path[n > 0 ? n : 0] = 0; }
#endif
    size_t len = strlen(path);
    if (len > cap) return 0;
    memcpy(out, path, len);
    return (uint32_t)len;
}

// Keeps the proxy at `exe` running on the socket `door` until it's told to stop. Returns what to exit with.
int32_t bp_keep(int32_t door, const uint8_t *exe, size_t exe_n, const uint8_t *config, size_t config_n) {
    keeper k = before;
    char *a = strndup((const char *)exe, exe_n), *b = strndup((const char *)config, config_n);
    if (!a || !b || !hear()) return 1;
    k.exe = a; k.config = b; k.door = door;
    inherit(door, false);
    if (k.life[0] < 0) { if (pipe(k.life)) return 1; inherit(k.life[0], false); inherit(k.life[1], false); }

    pid_t prior = k.worker;
    int why = 0, failures = 0;
    int64_t since = now_ms(), again = 0;
    bool stopping = false;
    k.worker = hire(&k, &why);
    if (k.worker && prior) {
        kill(prior, SIGUSR1);
        if (k.olds < MOST_OLD) k.old[k.olds++] = prior;
        say("info", "the new version serves now, and the old one finishes its answers");
    } else if (prior) {
        k.worker = prior;
        say("error", "the new version didn't start, so the old one stays");
    } else if (!k.worker) return leave_with(why);

    for (;;) {
        struct pollfd p = { .fd = calls[0], .events = POLLIN };
        int64_t wait = again ? again - now_ms() : -1;
        poll(&p, 1, again ? (wait > 0 ? (int)wait : 0) : -1);
        bool renews = false, stops = false; char c;
        while (read(calls[0], &c, 1) == 1) { if (c == 'h') renews = true; if (c == 't') stops = true; }

        for (int status; ;) {
            pid_t gone = waitpid(-1, &status, WNOHANG);
            if (gone <= 0) { if (gone < 0 && errno == ECHILD && stopping) return leave_with(why); break; }
            for (int i = 0; i < k.olds; i++) if (k.old[i] == gone) { k.old[i--] = k.old[--k.olds]; if (!stopping) say("info", "the old version has finished its last answer and left"); }
            if (gone != k.worker) continue;
            k.worker = 0; why = status;
            if (stopping) continue;
            // One that ran for a while is back at once. One that keeps falling over is given more and more time.
            failures = now_ms() - since > STEADY_S * 1000 ? 0 : failures + 1;
            again = now_ms() + (failures ? 1000 << (failures > 4 ? 3 : failures - 1) : 0);
            char text[96]; snprintf(text, sizeof text, "the proxy ended by itself (%s %d) and is started again", WIFSIGNALED(status) ? "signal" : "status", WIFSIGNALED(status) ? WTERMSIG(status) : WEXITSTATUS(status));
            say("error", text);
        }

        if (stops) {
            stopping = true; again = 0;
            if (k.worker) kill(k.worker, SIGTERM);
            for (int i = 0; i < k.olds; i++) kill(k.old[i], SIGTERM);
            if (!k.worker && !k.olds) return leave_with(why);
        }
        if (stopping) continue;
        if (again && now_ms() >= again) {
            again = 0; since = now_ms();
            k.worker = hire(&k, &why);
            // Whoever comes waits at the door meanwhile, and that has to end some time.
            if (!k.worker) { if (++failures > 5) { say("error", "the proxy won't start any more"); return leave_with(why); } again = now_ms() + (1000 << (failures > 4 ? 3 : failures - 1)); }
        }
        if (renews) {
            if (fit(&k)) { renew(&k); say("error", "the new version can't be run, so the old one stays"); }
            else say("error", "the new version or the config isn't fit to run, so the old one stays");
        }
    }
}

// ---- the worker's side

static int life = -1, tell = -1;
static volatile sig_atomic_t asked_to_leave;
static void on_leave(int s) { (void)s; asked_to_leave = 1; }

// The socket this worker's keeper holds for it, or -1 for a proxy without one. Nothing this process starts gets it.
int32_t bp_given_door(void) {
    const char *s = getenv(WORKER_ENV);
    int d = -1, l = -1, t = -1;
    if (!s) return -1;
    int n = sscanf(s, "%d,%d,%d", &d, &l, &t);
    unsetenv(WORKER_ENV);
    if (n != 3 || fcntl(d, F_GETFD) < 0 || fcntl(l, F_GETFD) < 0) return -1;
    inherit(d, false); inherit(l, false); inherit(t, false);
    life = l; tell = t;
    struct sigaction a = { .sa_handler = on_leave }; sigemptyset(&a.sa_mask);
    sigaction(SIGUSR1, &a, NULL);
    return d;
}
// Tells the keeper that this worker serves.
void bp_say_ready(void) { if (tell >= 0) { (void)!write(tell, "r", 1); close(tell); tell = -1; } }
// 1 when a newer worker has taken over, 2 when the keeper is gone, and 0 otherwise.
int32_t bp_told_to_leave(void) {
    if (asked_to_leave) return 1;
    if (life < 0) return 0;
    struct pollfd p = { .fd = life, .events = POLLIN };
    return poll(&p, 1, 0) > 0 && (p.revents & (POLLHUP | POLLIN)) ? 2 : 0;
}
