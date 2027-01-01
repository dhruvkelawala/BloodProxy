// The native edge: HTTP and TLS through libcurl: the system's, or on macOS Homebrew's when it is there.
//
// Everything here is pull-based. Blood asks for the status, then for bytes, and no C callback ever
// enters Blood. `curl_easy_setopt` is variadic, and Apple arm64 passes variadic arguments on the
// stack, so it can't be called through a fixed signature: that is why this file exists.
#include <arpa/inet.h>
#include <curl/curl.h>
#include <errno.h>
#include <poll.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <crt_externs.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#endif
#ifdef __GLIBC__
#include <malloc.h>
#endif

#define HIGH_WATER (256u * 1024u)

#ifdef __APPLE__
// The libcurl of macOS encrypts with a LibreSSL that leaves the processor's AES instructions unused, which is half
// of what a large request costs. Homebrew's uses OpenSSL, which doesn't. So every call goes through this table: it
// starts as the system's libcurl, which is linked, and `pick_curl` turns all of it to Homebrew's, or none.
#undef curl_easy_setopt
#undef curl_easy_getinfo
#define CURL_CALLS(X) X(easy_cleanup) X(easy_getinfo) X(easy_init) X(easy_pause) X(easy_setopt) X(easy_upkeep) X(global_init) \
    X(multi_add_handle) X(multi_cleanup) X(multi_fdset) X(multi_info_read) X(multi_init) X(multi_perform) \
    X(multi_remove_handle) X(multi_timeout) X(slist_append) X(slist_free_all) X(version) X(version_info)
#define FIELD(f) __typeof__(&curl_##f) f;
#define LINKED(f) curl_##f,
typedef struct { CURL_CALLS(FIELD) } curl_calls;
static curl_calls lib = { CURL_CALLS(LINKED) };
#define curl_easy_cleanup lib.easy_cleanup
#define curl_easy_getinfo lib.easy_getinfo
#define curl_easy_init lib.easy_init
#define curl_easy_pause lib.easy_pause
#define curl_easy_setopt lib.easy_setopt
#define curl_global_init lib.global_init
#define curl_multi_add_handle lib.multi_add_handle
#define curl_multi_cleanup lib.multi_cleanup
#define curl_multi_fdset lib.multi_fdset
#define curl_easy_upkeep lib.easy_upkeep
#define curl_multi_info_read lib.multi_info_read
#define curl_multi_init lib.multi_init
#define curl_multi_perform lib.multi_perform
#define curl_multi_remove_handle lib.multi_remove_handle
#define curl_multi_timeout lib.multi_timeout
#define curl_slist_append lib.slist_append
#define curl_slist_free_all lib.slist_free_all
#define curl_version lib.version

#ifdef __arm64__
#define BREW_CURL "/opt/homebrew/opt/curl/lib/libcurl.4.dylib"
#else
#define BREW_CURL "/usr/local/opt/curl/lib/libcurl.4.dylib"
#endif

// Keeps the system's libcurl unless the other one loads, has every call, is no older than the headers this was built
// with, and speaks TLS and HTTP/2. BLOOD_PROXY_CURL names another file to try; empty, it means the system's.
// Blood has no libcurl loader for a table of variadic C functions.
static void pick_curl(void) {
    const char *path = getenv("BLOOD_PROXY_CURL");
    if (!path) path = BREW_CURL;
    void *image = *path ? dlopen(path, RTLD_NOW | RTLD_LOCAL | RTLD_FIRST) : NULL;
    if (!image) return;
    curl_calls got;
    bool whole = true;
#define FIND(f) got.f = (__typeof__(got.f))dlsym(image, "curl_" #f); whole = whole && got.f;
    CURL_CALLS(FIND)
    const curl_version_info_data *is = whole ? got.version_info(CURLVERSION_NOW) : NULL;
    if (is && is->version_num >= LIBCURL_VERSION_NUM && (is->features & CURL_VERSION_SSL) && (is->features & CURL_VERSION_HTTP2)) lib = got;
    else dlclose(image);
}
#else
// Blood has no libcurl loader for a table of variadic C functions.
static void pick_curl(void) {}
#endif

// Where the machine stands: how long it has slept since it started, and which addresses it has. A connection made
// before either changed is most likely dead, and nobody says so.
typedef struct { int64_t slept_ms; uint64_t home; } standing;

typedef struct {
    CURLM *multi;
    CURL *easy;
    struct curl_slist *headers;
    char *url, *body;
    char *buf;
    size_t len, off, cap;
    bool paused, have_head, done, oom;
    CURLcode result;
    char content_type[128], retry_after[32], request_id[128];
    char *head; size_t head_len, head_cap;   // every header line of the final response
    char error[CURL_ERROR_SIZE];
    char *key;          // which idle connections may serve it; NULL when it must not be shared
    bool aimed;         // a connection was ready for the request; before that only a proxy is talked to
    bool wrote;         // part of the request has left (only known when `key` is set)
    bool chatty;        // the client sent more before its answer, so its socket can't be waited on
    standing from;      // how the machine stood when the request was made
    size_t body_n, out; // how long the body is, and how much of it libcurl has sent
    unsigned stream;    // the request's number on an HTTP/2 connection, as libcurl tells it
    bool unseen;        // the provider said that it never looked at the request
    bool again;         // and so it was sent a second time
    bool dead;          // the connection has been given up
} upstream;

// ---- idle connections, HTTP/2 only (see `may_serve_again`). A multi handle keeps the connection of the request it last ran, and only one
// thread uses it at a time, which is the one way libcurl shares connections between threads safely.
// As many as there are workers, and so requests at once (`WORKERS` in gateway/main.blood): with fewer, each rush of
// more requests than that began with a TLS handshake for the rest, which costs more than a small request does.
#define IDLE_MAX 512
#define IDLE_SECONDS 90
typedef struct { CURLM *multi; char *key; time_t since; standing from; } idle;
static idle idles[IDLE_MAX];
static size_t idle_n;
static pthread_mutex_t idle_lock = PTHREAD_MUTEX_INITIALIZER;

