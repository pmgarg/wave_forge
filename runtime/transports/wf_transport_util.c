#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "wf_transport_util.h"

static bool plain(char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' || c == '_' ||
           c == '-';
}

/* Length of `s` once every byte outside the plain set is written as %XX. */
static size_t escaped_len(const char *s)
{
    size_t n = 0u;
    for (; *s != '\0'; s++) {
        n += plain(*s) ? 1u : 3u;
    }
    return n;
}

/* Appends the escaped form of `s` at out[pos], never writing at or beyond out[limit]. An
 * escape is written whole or not at all. Returns the new position. */
static size_t put_escaped(char *out, size_t pos, size_t limit, const char *s)
{
    static const char hex[] = "0123456789ABCDEF";
    for (; *s != '\0'; s++) {
        if (plain(*s)) {
            if (pos + 1u > limit) {
                break;
            }
            out[pos++] = *s;
        } else {
            if (pos + 3u > limit) {
                break;
            }
            out[pos++] = '%';
            out[pos++] = hex[((uint8_t)*s >> 4) & 0xFu];
            out[pos++] = hex[(uint8_t)*s & 0xFu];
        }
    }
    return pos;
}

static uint64_t fnv1a64(uint64_t h, const char *s, bool with_nul)
{
    for (; *s != '\0'; s++) {
        h = (h ^ (uint8_t)*s) * 1099511628211u;
    }
    if (with_nul) {
        h = (h ^ 0u) * 1099511628211u; /* the terminator separates the two hashed strings */
    }
    return h;
}

wf_status wf_transport_name_(char *out, size_t cap, const char *prefix, const char *endpoint)
{
    if (out == NULL || prefix == NULL || endpoint == NULL || endpoint[0] == '\0') {
        return WF_INVALID;
    }
    const char *run = getenv("WF_RUN_ID");
    if (run == NULL || run[0] == '\0') {
        run = "0";
    }
    size_t plen = strlen(prefix), elen = escaped_len(endpoint), rlen = escaped_len(run);
    if (cap < plen + 24u) {
        return WF_TOO_SMALL;
    }
    size_t pos = plen;
    memcpy(out, prefix, plen);
    if (plen + elen + 1u + rlen + 1u <= cap) {
        /* The escape is reversible ('%' is itself escaped), so with one run id two
         * different endpoints never give the same name. */
        pos = put_escaped(out, pos, cap - 1u, endpoint);
        out[pos++] = '.';
        pos = put_escaped(out, pos, cap - 1u, run);
    } else {
        /* Too long: a readable head of the endpoint, then '~' and a 64-bit hash of the
         * exact endpoint and run id. '~' never occurs in the form above, so a shortened
         * name cannot equal a full one. The run id is kept at the end when it is short. */
        uint64_t h = fnv1a64(fnv1a64(14695981039346656037u, endpoint, true), run, false);
        const size_t fixed = plen + 1u + 16u; /* prefix, '~', 16 hex digits */
        size_t room = cap - 1u - fixed;
        bool keep_run = (rlen + 1u) <= room / 2u;
        if (keep_run) {
            room -= rlen + 1u;
        }
        pos = put_escaped(out, pos, plen + room, endpoint);
        out[pos++] = '~';
        static const char hex[] = "0123456789abcdef";
        for (int shift = 60; shift >= 0; shift -= 4) {
            out[pos++] = hex[(h >> shift) & 0xFu];
        }
        if (keep_run) {
            out[pos++] = '.';
            pos = put_escaped(out, pos, cap - 1u, run);
        }
    }
    out[pos] = '\0';
    return WF_OK;
}
