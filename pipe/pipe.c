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
#define CURL_CALLS(X) X(easy_cleanup) X(easy_getinfo) X(easy_init) X(easy_pause) X(easy_setopt) X(global_init) \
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
static void pick_curl(void) {}
#endif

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
} upstream;

// ---- idle connections, HTTP/2 only (see `may_serve_again`). A multi handle keeps the connection of the request it last ran, and only one
// thread uses it at a time, which is the one way libcurl shares connections between threads safely.
// As many as there are workers, and so requests at once (`WORKERS` in gateway/main.blood): with fewer, each rush of
// more requests than that began with a TLS handshake for the rest, which costs more than a small request does.
#define IDLE_MAX 512
#define IDLE_SECONDS 90
typedef struct { CURLM *multi; char *key; time_t since; } idle;
static idle idles[IDLE_MAX];
static size_t idle_n;
static pthread_mutex_t idle_lock = PTHREAD_MUTEX_INITIALIZER;

static time_t clock_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec; }

static CURLM *take_idle(const char *key) {
    CURLM *m = NULL;
    pthread_mutex_lock(&idle_lock);
    for (size_t i = idle_n; i-- > 0;) if (!strcmp(idles[i].key, key)) {
        m = idles[i].multi; free(idles[i].key); idles[i] = idles[--idle_n];
        break;
    }
    pthread_mutex_unlock(&idle_lock);
    return m;
}

// Takes `key` over.
static void keep_idle(CURLM *m, char *key) {
    CURLM *old = NULL; char *old_key = NULL;
    pthread_mutex_lock(&idle_lock);
    if (idle_n == IDLE_MAX) {
        size_t first = 0;
        for (size_t i = 1; i < idle_n; i++) if (idles[i].since < idles[first].since) first = i;
        old = idles[first].multi; old_key = idles[first].key; idles[first] = idles[--idle_n];
    }
    idles[idle_n++] = (idle){ m, key, clock_s() };
    pthread_mutex_unlock(&idle_lock);
    if (old) curl_multi_cleanup(old);
    free(old_key);
}

// When the last request came in, by `clock_s`.
static _Atomic time_t last_in;
#define QUIET_SECONDS 3

// Gives memory back once nobody has asked for anything for a moment. glibc keeps what each thread has freed, and
// after 150 long requests at once that was hundreds of megabytes for good. Its settings for giving it back at once
// cost every long request 40% more processor time.
static void give_back(void) {
#ifdef __GLIBC__
    static time_t done;   // only `bp_tidy`'s one caller comes here
    time_t at = atomic_load(&last_in);
    if (at == done || clock_s() - at < QUIET_SECONDS) return;
    done = at;
    malloc_trim(0);
#endif
}

// Closes connections nobody has used for a while, and gives memory back. Call it now and then, from one thread.
void bp_tidy(void) {
    give_back();
    for (;;) {
        CURLM *m = NULL; char *key = NULL; time_t now = clock_s();
        pthread_mutex_lock(&idle_lock);
        for (size_t i = 0; i < idle_n; i++) if (now - idles[i].since > IDLE_SECONDS) { m = idles[i].multi; key = idles[i].key; idles[i] = idles[--idle_n]; break; }
        pthread_mutex_unlock(&idle_lock);
        if (!m) return;
        curl_multi_cleanup(m); free(key);
    }
}

static int on_debug(CURL *e, curl_infotype kind, char *p, size_t n, void *arg) {
    (void)e; (void)p; (void)n;
    upstream *u = arg;
    if (u->aimed && (kind == CURLINFO_HEADER_OUT || kind == CURLINFO_DATA_OUT)) u->wrote = true;
    return 0;
}

// libcurl sends a request again by itself when a kept connection turns out dead. A provider may have
// begun the first one, so once any of it has left there is no second.
static int on_ready(void *arg, char *ip, char *local, int port, int local_port) {
    (void)ip; (void)local; (void)port; (void)local_port;
    upstream *u = arg;
    if (u->wrote) return CURL_PREREQFUNC_ABORT;
    u->aimed = true;
    return CURL_PREREQFUNC_OK;
}

static pthread_once_t once = PTHREAD_ONCE_INIT;
static void init_curl(void) { pick_curl(); curl_global_init(CURL_GLOBAL_DEFAULT); }