// libcurl's own idle times and malloc_trim's timer are kept here, so the clock is read here too. It goes on while the machine sleeps, as a provider's patience does. On a Mac the monotonic clock is that clock.
#ifdef __linux__
#define ALWAYS CLOCK_BOOTTIME
#define AWAKE CLOCK_MONOTONIC
#else
#define ALWAYS CLOCK_MONOTONIC
#define AWAKE CLOCK_UPTIME_RAW
#endif
static int64_t clock_ms(clockid_t which) { struct timespec t = {0}; clock_gettime(which, &t); return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000; }
static time_t clock_s(void) { return (time_t)(clock_ms(ALWAYS) / 1000); }

// All the machine's addresses in one number, whatever their order. Those that never lead to a provider don't count:
// containers come and go with a link-local one each. Blood has no getifaddrs.
static void read_home(_Atomic uint64_t *home) {
    struct ifaddrs *all = NULL; uint64_t sum = 0;
    if (getifaddrs(&all)) return;
    for (struct ifaddrs *i = all; i; i = i->ifa_next) {
        const uint8_t *p; size_t n;
        if (!i->ifa_addr || (i->ifa_flags & IFF_LOOPBACK)) continue;
        if (i->ifa_addr->sa_family == AF_INET) { p = (const uint8_t *)&((struct sockaddr_in *)(void *)i->ifa_addr)->sin_addr; n = 4; if (p[0] == 169 && p[1] == 254) continue; }
        else if (i->ifa_addr->sa_family == AF_INET6) { p = ((struct sockaddr_in6 *)(void *)i->ifa_addr)->sin6_addr.s6_addr; n = 16; if (p[0] == 0xfe && (p[1] & 0xc0) == 0x80) continue; }
        else continue;
        uint64_t one = 14695981039346656037u;
        while (n--) one = (one ^ *p++) * 1099511628211u;
        sum += one;
    }
    freeifaddrs(all);
    atomic_store(home, sum);
}

// How the machine stands now. Its addresses are read at most once a second, by one of those who ask.
// Blood's clock doesn't tell how long the machine has slept.
static standing stand(void) {
    static _Atomic int64_t read_at = -1;
    static _Atomic uint64_t home;
    int64_t up = clock_ms(AWAKE), all = clock_ms(ALWAYS), last = atomic_load(&read_at);
    if ((last < 0 || all - last >= 1000) && atomic_compare_exchange_strong(&read_at, &last, all)) read_home(&home);
    return (standing){ all - up, atomic_load(&home) };
}
// The two clocks are never read at once, so a little more sleep than before is none.
static bool moved(standing a, standing b) { return a.home != b.home || a.slept_ms - b.slept_ms > 1000 || b.slept_ms - a.slept_ms > 1000; }
static bool stale(const idle *i, time_t at, standing now) { return at - i->since > IDLE_SECONDS || moved(i->from, now); }

// Only this pool owns the reusable CURLM handles and their mutex. A kept connection, one of those used last, if there is no reason to think that it's dead. `bp_tidy` closes the others.
static CURLM *take_idle(const char *key, standing now) {
    CURLM *m = NULL;
    time_t at = clock_s();
    pthread_mutex_lock(&idle_lock);
    for (size_t i = idle_n; i-- > 0;) if (!strcmp(idles[i].key, key) && !stale(&idles[i], at, now)) {
        m = idles[i].multi; free(idles[i].key); idles[i] = idles[--idle_n];
        break;
    }
    pthread_mutex_unlock(&idle_lock);
    return m;
}

// Takes `key` over.
// Eviction calls curl_multi_cleanup on native handles outside the pool mutex.
static void keep_idle(CURLM *m, char *key, standing from) {
    CURLM *old = NULL; char *old_key = NULL;
    pthread_mutex_lock(&idle_lock);
    if (idle_n == IDLE_MAX) {
        size_t first = 0;
        for (size_t i = 1; i < idle_n; i++) if (idles[i].since < idles[first].since) first = i;
        old = idles[first].multi; old_key = idles[first].key; idles[first] = idles[--idle_n];
    }
    idles[idle_n++] = (idle){ m, key, clock_s(), from };
    pthread_mutex_unlock(&idle_lock);
    if (old) curl_multi_cleanup(old);
    free(old_key);
}

// When the last request came in, by `clock_s`.
static _Atomic time_t last_in;
#define QUIET_SECONDS 3

// Blood 0.0.21's pool runtime raises glibc's mmap threshold to 32 MB and trim threshold to 64 MB, which is as
// large as a thread's sub-heap so glibc never trims its free end and `malloc_trim` skips it too. Lowering them
// to 16 MB and 8 MB keeps ordinary traffic (small, 250 KB, and multi-MB chats) inside the heap at zero extra cost,
// while larger bodies map and unmap directly and immediately trim the 8 MB step left behind on growth.
#ifdef __GLIBC__
// Blood has no glibc mallopt binding.
static void set_heap_thresholds(void) {
    mallopt(M_MMAP_THRESHOLD, 16 * 1024 * 1024);
    mallopt(M_TRIM_THRESHOLD, 8 * 1024 * 1024);
}
// Runs `set_heap_thresholds` once after `PoolTasks` starts. Blood has no glibc mallopt binding.
static void tune_heap(void) {
    static pthread_once_t tuned = PTHREAD_ONCE_INIT;
    pthread_once(&tuned, set_heap_thresholds);
}
#else
// Blood has no glibc mallopt binding.
static void tune_heap(void) {}
#endif

// Gives memory back once nobody has asked for anything for a moment. glibc keeps what each thread has freed, and
// after 150 long requests at once that was hundreds of megabytes for good. Fixed 128 KB thresholds cost every
// 250 KB request ~40% more processor time; 16 MB / 8 MB set by `tune_heap` avoid that while keeping thread heaps
// bounded, and `malloc_trim(0)` returns free pages in the middle of heaps once quiet.
// Blood has no glibc malloc_trim or access to this pool’s last arrival.
static void give_back(void) {
#ifdef __GLIBC__
    tune_heap();
    static time_t done;   // only `bp_tidy`'s one caller comes here
    time_t at = atomic_load(&last_in);
    if (at == done || clock_s() - at < QUIET_SECONDS) return;
    done = at;
    malloc_trim(0);
#endif
}

