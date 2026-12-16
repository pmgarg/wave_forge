/* Component EvtMonitor, implementation linux_c (linux, memory profile INIT_ONLY): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in EvtMonitor.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "EvtMonitor.h"

/* Called once, before any other hook. Set up the state here. With profile INIT_ONLY this is
 * the last place where an allocation is tolerated. */
wf_status EvtMonitor_on_initialize(EvtMonitor *self)
{
    EvtMonitor_state *state = EvtMonitor_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status EvtMonitor_on_start(EvtMonitor *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status EvtMonitor_on_stop(EvtMonitor *self)
{
    return (EvtMonitor_state_of(self)->bad == 0u) ? WF_OK : WF_INVALID;
}

/* Called once at the end of the life of the instance. */
wf_status EvtMonitor_on_release(EvtMonitor *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status EvtMonitor_on_configure(EvtMonitor *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case EVTMONITOR_PROP_ID:   /* EvtMonitor_get_id(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Evt arrived on provides port `events`. Runs in context `mon`. */
void EvtMonitor_on_events(EvtMonitor *self, const Evt *msg)
{
    EvtMonitor_state *st = EvtMonitor_state_of(self);

    st->seen++;
    EvtMonitor_set_seen(self, st->seen);
    EvtMonitor_set_last_t(self, msg->t);
    if (msg->code >= 100u) {
        if (msg->flag && msg->t == (double)(-(INT64_C(1) << 40) - 7)) {
            st->acks++;
            EvtMonitor_set_acks(self, st->acks);
        } else {
            st->bad++;
        }
    }
}

/* What you can call from the hooks above:
 *
 *   Read property `id`:   uint16_t v = EvtMonitor_get_id(self);
 *
 *   Publish status property `seen`:   EvtMonitor_set_seen(self, value);
 *
 *   Publish status property `acks`:   EvtMonitor_set_acks(self, value);
 *
 *   Publish status property `last_t`:   EvtMonitor_set_last_t(self, value);
 *
 *   Stop the whole assembly:   EvtMonitor_request_stop(self);
 */
