/* Component Source, implementation linux_c (linux, memory profile MANAGED): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Source.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include <stdlib.h>

#include "Source.h"
#include "../common/tacnet_pattern.h"

#define SOURCE_BURST 4u
#define SOURCE_BIG_EVERY 40u   /* one Big per 40 frames of `count` */

/* Called once, before any other hook. Set up the state here. */
wf_status Source_on_initialize(Source *self)
{
    Source_state *state = Source_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Source_on_start(Source *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Source_on_stop(Source *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status Source_on_release(Source *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Source_on_configure(Source *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case SOURCE_PROP_COUNT:   /* Source_get_count(self) */
        return WF_OK;
    case SOURCE_PROP_P_U8:   /* Source_get_p_u8(self) */
        return WF_OK;
    case SOURCE_PROP_P_U16:   /* Source_get_p_u16(self) */
        return WF_OK;
    case SOURCE_PROP_P_U64:   /* Source_get_p_u64(self) */
        return WF_OK;
    case SOURCE_PROP_P_I8:   /* Source_get_p_i8(self) */
        return WF_OK;
    case SOURCE_PROP_P_I16:   /* Source_get_p_i16(self) */
        return WF_OK;
    case SOURCE_PROP_P_I32:   /* Source_get_p_i32(self) */
        return WF_OK;
    case SOURCE_PROP_P_I64:   /* Source_get_p_i64(self) */
        return WF_OK;
    case SOURCE_PROP_P_BOOL:   /* Source_get_p_bool(self) */
        return WF_OK;
    case SOURCE_PROP_P_F32:   /* Source_get_p_f32(self) */
        return WF_OK;
    case SOURCE_PROP_P_F64:   /* Source_get_p_f64(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* Timer `tick` fired (every 500 us, context `gen`). now_us is monotonic time. */
void Source_on_timer_tick(Source *self, uint64_t now_us)
{
    Source_state *st = Source_state_of(self);
    const uint32_t count = Source_get_count(self);

    (void)now_us;
    for (uint32_t n = 0; n < SOURCE_BURST && st->next_seq < count; n++) {
        Frame *f = NULL;
        const bool to_a = (st->next_seq % 2u) == 0u;
        wf_status rc = to_a ? Source_out_a_loan(self, &f) : Source_out_b_loan(self, &f);

        if (rc != WF_OK) {
            st->full_seen++;
            Source_set_full_seen(self, st->full_seen);
            return;   /* back-pressure: try again on the next tick */
        }
        tacnet_fill_frame(f, st->next_seq);
        rc = to_a ? Source_out_a_commit(self, f) : Source_out_b_commit(self, f);
        if (rc != WF_OK) {
            st->full_seen++;
            Source_set_full_seen(self, st->full_seen);
            return;
        }
        st->next_seq++;
        Source_set_sent(self, st->next_seq);
    }
    if (st->next_seq >= count) {
        Source_set_done(self, true);
    }
}

/* Timer `slow` fired (every 5000 us, context `aux`). now_us is monotonic time. */
void Source_on_timer_slow(Source *self, uint64_t now_us)
{
    Source_state *st = Source_state_of(self);
    const uint32_t bigs = Source_get_count(self) / SOURCE_BIG_EVERY;
    AllScalars *sc = NULL;
    Tiny tiny;
    void *scratch;

    (void)now_us;
    st->slow_ticks++;
    /* This implementation is MANAGED: an allocation here must not count as a heap violation. */
    scratch = malloc(64);
    free(scratch);

    if (st->big_seq < bigs) {
        Big *b = NULL;

        if (Source_big_out_loan(self, &b) == WF_OK) {
            tacnet_fill_big(b, st->big_seq);
            if (Source_big_out_commit(self, b) == WF_OK) {
                st->big_seq++;
                Source_set_big_sent(self, st->big_seq);
            }
        }
    }
    /* drop_new link: losing some is fine, the sink checks the content of what arrives */
    if (Source_scalars_out_loan(self, &sc) == WF_OK) {
        tacnet_fill_scalars(sc, st->scal_seq);
        if (Source_scalars_out_commit(self, sc) == WF_OK) {
            st->scal_seq++;
        }
    }
    /* keep_latest link */
    tiny.v = st->tiny++;
    (void)Source_tiny_out_send(self, &tiny);
    Source_set_avg(self, (double)st->big_seq / (double)st->slow_ticks);
}

/* What you can call from the hooks above:
 *
 *   Send a Frame on uses port `out_a` without copying:
 *       Frame *out;
 *       if (Source_out_a_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Source_out_a_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Frame on uses port `out_b` without copying:
 *       Frame *out;
 *       if (Source_out_b_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Source_out_b_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Big on uses port `big_out` without copying:
 *       Big *out;
 *       if (Source_big_out_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Source_big_out_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a AllScalars on uses port `scalars_out` without copying:
 *       AllScalars *out;
 *       if (Source_scalars_out_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Source_scalars_out_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Tiny on uses port `tiny_out` without copying:
 *       Tiny *out;
 *       if (Source_tiny_out_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Source_tiny_out_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `count`:   uint32_t v = Source_get_count(self);
 *
 *   Read property `p_u8`:   uint8_t v = Source_get_p_u8(self);
 *
 *   Read property `p_u16`:   uint16_t v = Source_get_p_u16(self);
 *
 *   Read property `p_u64`:   uint64_t v = Source_get_p_u64(self);
 *
 *   Read property `p_i8`:   int8_t v = Source_get_p_i8(self);
 *
 *   Read property `p_i16`:   int16_t v = Source_get_p_i16(self);
 *
 *   Read property `p_i32`:   int32_t v = Source_get_p_i32(self);
 *
 *   Read property `p_i64`:   int64_t v = Source_get_p_i64(self);
 *
 *   Read property `p_bool`:   bool v = Source_get_p_bool(self);
 *
 *   Read property `p_f32`:   float v = Source_get_p_f32(self);
 *
 *   Read property `p_f64`:   double v = Source_get_p_f64(self);
 *
 *   Publish status property `sent`:   Source_set_sent(self, value);
 *
 *   Publish status property `big_sent`:   Source_set_big_sent(self, value);
 *
 *   Publish status property `full_seen`:   Source_set_full_seen(self, value);
 *
 *   Publish status property `avg`:   Source_set_avg(self, value);
 *
 *   Publish status property `done`:   Source_set_done(self, value);
 *
 *   Stop the whole assembly:   Source_request_stop(self);
 */