// Closes the kept connections that are stale, or all of them. They are libcurl's own.
static void drop_idle(bool all) {
    for (;;) {
        CURLM *m = NULL; char *key = NULL; time_t at = clock_s();
        pthread_mutex_lock(&idle_lock);
        standing now = idle_n ? stand() : (standing){0};
        for (size_t i = 0; i < idle_n; i++) if (all || stale(&idles[i], at, now)) { m = idles[i].multi; key = idles[i].key; idles[i] = idles[--idle_n]; break; }
        pthread_mutex_unlock(&idle_lock);
        if (!m) return;
        curl_multi_cleanup(m); free(key);
    }
}

// Closes connections nobody has used for a while, and gives memory back. Call it now and then, from one thread.
void bp_tidy(void) { give_back(); drop_idle(false); }

// Whether libcurl's line begins with `words`, and the number behind them. It doesn't end in a zero.
static bool tells(const char *p, size_t n, const char *words, unsigned *number) {
    size_t k = strlen(words); unsigned v = 0;
    if (n < k || memcmp(p, words, k)) return false;
    for (; k < n && p[k] >= '0' && p[k] <= '9'; k++) v = v * 10 + (unsigned)(p[k] - '0');
    if (number) *number = v;
    return true;
}

// Only the libcurl debug callback sees outgoing header and data notifications, and what libcurl says of a stream.
static int on_debug(CURL *e, curl_infotype kind, char *p, size_t n, void *arg) {
    (void)e;
    upstream *u = arg;
    unsigned last;
    if (kind == CURLINFO_TEXT) {
        // libcurl tells these things in no other way. Should it change its words, a request is only sent again less often.
        if (!u->stream && tells(p, n, "[HTTP/2] [", &u->stream)) return 0;
        if (tells(p, n, "received GOAWAY,", NULL)) {
            for (size_t i = 0; i < n; i++) if (tells(p + i, n - i, "last_stream=", &last)) u->unseen = u->stream > last;
        } else if (tells(p, n, "REFUSED_STREAM, retrying", NULL)) u->unseen = true;
    }
    if (u->aimed && (kind == CURLINFO_HEADER_OUT || kind == CURLINFO_DATA_OUT)) { u->wrote = true; if (kind == CURLINFO_DATA_OUT) u->out += n; }
    return 0;
}

// libcurl sends a request again by itself when a kept connection turns out dead. A provider may have begun the first
// one, so once any of it has left there is no second, unless the provider said that it never looked at the first.
// The libcurl prerequisite callback must veto a retry before any bytes go out.
static int on_ready(void *arg, char *ip, char *local, int port, int local_port) {
    (void)ip; (void)local; (void)port; (void)local_port;
    upstream *u = arg;
    if (u->wrote && (!u->unseen || u->again)) return CURL_PREREQFUNC_ABORT;
    if (u->wrote) u->again = true;
    u->aimed = true; u->wrote = u->unseen = false; u->out = 0; u->stream = 0;
    return CURL_PREREQFUNC_OK;
}

static pthread_once_t once = PTHREAD_ONCE_INIT;
// The dynamically selected curl_global_init must run under the native pthread_once.
// The addresses are read here for the first time, so that the first requests, all at once, don't find none.
static void init_curl(void) { pick_curl(); curl_global_init(CURL_GLOBAL_DEFAULT); stand(); }

// libcurl keeps these NUL-terminated buffers past the Blood borrow.
static char *copy(const uint8_t *p, size_t n) {
    char *s = malloc(n + 1);
    if (s) { if (n) memcpy(s, p, n); s[n] = 0; }
    return s;
}

// The libcurl write callback must be able to return CURL_WRITEFUNC_PAUSE.
static size_t on_body(char *p, size_t size, size_t n, void *arg) {
    upstream *u = arg;
    size_t bytes = size * n;
    if (u->len - u->off > HIGH_WATER) { u->paused = true; return CURL_WRITEFUNC_PAUSE; }
    if (u->off) { memmove(u->buf, u->buf + u->off, u->len - u->off); u->len -= u->off; u->off = 0; }
    if (u->len + bytes > u->cap) {
        size_t cap = (u->len + bytes) * 2;
        char *grown = realloc(u->buf, cap);
        if (!grown) { u->oom = true; return 0; }
        u->buf = grown; u->cap = cap;
    }
    memcpy(u->buf + u->len, p, bytes);
    u->len += bytes;
    return bytes;
}

// Copies a non-terminated callback field into the native transfer before libcurl reuses it.
static void keep(char *dst, size_t cap, const char *p, size_t n) {
    while (n && (*p == ' ' || *p == '\t')) { p++; n--; }
    while (n && (p[n - 1] == '\r' || p[n - 1] == '\n' || p[n - 1] == ' ')) n--;
    if (n >= cap) n = cap - 1;
    memcpy(dst, p, n);
    dst[n] = 0;
}

// Only the libcurl header callback sees the raw status and header lines here.
static size_t on_header(char *p, size_t size, size_t n, void *arg) {
    upstream *u = arg;
    size_t bytes = size * n;
    if (bytes >= 5 && !memcmp(p, "HTTP/", 5)) { u->content_type[0] = u->retry_after[0] = u->request_id[0] = 0; u->head_len = 0; return bytes; }
    if (bytes <= 2) {
        long status = 0;
        curl_easy_getinfo(u->easy, CURLINFO_RESPONSE_CODE, &status);
        if (status >= 200) u->have_head = true;   // not a 1xx interim head
        return bytes;
    }
    if (u->head_len + bytes > u->head_cap) {
        size_t cap = (u->head_len + bytes) * 2;
        char *grown = realloc(u->head, cap);
        if (!grown) { u->oom = true; return 0; }
        u->head = grown; u->head_cap = cap;
    }
    memcpy(u->head + u->head_len, p, bytes);
    u->head_len += bytes;
#define HEADER(name, field) if (bytes > sizeof(name) - 1 && !strncasecmp(p, name, sizeof(name) - 1)) keep(u->field, sizeof(u->field), p + sizeof(name) - 1, bytes - sizeof(name) + 1)
    HEADER("content-type:", content_type);
    HEADER("retry-after:", retry_after);
    HEADER("request-id:", request_id);
    HEADER("x-request-id:", request_id);
    return bytes;
}

