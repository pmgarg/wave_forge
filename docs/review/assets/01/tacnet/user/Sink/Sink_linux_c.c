/* Component Sink, implementation linux_c (linux, memory profile INIT_ONLY): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Sink.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "Sink.h"
#include "../common/tacnet_pattern.h"

static void sink_error(Sink *self)
{
    /* two contexts may get here; a lost increment still leaves errors != 0 */
    Sink_set_errors(self, Sink_get_errors(self) + 1u);
}

static void sink_check_done(Sink *self)
{
    if (Sink_get_frames_ok(self) >= Sink_get_expect(self) && Sink_get_big_ok(self) >= Sink_get_expect_big(self)
        && Sink_get_scalars_ok(self) >= 1u && Sink_get_tiny_seen(self) >= 1u) {
        Sink_set_passed(self, Sink_get_errors(self) == 0u);
        Sink_request_stop(self);
    }
}

/* Called once, before any other hook. Set up the state here. With profile INIT_ONLY this is
 * the last place where an allocation is tolerated. */
wf_status Sink_on_initialize(Sink *self)
{
    Sink_state *state = Sink_state_of(self);

    memset(state, 0, sizeof *state);
    state->next_seq[0] = 0u;
    state->next_seq[1] = 1u;
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Sink_on_start(Sink *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Sink_on_stop(Sink *self)
{
    /* make the process report "failed" when the self-check did not pass */
    if (Sink_get_errors(self) != 0u) {
        return WF_INVALID;
    }
    /* The generated lifecycle test stops an instance that never saw traffic and expects WF_OK. */
    return (Sink_get_frames_ok(self) == 0u || Sink_get_passed(self)) ? WF_OK : WF_INVALID;
}

/* Called once at the end of the life of the instance. */
wf_status Sink_on_release(Sink *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Sink_on_configure(Sink *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case SINK_PROP_EXPECT:   /* Sink_get_expect(self) */
        return WF_OK;
    case SINK_PROP_EXPECT_BIG:   /* Sink_get_expect_big(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Frame arrived on provides port `rx`. Runs in context `rxc`. */
void Sink_on_rx(Sink *self, const Frame *msg)
{
    Sink_state *st = Sink_state_of(self);
    const uint32_t lane = msg->seq % 2u;

    if (msg->src != lane + 1u || msg->seq != st->next_seq[lane] || !tacnet_check_frame(msg)) {
        sink_error(self);
    } else {
        st->frames_ok++;
        Sink_set_frames_ok(self, st->frames_ok);
    }
    st->next_seq[lane] = msg->seq + 2u;
    if (!st->ctl_sent && st->frames_ok >= 10u) {
        Ctl ctl;

        ctl.cmd = 1u;
        ctl.arg = TACNET_CTL_ARG;
        if (Sink_ctl_a_send(self, &ctl) != WF_OK || Sink_ctl_b_send(self, &ctl) != WF_OK) {
            sink_error(self);
        }
        st->ctl_sent = true;
    }
    sink_check_done(self);
}

/* One Big arrived on provides port `big_in`. Runs in context `aux`. */
void Sink_on_big_in(Sink *self, const Big *msg)
{
    Sink_state *st = Sink_state_of(self);

    if (msg->seq != st->big_next || !tacnet_check_big(msg)) {
        sink_error(self);
    } else {
        st->big_ok++;
        Sink_set_big_ok(self, st->big_ok);
    }
    st->big_next = msg->seq + 1u;
    sink_check_done(self);
}

/* One AllScalars arrived on provides port `scalars_in`. Runs in context `aux`. */
void Sink_on_scalars_in(Sink *self, const AllScalars *msg)
{
    Sink_state *st = Sink_state_of(self);

    /* lossy link (drop_new): sequence numbers may skip but never go back */
    if (!tacnet_check_scalars(msg) || (st->scalars_ok > 0u && msg->a_u32 <= st->scalars_last)) {
        sink_error(self);
    } else {
        st->scalars_ok++;
        Sink_set_scalars_ok(self, st->scalars_ok);
    }
    st->scalars_last = msg->a_u32;
    sink_check_done(self);
}

/* One Tiny arrived on provides port `tiny_in`. Runs in context `aux`. */
void Sink_on_tiny_in(Sink *self, const Tiny *msg)
{
    Sink_state *st = Sink_state_of(self);

    /* lossy links (keep_latest, drop_oldest): values never go back (modulo 256) */
    if (st->tiny_seen > 0u && (uint8_t)(msg->v - st->tiny_last) > 128u) {
        sink_error(self);
    }
    st->tiny_last = msg->v;
    st->tiny_seen++;
    Sink_set_tiny_seen(self, st->tiny_seen);
    sink_check_done(self);
}

/* What you can call from the hooks above:
 *
 *   Send a Ctl on uses port `ctl_a` without copying:
 *       Ctl *out;
 *       if (Sink_ctl_a_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Sink_ctl_a_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Ctl on uses port `ctl_b` without copying:
 *       Ctl *out;
 *       if (Sink_ctl_b_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Sink_ctl_b_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `expect`:   uint32_t v = Sink_get_expect(self);
 *
 *   Read property `expect_big`:   uint32_t v = Sink_get_expect_big(self);
 *
 *   Publish status property `frames_ok`:   Sink_set_frames_ok(self, value);
 *
 *   Publish status property `big_ok`:   Sink_set_big_ok(self, value);
 *
 *   Publish status property `scalars_ok`:   Sink_set_scalars_ok(self, value);
 *
 *   Publish status property `tiny_seen`:   Sink_set_tiny_seen(self, value);
 *
 *   Publish status property `errors`:   Sink_set_errors(self, value);
 *
 *   Publish status property `passed`:   Sink_set_passed(self, value);
 *
 *   Stop the whole assembly:   Sink_request_stop(self);
 */
