/* WINNF-TIME2: offset and rate estimation between two timebases from paired stamps, the host
 * drift simulation of other domains' counters, and the nanosecond frame-stamp extension.
 * Portable (no OS calls besides the OSAL clock); no allocation. See wf/wf_time_ext.h. */
#include "wf/wf_time_ext.h"

#include "wf_internal.h"
#include "wf_time_internal.h"

#define NS_PER_S 1000000000LL
#define DRIFT_LIMIT_PPB 1000000

/* ---- estimation ------------------------------------------------------------------ */

wf_status wf_time_sync_estimate(const wf_time_sync_sample *samples, uint32_t n, wf_time_sync_result *out)
{
    if (samples == NULL || out == NULL || n == 0u) {
        return WF_INVALID;
    }
    int64_t rtt_min = INT64_MAX;
    for (uint32_t i = 0; i < n; i++) {
        int64_t rtt = samples[i].local_after_ns - samples[i].local_before_ns;
        if (rtt < 0) {
            return WF_INVALID;
        }
        if (rtt < rtt_min) {
            rtt_min = rtt;
        }
    }
    const int64_t keep = 2 * rtt_min + 100;
    /* Sums relative to the first kept sample, in double: the spans are short (seconds), so
     * the precision is far below one nanosecond. */
    int64_t x0 = 0, y0 = 0;
    bool have0 = false;
    double sx = 0.0, sy = 0.0, sxx = 0.0, sxy = 0.0;
    uint32_t used = 0u;
    int64_t last_mid = 0;
    int64_t last_rtt = 0;   /* read window of the sample at last_mid */
    for (uint32_t i = 0; i < n; i++) {
        const wf_time_sync_sample *s = &samples[i];
        int64_t rtt = s->local_after_ns - s->local_before_ns;
        if (rtt > keep) {
            continue;
        }
        int64_t mid = s->local_before_ns + rtt / 2;
        int64_t off = s->remote_ns - mid;
        if (!have0) {
            x0 = mid;
            y0 = off;
            have0 = true;
        }
        double x = (double)(mid - x0), y = (double)(off - y0);
        sx += x;
        sy += y;
        sxx += x * x;
        sxy += x * y;
        used++;
        if (mid > last_mid || used == 1u) {
            last_mid = mid;
            last_rtt = rtt;
        }
    }
    const double nn = (double)used;
    const double var = sxx - sx * sx / nn;
    double slope = 0.0;
    if (used >= 3u && var > 0.0) {
        slope = (sxy - sx * sy / nn) / var;   /* offset change per ns of terminal time */
    }
    if (slope > (double)DRIFT_LIMIT_PPB / 1e9) {
        slope = (double)DRIFT_LIMIT_PPB / 1e9;
    } else if (slope < -(double)DRIFT_LIMIT_PPB / 1e9) {
        slope = -(double)DRIFT_LIMIT_PPB / 1e9;
    }
    const double mean_x = sx / nn, mean_y = sy / nn;
    /* residuals of the line: the spread of the measurement */
    double worst = 0.0;
    for (uint32_t i = 0; i < n; i++) {
        const wf_time_sync_sample *s = &samples[i];
        int64_t rtt = s->local_after_ns - s->local_before_ns;
        if (rtt > keep) {
            continue;
        }
        int64_t mid = s->local_before_ns + rtt / 2;
        double x = (double)(mid - x0), y = (double)(s->remote_ns - mid - y0);
        double r = y - (mean_y + slope * (x - mean_x));
        if (r < 0.0) {
            r = -r;
        }
        if (r > worst) {
            worst = r;
        }
    }
    const double at = (double)(last_mid - x0);
    const double off_at = mean_y + slope * (at - mean_x);
    /* At the stamp the estimate is off from the sample read there by at most the largest
     * residual, and that read is off from the counter at the midpoint of its window by at most
     * half the window (scaled by the rate, at most 1000 ppm). */
    double unc = (double)last_rtt / 2.0 * (1.0 + (double)DRIFT_LIMIT_PPB / 1e9) + worst + 1.0;
    out->stamp_ns = last_mid;
    out->remote_ns = last_mid + y0 + (int64_t)(off_at >= 0.0 ? off_at + 0.5 : off_at - 0.5);
    out->rate_ppb = (int32_t)(slope * 1e9 >= 0.0 ? slope * 1e9 + 0.5 : slope * 1e9 - 0.5);
    out->uncertainty_ns = (unc >= (double)WF_TIME_UNCERTAINTY_MAX_NS) ? WF_TIME_UNCERTAINTY_BEYOND : (uint32_t)unc;
    out->used = used;
    out->rtt_min_ns = (rtt_min > (int64_t)UINT32_MAX) ? UINT32_MAX : (uint32_t)rtt_min;
    return WF_OK;
}