// Whether the connection may serve another request. Over HTTP/2 every byte says which request it answers.
// Over HTTP/1.1 only its place in the stream does: bytes left behind the answer, such as an answer sent
// twice, would be the next client's. They may sit inside TLS, where libcurl doesn't tell of them, so such a
// connection serves one request.
// The negotiated version comes from variadic curl_easy_getinfo.
static bool may_serve_again(upstream *u) {
    long version = 0;
    return u->key && u->done && !u->dead && curl_easy_getinfo(u->easy, CURLINFO_HTTP_VERSION, &version) == CURLE_OK && version == CURL_HTTP_VERSION_2_0;
}

static void turn(upstream *u);
// Blood cannot release the easy handle, multi handle and slist that libcurl owns.
void bp_close(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (!u) return;
    // An answer given up half way takes its connection with it. Over HTTP/2 libcurl would only note that
    // the stream is cancelled, and nobody would send the note while the connection waits for its next use.
    if (u->key && u->multi && u->easy && !u->done) turn(u);
    if (u->key && !(u->easy && may_serve_again(u))) { free(u->key); u->key = NULL; }
    if (u->multi && u->easy) curl_multi_remove_handle(u->multi, u->easy);
    if (u->easy) curl_easy_cleanup(u->easy);
    if (u->multi && u->key) { keep_idle(u->multi, u->key, u->from); u->multi = NULL; u->key = NULL; }
    if (u->multi) curl_multi_cleanup(u->multi);
    free(u->key);
    curl_slist_free_all(u->headers);
    free(u->url); free(u->body); free(u->buf); free(u->head); free(u);
}

// Starts a request. An empty `body` sends a GET. `headers` is one header per line. `ca` names a CA
// bundle to trust instead of the system's. Verification can't be turned off. Returns 0 on failure.
// Uses variadic curl_easy_setopt and installs the native transfer callbacks.
uint64_t bp_open(const uint8_t *url, size_t url_n, const uint8_t *headers, size_t headers_n,
                 const uint8_t *body, size_t body_n, const uint8_t *ca, size_t ca_n, uint32_t connect_ms) {
    pthread_once(&once, init_curl);
    upstream *u = calloc(1, sizeof *u);
    if (!u) return 0;
    u->url = copy(url, url_n);
    u->body = copy(body, body_n);
    u->easy = curl_easy_init();
    u->multi = curl_multi_init();
    char *lines = copy(headers, headers_n), *ca_path = copy(ca, ca_n);
    bool ok = u->url && u->body && u->easy && u->multi && lines && ca_path;
    if (ok) {
        char *rest = lines, *line;
        while ((line = strsep(&rest, "\n"))) if (*line) {
            struct curl_slist *more = curl_slist_append(u->headers, line);
            if (!more) { ok = false; break; }
            u->headers = more;
        }
    }
#define SET(opt, val) ok = ok && curl_easy_setopt(u->easy, opt, val) == CURLE_OK
    SET(CURLOPT_URL, u->url);
    SET(CURLOPT_PROTOCOLS_STR, "http,https");
    SET(CURLOPT_FOLLOWLOCATION, 0L);
    SET(CURLOPT_NOPROXY, "*");
    SET(CURLOPT_NOSIGNAL, 1L);
    SET(CURLOPT_SSL_VERIFYPEER, 1L);
    SET(CURLOPT_SSL_VERIFYHOST, 2L);
    SET(CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2);
    SET(CURLOPT_HTTP_VERSION, (long)CURL_HTTP_VERSION_1_1);
    SET(CURLOPT_CONNECTTIMEOUT_MS, (long)connect_ms);
    SET(CURLOPT_HTTPHEADER, u->headers);
    SET(CURLOPT_WRITEFUNCTION, on_body);
    SET(CURLOPT_WRITEDATA, u);
    SET(CURLOPT_HEADERFUNCTION, on_header);
    SET(CURLOPT_HEADERDATA, u);
    SET(CURLOPT_ERRORBUFFER, u->error);
    if (ca_n) SET(CURLOPT_CAINFO, ca_path);
    if (body_n) {
        SET(CURLOPT_POST, 1L);
        SET(CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)body_n);
        SET(CURLOPT_POSTFIELDS, u->body);
    }
    ok = ok && curl_multi_add_handle(u->multi, u->easy) == CURLM_OK;
    free(lines); free(ca_path);
    if (!ok) { bp_close((uint64_t)(uintptr_t)u); return 0; }
    return (uint64_t)(uintptr_t)u;
}

// Compares NUL-terminated fields in the native libcurl option buffer in place.
static bool same_word(const char *a, const char *b) { return !strcasecmp(a, b); }

