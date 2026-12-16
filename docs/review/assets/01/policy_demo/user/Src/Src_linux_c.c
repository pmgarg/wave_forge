/* Component Src, implementation linux_c (linux, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model PolicyDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Src.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "Src.h"

/* Called once, before any other hook. Set up the state here. */
wf_status Src_on_initialize(Src *self)
{
    Src_state *state = Src_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Src_on_start(Src *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Src_on_stop(Src *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status Src_on_release(Src *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Src_on_configure(Src *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case SRC_PROP_BURST:   /* Src_get_burst(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* Timer `tick` fired (every 1000 us, context `main_ctx`). now_us is monotonic time. */
void Src_on_timer_tick(Src *self, uint64_t now_us)
{
    Src_state *st = Src_state_of(self);
    const uint32_t burst = Src_get_burst(self);

    (void)now_us;
    st->ticks++;
    if (st->ticks == 1u) {
        /* one burst of `burst` numbered messages on every port, far more than queue_depth 4 */
        for (uint32_t i = 0; i < burst; i++) {
            Msg m;
            wf_status rc;

            m.seq = i + 1u;
            m.data_len = 0;
            rc = Src_o_return_full_send(self, &m);
            st->rc[0][rc == WF_OK ? 0 : rc == WF_FULL ? 1 : rc == WF_DROPPED ? 2 : 3]++;
            rc = Src_o_drop_new_send(self, &m);
            st->rc[1][rc == WF_OK ? 0 : rc == WF_FULL ? 1 : rc == WF_DROPPED ? 2 : 3]++;
            rc = Src_o_drop_oldest_send(self, &m);
            st->rc[2][rc == WF_OK ? 0 : rc == WF_FULL ? 1 : rc == WF_DROPPED ? 2 : 3]++;
            rc = Src_o_keep_latest_send(self, &m);
            st->rc[3][rc == WF_OK ? 0 : rc == WF_FULL ? 1 : rc == WF_DROPPED ? 2 : 3]++;
        }
        Src_set_rc_return_full_ok(self, st->rc[0][0]);
        Src_set_rc_return_full_full(self, st->rc[0][1]);
        Src_set_rc_return_full_dropped(self, st->rc[0][2]);
        Src_set_rc_return_full_other(self, st->rc[0][3]);
        Src_set_rc_drop_new_ok(self, st->rc[1][0]);
        Src_set_rc_drop_new_full(self, st->rc[1][1]);
        Src_set_rc_drop_new_dropped(self, st->rc[1][2]);
        Src_set_rc_drop_new_other(self, st->rc[1][3]);
        Src_set_rc_drop_oldest_ok(self, st->rc[2][0]);
        Src_set_rc_drop_oldest_full(self, st->rc[2][1]);
        Src_set_rc_drop_oldest_dropped(self, st->rc[2][2]);
        Src_set_rc_drop_oldest_other(self, st->rc[2][3]);
        Src_set_rc_keep_latest_ok(self, st->rc[3][0]);
        Src_set_rc_keep_latest_full(self, st->rc[3][1]);
        Src_set_rc_keep_latest_dropped(self, st->rc[3][2]);
        Src_set_rc_keep_latest_other(self, st->rc[3][3]);
    }
    if (st->ticks == 400u) {
        Src_request_stop(self);
    }
}

/* What you can call from the hooks above:
 *
 *   Send a Msg on uses port `o_return_full` without copying:
 *       Msg *out;
 *       if (Src_o_return_full_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Src_o_return_full_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Msg on uses port `o_drop_new` without copying:
 *       Msg *out;
 *       if (Src_o_drop_new_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Src_o_drop_new_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Msg on uses port `o_drop_oldest` without copying:
 *       Msg *out;
 *       if (Src_o_drop_oldest_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Src_o_drop_oldest_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Msg on uses port `o_keep_latest` without copying:
 *       Msg *out;
 *       if (Src_o_keep_latest_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Src_o_keep_latest_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `burst`:   uint32_t v = Src_get_burst(self);
 *
 *   Publish status property `rc_return_full_ok`:   Src_set_rc_return_full_ok(self, value);
 *
 *   Publish status property `rc_return_full_full`:   Src_set_rc_return_full_full(self, value);
 *
 *   Publish status property `rc_return_full_dropped`:   Src_set_rc_return_full_dropped(self, value);
 *
 *   Publish status property `rc_return_full_other`:   Src_set_rc_return_full_other(self, value);
 *
 *   Publish status property `rc_drop_new_ok`:   Src_set_rc_drop_new_ok(self, value);
 *
 *   Publish status property `rc_drop_new_full`:   Src_set_rc_drop_new_full(self, value);
 *
 *   Publish status property `rc_drop_new_dropped`:   Src_set_rc_drop_new_dropped(self, value);
 *
 *   Publish status property `rc_drop_new_other`:   Src_set_rc_drop_new_other(self, value);
 *
 *   Publish status property `rc_drop_oldest_ok`:   Src_set_rc_drop_oldest_ok(self, value);
 *
 *   Publish status property `rc_drop_oldest_full`:   Src_set_rc_drop_oldest_full(self, value);
 *
 *   Publish status property `rc_drop_oldest_dropped`:   Src_set_rc_drop_oldest_dropped(self, value);
 *
 *   Publish status property `rc_drop_oldest_other`:   Src_set_rc_drop_oldest_other(self, value);
 *
 *   Publish status property `rc_keep_latest_ok`:   Src_set_rc_keep_latest_ok(self, value);
 *
 *   Publish status property `rc_keep_latest_full`:   Src_set_rc_keep_latest_full(self, value);
 *
 *   Publish status property `rc_keep_latest_dropped`:   Src_set_rc_keep_latest_dropped(self, value);
 *
 *   Publish status property `rc_keep_latest_other`:   Src_set_rc_keep_latest_other(self, value);
 *
 *   Stop the whole assembly:   Src_request_stop(self);
 */
