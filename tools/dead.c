// Lets tools/dead.py put the machine to sleep and move it to another network, as far as one process can tell: the file
// that DEAD_SAYS names holds how many ms the machine has slept, and the last number of an address it has (0: none).
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <ifaddrs.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static void says(long *slept, long *address) {
    *slept = *address = 0;
    FILE *f = fopen(getenv("DEAD_SAYS"), "r");
    if (!f) return;
    if (fscanf(f, "%ld %ld", slept, address) != 2) *slept = *address = 0;
    fclose(f);
}

int clock_gettime(clockid_t which, struct timespec *t) {
    static int (*real)(clockid_t, struct timespec *);
    if (!real) real = (int (*)(clockid_t, struct timespec *))dlsym(RTLD_NEXT, "clock_gettime");
    int r = real(which, t);
    if (which == CLOCK_BOOTTIME && !r) { long slept, address; says(&slept, &address); t->tv_sec += slept / 1000; }
    return r;
}

// One address, and none of the machine's own.
int getifaddrs(struct ifaddrs **out) {
    long slept, address;
    says(&slept, &address);
    struct { struct ifaddrs i; struct sockaddr_in a; } *one = calloc(1, sizeof *one);
    if (!one) return -1;
    one->a.sin_family = AF_INET; one->a.sin_addr.s_addr = htonl(0xC0000200u + (unsigned)address);
    one->i.ifa_addr = (struct sockaddr *)&one->a;
    *out = &one->i;
    return 0;
}
void freeifaddrs(struct ifaddrs *all) { free(all); }