// Starts an ordinary request, on a kept connection when there is one. `line` holds four lines: the
// method, the address, a CA bundle or nothing, and a proxy's address or nothing for a direct connection.
// `how` adds up: 1, the answer may come compressed and is given out plain; 2, as Google's desktop app:
// HTTP/1.1, no ALPN in the handshake, and gzip alone. Returns 0 on failure.
// With `lent`, `body` isn't copied: libcurl sends from the caller's own bytes, which have to stay where
// they are and as they are until `bp_close` has returned. That is as long as the copy is kept.
// This builds the libcurl slist and sets typed options on the easy handle.
static uint64_t ask(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t how, uint32_t connect_ms, bool lent) {
    pthread_once(&once, init_curl);
    char *all = copy(line, line_n), *rest = all, *lines = copy(headers, headers_n), *more_lines = lines, *one;
    const char *method = all ? strsep(&rest, "\n") : NULL, *url = rest ? strsep(&rest, "\n") : NULL, *ca = rest ? strsep(&rest, "\n") : NULL, *proxy = rest ? strsep(&rest, "\n") : NULL;
    upstream *u = calloc(1, sizeof *u);
    bool ok = u && lines && proxy;
    if (ok) {
        u->body_n = body_n; u->from = stand();
        u->url = copy((const uint8_t *)url, strlen(url));
        if (!lent) u->body = copy(body, body_n);
        // Scheme and authority: what comes before the path.
        const char *host = strstr(url, "://");
        size_t place = host ? (size_t)(host + 3 - url) + strcspn(host + 3, "/?#") : strlen(url);
        size_t room = place + strlen(ca) + strlen(proxy) + 5;
        u->key = malloc(room);
        if (u->key) snprintf(u->key, room, "%.*s\n%s\n%s\n%c", (int)place, url, ca, proxy, how & 2 ? '1' : '2');
        u->easy = curl_easy_init();
        if (u->key) { u->multi = take_idle(u->key, u->from); if (!u->multi) u->multi = curl_multi_init(); }
        ok = u->url && (lent || u->body) && u->key && u->easy && u->multi;
    }
    if (ok) while ((one = strsep(&more_lines, "\n"))) if (*one) {
        struct curl_slist *more = curl_slist_append(u->headers, one);
        if (!more) { ok = false; break; }
        u->headers = more;
    }
    SET(CURLOPT_URL, u->url);
    SET(CURLOPT_PROTOCOLS_STR, "http,https");
    SET(CURLOPT_FOLLOWLOCATION, 0L);
    if (ok && *proxy) {
        SET(CURLOPT_PROXY, proxy);
        SET(CURLOPT_NOPROXY, "");
        SET(CURLOPT_SUPPRESS_CONNECT_HEADERS, 1L);
        if (*ca) SET(CURLOPT_PROXY_CAINFO, ca);
    } else SET(CURLOPT_NOPROXY, "*");
    SET(CURLOPT_NOSIGNAL, 1L);
    SET(CURLOPT_SSL_VERIFYPEER, 1L);
    SET(CURLOPT_SSL_VERIFYHOST, 2L);
    SET(CURLOPT_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2);
    SET(CURLOPT_HTTP_VERSION, how & 2 ? (long)CURL_HTTP_VERSION_1_1 : (long)CURL_HTTP_VERSION_2TLS);
    if (how & 2) SET(CURLOPT_SSL_ENABLE_ALPN, 0L);
    SET(CURLOPT_CONNECTTIMEOUT_MS, (long)connect_ms);
    SET(CURLOPT_MAXAGE_CONN, (long)IDLE_SECONDS);
    SET(CURLOPT_TCP_KEEPALIVE, 1L);
    // Where no PING can be sent, this finds a dead connection within a minute.
    SET(CURLOPT_TCP_KEEPIDLE, 10L);
    SET(CURLOPT_TCP_KEEPINTVL, 5L);
    SET(CURLOPT_HTTPHEADER, u->headers);
    SET(CURLOPT_WRITEFUNCTION, on_body);
    SET(CURLOPT_WRITEDATA, u);
    SET(CURLOPT_HEADERFUNCTION, on_header);
    SET(CURLOPT_HEADERDATA, u);
    SET(CURLOPT_ERRORBUFFER, u->error);
    SET(CURLOPT_VERBOSE, 1L);
    SET(CURLOPT_DEBUGFUNCTION, on_debug);
    SET(CURLOPT_DEBUGDATA, u);
    SET(CURLOPT_PREREQFUNCTION, on_ready);
    SET(CURLOPT_PREREQDATA, u);
    if (ok && *ca) SET(CURLOPT_CAINFO, ca);
    if (how & 1) SET(CURLOPT_ACCEPT_ENCODING, how & 2 ? "gzip" : "gzip, deflate");
    bool bodied = ok && (body_n || same_word(method, "POST") || same_word(method, "PUT") || same_word(method, "PATCH"));
    if (ok && same_word(method, "HEAD")) SET(CURLOPT_NOBODY, 1L);
    if (bodied) {
        SET(CURLOPT_POST, 1L);
        SET(CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)body_n);
        // An empty slice may come as no address at all, and libcurl takes that for "read the body from a callback".
        SET(CURLOPT_POSTFIELDS, !lent ? u->body : body_n ? (const char *)body : "");
    }
    if (ok && !same_word(method, bodied ? "POST" : "GET") && !same_word(method, "HEAD")) SET(CURLOPT_CUSTOMREQUEST, method);
    ok = ok && curl_multi_add_handle(u->multi, u->easy) == CURLM_OK;
    free(lines); free(all);
    if (!ok) { bp_close((uint64_t)(uintptr_t)u); return 0; }
    return (uint64_t)(uintptr_t)u;
}

// This libcurl entry point owns its copy of the upload past the call.
uint64_t bp_ask(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t how, uint32_t connect_ms) {
    return ask(line, line_n, headers, headers_n, body, body_n, how, connect_ms, false);
}

// This libcurl entry point lends the original pointer to CURLOPT_POSTFIELDS.
uint64_t bp_ask_lent(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t how, uint32_t connect_ms) {
    return ask(line, line_n, headers, headers_n, body, body_n, how, connect_ms, true);
}

// Turns a request that hasn't started into one that is sent once, on its own connection, with `method`,
// and whose compressed answer is decoded. Sign-in and refresh use it: their tokens work only once, so
// libcurl must never repeat a request on a second connection by itself. With `as_app` it goes out as from
// Google's desktop app: no ALPN in the handshake, and gzip alone. Returns 0 on failure.
// Configures the libcurl connection and retry options through variadic setopt.
int32_t bp_once(uint64_t h, const uint8_t *method, size_t n, uint32_t as_app) {
    upstream *u = (upstream *)(uintptr_t)h;
    char *m = copy(method, n);
    bool ok = m != NULL;
    SET(CURLOPT_CUSTOMREQUEST, m);   // libcurl keeps its own copy
    SET(CURLOPT_FRESH_CONNECT, 1L);
    SET(CURLOPT_FORBID_REUSE, 1L);
    if (as_app) SET(CURLOPT_SSL_ENABLE_ALPN, 0L);
    SET(CURLOPT_ACCEPT_ENCODING, as_app ? "gzip" : "");
    free(m);
    return ok;
}

