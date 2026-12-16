/* WINNF-TIME: the time service (WInnForum TS-3004-aligned), see runtime/README.md, "Time service".
 *
 * Terminal time is the OS-abstraction clock in ns (wf_osal_now_ns). Every other timebase except
 * MONOTONIC is a linear map from terminal time, kept in a static table:
 *
 *     value = ref_ns + d + d * rate_ppb / 1e9,   d = terminal - stamp_ns
 *
 * TAI and UTC share one map (stored as TAI); UTC = TAI - tai_utc_offset seconds.
 *
 * Concurrency: each map is a seqlock. Readers never block and never write; writers of one map
 * are serialised by the sequence number itself (an odd value marks a write in progress; another
 * writer sleeps 1 us and retries, so a lower-priority writer on an RTOS can finish). All fields
 * are atomics accessed relaxed inside the sequence, so the code is free of data races in the
 * C11 sense (and under ThreadSanitizer). No allocation anywhere. */
#include "wf_internal.h"

#define NS_PER_S 1000000000LL
#define RATE_PPB_LIMIT 1000000          /* +-1000 ppm */
#define TAI_UTC_DEFAULT_S 37            /* TAI - UTC since 2017-01-01 */

/* WINNF-TIME2: the map and the table live in wf_time_internal.h so that the table can also be
 * placed in memory shared between processes (wf_time_shared_open). */
#include "wf_time_internal.h"
typedef wf_time_map_ tb_map;

typedef struct {
    bool known;
    int64_t ref_ns, stamp_ns;
    uint32_t ref_unc;
    int32_t rate_ppb;
    uint16_t source;
} tb_snap;

static wf_time_table_ g_local;          /* static storage: zero = unknown */
static _Atomic(wf_time_table_ *) g_table; /* NULL: g_local; else a shared table */
static _Atomic uint32_t g_rate_unc_plus1;  /* 0: not stated */
#define g_tai_utc_delta (table()->tai_utc_delta)   /* offset - TAI_UTC_DEFAULT_S */
/* A seqlock entry that stays odd (being written) for this long belongs to a writer that died
 * (only possible for a shared table): readers report it unknown, a writer takes it over. */
#define SEQ_DEAD_NS 1000000000u

static wf_time_table_ *table(void)
{
    wf_time_table_ *t = atomic_load_explicit(&g_table, memory_order_acquire);
    return (t != NULL) ? t : &g_local;
}

typedef struct {
    _Atomic uint32_t state;             /* 0 free, 1 being claimed, 2 active */
    _Atomic(wf_time_ref_fn) fn;
    _Atomic(void *) arg;
} time_sub;
static time_sub g_subs[WF_TIME_SUBSCRIBERS_MAX];

/* ---- helpers ------------------------------------------------------------------ */

static bool tb_valid(wf_timebase tb)
{
    return tb < WF_TB_COUNT && (tb <= WF_TB_UTC || tb >= WF_TB_SPECIFIC0);
}

static bool tb_direct(wf_timebase tb) { return tb == WF_TB_MONOTONIC || tb == WF_TB_TERMINAL; }

static tb_map *map_of(wf_timebase tb) { return &table()->maps[tb == WF_TB_UTC ? WF_TB_TAI : tb]; }

static int64_t utc_shift_ns(void)
{
    return ((int64_t)TAI_UTC_DEFAULT_S + (int64_t)atomic_load_explicit(&g_tai_utc_delta, memory_order_relaxed)) *
           NS_PER_S;
}

