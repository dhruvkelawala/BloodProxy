// Policy dylibs, through dyld.
//
// Blood 0.0.21 links the C sources of the program's own package only, so `pipe`'s come in here.
#include "../pipe/pipe.c"
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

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