// Sends a request that hasn't started through a proxy, unless `proxy` is empty.
// Proxy and proxy CA options require variadic curl_easy_setopt.
int32_t bp_via(uint64_t h, const uint8_t *proxy, size_t proxy_n, const uint8_t *ca, size_t ca_n) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (!proxy_n) return 1;
    char *p = copy(proxy, proxy_n), *c = copy(ca, ca_n);
    bool ok = p && c;
    SET(CURLOPT_PROXY, p);
    SET(CURLOPT_NOPROXY, "");
    SET(CURLOPT_SUPPRESS_CONNECT_HEADERS, 1L);
    if (ca_n) SET(CURLOPT_PROXY_CAINFO, c);
    free(p); free(c);
    return ok;
}

// Whether any byte of the request may have reached the wire. Unsure counts as sent. The clock that
// starts once the connection and TLS are up is the test: CURLINFO_REQUEST_SIZE stays 0 until the
// answer arrives, so it calls a request that got no answer unsent.
// The wire evidence lives in libcurl callback state and variadic getinfo.
int32_t bp_sent(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    curl_off_t ready_us = 0;
    if (u->key) return u->wrote || u->have_head;
    if (curl_easy_getinfo(u->easy, CURLINFO_PRETRANSFER_TIME_T, &ready_us) != CURLE_OK) return 1;
    return ready_us > 0 || u->have_head;
}

// The response's header lines, each ending in CRLF. Answers how long they are; when that's more than
// `cap`, nothing was written.
// Copies raw bytes retained by the native libcurl header callback.
uint64_t bp_head_lines(uint64_t h, uint8_t *out, size_t cap) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (u->head_len && u->head_len <= cap) memcpy(out, u->head, u->head_len);
    return u->head_len;
}

// Whether the peer of socket `fd` has gone. Pipelined bytes don't count as gone, but are told of.
// The libcurl loop needs MSG_PEEK with MSG_DONTWAIT. std.os.recv consumes the byte.
static bool hung_up(int fd, bool *bytes) {
    if (fd < 0) return false;
    char c;
    ssize_t n = recv(fd, &c, 1, MSG_PEEK | MSG_DONTWAIT);
    if (n > 0) *bytes = true;
    return n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR);
}

// Restarts this process, once, with `n` scheduler threads. Every worker may block inside libcurl, and
// a blocked C call keeps its thread, so there must be one per worker. Blood reads BLOOD_THREADS from
// the memory the kernel passed to exec, where setenv can't reach, so only a new exec will do.
// Returns when the variable is already set, or on a system where this isn't written.
// exec_replace takes text argv. This early exec must retain the original OS argument bytes, including argv[0].
void bp_threads(uint32_t n) {
    if (getenv("BLOOD_THREADS")) return;
    char text[16], path[4096], **argv = NULL;
    snprintf(text, sizeof text, "%u", n);
#ifdef __APPLE__
    uint32_t size = sizeof path;
    if (_NSGetExecutablePath(path, &size)) return;
    argv = *_NSGetArgv();
#elif defined(__linux__)
    // glibc tells a library neither, but the kernel does.
    static char words[65536], *list[1024];
    ssize_t len = readlink("/proc/self/exe", path, sizeof path - 1), got;
    int fd = open("/proc/self/cmdline", O_RDONLY | O_CLOEXEC);
    size_t used = 0, count = 0;
    if (fd < 0) return;
    while (used < sizeof words - 1 && (got = read(fd, words + used, sizeof words - 1 - used)) > 0) used += (size_t)got;
    close(fd);
    // An argument that isn't there whole is worse than too few threads.
    if (len <= 0 || (size_t)len >= sizeof path - 1 || used == 0 || used >= sizeof words - 1) return;
    path[len] = 0;
    for (size_t at = 0; at < used; at += strlen(words + at) + 1) {
        if (count >= sizeof list / sizeof *list - 1) return;
        list[count++] = words + at;
    }
    argv = list;
#endif
    if (!argv || setenv("BLOOD_THREADS", text, 1)) return;
    execv(path, argv);
}

// Before a thread sleeps until something comes, whoever waits for its processor may go first. On a full machine that is
// often the one who is about to send, and then nobody needs to be woken. With nobody waiting it costs next to nothing.
// Not measured on macOS, so left alone there.
// Linux sched_yield belongs inside the native libcurl wait loop, before poll.
static void after_you(void) {
#ifdef __linux__
    sched_yield();
#endif
}

// Advances the native CURLM handle and consumes CURLMSG_DONE.
static void turn(upstream *u) {
    int running = 0, left = 0;
    if (curl_multi_perform(u->multi, &running) != CURLM_OK) { u->done = true; u->result = CURLE_RECV_ERROR; return; }
    for (CURLMsg *m; (m = curl_multi_info_read(u->multi, &left));)
        if (m->msg == CURLMSG_DONE) { u->done = true; u->result = m->data.result; }
}

// The callback offsets and CURLM completion flag are private to the native transfer.
static bool ready(const upstream *u, bool head) { return u->done || (head ? u->have_head : u->len > u->off); }

// Waits for the transfer, or for the client when `client` isn't -1, at most `ms`. True when the client has
// something to say. libcurl's own wait can't do this: on macOS it goes through `select`, which knows only
// the first 1024 files, and clients are above them (see `bp_accept`).
// Combines curl_multi_fdset and curl_multi_timeout with the client descriptor.
static bool wait_on(upstream *u, int client, uint32_t ms) {
    after_you();
    fd_set in, out, odd;
    FD_ZERO(&in); FD_ZERO(&out); FD_ZERO(&odd);
    int last = -1;
    long due = -1;
    curl_multi_fdset(u->multi, &in, &out, &odd, &last);
    curl_multi_timeout(u->multi, &due);
    struct pollfd p[16];
    nfds_t n = 0;
    p[n++] = (struct pollfd){ .fd = client, .events = POLLIN };   // -1 is skipped by poll
    for (int fd = 0; fd <= last && n < 16; fd++) {
        short want = (short)((FD_ISSET(fd, &in) ? POLLIN : 0) | (FD_ISSET(fd, &out) ? POLLOUT : 0));
        if (want) p[n++] = (struct pollfd){ .fd = fd, .events = want };
    }
    // Without a socket it's doing something it can't be waited on for, such as looking up a name.
    if (n == 1 && ms > 20) ms = 20;
    if (due >= 0 && (unsigned long)due < ms) ms = (uint32_t)due;
    return poll(p, n, (int)ms) > 0 && p[0].revents;
}

