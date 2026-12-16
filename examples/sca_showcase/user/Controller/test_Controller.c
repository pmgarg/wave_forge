/* Tests of the Controller user logic (showcase).
 * Built into test_Controller next to the generated checks and run by `wf test` (ctest). */
#include <string.h>

#include "Controller_harness.h"

static void tune_ack(uint32_t id, bool ok)
{
    TuneAck ack;

    memset(&ack, 0, sizeof ack);
    ack.id = id;
    ack.ok = ok;
    Controller_harness_inject_radio_call_reply(&ack);
}

static void mode_ack(uint32_t id, uint8_t mode)
{
    ModeAck ack;

    memset(&ack, 0, sizeof ack);
    ack.id = id;
    ack.mode = mode;
    Controller_harness_inject_modem_set_mode_reply(&ack);
}

/* Request/reply, then the two operations of ModemMgmt, in that order. */
static void test_tunes_then_resets_then_sets_the_mode(void)
{
    Controller *self = Controller_harness_self();
    const TuneReq *tune;
    const ModeReq *mode;

    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Controller_harness_configure_tune_khz(434000u), WF_OK);
    Controller_harness_fire_step(2000u);
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 1u);
    tune = Controller_harness_radio_call_at(0);
    WF_TEST_CHECK(tune != NULL && tune->freq_khz == 434000u);
    Controller_harness_fire_step(4000u);
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 1u);          /* waiting for the reply */
    WF_TEST_CHECK(Controller_harness_modem_set_mode_count() == 0u);

    tune_ack(tune != NULL ? tune->id : 0u, true);
    WF_TEST_CHECK(Controller_get_tunes_acked(self) == 1u);
    Controller_harness_fire_step(6000u);
    WF_TEST_CHECK(Controller_harness_modem_reset_stats_count() == 1u);   /* the operation without a reply */
    WF_TEST_CHECK(Controller_harness_modem_set_mode_count() == 0u);
    Controller_harness_fire_step(8000u);
    WF_TEST_CHECK(Controller_harness_modem_set_mode_count() == 1u);
    mode = Controller_harness_modem_set_mode_at(0);
    WF_TEST_CHECK(mode != NULL && mode->mode == 1u && tune != NULL && mode->id != tune->id);

    mode_ack(mode != NULL ? mode->id : 0u, 1u);
    WF_TEST_CHECK(Controller_get_modes_acked(self) == 1u);
    Controller_harness_fire_step(10000u);
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 1u && Controller_harness_modem_set_mode_count() == 1u);
    WF_TEST_CHECK(!Controller_harness_stop_requested());
    WF_TEST_STATUS(Controller_harness_shut_down(), WF_OK);
}

/* A reply is matched with its request by id; a request without a reply is sent again. */
static void test_reply_matching_and_repeat(void)
{
    Controller *self = Controller_harness_self();
    const TuneReq *first;
    const TuneReq *second;

    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);
    Controller_harness_fire_step(0u);
    first = Controller_harness_radio_call_at(0);
    tune_ack(first != NULL ? first->id + 100u : 0u, true);               /* not ours */
    WF_TEST_CHECK(Controller_get_tunes_acked(self) == 0u);
    for (uint32_t i = 0; i < 252u; i++) {
        Controller_harness_fire_step((uint64_t)(i + 1u) * 2000u);        /* no reply for half a second */
    }
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 2u);
    second = Controller_harness_radio_call_at(1);
    WF_TEST_CHECK(first != NULL && second != NULL && second->id != first->id);
    tune_ack(first != NULL ? first->id : 0u, true);                      /* the late reply to the first one */
    WF_TEST_CHECK(Controller_get_tunes_acked(self) == 0u);
    tune_ack(second != NULL ? second->id : 0u, true);
    WF_TEST_CHECK(Controller_get_tunes_acked(self) == 1u);
}

static void test_full_queue_is_retried(void)
{
    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);
    Controller_harness_radio_call_set_full(true);
    Controller_harness_fire_step(0u);
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 0u);
    Controller_harness_radio_call_set_full(false);
    Controller_harness_fire_step(2000u);
    WF_TEST_CHECK(Controller_harness_radio_call_count() == 1u);
}

static void test_refused_frequency_fails_the_run(void)
{
    const TuneReq *tune;

    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);
    Controller_harness_fire_step(0u);
    tune = Controller_harness_radio_call_at(0);
    tune_ack(tune != NULL ? tune->id : 0u, false);
    WF_TEST_CHECK(Controller_harness_stop_requested());
    {
        char reason[WF_RESULT_REASON_MAX];

        WF_TEST_CHECK(Controller_harness_result(reason, sizeof reason) == WF_RESULT_FAILED);   /* the verdict */
        WF_TEST_CHECK(strcmp(reason, "Controller: the radio refused a frequency") == 0);
    }
    WF_TEST_STATUS(Controller_harness_stop(), WF_OK);                    /* stopping itself works */
}

/* The test the model declares (runTest 2, tune_in_band): through the component's run_test, as
 * TestableInterface::runTest calls it after configuring tune_khz from testValues. */
static void test_tune_in_band(void)
{
    wf_component *component = Controller_harness_component();

    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(component->ops->run_test(Controller_harness_self(), CONTROLLER_TEST_TUNE_IN_BAND), WF_OK);
    WF_TEST_STATUS(Controller_harness_configure_tune_khz(433050u), WF_OK);   /* band edges pass */
    WF_TEST_STATUS(Controller_test(Controller_harness_self(), CONTROLLER_TEST_TUNE_IN_BAND), WF_OK);
    WF_TEST_STATUS(Controller_harness_configure_tune_khz(434790u), WF_OK);
    WF_TEST_STATUS(Controller_test(Controller_harness_self(), CONTROLLER_TEST_TUNE_IN_BAND), WF_OK);
    WF_TEST_STATUS(Controller_harness_configure_tune_khz(434791u), WF_OK);   /* outside: failed */
    WF_TEST_STATUS(Controller_test(Controller_harness_self(), CONTROLLER_TEST_TUNE_IN_BAND), WF_STATE);
    WF_TEST_STATUS(Controller_harness_configure_tune_khz(433049u), WF_OK);
    WF_TEST_STATUS(Controller_test(Controller_harness_self(), CONTROLLER_TEST_TUNE_IN_BAND), WF_STATE);
    WF_TEST_STATUS(Controller_test(Controller_harness_self(), 77u), WF_INVALID);   /* not declared */
}

void Controller_user_tests(void)
{
    Controller_harness_run("tunes_then_resets_then_sets_the_mode", test_tunes_then_resets_then_sets_the_mode);
    Controller_harness_run("reply_matching_and_repeat", test_reply_matching_and_repeat);
    Controller_harness_run("full_queue_is_retried", test_full_queue_is_retried);
    Controller_harness_run("refused_frequency_fails_the_run", test_refused_frequency_fails_the_run);
    Controller_harness_run("tune_in_band", test_tune_in_band);
}
