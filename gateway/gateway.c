// Blood 0.0.21 links the C sources of the program's own package only, so `pipe`'s come in here.
#include "../pipe/pipe.c"

#include <limits.h>
#include <zlib.h>

// Blood 0.0.21 has no DEFLATE decoder that gives out what has come so far: its gzip.Decoder keeps
// everything back until there's much more, so that a stream's events would come out in one lump at its end. Keep zlib's
// window between events. `wrapped`: 0 for bare DEFLATE, 1 for an RFC 1950 wrapper, 2 for gzip.
uint64_t bp_inflater(int32_t wrapped) {
    z_stream *z = calloc(1, sizeof *z);
    if (!z || inflateInit2(z, wrapped == 2 ? MAX_WBITS + 16 : wrapped ? MAX_WBITS : -MAX_WBITS) != Z_OK) {
        free(z);
        return 0;
    }
    return (uint64_t)(uintptr_t)z;
}

// Blood can't describe z_stream. Leave no borrowed pointer in it between calls.
int32_t bp_inflate(uint64_t handle, const uint8_t *in, size_t len, uint8_t *out, size_t cap, uint64_t *counts, size_t n) {
    z_stream *z = (z_stream *)(uintptr_t)handle;
    if (!z || n < 2 || len > UINT_MAX || cap > UINT_MAX) return -1;
    z->next_in = (Bytef *)in;
    z->avail_in = (uInt)len;
    z->next_out = out;
    z->avail_out = (uInt)cap;
    int rc = inflate(z, Z_NO_FLUSH);
    counts[0] = len - z->avail_in;
    counts[1] = cap - z->avail_out;
    z->next_in = z->next_out = NULL;
    return rc == Z_STREAM_END ? 1 : rc == Z_OK || rc == Z_BUF_ERROR ? 0 : -1;
}

// Only zlib can free the incremental decoder's window.
void bp_inflate_end(uint64_t handle) {
    z_stream *z = (z_stream *)(uintptr_t)handle;
    if (z) { inflateEnd(z); free(z); }
}
