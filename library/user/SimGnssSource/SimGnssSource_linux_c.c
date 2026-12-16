/* SimGnssSource, implementation linux_c (library reference logic, WINNF-TIME).
 *
 * Host simulation only. A real GNSS receiver delivers a PPS edge and a time message; their
 * capture needs hardware (hdl/wf_time_counter.sv captures PPS in the PL, nothing reads it
 * yet). This component stands in for one: each timer tick it sends a TAI reference whose
 * value is base_tai_s + terminal time + offset_ns + uniform jitter, stamped with the terminal
 * time of the tick. Copied into your project by WaveForge Studio because no file of this
 * name existed; it is yours from now on.
 */
#include <string.h>

#include "SimGnssSource.h"

wf_status SimGnssSource_on_initialize(SimGnssSource *self)
{
    SimGnssSource_state *s = SimGnssSource_state_of(self);

    memset(s, 0, sizeof(*s));
    s->rng = 0x9E3779B9u;
    return WF_OK;
}

wf_status SimGnssSource_on_start(SimGnssSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status SimGnssSource_on_stop(SimGnssSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status SimGnssSource_on_release(SimGnssSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status SimGnssSource_on_configure(SimGnssSource *self, uint32_t prop_index)
{
    if (prop_index == SIMGNSSSOURCE_PROP_UNCERTAINTY_NS &&
        SimGnssSource_get_uncertainty_ns(self) > WF_TIME_UNCERTAINTY_MAX_NS) {
        return WF_INVALID;   /* the reserved codes are not uncertainties */
    }
    return WF_OK;
}

static int64_t jitter(SimGnssSource_state *s, uint32_t bound)
{
    if (bound == 0u) {
        return 0;
    }
    s->rng ^= s->rng << 13;
    s->rng ^= s->rng >> 17;
    s->rng ^= s->rng << 5;
    return (int64_t)(s->rng % (2u * (uint64_t)bound + 1u)) - (int64_t)bound;
}

void SimGnssSource_on_timer_pps(SimGnssSource *self, uint64_t now_us)
{
    SimGnssSource_state *s = SimGnssSource_state_of(self);
    TimeReference ref;
    wf_time term;

    (void)now_us;
    if (s->stop_requested || wf_time_now(WF_TB_TERMINAL, &term) != WF_OK) {
        return;
    }
    memset(&ref, 0, sizeof(ref));
    ref.tb = WF_TB_TAI;
    ref.source = WF_TIME_SOURCE_SIMULATED;
    ref.stamp_ns = term.ns;
    ref.value_ns = SimGnssSource_get_base_tai_s(self) * 1000000000LL + term.ns + SimGnssSource_get_offset_ns(self) +
                   jitter(s, SimGnssSource_get_jitter_ns(self));
    ref.uncertainty_ns = SimGnssSource_get_uncertainty_ns(self);
    if (SimGnssSource_references_send(self, &ref) == WF_OK) {
        s->sent++;
        SimGnssSource_set_sent(self, s->sent);
    }
    const uint32_t stop_after = SimGnssSource_get_stop_after(self);
    if (stop_after != 0u && s->sent >= stop_after) {
        s->stop_requested = true;
        SimGnssSource_request_stop(self);
    }
}