static void snap_read(const tb_map *m, tb_snap *s)
{
    tb_map *mm = (tb_map *)(uintptr_t)m;
    uint32_t spins = 0u;
    uint64_t odd_since = 0u;
    for (;;) {
        uint32_t s1 = atomic_load_explicit(&mm->seq, memory_order_acquire);
        if ((s1 & 1u) != 0u) {
            /* a write is in progress (a few instructions). On a single-core RTOS the writer may
             * be preempted by this reader: yield after a short spin so it can finish. */
            if (++spins >= 64u) {
                spins = 0u;
                uint64_t now = wf_osal_now_ns();
                if (odd_since == 0u) {
                    odd_since = now;
                } else if (now - odd_since > SEQ_DEAD_NS) {
                    memset(s, 0, sizeof *s);   /* WINNF-TIME2: a dead writer; unknown */
                    return;
                }
                wf_osal_sleep_us(1u);
            }
            continue;
        }
        s->known = atomic_load_explicit(&mm->known, memory_order_relaxed) != 0u;
        s->ref_ns = atomic_load_explicit(&mm->ref_ns, memory_order_relaxed);
        s->stamp_ns = atomic_load_explicit(&mm->stamp_ns, memory_order_relaxed);
        s->ref_unc = atomic_load_explicit(&mm->ref_unc, memory_order_relaxed);
        s->rate_ppb = atomic_load_explicit(&mm->rate_ppb, memory_order_relaxed);
        s->source = (uint16_t)atomic_load_explicit(&mm->source, memory_order_relaxed);
        atomic_thread_fence(memory_order_acquire);
        if (atomic_load_explicit(&mm->seq, memory_order_relaxed) == s1) {
            return;
        }
    }
}

static void write_begin(tb_map *m)
{
    uint64_t odd_since = 0u;
    uint32_t odd_value = 0u;
    for (;;) {
        uint32_t s = atomic_load_explicit(&m->seq, memory_order_relaxed);
        if ((s & 1u) == 0u &&
            atomic_compare_exchange_weak_explicit(&m->seq, &s, s + 1u, memory_order_relaxed, memory_order_relaxed)) {
            atomic_thread_fence(memory_order_release);
            return;
        }
        if ((s & 1u) != 0u) {
            /* WINNF-TIME2: the same odd value for SEQ_DEAD_NS: its writer died; take it over
             * (s + 2 is odd again, so readers keep waiting until write_end) */
            uint64_t now = wf_osal_now_ns();
            if (odd_since == 0u || s != odd_value) {
                odd_since = now;
                odd_value = s;
            } else if (now - odd_since > SEQ_DEAD_NS &&
                       atomic_compare_exchange_strong_explicit(&m->seq, &s, s + 2u, memory_order_relaxed,
                                                               memory_order_relaxed)) {
                atomic_thread_fence(memory_order_release);
                return;
            }
        }
        wf_osal_sleep_us(1u);
    }
}

static void write_end(tb_map *m)
{
    uint32_t s = atomic_load_explicit(&m->seq, memory_order_relaxed);
    atomic_store_explicit(&m->seq, s + 1u, memory_order_release);
}

/* d * rate / 1e9 without overflow for |rate| <= RATE_PPB_LIMIT. */
static int64_t scale_ppb(int64_t d, int32_t rate)
{
    int64_t q = d / NS_PER_S, r = d % NS_PER_S;
    return q * (int64_t)rate + (r * (int64_t)rate) / NS_PER_S;
}

static int64_t map_forward(const tb_snap *s, int64_t terminal)
{
    int64_t d = terminal - s->stamp_ns;
    return s->ref_ns + d + scale_ppb(d, s->rate_ppb);
}

static int64_t map_inverse(const tb_snap *s, int64_t value)
{
    int64_t e = value - s->ref_ns;
    int64_t den = NS_PER_S + (int64_t)s->rate_ppb; /* > 0 */
    int64_t q = e / den, r = e % den;
    int64_t corr = q * (int64_t)s->rate_ppb + (r * (int64_t)s->rate_ppb) / den;
    return s->stamp_ns + e - corr;
}

static uint64_t sat_add(uint64_t a, uint64_t b) { return (a > UINT64_MAX - b) ? UINT64_MAX : a + b; }

static uint32_t unc_encode(uint64_t u) { return (u > WF_TIME_UNCERTAINTY_MAX_NS) ? WF_TIME_UNCERTAINTY_BEYOND : (uint32_t)u; }

