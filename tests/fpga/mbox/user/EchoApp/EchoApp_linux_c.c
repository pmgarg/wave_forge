/* Component EchoApp, implementation linux_c: software end of the mailbox test fixture
 * (tests/fpga/mbox, FPGA-XCVR).
 *
 * 1. Sends `rounds` EchoReq commands on the operations port ctl (bound to the AXI4-Lite command
 *    mailbox of the FPGA core), up to ECHOAPP_IN_FLIGHT_MAX at once. The core delays each command,
 *    so the bridge meets a busy mailbox and has to retry.
 * 2. Checks every EchoRep: replies come in request order (tag), sum = a + b * scale, the PL time
 *    stamp never goes back and stays close to this process's terminal time (the Verilated PL
 *    time counter is coupled to the host clock).
 * 3. Sends ECHOAPP_POKES Poke commands; each makes the core send ECHOAPP_TICKS_PER_POKE Tick
 *    packets on the stream port ticks, with seq counting from 0 and a non-decreasing PL time.
 * Then it publishes its counters, reports the verdict and asks the assembly to stop.
 */
#include <stdio.h>
#include <string.h>

#include "EchoApp.h"
#include "EchoApp_logic.h"

/* A PL stamp may not be later than the moment it is received (one clock, so only the read
 * granularity is allowed), nor older than this: replies cross two processes and a Verilated
 * clock, which is slow on a loaded machine but not this slow. */
#define ECHOAPP_FUTURE_SLACK_NS 1000000ull
#define ECHOAPP_PAST_LIMIT_NS 5000000000ull

static uint64_t now_ns(void)
{
    wf_time t;
    if (wf_time_now(WF_TB_TERMINAL, &t) == WF_OK && t.ns >= 0) {
        return (uint64_t)t.ns;
    }
    return wf_now_us() * 1000u;
}

static void fail(EchoApp *self, const char *why)
{
    EchoApp_state *s = EchoApp_state_of(self);
    s->errors++;
    if (s->why[0] == '\0') {
        (void)snprintf(s->why, sizeof s->why, "%s", why);
    }
}

static void publish(EchoApp *self)
{
    EchoApp_state *s = EchoApp_state_of(self);
    uint64_t skew_us = s->max_skew_ns / 1000u;
    EchoApp_set_replies(self, s->replies);
    EchoApp_set_ticks_seen(self, s->ticks);
    EchoApp_set_errors(self, s->errors);
    EchoApp_set_max_time_skew_us(self, skew_us > 0xFFFFFFFFull ? 0xFFFFFFFFu : (uint32_t)skew_us);
}

/* A PL time stamp received now: not in the future, not too old. */
static void check_stamp(EchoApp *self, uint64_t pl_ns, uint64_t *last_ns, const char *what)
{
    EchoApp_state *s = EchoApp_state_of(self);
    uint64_t host = now_ns();
    char why[96];

    if (pl_ns < *last_ns) {
        (void)snprintf(why, sizeof why, "%s time went back", what);
        fail(self, why);
    }
    *last_ns = pl_ns;
    if (pl_ns > host + ECHOAPP_FUTURE_SLACK_NS) {
        (void)snprintf(why, sizeof why, "%s time is ahead of the host clock", what);
        fail(self, why);
        if (pl_ns - host > s->max_skew_ns) s->max_skew_ns = pl_ns - host;
    } else if (host > pl_ns) {
        if (host - pl_ns > ECHOAPP_PAST_LIMIT_NS) {
            (void)snprintf(why, sizeof why, "%s time is far behind the host clock", what);
            fail(self, why);
        }
        if (host - pl_ns > s->max_skew_ns) s->max_skew_ns = host - pl_ns;
    }
}

static void finish(EchoApp *self, const char *forced)
{
    EchoApp_state *s = EchoApp_state_of(self);
    if (s->finished) return;
    if (forced != NULL) fail(self, forced);
    publish(self);
    EchoApp_set_done(self, forced == NULL);
    wf_log("%s: %lu echo replies, %lu ticks, max PL/host time skew %lu us: %s", EchoApp_instance_id(self),
           (unsigned long)s->replies, (unsigned long)s->ticks, (unsigned long)(s->max_skew_ns / 1000u),
           s->errors == 0u ? "all checks passed" : s->why);
    EchoApp_report_result(self, s->errors == 0u, s->errors == 0u ? NULL : s->why);
    s->finished = true;
    EchoApp_request_stop(self);
}