wf_status wf_time_sync_apply(wf_timebase tb, const wf_time_sync_result *r, uint16_t source_id)
{
    if (r == NULL) {
        return WF_INVALID;
    }
    wf_time_ref ref;
    ref.value.ns = r->remote_ns;
    ref.value.uncertainty_ns = r->uncertainty_ns;
    ref.value.tb = tb;
    ref.value.flags = 0u;
    ref.stamp_terminal_ns = r->stamp_ns;
    return wf_time_provide_rate_(tb, &ref, source_id, r->rate_ppb);
}

/* ---- host drift simulation ----------------------------------------------------------- */

typedef struct {
    _Atomic uint32_t set;
    _Atomic int64_t offset_ns;
    _Atomic int64_t t_set;
    _Atomic int32_t drift_ppb;
    _Atomic uint32_t latency_ns;
    _Atomic uint32_t jitter_ns;
    _Atomic uint32_t rng;
} sim_domain;
static sim_domain g_sim[WF_TIME_SIM_DOMAINS];

static int64_t scale_ppb(int64_t d, int32_t rate)
{
    int64_t q = d / NS_PER_S, r = d % NS_PER_S;
    return q * (int64_t)rate + (r * (int64_t)rate) / NS_PER_S;
}

wf_status wf_time_sim_domain_set(uint32_t domain, const wf_time_sim_domain *cfg)
{
    if (domain >= WF_TIME_SIM_DOMAINS || cfg == NULL || cfg->drift_ppb > DRIFT_LIMIT_PPB ||
        cfg->drift_ppb < -DRIFT_LIMIT_PPB || cfg->jitter_ns > cfg->read_latency_ns / 2u + cfg->read_latency_ns % 2u) {
        return WF_INVALID;
    }
    sim_domain *d = &g_sim[domain];
    atomic_store_explicit(&d->set, 0u, memory_order_relaxed);
    atomic_store_explicit(&d->offset_ns, cfg->offset_ns, memory_order_relaxed);
    atomic_store_explicit(&d->t_set, (int64_t)wf_osal_now_ns(), memory_order_relaxed);
    atomic_store_explicit(&d->drift_ppb, cfg->drift_ppb, memory_order_relaxed);
    atomic_store_explicit(&d->latency_ns, cfg->read_latency_ns, memory_order_relaxed);
    atomic_store_explicit(&d->jitter_ns, cfg->jitter_ns, memory_order_relaxed);
    atomic_store_explicit(&d->rng, cfg->seed != 0u ? cfg->seed : 0x9E3779B9u, memory_order_relaxed);
    atomic_store_explicit(&d->set, 1u, memory_order_release);
    return WF_OK;
}

wf_status wf_time_sim_read(uint32_t domain, int64_t terminal_ns, int64_t *counter_ns)
{
    if (domain >= WF_TIME_SIM_DOMAINS || counter_ns == NULL) {
        return WF_INVALID;
    }
    sim_domain *d = &g_sim[domain];
    if (atomic_load_explicit(&d->set, memory_order_acquire) == 0u) {
        return WF_UNAVAILABLE;
    }
    int64_t t_set = atomic_load_explicit(&d->t_set, memory_order_relaxed);
    *counter_ns = atomic_load_explicit(&d->offset_ns, memory_order_relaxed) + terminal_ns +
                  scale_ppb(terminal_ns - t_set, atomic_load_explicit(&d->drift_ppb, memory_order_relaxed));
    return WF_OK;
}