static uint64_t unc_decode(uint32_t u) { return (u > WF_TIME_UNCERTAINTY_MAX_NS) ? UINT64_MAX : u; }

/* Uncertainty of a map at terminal instant t; sets WF_TIME_F_RATE_UNKNOWN in *flags when the
 * rate growth cannot be stated. */
static uint64_t map_unc(const tb_snap *s, int64_t t, uint16_t *flags)
{
    uint64_t u = sat_add(unc_decode(s->ref_unc), wf_osal_time_resolution_ns());
    uint32_t rate_plus1 = atomic_load_explicit(&g_rate_unc_plus1, memory_order_relaxed);
    if (rate_plus1 == 0u) {
        *flags = (uint16_t)(*flags | WF_TIME_F_RATE_UNKNOWN);
        return u;
    }
    uint64_t elapsed = (t >= s->stamp_ns) ? (uint64_t)(t - s->stamp_ns) : (uint64_t)(s->stamp_ns - t);
    uint64_t ppb = rate_plus1 - 1u;
    uint64_t q = elapsed / 1000000000u, r = elapsed % 1000000000u;
    uint64_t growth = (q > UINT64_MAX / (ppb + 1u)) ? UINT64_MAX : q * ppb + (r * ppb + 999999999u) / 1000000000u;
    return sat_add(u, growth);
}

static void set_unknown(wf_time *out, wf_timebase tb)
{
    out->ns = 0;
    out->uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN;
    out->tb = tb;
    out->flags = 0u;
}

/* ---- public API ----------------------------------------------------------------- */

const char *wf_time_timebase_str(wf_timebase tb)
{
    if (!tb_valid(tb)) {
        return "invalid";
    }
    switch (tb) {
    case WF_TB_MONOTONIC: return "monotonic";
    case WF_TB_TERMINAL: return "terminal";
    case WF_TB_TAI: return "tai";
    case WF_TB_UTC: return "utc";
    default: return (tb < WF_TB_XCVR0) ? "specific" : "xcvr";
    }
}

uint32_t wf_time_resolution_ns(void) { return wf_osal_time_resolution_ns(); }

wf_status wf_time_now(wf_timebase tb, wf_time *out)
{
    if (out == NULL || !tb_valid(tb)) {
        return WF_INVALID;
    }
    int64_t t = (int64_t)wf_osal_now_ns();
    if (tb_direct(tb)) {
        out->ns = t;
        out->uncertainty_ns = unc_encode(wf_osal_time_resolution_ns());
        out->tb = tb;
        out->flags = WF_TIME_F_MONOTONIC;
        return WF_OK;
    }
    tb_snap s;
    snap_read(map_of(tb), &s);
    if (!s.known) {
        set_unknown(out, tb);
        return WF_UNAVAILABLE;
    }
    uint16_t flags = 0u;
    int64_t v = map_forward(&s, t);
    out->ns = (tb == WF_TB_UTC) ? v - utc_shift_ns() : v;
    out->uncertainty_ns = unc_encode(map_unc(&s, t, &flags));
    out->tb = tb;
    out->flags = flags;
    return WF_OK;
}

