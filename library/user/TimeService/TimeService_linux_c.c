/* TimeService, implementation linux_c (library reference logic, WINNF-TIME).
 *
 * Wraps the runtime time service (wf_time_* in wf.h): every reference that arrives on
 * `references` goes to wf_time_provide, so wf_time_now(WF_TB_TAI / WF_TB_UTC / a specific
 * time) works in this process afterwards; accepted references are forwarded on `notify`.
 * The time table is per process: components in other processes need their own TimeService.
 * Copied into your project by WaveForge Studio because no file of this name existed; it is
 * yours from now on.
 */
#include <string.h>

#include "TimeService.h"

static void apply_settings(TimeService *self)
{
    (void)wf_time_set_rate_uncertainty_ppb(TimeService_get_rate_uncertainty_ppb(self));
    (void)wf_time_set_tai_utc_offset(TimeService_get_tai_utc_offset_s(self));
}

wf_status TimeService_on_initialize(TimeService *self)
{
    memset(TimeService_state_of(self), 0, sizeof(TimeService_state));
    apply_settings(self);
    return WF_OK;
}

wf_status TimeService_on_start(TimeService *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeService_on_stop(TimeService *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeService_on_release(TimeService *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeService_on_configure(TimeService *self, uint32_t prop_index)
{
    if (prop_index == TIMESERVICE_PROP_TAI_UTC_OFFSET_S) {
        int32_t offset = TimeService_get_tai_utc_offset_s(self);
        if (offset < -3600 || offset > 3600) {
            return WF_INVALID;
        }
    }
    /* the candidate is visible to this call only; it is applied on the next status tick */
    return WF_OK;
}

static void update_status(TimeService *self)
{
    wf_time tai;
    const bool known = wf_time_now(WF_TB_TAI, &tai) == WF_OK;

    TimeService_set_system_time_known(self, known);
    TimeService_set_tai_uncertainty_ns(self, tai.uncertainty_ns);
}

void TimeService_on_references(TimeService *self, const TimeReference *msg)
{
    TimeService_state *s = TimeService_state_of(self);
    wf_time_ref ref;

    memset(&ref, 0, sizeof(ref));
    ref.value.ns = msg->value_ns;
    ref.value.uncertainty_ns = msg->uncertainty_ns;
    ref.value.tb = msg->tb;
    ref.value.flags = msg->flags;
    ref.stamp_terminal_ns = msg->stamp_ns;
    if (wf_time_provide(msg->tb, &ref, msg->source) != WF_OK) {
        s->refused++;
        TimeService_set_refused(self, s->refused);
        return;
    }
    s->accepted++;
    TimeService_set_accepted(self, s->accepted);
    TimeService_set_last_source(self, msg->source);
    update_status(self);
    (void)TimeService_notify_send(self, msg);   /* WF_UNAVAILABLE when nobody listens */
}

void TimeService_on_timer_status(TimeService *self, uint64_t now_us)
{
    (void)now_us;
    apply_settings(self);
    update_status(self);
}
