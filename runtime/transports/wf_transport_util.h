/* Helpers shared by the host transports. */
#ifndef WF_TRANSPORT_UTIL_H
#define WF_TRANSPORT_UTIL_H

#include <stddef.h>

#include "wf/wf.h"

/* Builds "<prefix><endpoint>.<WF_RUN_ID>". Bytes outside [A-Za-z0-9._-] are written as
 * %XX (two upper-case hex digits), which is reversible: with one run id, two different
 * endpoints never give the same name ("a/b" -> "a%2Fb", "a_b" -> "a_b"). WF_RUN_ID
 * defaults to "0". When the result would not fit in `cap`, the name is
 * "<prefix><head of the endpoint>~<16 hex digits>[.<WF_RUN_ID>]": the digits are a 64-bit
 * FNV-1a hash of the exact endpoint and run id, and '~' occurs in no full-length name, so
 * a shortened name never equals a full one; two shortened names differ unless the 64-bit
 * hashes collide. The run id is kept at the end when it takes at most half of the room.
 * Returns WF_INVALID for an empty endpoint, WF_TOO_SMALL when cap < strlen(prefix) + 24. */
wf_status wf_transport_name_(char *out, size_t cap, const char *prefix, const char *endpoint);

#endif /* WF_TRANSPORT_UTIL_H */