// Runs the transfer until the head (or some body) is here, or `wait_ms` pass. False: client gone.
// Drives libcurl and checks native callback state without re-entering Blood.
static bool drive(upstream *u, bool head, int client, uint32_t wait_ms) {
    if (!u->done) turn(u);
    if (ready(u, head)) return true;
    if (hung_up(client, &u->chatty)) return false;
    if (wait_on(u, u->chatty ? -1 : client, wait_ms) && hung_up(client, &u->chatty)) return false;
    turn(u);
    return true;
}

// What the kernel knows of a request's connection: [0] bytes that came, [1] bytes the other side hasn't confirmed, [2]
// bytes that were sent, [3] whether all of the request has been sent. 0 when there is no telling yet.
// Blood's getsockopt gives 128 bytes, and on Linux the counts of bytes that came and went lie behind those.
int32_t bp_pulse(uint64_t h, int64_t *out, size_t n) {
    upstream *u = (upstream *)(uintptr_t)h;
    int left = 0, fd = -1;
    if (n < 4 || u->done || !u->wrote) return 0;
#ifdef __APPLE__
    enum { INFO = TCP_CONNECTION_INFO };
    struct tcp_connection_info t = {0};
#else
    // Older system headers end their `struct tcp_info` before these two. The kernel only ever adds to its end, so they are
    // where linux/tcp.h has them. One before 4.19 doesn't know the second and leaves it 0: then no PING ever counts as
    // sent, and what is confirmed is known all the same.
    enum { INFO = TCP_INFO, BYTES_RECEIVED = 128, BYTES_SENT = 200 };
    uint8_t t[BYTES_SENT + 8] = {0}; uint64_t came, went;
#endif
    // Next to the connection libcurl waits for a pipe of its own, and that has nothing to say here. CURLINFO_ACTIVESOCKET
    // names the connection only when the request is over, except in the newest versions.
    fd_set in, sending, odd;
    FD_ZERO(&in); FD_ZERO(&sending); FD_ZERO(&odd);
    curl_multi_fdset(u->multi, &in, &sending, &odd, &fd);
    for (; fd >= 0; fd--) {
        socklen_t size = sizeof t;
        if ((FD_ISSET(fd, &in) || FD_ISSET(fd, &sending)) && !getsockopt(fd, IPPROTO_TCP, INFO, &t, &size)) break;
    }
    if (fd < 0) return 0;
#ifdef __APPLE__
    socklen_t small = sizeof left;
    if (getsockopt(fd, SOL_SOCKET, SO_NWRITE, &left, &small)) return 0;
    out[0] = (int64_t)t.tcpi_rxbytes; out[2] = (int64_t)t.tcpi_txbytes;
#else
    if (ioctl(fd, TIOCOUTQ, &left)) return 0;
    memcpy(&came, t + BYTES_RECEIVED, 8); memcpy(&went, t + BYTES_SENT, 8);
    out[0] = (int64_t)came; out[2] = (int64_t)went;
#endif
    out[1] = left; out[3] = u->out >= u->body_n;
    return 1;
}

// Asks the provider for a sign of life: an HTTP/2 PING, which it has to answer whatever it's busy with. libcurl only
// does this for a handle that has no request. Over HTTP/1.1, and with a libcurl before 8.10, nothing is sent.
// Blood has no loader for the variadic libcurl calls.
void bp_ping(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    CURL *e = u->done ? NULL : curl_easy_init();
    if (!e) return;
    if (curl_easy_setopt(e, CURLOPT_UPKEEP_INTERVAL_MS, 0L) == CURLE_OK && curl_multi_add_handle(u->multi, e) == CURLM_OK) {
        curl_easy_upkeep(e);
        curl_multi_remove_handle(u->multi, e);
    }
    curl_easy_cleanup(e);
}

// Ends a request whose connection has died without a word. The kept ones went the same way, most likely.
// They and the request's state are this file's, next to libcurl's handles.
void bp_give_up(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (u->done) return;
    u->done = u->dead = true; u->result = CURLE_RECV_ERROR;
    drop_idle(true);
}

// The status once the head is here; 0 to ask again; -1 the client left; below -1, -1 - CURLcode.
// The response code is a variadic curl_easy_getinfo result.
int32_t bp_head(uint64_t h, int32_t client, uint32_t wait_ms) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (!drive(u, true, client, wait_ms)) return -1;
    if (u->have_head) {
        long status = 0;
        curl_easy_getinfo(u->easy, CURLINFO_RESPONSE_CODE, &status);
        return (int32_t)status;
    }
    if (!u->done) return 0;
    return -1 - (int32_t)(u->result ? u->result : CURLE_GOT_NOTHING);
}

// Bytes copied into `out`; 0 to ask again; -1 the client left; -2 a clean end; below -2, -2 - CURLcode.
// Resuming a paused transfer needs curl_easy_pause and the callback buffer.
int64_t bp_read(uint64_t h, int32_t client, uint32_t wait_ms, uint8_t *out, size_t cap) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (u->len == u->off) {
        if (u->paused) { u->paused = false; curl_easy_pause(u->easy, CURLPAUSE_CONT); }
        if (!drive(u, false, client, wait_ms)) return -1;
    }
    size_t n = u->len - u->off;
    if (n > cap) n = cap;
    if (n) { memcpy(out, u->buf + u->off, n); u->off += n; return (int64_t)n; }
    if (!u->done) return 0;
    if (u->oom) return -2 - (int64_t)CURLE_OUT_OF_MEMORY;
    return -2 - (int64_t)u->result;
}

