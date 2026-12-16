/* WaveForge time service, package 2 (WINNF-TIME2): additions to the "WINNF-TIME" section of
 * wf.h, kept in their own header so that wf.h only gains an include-free API.
 *
 *  1. A time table shared by the processes of one deployment on the host (POSIX shared
 *     memory): TAI/UTC, the specific and the transceiver times, with their uncertainty.
 *  2. Offset and rate estimation between two timebases from paired stamps (the software
 *     half of a PS-PL or APU-RPU time synchronisation) and a per-domain drift simulation.
 *  3. Nanosecond stamps in the frame header: a backwards-compatible flag in the `flags` word.
 *
 * Nothing here allocates. Semantics and the trust model: runtime/README.md, "Time service",
 * and docs/review/wp/WINNF-TIME2.md. */
#ifndef WF_TIME_EXT_H
#define WF_TIME_EXT_H

#include <stddef.h>
#include <stdint.h>

#include "wf/wf.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ---- 1. shared time table (host: POSIX shared memory; not on bare-metal targets) ------- */
/* Every mapped timebase (TAI/UTC, WF_TB_SPECIFIC0 + n, WF_TB_XCVR0 + n) and the TAI-UTC
 * offset of this process are moved into a named shared-memory object
 * "/wf.time.<deployment>.<WF_RUN_ID>", read and written through the same seqlocks as the
 * process-local table. A reference provided in any attached process (wf_time_provide) is
 * seen by wf_time_now in every other one. Terminal time stays the clock of each process; the
 * table is meaningful across processes only when they read the same terminal clock (on the
 * host: CLOCK_MONOTONIC, for Linux and FreeRTOS-simulator processes alike). Not shared: the
 * rate uncertainty of the terminal clock (a property of each domain) and the subscribers
 * (wf_time_subscribe calls back only for references provided in the same process).
 *
 * owner: creates the object (an object left by an earlier run under the same name is
 *        removed first) and copies the references it already has into it. One per deployment.
 * peer:  waits up to wait_ms for a complete object of a live owner, then uses it.
 * Trust model: every attached process may write every entry. The object is created with
 * mode 0600, so only processes of the same user can open it; there is no authentication
 * beyond that. Readers check nothing but the seqlock: a process that writes a wrong
 * reference makes every process read a wrong time. A writer that dies inside its few-store
 * write section is detected after about one second: readers then report the entry as
 * unknown and the next writer takes the entry over.
 * WF_INVALID: empty name; WF_STATE: already attached; WF_TIMEOUT: (peer) no usable object
 * within wait_ms; WF_VERSION: an object of another layout; WF_IO: the system refused. */
wf_status wf_time_shared_open(const char *deployment, bool owner, uint32_t wait_ms);
/* Back to the process-local table, which receives a copy of the shared entries. The owner
 * removes the name. The mapping itself is kept until the process exits, so a thread that is
 * still reading cannot fault. */
wf_status wf_time_shared_close(void);
/* true while this process reads and writes the shared table. */
bool wf_time_shared_active(void);

/* ---- 2. synchronisation between two timebases (PS-PL, APU-RPU) ---------------------- */
/* One paired read: terminal time just before and just after reading the other counter, and
 * the value read. On a board the other counter is the PL time counter (hdl/wf_time_counter.sv,
 * read by MMIO) or the counter of another processor; on the host it is a simulated domain
 * (wf_time_sim_sample). */
typedef struct {
    int64_t local_before_ns;
    int64_t remote_ns;
    int64_t local_after_ns;
} wf_time_sync_sample;

typedef struct {
    int64_t stamp_ns;        /* terminal time of the estimate (midpoint of the last sample used) */
    int64_t remote_ns;       /* the other counter at stamp_ns */
    int32_t rate_ppb;        /* rate of the other counter against terminal time, ppb */
    uint32_t uncertainty_ns; /* half the read window at stamp_ns + the largest residual, rounded up */
    uint32_t used;           /* samples used (those with a read window close to the smallest) */
    uint32_t rtt_min_ns;     /* smallest read window seen */
} wf_time_sync_result;

