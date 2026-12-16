/* Behavioural tests of PhyLoopback (reference waveform). Run by `wf test`. */
#include <string.h>

#include "PhyLoopback_harness.h"

static void make_burst(Burst *burst, uint32_t seq, uint16_t len)
{
    memset(burst, 0, sizeof *burst);
    burst->slot = 100u + seq;
    burst->seq = seq;
    burst->payload_len = len;
    for (uint32_t i = 0; i < len; i++) {
        burst->payload[i] = (uint8_t)(seq + 3u * i);
    }
}

static void test_returns_what_it_receives(void)
{
    Burst burst;

    if (!WF_TEST_STATUS(PhyLoopback_harness_bring_up(), WF_OK)) {
        return;
    }
    for (uint32_t seq = 0; seq < 5u; seq++) {
        make_burst(&burst, seq, (uint16_t)(1u + 50u * seq));
        PhyLoopback_harness_inject_tx(&burst);
        if (!WF_TEST_CHECK(PhyLoopback_harness_rx_count() == seq + 1u)) {
            return;
        }
        const Burst *back = PhyLoopback_harness_rx_at(seq);
        WF_TEST_CHECK(back->slot == burst.slot && back->seq == burst.seq);
        WF_TEST_CHECK(back->payload_len == burst.payload_len);
        WF_TEST_CHECK(memcmp(back->payload, burst.payload, burst.payload_len) == 0);
    }
    WF_TEST_CHECK(PhyLoopback_get_loop_count(PhyLoopback_harness_self()) == 5u);
    WF_TEST_STATUS(PhyLoopback_harness_shut_down(), WF_OK);
}

static void test_a_full_receive_queue_drops_the_burst(void)
{
    Burst burst;

    if (!WF_TEST_STATUS(PhyLoopback_harness_bring_up(), WF_OK)) {
        return;
    }
    make_burst(&burst, 1u, 32u);
    PhyLoopback_harness_rx_set_full(true);
    PhyLoopback_harness_inject_tx(&burst);
    WF_TEST_CHECK(PhyLoopback_harness_rx_count() == 0u);
    WF_TEST_CHECK(PhyLoopback_get_loop_count(PhyLoopback_harness_self()) == 0u);   /* a dropped burst is not counted */
    PhyLoopback_harness_rx_set_full(false);
    PhyLoopback_harness_inject_tx(&burst);
    WF_TEST_CHECK(PhyLoopback_harness_rx_count() == 1u);
    WF_TEST_CHECK(PhyLoopback_get_loop_count(PhyLoopback_harness_self()) == 1u);
}

static void test_rejects_zero_gain(void)
{
    WF_TEST_STATUS(PhyLoopback_harness_initialize(), WF_OK);
    WF_TEST_STATUS(PhyLoopback_harness_configure_gain(8u), WF_OK);
    WF_TEST_STATUS(PhyLoopback_harness_configure_gain(0u), WF_INVALID);
    WF_TEST_CHECK(PhyLoopback_get_gain(PhyLoopback_harness_self()) == 8u);
}

void PhyLoopback_user_tests(void)
{
    PhyLoopback_harness_run("returns_what_it_receives", test_returns_what_it_receives);
    PhyLoopback_harness_run("a_full_receive_queue_drops_the_burst", test_a_full_receive_queue_drops_the_burst);
    PhyLoopback_harness_run("rejects_zero_gain", test_rejects_zero_gain);
}