// Copies a bounded native C string before its libcurl owner can release it.
static uint32_t give(const char *s, uint8_t *out, size_t cap) {
    size_t n = strlen(s);
    if (n > cap) n = cap;
    memcpy(out, s, n);
    return (uint32_t)n;
}

// 0 content-type, 1 retry-after, 2 request id, 3 libcurl's last error, 4 the TLS version in use.
// Reads libcurl’s native error buffer and variadic TLS verification results.
uint32_t bp_info(uint64_t h, uint32_t what, uint8_t *out, size_t cap) {
    upstream *u = (upstream *)(uintptr_t)h;
    switch (what) {
        case 0: return give(u->content_type, out, cap);
        case 1: return give(u->retry_after, out, cap);
        case 2: return give(u->request_id, out, cap);
        case 3: return give(u->error, out, cap);
        case 4: {
            char *scheme = NULL; long verify = -1;
            curl_easy_getinfo(u->easy, CURLINFO_SCHEME, &scheme);
            curl_easy_getinfo(u->easy, CURLINFO_SSL_VERIFYRESULT, &verify);
            if (!scheme || strcasecmp(scheme, "https")) return give("plaintext", out, cap);
            return give(verify == 0 ? "https verified" : "https unverified", out, cap);
        }
        default: return 0;
    }
}

// Queries the libcurl image actually selected by the native loader.
uint32_t bp_curl_version(uint8_t *out, size_t cap) { pthread_once(&once, init_curl); return give(curl_version(), out, cap); }


// ---- sockets

// Blood has no getrlimit/setrlimit for the soft RLIMIT_NOFILE ceiling.
void bp_ready(void) {
    struct rlimit r;
    if (getrlimit(RLIMIT_NOFILE, &r)) return;
    rlim_t want = r.rlim_max == RLIM_INFINITY || r.rlim_max > 10240 ? 10240 : r.rlim_max;
    if (r.rlim_cur < want) { r.rlim_cur = want; setrlimit(RLIMIT_NOFILE, &r); }
}

// The libcurl idle pool and glibc trim share this native monotonic clock and atomic.
void bp_arrived(void) { atomic_store(&last_in, clock_s()); }

// 1 when the client has closed its side.
// Expose the libcurl loop’s non-consuming peek. Net.readable cannot distinguish idle from EOF.
int32_t bp_gone(int32_t fd) { bool bytes = false; return hung_up(fd, &bytes); }

static atomic_uint told;
static atomic_int watch_fd = -1;
_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "signal notifications must be lock-free");

// Blood has no async-signal-safe way to interrupt a poll on another thread.
void bp_wake_watch(void) {
    int saved = errno, fd = atomic_load(&watch_fd);
    if (fd >= 0) while (write(fd, "!", 1) < 0 && errno == EINTR) {}
    errno = saved;
}

// The signal handlers cannot borrow a Blood pipe. Keep just its write fd.
void bp_watch_fd(int32_t fd) { atomic_store(&watch_fd, fd); }

// The third time it's over at once, even if whoever acts on the first two is stuck, on a terminal that takes no
// more output, say.
// Signals has no async handler for _exit while all Blood threads are blocked.
static void on_told(int s) { (void)s; if (++told > 2) _exit(130); bp_wake_watch(); }
// Counts SIGINT and SIGTERM from now on instead of dying of them. Also applies Linux glibc heap thresholds once
// `PoolTasks` has initialized, before the lobby and workers start.
// Unlike a thread-local signal mask, sigaction covers existing pool threads.
void bp_listen_for_stop(void) { tune_heap(); struct sigaction a = { .sa_handler = on_told }; sigemptyset(&a.sa_mask); sigaction(SIGINT, &a, NULL); sigaction(SIGTERM, &a, NULL); }
// How long the machine has slept since it started: a clock that goes on meanwhile, less one that doesn't.
// Clock has no pair of suspend-inclusive and suspend-exclusive monotonic clocks.
int64_t bp_slept_ms(void) {
#ifdef __APPLE__
    int64_t up = (int64_t)clock_gettime_nsec_np(CLOCK_UPTIME_RAW), all = (int64_t)clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    int64_t ms = (all - up) / 1000000;
#else
    struct timespec all, up;
    if (clock_gettime(CLOCK_MONOTONIC, &up) || clock_gettime(CLOCK_BOOTTIME, &all)) return 0;
    int64_t ms = (int64_t)(all.tv_sec - up.tv_sec) * 1000 + (all.tv_nsec - up.tv_nsec) / 1000000;
#endif
    return ms > 0 ? ms : 0;   // nobody looks at both at once, so a machine that never slept can seem to be a little behind
}
// Blood cannot directly read the handler’s volatile sig_atomic_t.
uint32_t bp_told_to_stop(void) { return (uint32_t)told; }

// The next visitor, ready to be read without waiting; -1 when there is none. Its number is above 1023
// if at all possible: on macOS libcurl calls a connection with a higher one broken, so the low ones are
// kept for it.
// Net.accept_nonblocking lacks F_DUPFD_CLOEXEC with a minimum number and SO_KEEPALIVE.
int32_t bp_accept(int32_t listener) {
    tune_heap();
    int fd = accept(listener, NULL, NULL), on = 1;
    if (fd < 0) return -1;
    int high = fcntl(fd, F_DUPFD_CLOEXEC, FD_SETSIZE);
    if (high >= 0) { close(fd); fd = high; }
    // Even MSG_DONTWAIT can block a Darwin send on a blocking socket.
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0 || fcntl(fd, F_SETFD, FD_CLOEXEC) < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {
        close(fd);
        return -1;
    }
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &on, sizeof on);
    return fd;
}

// Stops listening: whoever comes from now on is refused. The number stays taken until its owner closes it.
// Blood has no dup2 for atomically replacing a live listener while reserving its number.
void bp_shut_door(int32_t listener) { int n = open("/dev/null", O_RDONLY | O_CLOEXEC); if (n >= 0) { dup2(n, listener); close(n); } }
