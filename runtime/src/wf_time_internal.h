/* WINNF-TIME2: the time table, private to wf_time.c, wf_time_sync.c and the shared-memory
 * transport of the table (transports/wf_time_shm.c). Every field is an atomic, so the table
 * is free of data races in one process and lock-free across processes (address-free atomics
 * of 32 and 64 bits). */
#ifndef WF_TIME_INTERNAL_H
#define WF_TIME_INTERNAL_H

#include <stdatomic.h>
#include <stdint.h>

#include "wf/wf.h"

typedef struct {
    _Atomic uint32_t seq;
    _Atomic uint32_t known;
    _Atomic int64_t ref_ns;             /* TAI for the system-time map */
    _Atomic int64_t stamp_ns;           /* terminal time of the reference */
    _Atomic uint32_t ref_unc;
    _Atomic int32_t rate_ppb;
    _Atomic uint32_t source;
    uint32_t reserved_;
} wf_time_map_;

typedef struct {
    wf_time_map_ maps[WF_TB_COUNT];
    _Atomic int32_t tai_utc_delta;      /* offset - 37 s */
    uint32_t reserved_[15];
} wf_time_table_;

/* Make `t` the table every wf_time call uses. copy_local: first copy the process-local
 * table into `t` (the owner of a shared table); t == NULL: back to the local table, which
 * receives a copy of the table in use. Called before the components run or after they stop. */
void wf_time_table_use_(wf_time_table_ *t, bool copy_local);

/* wf_time_provide with an explicit rate (ppb, clamped to +-1000000). */
wf_status wf_time_provide_rate_(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id, int32_t rate_ppb);

/* ---- the reference time of a queued message (wf_block_hdr.tag) ---------------------------
 * Bits 0..53: microseconds of the sender's clock, as before (the deadline check and the
 * handler's now_us read only these). Bits 54..63: 0 when only microseconds are known, else
 * the sub-microsecond rest + 1 (1..1000). 2^54 us is 570 years of uptime; a larger value is
 * kept as plain microseconds. */
#define WF_TAG_US_BITS 54u
#define WF_TAG_US_MASK ((UINT64_C(1) << WF_TAG_US_BITS) - 1u)

static inline uint64_t wf_tag_from_ns_(uint64_t ns)
{
    uint64_t us = ns / 1000u;
    return (us > WF_TAG_US_MASK) ? us : (us | ((ns % 1000u + 1u) << WF_TAG_US_BITS));
}

static inline uint64_t wf_tag_us_(uint64_t tag) { return tag & WF_TAG_US_MASK; }

/* true when the tag carries nanoseconds; *ns is the time either way. */
static inline bool wf_tag_ns_(uint64_t tag, uint64_t *ns)
{
    uint64_t rest = tag >> WF_TAG_US_BITS;
    *ns = wf_tag_us_(tag) * 1000u + ((rest != 0u) ? rest - 1u : 0u);
    return rest != 0u;
}

/* The tag of the message whose handler runs in this thread's context (wf_mq.c sets it around
 * the call; 0 = none). wf_context.c keeps it in the context, so it is per context on every OS. */
void wf_context_set_msg_tag_(uint64_t tag);
uint64_t wf_context_msg_tag_(void);

#endif /* WF_TIME_INTERNAL_H */
