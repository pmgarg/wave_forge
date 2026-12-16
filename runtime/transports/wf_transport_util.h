/* Helpers shared by the host transports. */
#ifndef WF_TRANSPORT_UTIL_H
#define WF_TRANSPORT_UTIL_H

#include <stddef.h>

#include "wf/wf.h"

/* Builds "<prefix><endpoint>.<WF_RUN_ID>" using only [A-Za-z0-9._-] (anything else
 * becomes '_'). WF_RUN_ID defaults to "0". When the result would not fit in `cap`
 * the endpoint part is cut and an 8-digit hash of the full name is appended, so
 * distinct endpoints stay distinct. Returns WF_INVALID for an empty endpoint. */
wf_status wf_transport_name_(char *out, size_t cap, const char *prefix, const char *endpoint);

#endif /* WF_TRANSPORT_UTIL_H */