static char *copy(const uint8_t *p, size_t n) {
    char *s = malloc(n + 1);
    if (s) { if (n) memcpy(s, p, n); s[n] = 0; }
    return s;
}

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

static void keep(char *dst, size_t cap, const char *p, size_t n) {
    while (n && (*p == ' ' || *p == '\t')) { p++; n--; }
    while (n && (p[n - 1] == '\r' || p[n - 1] == '\n' || p[n - 1] == ' ')) n--;
    if (n >= cap) n = cap - 1;
    memcpy(dst, p, n);
    dst[n] = 0;
}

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
static bool may_serve_again(upstream *u) {
    long version = 0;
    return u->key && u->done && curl_easy_getinfo(u->easy, CURLINFO_HTTP_VERSION, &version) == CURLE_OK && version == CURL_HTTP_VERSION_2_0;
}

static void turn(upstream *u);
void bp_close(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (!u) return;
    // An answer given up half way takes its connection with it. Over HTTP/2 libcurl would only note that
    // the stream is cancelled, and nobody would send the note while the connection waits for its next use.
    if (u->key && u->multi && u->easy && !u->done) turn(u);
    if (u->key && !(u->easy && may_serve_again(u))) { free(u->key); u->key = NULL; }
    if (u->multi && u->easy) curl_multi_remove_handle(u->multi, u->easy);
    if (u->easy) curl_easy_cleanup(u->easy);
    if (u->multi && u->key) { keep_idle(u->multi, u->key); u->multi = NULL; u->key = NULL; }
    if (u->multi) curl_multi_cleanup(u->multi);
    free(u->key);
    curl_slist_free_all(u->headers);
    free(u->url); free(u->body); free(u->buf); free(u->head); free(u);
}

// Starts a request. An empty `body` sends a GET. `headers` is one header per line. `ca` names a CA
// bundle to trust instead of the system's. Verification can't be turned off. Returns 0 on failure.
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

static bool same_word(const char *a, const char *b) { return !strcasecmp(a, b); }