/* Least-squares offset and rate from `n` samples (n >= 1; the rate needs n >= 3 and two
 * samples apart in time, else it is 0). Samples whose read window is more than twice the
 * smallest (+ 100 ns) are left out: they were interrupted. WF_INVALID: NULL, n == 0, or a
 * sample with local_after_ns < local_before_ns. */
wf_status wf_time_sync_estimate(const wf_time_sync_sample *samples, uint32_t n, wf_time_sync_result *out);
/* Gives the estimate to `tb` (a specific or transceiver time, or TAI/UTC when the other
 * counter keeps system time) as a reference with the estimated rate: wf_time_now(tb) then
 * reads the other counter as seen from this domain. */
wf_status wf_time_sync_apply(wf_timebase tb, const wf_time_sync_result *r, uint16_t source_id);

/* Host drift simulation, one entry per simulated domain (< WF_TIME_SIM_DOMAINS): a counter
 * counter(t) = offset_ns + t + (t - t_set) * drift_ppb / 1e9 over terminal time t, read with a
 * simulated read latency (the window between the two local stamps) and a uniform jitter of the
 * instant inside it (deterministic, from `seed`). 1 ppm = 1000 ppb. Nothing sleeps. */
#define WF_TIME_SIM_DOMAINS 4u
typedef struct {
    int64_t offset_ns;
    int32_t drift_ppb;          /* within +-1000000 */
    uint32_t read_latency_ns;   /* simulated read window */
    uint32_t jitter_ns;         /* the read instant moves by up to +-jitter_ns inside it */
    uint32_t seed;
} wf_time_sim_domain;
wf_status wf_time_sim_domain_set(uint32_t domain, const wf_time_sim_domain *cfg);
wf_status wf_time_sim_read(uint32_t domain, int64_t terminal_ns, int64_t *counter_ns);   /* exact, no jitter */
wf_status wf_time_sim_sample(uint32_t domain, wf_time_sync_sample *out);

/* ---- 3. nanosecond stamps in the frame header -------------------------------------- */
/* The 24-byte frame header keeps `u64 send_time_us` at offset 16. A sender that knows the
 * nanoseconds sets WF_FRAME_F_STAMP_NS in `flags` (offset 12) and the sub-microsecond rest
 * (0..999) in the low bits. Receivers that ignore `flags` (every release before this one)
 * keep reading the same microseconds; receivers that know the flag get nanoseconds. Other
 * flag bits are preserved. The runtime's remote connections send this way, and its ingress
 * reads either form. */
#define WF_FRAME_F_STAMP_NS 0x80000000u
#define WF_FRAME_STAMP_SUBUS_MASK 0x000003FFu
/* Writes send_time_us and the flag bits of `terminal_ns` (>= 0) into a frame header. */
void wf_frame_stamp_write(uint8_t *frame, uint64_t terminal_ns);
/* The send stamp of a received frame as terminal time: ns resolution when the flag is set
 * (uncertainty: the clock resolution), else microseconds (uncertainty 1000 ns, or the
 * resolution when coarser).
 * WF_INVALID: len < WF_FRAME_HEADER_BYTES, NULL, or a rest above 999. */
wf_status wf_frame_stamp_read(const uint8_t *frame, size_t len, wf_time *out);
/* The reference time a handler receives (`now_us`, microseconds of this domain's clock) as
 * a wf_time in WF_TB_TERMINAL, uncertainty 1000 ns (or the resolution when coarser). */
wf_status wf_time_from_us(uint64_t us, wf_time *out);
/* Inside a message handler: the time the message being handled was committed by its sender,
 * as WF_TB_TERMINAL time of the sender's clock (on the host every process reads the same
 * clock; on a board only domains that share a terminal timebase can compare it). Uncertainty:
 * the clock resolution when the stamp has nanoseconds (local and direct connections, and
 * remote frames with WF_FRAME_F_STAMP_NS), 1000 ns (or the resolution when coarser) when it
 * has only microseconds (frames of an older sender). WF_UNAVAILABLE outside a message handler (timer handlers, life-cycle
 * hooks, threads that are not a context); WF_INVALID: out == NULL. */
wf_status wf_time_msg_stamp(wf_time *out);

#ifdef __cplusplus
}
#endif

#endif /* WF_TIME_EXT_H */
