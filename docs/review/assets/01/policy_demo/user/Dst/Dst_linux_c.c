/* Component Dst, implementation linux_c (linux, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model PolicyDemo. This file is yours: `wf generate`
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
    switch (prop_index) {
    case DST_PROP_BUSY_US:   /* Dst_get_busy_us(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Msg arrived on provides port `inp`. Runs in context `rx`. */
void Dst_on_inp(Dst *self, const Msg *msg)
{
    Dst_state *st = Dst_state_of(self);
    const uint64_t until = wf_now_us() + Dst_get_busy_us(self);

    if (st->seen == 0u) {
        Dst_set_first(self, msg->seq);
    } else if (msg->seq != st->last + 1u) {
        st->gaps++;
        Dst_set_gaps(self, st->gaps);
    }
    st->seen++;
    st->last = msg->seq;
    Dst_set_seen(self, st->seen);
    Dst_set_last(self, msg->seq);
    while (wf_now_us() < until) {
        /* a deliberately slow receiver (busy, not blocked) so the queue overflows */
    }
}

/* What you can call from the hooks above:
 *
 *   Publish status property `seen`:   Dst_set_seen(self, value);
 *
 *   Publish status property `first`:   Dst_set_first(self, value);
 *
 *   Publish status property `last`:   Dst_set_last(self, value);
 *
 *   Publish status property `gaps`:   Dst_set_gaps(self, value);
 *
 *   Read property `busy_us`:   uint32_t v = Dst_get_busy_us(self);
 *
 *   Stop the whole assembly:   Dst_request_stop(self);
 */