// Starts an ordinary request, on a kept connection when there is one. `line` holds four lines: the
// method, the address, a CA bundle or nothing, and a proxy's address or nothing for a direct connection.
// With `unpack` the answer may come compressed and is given out plain. Returns 0 on failure.
// With `lent`, `body` isn't copied: libcurl sends from the caller's own bytes, which have to stay where
// they are and as they are until `bp_close` has returned. That is as long as the copy is kept.
static uint64_t ask(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t unpack, uint32_t connect_ms, bool lent) {
    pthread_once(&once, init_curl);
    char *all = copy(line, line_n), *rest = all, *lines = copy(headers, headers_n), *more_lines = lines, *one;
    const char *method = all ? strsep(&rest, "\n") : NULL, *url = rest ? strsep(&rest, "\n") : NULL, *ca = rest ? strsep(&rest, "\n") : NULL, *proxy = rest ? strsep(&rest, "\n") : NULL;
    upstream *u = calloc(1, sizeof *u);
    bool ok = u && lines && proxy;
    if (ok) {
        u->url = copy((const uint8_t *)url, strlen(url));
        if (!lent) u->body = copy(body, body_n);
        // Scheme and authority: what comes before the path.
        const char *host = strstr(url, "://");
        size_t place = host ? (size_t)(host + 3 - url) + strcspn(host + 3, "/?#") : strlen(url);
        size_t room = place + strlen(ca) + strlen(proxy) + 3;
        u->key = malloc(room);
        if (u->key) snprintf(u->key, room, "%.*s\n%s\n%s", (int)place, url, ca, proxy);
        u->easy = curl_easy_init();
        if (u->key) { u->multi = take_idle(u->key); if (!u->multi) u->multi = curl_multi_init(); }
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
    SET(CURLOPT_HTTP_VERSION, (long)CURL_HTTP_VERSION_2TLS);
    SET(CURLOPT_CONNECTTIMEOUT_MS, (long)connect_ms);
    SET(CURLOPT_MAXAGE_CONN, (long)IDLE_SECONDS);
    SET(CURLOPT_TCP_KEEPALIVE, 1L);
    SET(CURLOPT_TCP_KEEPIDLE, 30L);
    SET(CURLOPT_TCP_KEEPINTVL, 15L);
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
    if (unpack) SET(CURLOPT_ACCEPT_ENCODING, "gzip, deflate");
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

uint64_t bp_ask(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t unpack, uint32_t connect_ms) {
    return ask(line, line_n, headers, headers_n, body, body_n, unpack, connect_ms, false);
}

uint64_t bp_ask_lent(const uint8_t *line, size_t line_n, const uint8_t *headers, size_t headers_n, const uint8_t *body, size_t body_n, uint32_t unpack, uint32_t connect_ms) {
    return ask(line, line_n, headers, headers_n, body, body_n, unpack, connect_ms, true);
}

// Turns a request that hasn't started into one that is sent once, on its own connection, with `method`,
// and whose compressed answer is decoded. Sign-in and refresh use it: their tokens work only once, so
// libcurl must never repeat a request on a second connection by itself. Returns 0 on failure.
int32_t bp_once(uint64_t h, const uint8_t *method, size_t n) {
    upstream *u = (upstream *)(uintptr_t)h;
    char *m = copy(method, n);
    bool ok = m != NULL;
    SET(CURLOPT_CUSTOMREQUEST, m);   // libcurl keeps its own copy
    SET(CURLOPT_FRESH_CONNECT, 1L);
    SET(CURLOPT_FORBID_REUSE, 1L);
    SET(CURLOPT_ACCEPT_ENCODING, "");
    free(m);
    return ok;
}

// Sends a request that hasn't started through a proxy, unless `proxy` is empty.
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
int32_t bp_sent(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    curl_off_t ready_us = 0;
    if (u->key) return u->wrote || u->have_head;
    if (curl_easy_getinfo(u->easy, CURLINFO_PRETRANSFER_TIME_T, &ready_us) != CURLE_OK) return 1;
    return ready_us > 0 || u->have_head;
}

// The response's header lines, each ending in CRLF. Answers how long they are; when that's more than
// `cap`, nothing was written.
uint64_t bp_head_lines(uint64_t h, uint8_t *out, size_t cap) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (u->head_len && u->head_len <= cap) memcpy(out, u->head, u->head_len);
    return u->head_len;
}

// Whether the peer of socket `fd` has gone. Pipelined bytes don't count as gone, but are told of.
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
static void after_you(void) {
#ifdef __linux__
    sched_yield();
#endif
}

// 1 when `fd` has bytes, a new connection or an end to report; 0 when `wait_ms` passed first.
int32_t bp_wait_readable(int32_t fd, uint32_t wait_ms) {
    struct pollfd p = { .fd = fd, .events = POLLIN };
    if (wait_ms) after_you();
    return poll(&p, 1, (int)wait_ms) > 0;
}

static void turn(upstream *u) {
    int running = 0, left = 0;
    if (curl_multi_perform(u->multi, &running) != CURLM_OK) { u->done = true; u->result = CURLE_RECV_ERROR; return; }
    for (CURLMsg *m; (m = curl_multi_info_read(u->multi, &left));)
        if (m->msg == CURLMSG_DONE) { u->done = true; u->result = m->data.result; }
}

static bool ready(const upstream *u, bool head) { return u->done || (head ? u->have_head : u->len > u->off); }

// Waits for the transfer, or for the client when `client` isn't -1, at most `ms`. True when the client has
// something to say. libcurl's own wait can't do this: on macOS it goes through `select`, which knows only
// the first 1024 files, and clients are above them (see `bp_accept`).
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
static bool drive(upstream *u, bool head, int client, uint32_t wait_ms) {
    if (!u->done) turn(u);
    if (ready(u, head)) return true;
    if (hung_up(client, &u->chatty)) return false;
    if (wait_on(u, u->chatty ? -1 : client, wait_ms) && hung_up(client, &u->chatty)) return false;
    turn(u);
    return true;
}

// The status once the head is here; 0 to ask again; -1 the client left; below -1, -1 - CURLcode.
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

static uint32_t give(const char *s, uint8_t *out, size_t cap) {
    size_t n = strlen(s);
    if (n > cap) n = cap;
    memcpy(out, s, n);
    return (uint32_t)n;
}

// 0 content-type, 1 retry-after, 2 request id, 3 libcurl's last error, 4 the TLS version in use.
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

uint32_t bp_curl_version(uint8_t *out, size_t cap) { pthread_once(&once, init_curl); return give(curl_version(), out, cap); }


// ---- sockets

// Before anything else: a write to a closed socket is an error and not a signal, and as many files may
// be open as the system lets us.
void bp_ready(void) {
    signal(SIGPIPE, SIG_IGN);
    struct rlimit r;
    if (getrlimit(RLIMIT_NOFILE, &r)) return;
    rlim_t want = r.rlim_max == RLIM_INFINITY || r.rlim_max > 10240 ? 10240 : r.rlim_max;
    if (r.rlim_cur < want) { r.rlim_cur = want; setrlimit(RLIMIT_NOFILE, &r); }
}

static int bell[2] = { -1, -1 };
static pthread_once_t bell_once = PTHREAD_ONCE_INIT;
static void make_bell(void) { if (socketpair(AF_UNIX, SOCK_STREAM, 0, bell)) bell[0] = bell[1] = -1; }

// Ends the current or the next `bp_poll` early.
void bp_ring(void) { pthread_once(&bell_once, make_bell); char c = 1; if (bell[1] >= 0) (void)send(bell[1], &c, 1, MSG_DONTWAIT); }

// Waits until one of the sockets has bytes, a connection or an end to report, `bp_ring` is called, or
// `wait_ms` pass. `out` gets a 1 for each socket that is ready.
int32_t bp_poll(const int32_t *fds, size_t n, uint8_t *out, size_t cap, uint32_t wait_ms) {
    pthread_once(&bell_once, make_bell);
    if (cap < n) return -1;
    struct pollfd *p = calloc(n + 1, sizeof *p);
    if (!p) return -1;
    for (size_t i = 0; i < n; i++) p[i] = (struct pollfd){ .fd = fds[i], .events = POLLIN };
    p[n] = (struct pollfd){ .fd = bell[0], .events = POLLIN };
    int got = poll(p, (nfds_t)(n + 1), (int)wait_ms);
    for (size_t i = 0; i < n; i++) out[i] = got > 0 && p[i].revents != 0;
    if (got > 0 && p[n].revents) { char junk[256]; while (recv(bell[0], junk, sizeof junk, MSG_DONTWAIT) > 0) {} }
    free(p);
    return got;
}

// Requests waiting for a worker, and whether answers under way have to end now.
static atomic_int in_line;
static atomic_bool over;
void bp_in_line(int32_t more) { atomic_fetch_add(&in_line, more); if (more > 0) atomic_store(&last_in, clock_s()); }
void bp_end_all(void) { atomic_store(&over, true); }

// How long a client may take nothing while others wait for the worker it holds.
#define CROWDED_MS 20000

// Sends everything. 0 when done, -1 when the client is gone, -2 when it took nothing for `stall_ms`, or
// for a shorter time while others wait, or when everything has to end.
int32_t bp_put(int32_t fd, const uint8_t *p, size_t n, uint32_t stall_ms) {
    uint32_t still = 0;
    while (n) {
        ssize_t k = send(fd, p, n, MSG_DONTWAIT);
        if (k > 0) { p += k; n -= (size_t)k; still = 0; continue; }
        if (k < 0 && errno == EINTR) continue;
        if (k < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != ENOBUFS) return -1;
        if (atomic_load(&over) || still >= stall_ms || (still >= CROWDED_MS && atomic_load(&in_line) > 0)) return -2;
        uint32_t slice = stall_ms - still < 250 ? stall_ms - still : 250;
        struct pollfd w = { .fd = fd, .events = POLLOUT };
        int r = poll(&w, 1, (int)slice);
        if (r == 0) still += slice;
        if (r < 0 && errno != EINTR) return -1;
        if (r > 0 && (w.revents & (POLLERR | POLLNVAL))) return -1;
    }
    return 0;
}

// 1 when the client has closed its side.
int32_t bp_gone(int32_t fd) { bool bytes = false; return hung_up(fd, &bytes); }

// The address of the socket's other end, without its port.
uint32_t bp_peer(int32_t fd, uint8_t *out, size_t cap) {
    struct sockaddr_storage a; socklen_t n = sizeof a; char text[INET6_ADDRSTRLEN] = "";
    if (getpeername(fd, (struct sockaddr *)&a, &n)) return 0;
    if (a.ss_family == AF_INET) inet_ntop(AF_INET, &((struct sockaddr_in *)&a)->sin_addr, text, sizeof text);
    else if (a.ss_family == AF_INET6) {
        struct in6_addr *x = &((struct sockaddr_in6 *)&a)->sin6_addr;
        if (IN6_IS_ADDR_V4MAPPED(x)) inet_ntop(AF_INET, &x->s6_addr[12], text, sizeof text); else inet_ntop(AF_INET6, x, text, sizeof text);
    }
    return give(text, out, cap);
}

// Whether address `ip` is `net`, or in it when that is written with a `/`. -1 when `ip` is no address.
int32_t bp_in_net(const uint8_t *ip, size_t ip_n, const uint8_t *net, size_t net_n) {
    char a[64] = "", b[80] = ""; uint8_t x[16] = {0}, y[16] = {0};
    if (ip_n >= sizeof a || net_n >= sizeof b) return -1;
    memcpy(a, ip, ip_n); memcpy(b, net, net_n);
    int fam = strchr(a, ':') ? AF_INET6 : AF_INET;
    if (inet_pton(fam, a, x) != 1) return -1;
    char *slash = strchr(b, '/'); long bits = fam == AF_INET ? 32 : 128;
    if (slash) { *slash = 0; char *end; long v = strtol(slash + 1, &end, 10); if (*end || end == slash + 1 || v < 0 || v > bits) return 0; bits = v; }
    if ((strchr(b, ':') ? AF_INET6 : AF_INET) != fam || inet_pton(fam, b, y) != 1) return 0;
    for (long i = 0; i < bits; i++) if ((x[i / 8] ^ y[i / 8]) & (0x80 >> (i % 8))) return 0;
    return 1;
}

// Ends the process now, leaving everything as it is.
void bp_quit(int32_t code) { _exit(code); }

int32_t bp_pid(void) { return (int32_t)getpid(); }

static volatile sig_atomic_t told;
// The third time it's over at once, even if whoever acts on the first two is stuck, on a terminal that takes no
// more output, say.
static void on_told(int s) { (void)s; if (++told > 2) _exit(130); }
// Counts SIGINT and SIGTERM from now on instead of dying of them.
void bp_listen_for_stop(void) { struct sigaction a = { .sa_handler = on_told }; sigemptyset(&a.sa_mask); sigaction(SIGINT, &a, NULL); sigaction(SIGTERM, &a, NULL); }
// How long the machine has slept since it started: a clock that goes on meanwhile, less one that doesn't.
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
uint32_t bp_told_to_stop(void) { return (uint32_t)told; }

// The next visitor, ready to be read without waiting; -1 when there is none. Its number is above 1023
// if at all possible: on macOS libcurl calls a connection with a higher one broken, so the low ones are
// kept for it.
int32_t bp_accept(int32_t listener) {
    int fd = accept(listener, NULL, NULL), on = 1;
    if (fd < 0) return -1;
    int high = fcntl(fd, F_DUPFD_CLOEXEC, FD_SETSIZE);
    if (high >= 0) { close(fd); fd = high; }
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &on, sizeof on);
    return fd;
}

// Stops listening: whoever comes from now on is refused. The number stays taken until its owner closes it.
void bp_shut_door(int32_t listener) { int n = open("/dev/null", O_RDONLY | O_CLOEXEC); if (n >= 0) { dup2(n, listener); close(n); } }

// Bytes read; 0 at the end, -1 when there are none yet, -2 when the connection broke.
int64_t bp_take(int32_t fd, uint8_t *out, size_t cap) {
    ssize_t n;
    do n = recv(fd, out, cap, MSG_DONTWAIT); while (n < 0 && errno == EINTR);
    if (n >= 0) return n;
    return errno == EAGAIN || errno == EWOULDBLOCK ? -1 : -2;
}

void bp_hang_up(int32_t fd) { close(fd); }
void bp_say_done(int32_t fd) { shutdown(fd, SHUT_WR); }
