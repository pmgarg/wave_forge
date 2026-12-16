/* Behavioural tests of AppSource (reference waveform). Run by `wf test` in the
 * test_AppSource executable, after the generated checks. Single-threaded: the harness
 * fires the timer and delivers PDUs in the calling thread.
 */
#include <string.h>

#include "AppSource_harness.h"
#include "AppSource_pdu.h"

#define TOTAL 5u
#define LEN 16u

static bool bring_up_with(uint32_t total)
{
    return WF_TEST_STATUS(AppSource_harness_bring_up(), WF_OK)
           && WF_TEST_STATUS(AppSource_harness_configure_total_pdus(total), WF_OK)
           && WF_TEST_STATUS(AppSource_harness_configure_payload_len((uint16_t)LEN), WF_OK);
}

static bool bring_up(void)
{
    return bring_up_with(TOTAL);
}

/* The run's verdict after shut_down: stopping itself always succeeds, and a failure is
 * reported with AppSource_report_result, whose reason must contain `expect`. */
static void check_failed(const char *expect)
{
    char reason[WF_RESULT_REASON_MAX];

    WF_TEST_STATUS(AppSource_harness_shut_down(), WF_OK);
    WF_TEST_CHECK(AppSource_harness_result(reason, sizeof reason) == WF_RESULT_FAILED);
    WF_TEST_CHECK(strstr(reason, expect) != NULL);
    WF_TEST_CHECK(strncmp(reason, "uut: ", 5u) == 0);   /* the instance id comes first */
    WF_TEST_CHECK(AppSource_harness_stops_refused() == 0u);
}

/* Fire `ticks` timer ticks one millisecond apart. Time only moves forward. */
static void tick(uint32_t ticks)
{
    static uint64_t now_us;

    for (uint32_t i = 0; i < ticks; i++) {
        now_us += 1000u;
        AppSource_harness_fire_tick(now_us);
    }
}

static void test_sends_every_pdu_once_in_order(void)
{
    if (!bring_up()) {
        return;
    }
    tick(1u);
    WF_TEST_CHECK(AppSource_harness_tx_count() == APP_BURST);   /* a burst per tick */
    tick(10u);
    WF_TEST_CHECK(AppSource_harness_tx_count() == TOTAL);       /* and then it stops sending */
    for (uint32_t i = 0; i < TOTAL; i++) {
        const Pdu *pdu = AppSource_harness_tx_at(i);

        if (!WF_TEST_CHECK(pdu != NULL)) {
            return;
        }
        WF_TEST_CHECK(pdu->seq == i);
        WF_TEST_CHECK(app_pdu_intact(pdu, (uint16_t)LEN));
    }
    WF_TEST_CHECK(!AppSource_harness_stop_requested());
}

/* No more than APP_WINDOW PDUs are on their way: the sender waits for returns. */
static void test_keeps_the_window(void)
{
    if (!bring_up_with(3u * APP_WINDOW)) {
        return;
    }
    tick(50u);
    WF_TEST_CHECK(AppSource_harness_tx_count() == APP_WINDOW);
    for (uint32_t i = 0; i < 3u; i++) {
        AppSource_harness_inject_rx(AppSource_harness_tx_at(i));
    }
    tick(50u);
    if (WF_TEST_CHECK(AppSource_harness_tx_count() == APP_WINDOW + 3u)) {
        WF_TEST_CHECK(AppSource_harness_tx_at(APP_WINDOW + 2u)->seq == APP_WINDOW + 2u);
    }
    WF_TEST_CHECK(!AppSource_harness_stop_requested());
}

static void test_completes_when_everything_returns(void)
{
    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    for (uint32_t i = 0; i < TOTAL; i++) {
        WF_TEST_CHECK(!AppSource_harness_stop_requested());
        AppSource_harness_inject_rx(AppSource_harness_tx_at(i));
    }
    WF_TEST_CHECK(AppSource_get_pdus_ok(AppSource_harness_self()) == TOTAL);
    WF_TEST_CHECK(AppSource_harness_stop_requested());
    WF_TEST_STATUS(AppSource_harness_shut_down(), WF_OK);
    WF_TEST_CHECK(AppSource_harness_result(NULL, 0u) == WF_RESULT_NONE);   /* nothing went wrong */
}

static void test_detects_a_corrupted_pdu(void)
{
    Pdu bad;

    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    for (uint32_t i = 0; i < TOTAL; i++) {
        bad = *AppSource_harness_tx_at(i);
        if (i == 2u) {
            bad.payload[7] ^= 0x10u;   /* one flipped bit */
        }
        AppSource_harness_inject_rx(&bad);
    }
    WF_TEST_CHECK(AppSource_get_pdus_ok(AppSource_harness_self()) == TOTAL - 1u);
    WF_TEST_CHECK(AppSource_harness_stop_requested());
    check_failed("PDUs lost, duplicated or corrupted: 4 of 5 PDUs returned intact");   /* the run failed */
}

static void test_detects_loss(void)
{
    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    for (uint32_t i = 0; i < TOTAL; i++) {
        if (i != 1u) {
            AppSource_harness_inject_rx(AppSource_harness_tx_at(i));
        }
    }
    WF_TEST_CHECK(AppSource_get_pdus_ok(AppSource_harness_self()) == TOTAL - 1u);
    WF_TEST_CHECK(AppSource_harness_stop_requested());
    check_failed("PDUs lost, duplicated or corrupted:");
}

