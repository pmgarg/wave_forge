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

#endif /* WF_TIME_INTERNAL_H */
