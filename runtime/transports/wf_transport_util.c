#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "wf_transport_util.h"

static char clean(char c)
{
    if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' || c == '_' ||
        c == '-') {
        return c;
    }
    return '_';
}

static uint32_t fnv1a(uint32_t h, const char *s)
{
    for (; *s != '\0'; s++) {
        h = (h ^ (uint8_t)*s) * 16777619u;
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
    size_t plen = strlen(prefix), elen = strlen(endpoint), rlen = strlen(run);
    if (cap < plen + 24u) {
        return WF_TOO_SMALL;
    }
    size_t pos = 0u;
    memcpy(out, prefix, plen);
    pos = plen;
    if (plen + elen + 1u + rlen + 1u <= cap) {
        for (size_t i = 0; i < elen; i++) {
            out[pos++] = clean(endpoint[i]);
        }
        out[pos++] = '.';
        for (size_t i = 0; i < rlen; i++) {
            out[pos++] = clean(run[i]);
        }
    } else {
        /* too long: keep a readable head and make it unique with a hash of everything */
        uint32_t h = fnv1a(fnv1a(fnv1a(2166136261u, endpoint), "."), run);
        size_t room = cap - plen - 10u; /* '.' + 8 hex digits + NUL */
        for (size_t i = 0; i < elen && i < room; i++) {
            out[pos++] = clean(endpoint[i]);
        }
        out[pos++] = '.';
        static const char hex[] = "0123456789abcdef";
        for (int shift = 28; shift >= 0; shift -= 4) {
            out[pos++] = hex[(h >> shift) & 0xFu];
        }
    }
    out[pos] = '\0';
    return WF_OK;
}