wf_status wf_time_convert(const wf_time *in, wf_timebase to, wf_time *out)
{
    if (in == NULL || out == NULL || !tb_valid(in->tb) || !tb_valid(to)) {
        return WF_INVALID;
    }
    const wf_timebase from = in->tb;
    const int64_t in_ns = in->ns;
    const uint32_t in_unc = in->uncertainty_ns;
    if (in_unc == WF_TIME_UNCERTAINTY_UNKNOWN || in_unc == WF_TIME_UNCERTAINTY_UNDEFINED) {
        set_unknown(out, to);
        return WF_UNAVAILABLE;
    }
    uint16_t flags = 0u;
    uint64_t unc = unc_decode(in_unc);
    if (!tb_direct(from) && !tb_direct(to) && map_of(from) == map_of(to)) {
        /* TAI <-> UTC, or a timebase to itself: an exact shift, no map uncertainty added */
        tb_snap s;
        snap_read(map_of(from), &s);
        if (!s.known) {
            set_unknown(out, to);
            return WF_UNAVAILABLE;
        }
        int64_t tai = (from == WF_TB_UTC) ? in_ns + utc_shift_ns() : in_ns;
        out->ns = (to == WF_TB_UTC) ? tai - utc_shift_ns() : tai;
        out->uncertainty_ns = in_unc;
        out->tb = to;
        out->flags = in->flags & (uint16_t)WF_TIME_F_RATE_UNKNOWN;
        return WF_OK;
    }
    int64_t terminal;
    if (tb_direct(from)) {
        terminal = in_ns;
    } else {
        tb_snap s;
        snap_read(map_of(from), &s);
        if (!s.known) {
            set_unknown(out, to);
            return WF_UNAVAILABLE;
        }
        terminal = map_inverse(&s, (from == WF_TB_UTC) ? in_ns + utc_shift_ns() : in_ns);
        unc = sat_add(unc, map_unc(&s, terminal, &flags));
    }
    int64_t result;
    if (tb_direct(to)) {
        result = terminal;
        flags = (uint16_t)(flags | WF_TIME_F_MONOTONIC);
    } else {
        tb_snap s;
        snap_read(map_of(to), &s);
        if (!s.known) {
            set_unknown(out, to);
            return WF_UNAVAILABLE;
        }
        int64_t v = map_forward(&s, terminal);
        result = (to == WF_TB_UTC) ? v - utc_shift_ns() : v;
        unc = sat_add(unc, map_unc(&s, terminal, &flags));
    }
    out->ns = result;
    out->uncertainty_ns = unc_encode(unc);
    out->tb = to;
    out->flags = flags;
    return WF_OK;
}

static wf_status provide_impl(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id, bool have_rate,
                              int32_t given_rate);

wf_status wf_time_provide(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id)
{
    return provide_impl(tb, ref, source_id, false, 0);
}

/* WINNF-TIME2: a reference with a rate measured elsewhere (wf_time_sync_apply). */
wf_status wf_time_provide_rate_(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id, int32_t rate_ppb)
{
    if (rate_ppb > RATE_PPB_LIMIT) {
        rate_ppb = RATE_PPB_LIMIT;
    } else if (rate_ppb < -RATE_PPB_LIMIT) {
        rate_ppb = -RATE_PPB_LIMIT;
    }
    return provide_impl(tb, ref, source_id, true, rate_ppb);
}

/* WINNF-TIME2: switch between the process-local and a shared table. */
void wf_time_table_use_(wf_time_table_ *t, bool copy_local)
{
    wf_time_table_ *from = table();
    wf_time_table_ *to = (t != NULL) ? t : &g_local;
    if (from == to) {
        return;
    }
    if (t == NULL || copy_local) {
        for (uint32_t i = 0; i < WF_TB_COUNT; i++) {
            tb_snap s;
            snap_read(&from->maps[i], &s);
            tb_map *m = &to->maps[i];
            write_begin(m);
            atomic_store_explicit(&m->ref_ns, s.ref_ns, memory_order_relaxed);
            atomic_store_explicit(&m->stamp_ns, s.stamp_ns, memory_order_relaxed);
            atomic_store_explicit(&m->ref_unc, s.ref_unc, memory_order_relaxed);
            atomic_store_explicit(&m->rate_ppb, s.rate_ppb, memory_order_relaxed);
            atomic_store_explicit(&m->source, s.source, memory_order_relaxed);
            atomic_store_explicit(&m->known, s.known ? 1u : 0u, memory_order_relaxed);
            write_end(m);
        }
        atomic_store_explicit(&to->tai_utc_delta, atomic_load_explicit(&from->tai_utc_delta, memory_order_relaxed),
                              memory_order_relaxed);
    }
    atomic_store_explicit(&g_table, t, memory_order_release);
}

