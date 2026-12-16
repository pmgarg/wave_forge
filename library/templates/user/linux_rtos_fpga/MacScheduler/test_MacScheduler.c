/* Behavioural tests of MacScheduler (reference waveform). Run by `wf test` in the
 * test_MacScheduler executable, after the generated checks. The same tests cover the
 * linux_c and the rtos_c implementation: both share MacScheduler_logic.h.
 */
#include <string.h>

#include "MacScheduler_harness.h"
#include "MacScheduler_logic.h"

static void make_pdu(Pdu *pdu, uint32_t seq, uint16_t len)
{
    memset(pdu, 0, sizeof *pdu);
    pdu->seq = seq;
    pdu->dst = (uint16_t)(0x1200u + seq);
    pdu->payload_len = len;
    for (uint32_t i = 0; i < len; i++) {
        pdu->payload[i] = (uint8_t)(seq * 5u + i);
    }
}

static void queue_pdus(uint32_t count, uint16_t len)
{
    Pdu pdu;

    for (uint32_t seq = 0; seq < count; seq++) {
        make_pdu(&pdu, seq, len);
        MacScheduler_harness_inject_from_app(&pdu);
    }
}

static void test_releases_at_most_slot_budget_per_slot(void)
{
    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(MacScheduler_harness_configure_slot_budget(3u), WF_OK);
    queue_pdus(10u, 20u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 0u);   /* nothing leaves before a slot tick */

    MacScheduler_harness_fire_slot(500u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 3u);
    MacScheduler_harness_fire_slot(1000u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 6u);
    MacScheduler_harness_fire_slot(1500u);
    MacScheduler_harness_fire_slot(2000u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 10u);  /* 3 + 3 + 3 + 1 */
    MacScheduler_harness_fire_slot(2500u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 10u);  /* and nothing is sent twice */
    WF_TEST_CHECK(MacScheduler_get_slots(MacScheduler_harness_self()) == 5u);
}

static void test_preserves_order_and_content(void)
{
    Pdu pdu;

    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(MacScheduler_harness_configure_slot_budget(4u), WF_OK);
    queue_pdus(8u, 33u);
    MacScheduler_harness_fire_slot(500u);
    MacScheduler_harness_fire_slot(1000u);
    if (!WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 8u)) {
        return;
    }
    for (uint32_t seq = 0; seq < 8u; seq++) {
        const Burst *burst = MacScheduler_harness_to_phy_at(seq);

        make_pdu(&pdu, seq, 33u);
        WF_TEST_CHECK(burst->seq == seq);
        WF_TEST_CHECK(burst->slot == ((seq < 4u) ? 1u : 2u));               /* first four in slot 1 */
        WF_TEST_CHECK(burst->payload_len == 33u + MAC_HEADER_BYTES);
        WF_TEST_CHECK(burst->payload[0] == (pdu.dst & 0xFFu) && burst->payload[1] == (pdu.dst >> 8));
        WF_TEST_CHECK(memcmp(&burst->payload[MAC_HEADER_BYTES], pdu.payload, 33u) == 0);
    }
}

static void test_keeps_pdus_while_the_phy_queue_is_full(void)
{
    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    queue_pdus(3u, 8u);
    MacScheduler_harness_to_phy_set_full(true);
    MacScheduler_harness_fire_slot(500u);
    WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 0u);
    MacScheduler_harness_to_phy_set_full(false);
    MacScheduler_harness_fire_slot(1000u);
    if (WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 3u)) {
        WF_TEST_CHECK(MacScheduler_harness_to_phy_at(0)->seq == 0u);
        WF_TEST_CHECK(MacScheduler_harness_to_phy_at(2)->seq == 2u);
    }
}

/* Send PDUs down, feed the resulting bursts back up: the application gets its PDUs back. */
static void test_returns_bursts_to_the_application(void)
{
    Pdu pdu;

    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    queue_pdus(4u, 100u);
    MacScheduler_harness_fire_slot(500u);
    if (!WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 4u)) {
        return;
    }
    for (uint32_t seq = 0; seq < 4u; seq++) {
        MacScheduler_harness_inject_from_phy(MacScheduler_harness_to_phy_at(seq));
    }
    if (!WF_TEST_CHECK(MacScheduler_harness_to_app_count() == 4u)) {
        return;
    }
    for (uint32_t seq = 0; seq < 4u; seq++) {
        const Pdu *back = MacScheduler_harness_to_app_at(seq);

        make_pdu(&pdu, seq, 100u);
        WF_TEST_CHECK(back->seq == pdu.seq && back->dst == pdu.dst && back->payload_len == pdu.payload_len);
        WF_TEST_CHECK(memcmp(back->payload, pdu.payload, pdu.payload_len) == 0);
    }
}