static void test_detects_duplication(void)
{
    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    AppSource_harness_inject_rx(AppSource_harness_tx_at(0));
    AppSource_harness_inject_rx(AppSource_harness_tx_at(0));
    for (uint32_t i = 1; i < TOTAL; i++) {
        AppSource_harness_inject_rx(AppSource_harness_tx_at(i));
    }
    WF_TEST_CHECK(AppSource_get_pdus_ok(AppSource_harness_self()) == TOTAL);
    check_failed("PDUs lost, duplicated or corrupted: 5 of 5");
}

static void test_retries_when_the_queue_is_full(void)
{
    if (!bring_up()) {
        return;
    }
    AppSource_harness_tx_set_full(true);
    AppSource_harness_fire_tick(1000u);
    AppSource_harness_fire_tick(2000u);
    WF_TEST_CHECK(AppSource_harness_tx_count() == 0u);
    AppSource_harness_tx_set_full(false);
    AppSource_harness_fire_tick(3000u);
    if (WF_TEST_CHECK(AppSource_harness_tx_count() == APP_BURST)) {
        WF_TEST_CHECK(AppSource_harness_tx_at(0)->seq == 0u);   /* nothing was skipped */
        WF_TEST_CHECK(AppSource_harness_tx_at(APP_BURST - 1u)->seq == APP_BURST - 1u);
    }
}

static void test_times_out_when_nothing_returns(void)
{
    if (!bring_up()) {
        return;
    }
    AppSource_harness_fire_tick(1000u);
    WF_TEST_CHECK(!AppSource_harness_stop_requested());
    AppSource_harness_fire_tick(1000u + 3600u * 1000000u);   /* an hour later */
    WF_TEST_CHECK(AppSource_harness_stop_requested());
    check_failed("timed out with 0 of 5 PDUs returned");
}

/* Stopped from outside (a duration, Ctrl+C, a client) before every PDU came back: the
 * stop succeeds, and the release reports the incomplete run. */
static void test_an_incomplete_run_is_a_failed_verdict_not_a_failed_stop(void)
{
    char reason[WF_RESULT_REASON_MAX];

    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    AppSource_harness_inject_rx(AppSource_harness_tx_at(0));
    AppSource_harness_inject_rx(AppSource_harness_tx_at(1));
    WF_TEST_CHECK(!AppSource_harness_stop_requested());
    WF_TEST_STATUS(AppSource_harness_stop(), WF_OK);
    WF_TEST_CHECK(AppSource_harness_result(NULL, 0u) == WF_RESULT_NONE);   /* nothing wrong so far */
    WF_TEST_STATUS(AppSource_harness_release(), WF_OK);
    WF_TEST_CHECK(AppSource_harness_result(reason, sizeof reason) == WF_RESULT_FAILED);
    WF_TEST_CHECK(strcmp(reason, "uut: stopped after 2 of 5 PDUs returned (incomplete run)") == 0);
}

/* Stopped and started again in the middle of a run (wf run --cycle-component app): no
 * verdict at the stop; the run goes on and completes. */
static void test_stop_and_start_in_the_middle_of_a_run(void)
{
    if (!bring_up()) {
        return;
    }
    tick(TOTAL);
    AppSource_harness_inject_rx(AppSource_harness_tx_at(0));
    WF_TEST_STATUS(AppSource_harness_component_stop(), WF_OK);
    WF_TEST_STATUS(AppSource_harness_component_start(), WF_OK);
    for (uint32_t i = 1; i < TOTAL; i++) {
        AppSource_harness_inject_rx(AppSource_harness_tx_at(i));
    }
    WF_TEST_CHECK(AppSource_harness_stop_requested());
    WF_TEST_STATUS(AppSource_harness_shut_down(), WF_OK);
    WF_TEST_CHECK(AppSource_harness_result(NULL, 0u) == WF_RESULT_NONE);
    WF_TEST_CHECK(AppSource_harness_stops_refused() == 0u);
}

static void test_rejects_a_payload_the_mac_cannot_carry(void)
{
    WF_TEST_STATUS(AppSource_harness_initialize(), WF_OK);
    WF_TEST_STATUS(AppSource_harness_configure_payload_len((uint16_t)APP_MAX_PAYLOAD), WF_OK);
    WF_TEST_STATUS(AppSource_harness_configure_payload_len((uint16_t)(APP_MAX_PAYLOAD + 1u)), WF_INVALID);
    WF_TEST_CHECK(AppSource_get_payload_len(AppSource_harness_self()) == APP_MAX_PAYLOAD);   /* old value kept */
}

void AppSource_user_tests(void)
{
    AppSource_harness_run("sends_every_pdu_once_in_order", test_sends_every_pdu_once_in_order);
    AppSource_harness_run("keeps_the_window", test_keeps_the_window);
    AppSource_harness_run("completes_when_everything_returns", test_completes_when_everything_returns);
    AppSource_harness_run("detects_a_corrupted_pdu", test_detects_a_corrupted_pdu);
    AppSource_harness_run("detects_loss", test_detects_loss);
    AppSource_harness_run("detects_duplication", test_detects_duplication);
    AppSource_harness_run("retries_when_the_queue_is_full", test_retries_when_the_queue_is_full);
    AppSource_harness_run("times_out_when_nothing_returns", test_times_out_when_nothing_returns);
    AppSource_harness_run("an_incomplete_run_is_a_failed_verdict_not_a_failed_stop",
                          test_an_incomplete_run_is_a_failed_verdict_not_a_failed_stop);
    AppSource_harness_run("stop_and_start_in_the_middle_of_a_run", test_stop_and_start_in_the_middle_of_a_run);
    AppSource_harness_run("rejects_a_payload_the_mac_cannot_carry", test_rejects_a_payload_the_mac_cannot_carry);
}