wf_status wf_time_sim_sample(uint32_t domain, wf_time_sync_sample *out)
{
    if (domain >= WF_TIME_SIM_DOMAINS || out == NULL) {
        return WF_INVALID;
    }
    sim_domain *d = &g_sim[domain];
    if (atomic_load_explicit(&d->set, memory_order_acquire) == 0u) {
        return WF_UNAVAILABLE;
    }
    const int64_t before = (int64_t)wf_osal_now_ns();
    const uint32_t lat = atomic_load_explicit(&d->latency_ns, memory_order_relaxed);
    const uint32_t jit = atomic_load_explicit(&d->jitter_ns, memory_order_relaxed);
    /* xorshift32, one step per sample; the CAS keeps concurrent samplers apart */
    uint32_t x = atomic_load_explicit(&d->rng, memory_order_relaxed), nx;
    do {
        nx = x;
        nx ^= nx << 13;
        nx ^= nx >> 17;
        nx ^= nx << 5;
    } while (!atomic_compare_exchange_weak_explicit(&d->rng, &x, nx, memory_order_relaxed, memory_order_relaxed));
    int64_t shift = (jit == 0u) ? 0 : (int64_t)(nx % (2u * jit + 1u)) - (int64_t)jit;
    int64_t at = before + (int64_t)(lat / 2u) + shift;
    int64_t after = (int64_t)wf_osal_now_ns();
    if (after < before + (int64_t)lat) {
        after = before + (int64_t)lat;   /* the simulated read takes at least its latency */
    }
    if (at > after) {
        at = after;
    }
    out->local_before_ns = before;
    out->local_after_ns = after;
    return wf_time_sim_read(domain, at, &out->remote_ns);
}

/* ---- nanosecond frame stamps -------------------------------------------------------- */

/* A stamp in whole microseconds: truncated, so up to 1 us early, or the clock's resolution
 * when that is coarser (an RTOS tick). */
static uint32_t us_uncertainty(void)
{
    uint32_t res = wf_osal_time_resolution_ns();
    return (res > 1000u) ? res : 1000u;
}

void wf_frame_stamp_write(uint8_t *frame, uint64_t terminal_ns)
{
    uint32_t flags = wf_rd_u32le(frame + 12) & ~(WF_FRAME_F_STAMP_NS | WF_FRAME_STAMP_SUBUS_MASK);
    flags |= WF_FRAME_F_STAMP_NS | (uint32_t)(terminal_ns % 1000u);
    wf_wr_u32le(frame + 12, flags);
    wf_wr_u64le(frame + 16, terminal_ns / 1000u);
}

wf_status wf_frame_stamp_read(const uint8_t *frame, size_t len, wf_time *out)
{
    if (frame == NULL || out == NULL || len < WF_FRAME_HEADER_BYTES) {
        return WF_INVALID;
    }
    uint32_t flags = wf_rd_u32le(frame + 12);
    uint64_t us = wf_rd_u64le(frame + 16);
    uint64_t ns = (us > (uint64_t)INT64_MAX / 1000u) ? (uint64_t)INT64_MAX : us * 1000u;
    uint32_t unc = us_uncertainty();
    if ((flags & WF_FRAME_F_STAMP_NS) != 0u) {
        uint32_t rest = flags & WF_FRAME_STAMP_SUBUS_MASK;
        if (rest > 999u) {
            return WF_INVALID;
        }
        ns += rest;
        unc = wf_osal_time_resolution_ns();
    }
    out->ns = (int64_t)ns;
    out->uncertainty_ns = unc;
    out->tb = WF_TB_TERMINAL;
    out->flags = WF_TIME_F_MONOTONIC;
    return WF_OK;
}

wf_status wf_time_from_us(uint64_t us, wf_time *out)
{
    if (out == NULL || us > (uint64_t)INT64_MAX / 1000u) {
        return WF_INVALID;
    }
    out->ns = (int64_t)(us * 1000u);
    out->uncertainty_ns = us_uncertainty();
    out->tb = WF_TB_TERMINAL;
    out->flags = WF_TIME_F_MONOTONIC;
    return WF_OK;
}

wf_status wf_time_msg_stamp(wf_time *out)
{
    if (out == NULL) {
        return WF_INVALID;
    }
    const uint64_t tag = wf_context_msg_tag_();
    if (tag == 0u) {
        out->ns = 0;
        out->uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN;
        out->tb = WF_TB_TERMINAL;
        out->flags = 0u;
        return WF_UNAVAILABLE;
    }
    uint64_t ns;
    const bool precise = wf_tag_ns_(tag, &ns);
    out->ns = (int64_t)ns;
    out->uncertainty_ns = precise ? wf_osal_time_resolution_ns() : us_uncertainty();
    out->tb = WF_TB_TERMINAL;
    out->flags = WF_TIME_F_MONOTONIC;
    return WF_OK;
}