static void test_holds_pdus_while_the_application_queue_is_full(void)
{
    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    queue_pdus(3u, 10u);
    MacScheduler_harness_fire_slot(500u);
    MacScheduler_harness_to_app_set_full(true);
    for (uint32_t seq = 0; seq < 3u; seq++) {
        MacScheduler_harness_inject_from_phy(MacScheduler_harness_to_phy_at(seq));
    }
    WF_TEST_CHECK(MacScheduler_harness_to_app_count() == 0u);
    MacScheduler_harness_to_app_set_full(false);
    MacScheduler_harness_fire_slot(1000u);                       /* delivered on the next slot, in order */
    if (WF_TEST_CHECK(MacScheduler_harness_to_app_count() == 3u)) {
        WF_TEST_CHECK(MacScheduler_harness_to_app_at(0)->seq == 0u);
        WF_TEST_CHECK(MacScheduler_harness_to_app_at(1)->seq == 1u);
        WF_TEST_CHECK(MacScheduler_harness_to_app_at(2)->seq == 2u);
    }
}

static void test_drops_what_it_cannot_carry(void)
{
    Pdu pdu;
    Burst burst;

    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    make_pdu(&pdu, 0u, (uint16_t)(MAC_MAX_PDU_PAYLOAD + 1u));   /* does not fit a burst with the header */
    MacScheduler_harness_inject_from_app(&pdu);
    make_pdu(&pdu, 1u, (uint16_t)MAC_MAX_PDU_PAYLOAD);          /* the largest that fits */
    MacScheduler_harness_inject_from_app(&pdu);
    MacScheduler_harness_fire_slot(500u);
    if (WF_TEST_CHECK(MacScheduler_harness_to_phy_count() == 1u)) {
        WF_TEST_CHECK(MacScheduler_harness_to_phy_at(0)->seq == 1u);
        WF_TEST_CHECK(MacScheduler_harness_to_phy_at(0)->payload_len == sizeof burst.payload);
    }

    memset(&burst, 0, sizeof burst);
    burst.payload_len = 1u;                                       /* shorter than the MAC header */
    MacScheduler_harness_inject_from_phy(&burst);
    WF_TEST_CHECK(MacScheduler_harness_to_app_count() == 0u);
    WF_TEST_CHECK(MacScheduler_state_of(MacScheduler_harness_self())->oversize == 1u);
    WF_TEST_CHECK(MacScheduler_state_of(MacScheduler_harness_self())->malformed == 1u);
}

static void test_a_full_transmit_fifo_drops_new_pdus(void)
{
    if (!WF_TEST_STATUS(MacScheduler_harness_bring_up(), WF_OK)) {
        return;
    }
    queue_pdus(MAC_FIFO_CAPACITY + 5u, 4u);
    WF_TEST_CHECK(MacScheduler_state_of(MacScheduler_harness_self())->tx.count == MAC_FIFO_CAPACITY);
    WF_TEST_CHECK(MacScheduler_state_of(MacScheduler_harness_self())->tx_overflow == 5u);
}

static void test_rejects_a_slot_budget_of_zero(void)
{
    WF_TEST_STATUS(MacScheduler_harness_initialize(), WF_OK);
    WF_TEST_STATUS(MacScheduler_harness_configure_slot_budget(6u), WF_OK);
    WF_TEST_STATUS(MacScheduler_harness_configure_slot_budget(0u), WF_INVALID);
    WF_TEST_CHECK(MacScheduler_get_slot_budget(MacScheduler_harness_self()) == 6u);   /* previous value restored */
}

void MacScheduler_user_tests(void)
{
    MacScheduler_harness_run("releases_at_most_slot_budget_per_slot", test_releases_at_most_slot_budget_per_slot);
    MacScheduler_harness_run("preserves_order_and_content", test_preserves_order_and_content);
    MacScheduler_harness_run("keeps_pdus_while_the_phy_queue_is_full", test_keeps_pdus_while_the_phy_queue_is_full);
    MacScheduler_harness_run("returns_bursts_to_the_application", test_returns_bursts_to_the_application);
    MacScheduler_harness_run("holds_pdus_while_the_application_queue_is_full",
                             test_holds_pdus_while_the_application_queue_is_full);
    MacScheduler_harness_run("drops_what_it_cannot_carry", test_drops_what_it_cannot_carry);
    MacScheduler_harness_run("a_full_transmit_fifo_drops_new_pdus", test_a_full_transmit_fifo_drops_new_pdus);
    MacScheduler_harness_run("rejects_a_slot_budget_of_zero", test_rejects_a_slot_budget_of_zero);
}
