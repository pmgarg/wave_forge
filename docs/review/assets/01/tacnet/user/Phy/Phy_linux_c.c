/* Component Phy, implementation linux_c (linux, memory profile STATIC_ONLY): your logic.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Every hook below is called by generated code; the declarations and the API you can
 * call are in Phy.h (generated). Rules for hooks: do not block, do not call
 * malloc/free, do not keep a pointer to `msg` after the handler returns. */
#include <string.h>

#include "Phy.h"

/* Called once, before any other hook. Set up the state here. */
wf_status Phy_on_initialize(Phy *self)
{
    Phy_state *state = Phy_state_of(self);

    memset(state, 0, sizeof *state);
    return WF_OK;
}

/* Called when the assembly starts. Handlers and timers begin to run after every
 * component has started. */
wf_status Phy_on_start(Phy *self)
{
    (void)self;
    return WF_OK;
}

/* Called when the assembly stops; no handler or timer of this process runs any more.
 * Return an error to make the process report "failed". */
wf_status Phy_on_stop(Phy *self)
{
    (void)self;
    return WF_OK;
}

/* Called once at the end of the life of the instance. */
wf_status Phy_on_release(Phy *self)
{
    (void)self;
    return WF_OK;
}

/* Called after a read-write property was set (model value at start-up, --set, or
 * wf_app_configure). The new value is already visible through the getter.
 * Return WF_INVALID to reject it: the previous value is restored. */
wf_status Phy_on_configure(Phy *self, uint32_t prop_index)
{
    (void)self;
    switch (prop_index) {
    case PHY_PROP_GAIN:   /* Phy_get_gain(self) */
        return WF_OK;
    default:
        return WF_OK;
    }
}

/* One Big arrived on provides port `tx`. Runs in context `phy`. */
void Phy_on_tx(Phy *self, const Big *msg)
{
    Phy_state *st = Phy_state_of(self);
    Big *out = NULL;

    if (Phy_rx_loan(self, &out) != WF_OK) {
        st->lost++;
        return;
    }
    *out = *msg;
    if (Phy_rx_commit(self, out) != WF_OK) {
        st->lost++;
        return;
    }
    st->loops++;
    Phy_set_loop_count(self, st->loops);
}

/* What you can call from the hooks above:
 *
 *   Send a Big on uses port `rx` without copying:
 *       Big *out;
 *       if (Phy_rx_loan(self, &out) == WF_OK) {
 *           ... fill *out ...
 *           (void)Phy_rx_commit(self, out);
 *       }   // WF_FULL: the queue is full, try again later (for example on the next timer tick)
 *
 *   Read property `gain`:   uint32_t v = Phy_get_gain(self);
 *
 *   Publish status property `loop_count`:   Phy_set_loop_count(self, value);
 *
 *   Stop the whole assembly:   Phy_request_stop(self);
 */
