/* Component Dst, implementation linux_c (linux, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model DirectDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Dst.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "Dst.h"

/* Called once, before any other hook. Set up the state here. */
wf_status Dst_on_initialize(Dst *self)
{
    Dst_state *state = Dst_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Dst_on_start(Dst *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Dst_on_stop(Dst *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status Dst_on_release(Dst *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Dst_on_configure(Dst *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

/* One Msg arrived on provides port `inp`. Runs in context `rx`. */
void Dst_on_inp(Dst *self, const Msg *msg)
{
    Dst_state *st = Dst_state_of(self);

    if (st->own_known && !pthread_equal(pthread_self(), st->own_thread)) {
        st->foreign_calls++;
        Dst_set_foreign_calls(self, st->foreign_calls);
    } else {
        st->own_calls++;
        Dst_set_own_calls(self, st->own_calls);
    }
    (void)Dst_back_send(self, msg);   /* pong */
}

/* Timer `own` fired (every 200 us, context `rx`). now_us is monotonic time. */
void Dst_on_timer_own(Dst *self, uint64_t now_us)
{
    Dst_state *st = Dst_state_of(self);

    (void)now_us;
    st->own_thread = pthread_self();
    st->own_known = true;
}

/* What you can call from the hooks above:
 *
 *   Send a Msg on uses port `back` without copying:
 *       Msg *out;
 *       if (Dst_back_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Dst_back_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Publish status property `seen`:   Dst_set_seen(self, value);
 *
 *   Publish status property `foreign_calls`:   Dst_set_foreign_calls(self, value);
 *
 *   Publish status property `own_calls`:   Dst_set_own_calls(self, value);
 *
 *   Stop the whole assembly:   Dst_request_stop(self);
 */