/* Request i: a and b vary so that a wrong scale, a swapped field or a truncated 64-bit
 * product shows up. */
static void make_request(uint32_t i, EchoReq *req)
{
    req->tag = 0x1000u + i;
    req->a = 7u * i + 1u;
    req->b = ((uint64_t)(i + 1u) << 33) + 0x9E37u * i;
}

wf_status EchoApp_on_initialize(EchoApp *self)
{
    memset(EchoApp_state_of(self), 0, sizeof(EchoApp_state));
    return WF_OK;
}

wf_status EchoApp_on_start(EchoApp *self)
{
    (void)self;
    return WF_OK;
}

wf_status EchoApp_on_stop(EchoApp *self)
{
    EchoApp_state *s = EchoApp_state_of(self);
    if (!s->finished) {
        if (s->why[0] == '\0') (void)snprintf(s->why, sizeof s->why, "stopped before all checks ran");
        publish(self);
        EchoApp_report_result(self, false, s->why);
        s->finished = true;
    }
    return WF_OK;
}

wf_status EchoApp_on_release(EchoApp *self)
{
    (void)self;
    return WF_OK;
}

wf_status EchoApp_on_configure(EchoApp *self, uint32_t prop_index)
{
    switch (prop_index) {
    case ECHOAPP_PROP_ROUNDS:
        return EchoApp_get_rounds(self) >= 1u && EchoApp_get_rounds(self) <= 100000u ? WF_OK : WF_INVALID;
    case ECHOAPP_PROP_SCALE:
        return WF_OK;
    default:
        return WF_OK;
    }
}

void EchoApp_on_ctl_echo_reply(EchoApp *self, const EchoRep *msg)
{
    EchoApp_state *s = EchoApp_state_of(self);
    EchoReq want;

    if (s->finished) return;
    if (s->replies >= s->sent) {
        fail(self, "echo reply without a request");
        return;
    }
    make_request(s->replies, &want);
    if (msg->tag != want.tag) {
        fail(self, "echo reply out of order");
    } else if (msg->sum != (uint64_t)want.a + want.b * (uint64_t)EchoApp_get_scale(self)) {
        fail(self, "echo sum is not a + b * scale");
    }
    check_stamp(self, msg->time_ns, &s->last_reply_ns, "echo reply");
    s->replies++;
    publish(self);
}

void EchoApp_on_ticks(EchoApp *self, const Tick *msg)
{
    EchoApp_state *s = EchoApp_state_of(self);

    if (s->finished) return;
    if (msg->seq != s->ticks) fail(self, "tick sequence gap");
    if (s->ticks >= s->pokes_sent * ECHOAPP_TICKS_PER_POKE) fail(self, "more ticks than were asked for");
    check_stamp(self, msg->time_ns, &s->last_tick_ns, "tick");
    if (msg->time_ns < s->last_reply_ns) fail(self, "tick time before the last echo reply");
    s->ticks++;
    publish(self);
}

void EchoApp_on_timer_step(EchoApp *self, uint64_t now_us)
{
    EchoApp_state *s = EchoApp_state_of(self);
    uint32_t rounds = EchoApp_get_rounds(self);

    if (s->finished) return;
    if (!s->started) {
        s->started = true;
        s->start_us = now_us;
    }
    if (now_us - s->start_us > ECHOAPP_DEADLINE_US) {
        finish(self, "deadline passed before every reply and tick arrived");
        return;
    }
    /* echo rounds, a bounded number in flight */
    while (s->sent < rounds && s->sent - s->replies < ECHOAPP_IN_FLIGHT_MAX) {
        EchoReq req;
        make_request(s->sent, &req);
        if (EchoApp_ctl_echo_send(self, &req) != WF_OK) break;     /* queue full: next tick */
        s->sent++;
    }
    if (s->replies < rounds) return;
    /* then the pokes, one at a time */
    if (s->pokes_sent < ECHOAPP_POKES && s->ticks == s->pokes_sent * ECHOAPP_TICKS_PER_POKE) {
        Poke poke = {.count = (uint16_t)ECHOAPP_TICKS_PER_POKE};
        if (EchoApp_ctl_poke_send(self, &poke) == WF_OK) s->pokes_sent++;
        return;
    }
    if (s->ticks >= ECHOAPP_POKES * ECHOAPP_TICKS_PER_POKE) finish(self, NULL);
}
