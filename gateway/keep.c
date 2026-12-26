// The keeper's signal handlers. All child and socket ownership is in Blood.
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <unistd.h>

static volatile sig_atomic_t wake_fd;
static atomic_uint pending;
_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "signal flags must be lock-free");

// Signals has no SIGCHLD. Keep the bits even when the nonblocking wake pipe is full.
static void on_call(int sig) {
    int saved = errno;
    atomic_fetch_or(&pending, 1u << sig);
    while (write(wake_fd, "!", 1) < 0 && errno == EINTR) {}
    errno = saved;
}

// Blood has no async-signal-safe callback that can wake poll from an arbitrary thread.
int32_t bp_hear(int32_t fd) {
    wake_fd = fd;
    struct sigaction a = { .sa_handler = on_call, .sa_flags = SA_RESTART };
    sigemptyset(&a.sa_mask);
    int signals[] = { SIGHUP, SIGCHLD, SIGTERM, SIGINT };
    for (int i = 0; i < 4; i++) if (sigaction(signals[i], &a, NULL)) return -1;
    return 0;
}

// The handler and the Blood loop need a single atomic read-and-clear.
uint32_t bp_calls(void) { return atomic_exchange(&pending, 0); }

// ProcSys.sigmask uses sigprocmask, not pthread_sigmask. Darwin Signals.open
// installs SIG_IGN, discarding signals that arrived during exec.
int32_t bp_block(int32_t block) {
    sigset_t s;
    sigemptyset(&s); sigaddset(&s, SIGHUP); sigaddset(&s, SIGCHLD); sigaddset(&s, SIGTERM); sigaddset(&s, SIGINT);
    return pthread_sigmask(block ? SIG_BLOCK : SIG_UNBLOCK, &s, NULL);
}

extern void bp_wake_watch(void);
static volatile sig_atomic_t leaving;
// Linux Signals blocks only the calling thread. Blood's pool is already alive here.
static void on_leave(int sig) { (void)sig; leaving = 1; bp_wake_watch(); }
// A process-wide handler must cover all existing worker threads.
int32_t bp_hear_leave(void) {
    struct sigaction a = { .sa_handler = on_leave };
    sigemptyset(&a.sa_mask);
    return sigaction(SIGUSR1, &a, NULL);
}
// Blood cannot read the handler's volatile sig_atomic_t directly.
int32_t bp_leaving(void) { return leaving; }
