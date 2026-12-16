/* Unit tests of the EchoApp checker (mailbox test fixture, tests/fpga/mbox): the checks that
 * the end-to-end run relies on must catch a wrong reply, a time stamp from the future and a
 * gap in the ticks. */
#include <string.h>

#include "EchoApp_harness.h"

static uint64_t host_ns(void)
{
    wf_time t;
    if (wf_time_now(WF_TB_TERMINAL, &t) == WF_OK && t.ns >= 0) {
        return (uint64_t)t.ns;
    }
    return wf_now_us() * 1000u;
}

/* The reply the core would make to request `req`. */
static EchoRep reply_to(const EchoReq *req, uint32_t scale, uint64_t time_ns)
{
    EchoRep rep;
    memset(&rep, 0, sizeof rep);
    rep.tag = req->tag;
    rep.sum = (uint64_t)req->a + req->b * scale;
    rep.time_ns = time_ns;
    return rep;
}

static void answer_all(uint32_t from, uint32_t scale)
{
    for (uint32_t i = from; i < EchoApp_harness_ctl_echo_count(); i++) {
        EchoRep rep = reply_to(EchoApp_harness_ctl_echo_at(i), scale, host_ns() - 1000u);
        EchoApp_harness_inject_ctl_echo_reply(&rep);
    }
}

static void test_full_exchange_passes(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(EchoApp_harness_configure_rounds(10u), WF_OK);
    EchoApp_harness_fire_step(1000u);
    WF_TEST_CHECK(EchoApp_harness_ctl_echo_count() == 6u);       /* bounded in flight */
    answer_all(0u, EchoApp_get_scale(EchoApp_harness_self()));
    EchoApp_harness_fire_step(2000u);
    WF_TEST_CHECK(EchoApp_harness_ctl_echo_count() == 10u);
    answer_all(6u, EchoApp_get_scale(EchoApp_harness_self()));
    for (uint32_t p = 0; p < 3u; p++) {
        EchoApp_harness_fire_step(3000u + p);
        WF_TEST_CHECK(EchoApp_harness_ctl_poke_count() == p + 1u);
        WF_TEST_CHECK(EchoApp_harness_ctl_poke_at(p)->count == 4u);
        for (uint32_t k = 0; k < 4u; k++) {
            Tick tick = {.seq = p * 4u + k, .time_ns = host_ns()};
            EchoApp_harness_inject_ticks(&tick);
        }
    }
    EchoApp_harness_fire_step(4000u);
    EchoApp *self = EchoApp_harness_self();
    WF_TEST_CHECK(EchoApp_get_errors(self) == 0u);
    WF_TEST_CHECK(EchoApp_get_replies(self) == 10u && EchoApp_get_ticks_seen(self) == 12u);
    WF_TEST_CHECK(EchoApp_get_done(self));
    WF_TEST_CHECK(EchoApp_harness_stop_requested());
}

static void test_wrong_sum_and_order_are_errors(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(EchoApp_harness_configure_rounds(3u), WF_OK);
    EchoApp_harness_fire_step(1000u);
    WF_TEST_CHECK(EchoApp_harness_ctl_echo_count() == 3u);
    EchoRep rep = reply_to(EchoApp_harness_ctl_echo_at(0), 2u, host_ns());   /* scale is 3 */
    EchoApp_harness_inject_ctl_echo_reply(&rep);
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 1u);
    rep = reply_to(EchoApp_harness_ctl_echo_at(2), 3u, host_ns());           /* skips request 1 */
    EchoApp_harness_inject_ctl_echo_reply(&rep);
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 2u);
}

static void test_bad_time_stamps_are_errors(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(EchoApp_harness_configure_rounds(3u), WF_OK);
    EchoApp_harness_fire_step(1000u);
    uint32_t scale = EchoApp_get_scale(EchoApp_harness_self());
    EchoRep rep = reply_to(EchoApp_harness_ctl_echo_at(0), scale, host_ns() + 50000000u);   /* future */
    EchoApp_harness_inject_ctl_echo_reply(&rep);
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 1u);
    rep = reply_to(EchoApp_harness_ctl_echo_at(1), scale, host_ns() - 1000u);               /* goes back */
    EchoApp_harness_inject_ctl_echo_reply(&rep);
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 2u);
    rep = reply_to(EchoApp_harness_ctl_echo_at(2), scale, 1u);                              /* far behind */
    EchoApp_harness_inject_ctl_echo_reply(&rep);
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) >= 3u);
}

static void test_tick_gap_and_unasked_ticks_are_errors(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    Tick tick = {.seq = 0u, .time_ns = host_ns()};
    EchoApp_harness_inject_ticks(&tick);                       /* no poke sent yet */
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 1u);
    tick.seq = 5u;
    EchoApp_harness_inject_ticks(&tick);                       /* gap */
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) >= 2u);
}

static void test_full_queue_is_retried_and_deadline_fails(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    EchoApp_harness_ctl_echo_set_full(true);
    EchoApp_harness_fire_step(1000u);
    WF_TEST_CHECK(EchoApp_harness_ctl_echo_count() == 0u);
    EchoApp_harness_ctl_echo_set_full(false);
    EchoApp_harness_fire_step(2000u);
    WF_TEST_CHECK(EchoApp_harness_ctl_echo_count() == 6u);
    EchoApp_harness_fire_step(1000u + 30000001u);              /* no reply within the deadline */
    WF_TEST_CHECK(!EchoApp_get_done(EchoApp_harness_self()));
    WF_TEST_CHECK(EchoApp_get_errors(EchoApp_harness_self()) == 1u);
    WF_TEST_CHECK(EchoApp_harness_stop_requested());
}

static void test_rounds_out_of_range_is_refused(void)
{
    WF_TEST_STATUS(EchoApp_harness_bring_up(), WF_OK);
    WF_TEST_CHECK(EchoApp_harness_configure_rounds(0u) != WF_OK);
}

void EchoApp_user_tests(void)
{
    EchoApp_harness_run("full exchange passes", test_full_exchange_passes);
    EchoApp_harness_run("wrong sum and order are errors", test_wrong_sum_and_order_are_errors);
    EchoApp_harness_run("bad time stamps are errors", test_bad_time_stamps_are_errors);
    EchoApp_harness_run("tick gap and unasked ticks are errors", test_tick_gap_and_unasked_ticks_are_errors);
    EchoApp_harness_run("full queue is retried, deadline fails", test_full_queue_is_retried_and_deadline_fails);
    EchoApp_harness_run("rounds out of range is refused", test_rounds_out_of_range_is_refused);
}