static wf_status provide_impl(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id, bool have_rate,
                              int32_t given_rate)
{
    if (ref == NULL || !tb_valid(tb) || tb_direct(tb) || ref->value.uncertainty_ns == WF_TIME_UNCERTAINTY_UNKNOWN ||
        ref->value.uncertainty_ns == WF_TIME_UNCERTAINTY_UNDEFINED) {
        return WF_INVALID;
    }
    int64_t value = (tb == WF_TB_UTC) ? ref->value.ns + utc_shift_ns() : ref->value.ns;
    tb_map *m = map_of(tb);
    write_begin(m);
    int32_t rate = have_rate ? given_rate : atomic_load_explicit(&m->rate_ppb, memory_order_relaxed);
    if (!have_rate && (ref->value.flags & WF_TIME_F_RATE_ESTIMATE) != 0u &&
        atomic_load_explicit(&m->known, memory_order_relaxed) != 0u) {
        int64_t dt = ref->stamp_terminal_ns - atomic_load_explicit(&m->stamp_ns, memory_order_relaxed);
        int64_t dv = value - atomic_load_explicit(&m->ref_ns, memory_order_relaxed);
        if (dt > 0) {
            double est = ((double)(dv - dt) / (double)dt) * 1e9;
            if (est > (double)RATE_PPB_LIMIT) {
                est = (double)RATE_PPB_LIMIT;
            } else if (est < -(double)RATE_PPB_LIMIT) {
                est = -(double)RATE_PPB_LIMIT;
            }
            rate = (int32_t)(est >= 0.0 ? est + 0.5 : est - 0.5);
        }
    }
    atomic_store_explicit(&m->ref_ns, value, memory_order_relaxed);
    atomic_store_explicit(&m->stamp_ns, ref->stamp_terminal_ns, memory_order_relaxed);
    atomic_store_explicit(&m->ref_unc, ref->value.uncertainty_ns, memory_order_relaxed);
    atomic_store_explicit(&m->rate_ppb, rate, memory_order_relaxed);
    atomic_store_explicit(&m->source, source_id, memory_order_relaxed);
    atomic_store_explicit(&m->known, 1u, memory_order_relaxed);
    write_end(m);

    wf_time_ref copy = *ref;
    copy.value.tb = tb;
    for (uint32_t i = 0; i < WF_TIME_SUBSCRIBERS_MAX; i++) {
        if (atomic_load_explicit(&g_subs[i].state, memory_order_acquire) == 2u) {
            wf_time_ref_fn fn = atomic_load_explicit(&g_subs[i].fn, memory_order_relaxed);
            void *arg = atomic_load_explicit(&g_subs[i].arg, memory_order_relaxed);
            if (fn != NULL) {
                fn(arg, tb, &copy, source_id);
            }
        }
    }
    return WF_OK;
}

wf_status wf_time_last_reference(wf_timebase tb, wf_time_ref *ref, uint16_t *source_id)
{
    if (ref == NULL || !tb_valid(tb) || tb_direct(tb)) {
        return WF_INVALID;
    }
    tb_snap s;
    snap_read(map_of(tb), &s);
    if (!s.known) {
        set_unknown(&ref->value, tb);
        ref->stamp_terminal_ns = 0;
        return WF_UNAVAILABLE;
    }
    ref->value.ns = (tb == WF_TB_UTC) ? s.ref_ns - utc_shift_ns() : s.ref_ns;
    ref->value.uncertainty_ns = s.ref_unc;
    ref->value.tb = tb;
    ref->value.flags = 0u;
    ref->stamp_terminal_ns = s.stamp_ns;
    if (source_id != NULL) {
        *source_id = s.source;
    }
    return WF_OK;
}

wf_status wf_time_forget(wf_timebase tb)
{
    if (!tb_valid(tb) || tb_direct(tb)) {
        return WF_INVALID;
    }
    tb_map *m = map_of(tb);
    write_begin(m);
    atomic_store_explicit(&m->known, 0u, memory_order_relaxed);
    atomic_store_explicit(&m->rate_ppb, 0, memory_order_relaxed);
    atomic_store_explicit(&m->source, 0u, memory_order_relaxed);
    write_end(m);
    return WF_OK;
}

