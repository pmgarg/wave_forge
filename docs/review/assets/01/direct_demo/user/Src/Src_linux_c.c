/* Component Src, implementation linux_c (linux, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model DirectDemo. This file is yours: `wf generate`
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
    case SRC_PROP_COUNT:   /* Src_get_count(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Msg arrived on provides port `resp`. Runs in context `main_ctx`. */
void Src_on_resp(Src *self, const Msg *msg)
{
    Src_state *st = Src_state_of(self);
    Msg next;

    st->rounds++;
    Src_set_rounds(self, st->rounds);
    if (st->rounds >= Src_get_count(self)) {
        Src_request_stop(self);
        return;
    }
    next.seq = msg->seq + 1u;
    next.data_len = 0;
    (void)Src_out_send(self, &next);   /* ping again */
}

/* Timer `tick` fired (every 1000 us, context `main_ctx`). now_us is monotonic time. */
void Src_on_timer_tick(Src *self, uint64_t now_us)
{
    Src_state *st = Src_state_of(self);

    (void)now_us;
    if (!st->started) {
        Msg first;

        st->started = true;
        first.seq = 0;
        first.data_len = 0;
        (void)Src_out_send(self, &first);
    }
}

/* What you can call from the hooks above:
 *
 *   Send a Msg on uses port `out` without copying:
 *       Msg *out;
 *       if (Src_out_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Src_out_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `count`:   uint32_t v = Src_get_count(self);
 *
 *   Publish status property `rounds`:   Src_set_rounds(self, value);
 *
 *   Stop the whole assembly:   Src_request_stop(self);
 */
