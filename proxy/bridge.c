// The proxy's native edge: HTTP and TLS through the system libcurl, and policy dylibs through dyld.
//
// Everything here is pull-based. Blood asks for the status, then for bytes, and no C callback ever
// enters Blood. `curl_easy_setopt` is variadic, and Apple arm64 passes variadic arguments on the
// stack, so it can't be called through a fixed signature: that is why this file exists.
#include <curl/curl.h>
#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>
#ifdef __APPLE__
#include <crt_externs.h>
#include <mach-o/dyld.h>
#endif

#define HIGH_WATER (256u * 1024u)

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
    char error[CURL_ERROR_SIZE];
} upstream;

static pthread_once_t once = PTHREAD_ONCE_INIT;
static void init_curl(void) { curl_global_init(CURL_GLOBAL_DEFAULT); }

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
    if (bytes >= 5 && !memcmp(p, "HTTP/", 5)) { u->content_type[0] = u->retry_after[0] = u->request_id[0] = 0; return bytes; }
    if (bytes <= 2) {
        long status = 0;
        curl_easy_getinfo(u->easy, CURLINFO_RESPONSE_CODE, &status);
        if (status >= 200) u->have_head = true;   // not a 1xx interim head
        return bytes;
    }
#define HEADER(name, field) if (bytes > sizeof(name) - 1 && !strncasecmp(p, name, sizeof(name) - 1)) keep(u->field, sizeof(u->field), p + sizeof(name) - 1, bytes - sizeof(name) + 1)
    HEADER("content-type:", content_type);
    HEADER("retry-after:", retry_after);
    HEADER("request-id:", request_id);
    HEADER("x-request-id:", request_id);
    return bytes;
}

void bp_close(uint64_t h) {
    upstream *u = (upstream *)(uintptr_t)h;
    if (!u) return;
    if (u->multi && u->easy) curl_multi_remove_handle(u->multi, u->easy);
    if (u->easy) curl_easy_cleanup(u->easy);
    if (u->multi) curl_multi_cleanup(u->multi);
    curl_slist_free_all(u->headers);
    free(u->url); free(u->body); free(u->buf); free(u);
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

// Whether the peer of socket `fd` has gone. Pipelined bytes don't count as gone.
static bool hung_up(int fd) {
    if (fd < 0) return false;
    char c;
    ssize_t n = recv(fd, &c, 1, MSG_PEEK | MSG_DONTWAIT);
    return n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR);
}

// Restarts this process, once, with `n` scheduler threads. Every worker may block inside libcurl, and
// a blocked C call keeps its thread, so there must be one per worker. Blood reads BLOOD_THREADS from
// the memory the kernel passed to exec, where setenv can't reach, so only a new exec will do.
// Returns when the variable is already set, or on a system where this isn't written.
void bp_threads(uint32_t n) {
    if (getenv("BLOOD_THREADS")) return;
#ifdef __APPLE__
    char text[16], path[4096];
    uint32_t size = sizeof path;
    snprintf(text, sizeof text, "%u", n);
    if (_NSGetExecutablePath(path, &size) || setenv("BLOOD_THREADS", text, 1)) return;
    execv(path, *_NSGetArgv());
#else
    (void)n;
#endif
}

// 1 when `fd` has bytes, a new connection or an end to report; 0 when `wait_ms` passed first.
int32_t bp_wait_readable(int32_t fd, uint32_t wait_ms) {
    struct pollfd p = { .fd = fd, .events = POLLIN };
    return poll(&p, 1, (int)wait_ms) > 0;
}

static void turn(upstream *u) {
    int running = 0, left = 0;
    if (curl_multi_perform(u->multi, &running) != CURLM_OK) { u->done = true; u->result = CURLE_RECV_ERROR; return; }
    for (CURLMsg *m; (m = curl_multi_info_read(u->multi, &left));)
        if (m->msg == CURLMSG_DONE) { u->done = true; u->result = m->data.result; }
}

static bool ready(const upstream *u, bool head) { return u->done || (head ? u->have_head : u->len > u->off); }

// Runs the transfer until the head (or some body) is here, or `wait_ms` pass. False: client gone.
static bool drive(upstream *u, bool head, int client, uint32_t wait_ms) {
    if (!u->done) turn(u);
    if (ready(u, head)) return true;
    if (hung_up(client)) return false;
    curl_multi_poll(u->multi, NULL, 0, (int)wait_ms, NULL);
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

uint32_t bp_curl_version(uint8_t *out, size_t cap) { return give(curl_version(), out, cap); }

// ---- policy dylibs ----

typedef struct {
    void *image;
    int32_t (*enter)(void);
    void (*leave)(void);
    int32_t (*trap)(void);
    uint32_t (*abi)(void);
    uint32_t (*name)(uint8_t *, size_t);
    int32_t (*config)(uint32_t *, size_t);
    uint64_t (*decide)(const uint32_t *, size_t, const uint32_t *, size_t);
    int32_t (*settle)(uint32_t *, size_t, const uint32_t *, size_t);
    int32_t (*advance)(uint32_t *, size_t, uint32_t);
} policy;

// Loads a policy, or writes why not into `err` and returns 0. A loaded policy stays loaded: its
// runtime owns thread state, so unmapping it under a running thread is not safe.
uint64_t bp_policy_load(const uint8_t *path, size_t n, uint8_t *err, size_t cap, uint32_t *err_n) {
    *err_n = 0;
    char *p = copy(path, n);
    policy *b = calloc(1, sizeof *b);
    if (!p || !b) { free(p); free(b); return 0; }
    b->image = dlopen(p, RTLD_NOW | RTLD_LOCAL);
    free(p);
    if (!b->image) { *err_n = give(dlerror(), err, cap); free(b); return 0; }
#define SYM(field, name) if (!(*(void **)&b->field = dlsym(b->image, name))) { *err_n = give("missing symbol " name, err, cap); dlclose(b->image); free(b); return 0; }
    SYM(enter, "blood_thread_enter") SYM(leave, "blood_thread_leave") SYM(trap, "blood_last_trap_code")
    SYM(abi, "policy_abi") SYM(name, "policy_name") SYM(config, "policy_config")
    SYM(decide, "policy_decide") SYM(settle, "policy_settle") SYM(advance, "policy_advance")
    return (uint64_t)(uintptr_t)b;
}

#define ENTERED(fail, call) \
    policy *b = (policy *)(uintptr_t)h; \
    if (b->enter()) return fail; \
    __auto_type r = (call); \
    int32_t trapped = b->trap(); \
    b->leave(); \
    return trapped ? fail : r

uint32_t bp_policy_abi(uint64_t h) { ENTERED(0u, b->abi()); }
uint32_t bp_policy_name(uint64_t h, uint8_t *out, size_t cap) { ENTERED(0u, b->name(out, cap)); }
int32_t bp_policy_config(uint64_t h, uint32_t *out, size_t n) { ENTERED(0, b->config(out, n)); }
uint64_t bp_policy_decide(uint64_t h, const uint32_t *f, size_t fn, const uint32_t *q, size_t qn) { ENTERED(0ull, b->decide(f, fn, q, qn)); }
int32_t bp_policy_settle(uint64_t h, uint32_t *f, size_t fn, const uint32_t *a, size_t an) { ENTERED(0, b->settle(f, fn, a, an)); }
int32_t bp_policy_advance(uint64_t h, uint32_t *f, size_t fn, uint32_t dt) { ENTERED(0, b->advance(f, fn, dt)); }