wf_status wf_time_rate_uncertainty_ppb(wf_timebase tb, uint32_t *ppb)
{
    if (ppb == NULL || !tb_valid(tb)) {
        return WF_INVALID;
    }
    uint32_t v = atomic_load_explicit(&g_rate_unc_plus1, memory_order_relaxed);
    *ppb = (v == 0u) ? WF_TIME_RATE_UNKNOWN : v - 1u;
    return (v == 0u) ? WF_UNAVAILABLE : WF_OK;
}

wf_status wf_time_set_rate_uncertainty_ppb(uint32_t ppb)
{
    atomic_store_explicit(&g_rate_unc_plus1, (ppb == WF_TIME_RATE_UNKNOWN) ? 0u : ppb + 1u, memory_order_relaxed);
    return WF_OK;
}

wf_status wf_time_rate_ppb(wf_timebase tb, int32_t *ppb)
{
    if (ppb == NULL || !tb_valid(tb)) {
        return WF_INVALID;
    }
    if (tb_direct(tb)) {
        *ppb = 0;
        return WF_OK;
    }
    tb_snap s;
    snap_read(map_of(tb), &s);
    *ppb = s.known ? s.rate_ppb : 0;
    return s.known ? WF_OK : WF_UNAVAILABLE;
}

int32_t wf_time_tai_utc_offset(void)
{
    return TAI_UTC_DEFAULT_S + atomic_load_explicit(&g_tai_utc_delta, memory_order_relaxed);
}

wf_status wf_time_set_tai_utc_offset(int32_t seconds)
{
    if (seconds < -3600 || seconds > 3600) {
        return WF_INVALID;
    }
    atomic_store_explicit(&g_tai_utc_delta, seconds - TAI_UTC_DEFAULT_S, memory_order_relaxed);
    return WF_OK;
}

wf_status wf_time_subscribe(wf_time_ref_fn fn, void *arg)
{
    if (fn == NULL) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; i < WF_TIME_SUBSCRIBERS_MAX; i++) {
        uint32_t expected = 0u;
        if (atomic_compare_exchange_strong_explicit(&g_subs[i].state, &expected, 1u, memory_order_acquire,
                                                    memory_order_relaxed)) {
            atomic_store_explicit(&g_subs[i].fn, fn, memory_order_relaxed);
            atomic_store_explicit(&g_subs[i].arg, arg, memory_order_relaxed);
            atomic_store_explicit(&g_subs[i].state, 2u, memory_order_release);
            return WF_OK;
        }
    }
    return WF_EXHAUSTED;
}

wf_status wf_time_unsubscribe(wf_time_ref_fn fn, void *arg)
{
    if (fn == NULL) {
        return WF_INVALID;
    }
    for (uint32_t i = 0; i < WF_TIME_SUBSCRIBERS_MAX; i++) {
        if (atomic_load_explicit(&g_subs[i].state, memory_order_acquire) == 2u &&
            atomic_load_explicit(&g_subs[i].fn, memory_order_relaxed) == fn &&
            atomic_load_explicit(&g_subs[i].arg, memory_order_relaxed) == arg) {
            atomic_store_explicit(&g_subs[i].fn, (wf_time_ref_fn)NULL, memory_order_relaxed);
            atomic_store_explicit(&g_subs[i].state, 0u, memory_order_release);
            return WF_OK;
        }
    }
    return WF_INVALID;
}

/* Converts an absolute time to this domain's clock in us, rounded up (fires at or after it).
 * Used by wf_timer_start_at (wf_context.c). */
wf_status wf_time_to_monotonic_us_(const wf_time *t, uint64_t *us)
{
    wf_time m;
    wf_status st = wf_time_convert(t, WF_TB_MONOTONIC, &m);
    if (st != WF_OK) {
        return st;
    }
    *us = (m.ns <= 0) ? 0u : ((uint64_t)m.ns + 999u) / 1000u;
    return WF_OK;
}
