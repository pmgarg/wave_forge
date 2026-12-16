/* Component Mac, implementation linux_c (linux, memory profile NO_HEAP): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Mac.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "Mac.h"
#include "Mac_logic.h"

/* Called once, before any other hook. Set up the state here. */
wf_status Mac_on_initialize(Mac *self)
{
    Mac_state *state = Mac_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Mac_on_start(Mac *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Mac_on_stop(Mac *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status Mac_on_release(Mac *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Mac_on_configure(Mac *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case MAC_PROP_ID:   /* Mac_get_id(self) */
        return WF_OK;
    case MAC_PROP_ENABLED:   /* Mac_get_enabled(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Frame arrived on provides port `in`. Runs in context `fwd`. */
void Mac_on_in(Mac *self, const Frame *msg)
{
    mac_on_in(self, msg);
}

/* One Ctl arrived on provides port `ctl`. Runs in context `mgmt`. */
void Mac_on_ctl(Mac *self, const Ctl *msg)
{
    mac_on_ctl(self, msg);
}

/* Timer `beacon` fired (every 2000 us, context `mgmt`). now_us is monotonic time. */
void Mac_on_timer_beacon(Mac *self, uint64_t now_us)
{
    mac_on_beacon(self, now_us);
}

/* Timer `drain` fired (every 1000 us, context `fwd`). now_us is monotonic time. */
void Mac_on_timer_drain(Mac *self, uint64_t now_us)
{
    (void)now_us;
    mac_drain(self);
}

/* What you can call from the hooks above:
 *
 *   Send a Frame on uses port `out` without copying:
 *       Frame *out;
 *       if (Mac_out_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Mac_out_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Send a Evt on uses port `evt` without copying:
 *       Evt *out;
 *       if (Mac_evt_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Mac_evt_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `id`:   uint8_t v = Mac_get_id(self);
 *
 *   Read property `enabled`:   bool v = Mac_get_enabled(self);
 *
 *   Publish status property `forwarded`:   Mac_set_forwarded(self, value);
 *
 *   Publish status property `last_cmd`:   Mac_set_last_cmd(self, value);
 *
 *   Stop the whole assembly:   Mac_request_stop(self);
 */
