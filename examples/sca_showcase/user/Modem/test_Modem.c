/* Tests of the Modem user logic (showcase).
 * Built into test_Modem next to the generated checks and run by `wf test` (ctest). The same
 * tests run for the Linux and for the RTOS implementation: the logic is shared. */
#include <string.h>

#include "Modem_harness.h"

static void set_mode(uint32_t id, uint8_t mode)
{
    ModeReq req;

    memset(&req, 0, sizeof req);
    req.id = id;
    req.mode = mode;
    Modem_harness_inject_mgmt_set_mode(&req);
}

static void text_is(const char *want)
{
    char text[MODEM_STATUS_TEXT_MAX_LENGTH + 1u];

    Modem_get_status_text(Modem_harness_self(), text);
    WF_TEST_CHECK(strcmp(text, want) == 0);
}

/* Operation set_mode: nothing is sent before it, the reply carries the request id. */
static void test_idle_until_set_mode(void)
{
    Modem *self = Modem_harness_self();
    const ModeAck *ack;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    Modem_harness_fire_tick(500u);
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 0u);
    text_is("idle");
    set_mode(41u, 1u);
    WF_TEST_CHECK(Modem_harness_mgmt_set_mode_reply_count() == 1u);
    ack = Modem_harness_mgmt_set_mode_reply_at(0);
    WF_TEST_CHECK(ack != NULL && ack->id == 41u && ack->mode == 1u);
    WF_TEST_CHECK(Modem_get_mode(self) == 1u);
    text_is("transmitting");
    Modem_harness_fire_tick(1000u);
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 2u);                /* MODEM_BURST frames per tick */
}

/* String, struct and sequence properties shape every frame. */
static void test_frames_follow_the_properties(void)
{
    static const Modem_hop_set_t hops = {.count = 3u, .items = {401000u, 402000u, 403000u}};
    static const Modem_framing_t framing = {.preamble_len = 2u, .sync_word = 0x11223344u, .crc = false};
    const Frame *f;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_waveform_name("AB"), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_framing(&framing), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_hop_set(&hops), WF_OK);
    set_mode(1u, 1u);
    for (uint32_t i = 0; i < 2u; i++) {
        Modem_harness_fire_tick(500u * (i + 1u));
    }
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 4u);
    for (uint32_t i = 0; i < 4u; i++) {
        f = Modem_harness_to_radio_at(i);
        WF_TEST_CHECK(f != NULL && f->seq == i && f->freq_khz == hops.items[i % 3u]);   /* the hop set in turn */
        WF_TEST_CHECK(f != NULL && f->payload_len == 2u + 4u + 2u);                      /* preamble, sync word, name, no crc */
        WF_TEST_CHECK(f != NULL && f->payload[0] == 0x55u && f->payload[2] == 0x44u && f->payload[5] == 0x11u);
        WF_TEST_CHECK(f != NULL && f->payload[6] == 'A' && f->payload[7] == 'B');
    }
}

/* Values that only this component can judge are refused in on_configure; the old value stays. */
static void test_on_configure_refuses(void)
{
    static const Modem_hop_set_t empty = {.count = 0u};
    static const Modem_hop_set_t outside = {.count = 1u, .items = {399999u}};     /* below the range of the model */
    Modem_framing_t framing;
    Modem_hop_set_t hops;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    Modem_get_framing(Modem_harness_self(), &framing);
    framing.preamble_len = 17u;
    WF_TEST_STATUS(Modem_harness_configure_framing(&framing), WF_INVALID);
    Modem_get_framing(Modem_harness_self(), &framing);
    WF_TEST_CHECK(framing.preamble_len == 4u);
    WF_TEST_STATUS(Modem_harness_configure_hop_set(&empty), WF_INVALID);          /* on_configure */
    WF_TEST_STATUS(Modem_harness_configure_hop_set(&outside), WF_INVALID);        /* generated range check */
    Modem_get_hop_set(Modem_harness_self(), &hops);
    WF_TEST_CHECK(hops.count == 3u && hops.items[0] == 433050u);
    WF_TEST_STATUS(Modem_harness_configure_waveform_name("0123456789012345678901234567890"), WF_OK);   /* 31 characters */
    WF_TEST_STATUS(Modem_harness_configure_waveform_name("01234567890123456789012345678901"), WF_INVALID);
}

/* The whole run: every frame comes back, the modem reports and asks to stop. */
static void test_complete_run(void)
{
    Modem *self = Modem_harness_self();
    uint32_t returned = 0;
    uint64_t now = 0;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_total_frames(20u), WF_OK);
    set_mode(1u, 1u);
    for (uint32_t round = 0; round < 100u && !Modem_harness_stop_requested(); round++) {
        Modem_harness_fire_tick(now += 500u);
        while (returned < Modem_harness_to_radio_count()) {
            Frame back = *Modem_harness_to_radio_at(returned++);

            back.rssi_dbm = -40;                         /* the radio stamps a level; the modem does not judge it */
            Modem_harness_inject_from_radio(&back);
        }
    }
    WF_TEST_CHECK(Modem_harness_stop_requested());
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 20u);
    WF_TEST_CHECK(Modem_get_frames_ok(self) == 20u);
    text_is("done");
    WF_TEST_STATUS(Modem_harness_shut_down(), WF_OK);
    WF_TEST_CHECK(Modem_harness_result(NULL, 0u) == WF_RESULT_NONE);   /* nothing went wrong */
}

/* The window: at most 8 frames on their way, however many ticks pass. */
static void test_window_and_full_queue(void)
{
    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    set_mode(1u, 1u);
    Modem_harness_to_radio_set_full(true);
    Modem_harness_fire_tick(500u);
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 0u);                /* full: the same frame goes out later */
    Modem_harness_to_radio_set_full(false);
    for (uint32_t i = 0; i < 20u; i++) {
        Modem_harness_fire_tick(1000u + 500u * i);
    }
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 8u);
    WF_TEST_CHECK(Modem_harness_to_radio_at(0)->seq == 0u && Modem_harness_to_radio_at(7)->seq == 7u);
}

/* A damaged frame is counted and fails the run through the verdict; the stop itself succeeds. */
static void test_damaged_frame_fails_the_run(void)
{
    Frame back;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_total_frames(1u), WF_OK);
    set_mode(1u, 1u);
    Modem_harness_fire_tick(500u);
    WF_TEST_CHECK(Modem_harness_to_radio_count() == 1u);
    back = *Modem_harness_to_radio_at(0);
    back.payload[back.payload_len - 1u] ^= 0x01u;
    Modem_harness_inject_from_radio(&back);
    WF_TEST_CHECK(Modem_harness_stop_requested());
    WF_TEST_CHECK(Modem_get_frames_ok(Modem_harness_self()) == 0u);
    text_is("done with errors");
    WF_TEST_STATUS(Modem_harness_stop(), WF_OK);
    {
        char reason[WF_RESULT_REASON_MAX];

        WF_TEST_CHECK(Modem_harness_result(reason, sizeof reason) == WF_RESULT_FAILED);
        WF_TEST_CHECK(strcmp(reason, "Modem: frames came back corrupted") == 0);
    }
}

/* Stopped from outside before every frame came back: the stop succeeds (also in the middle
 * of a run, to be started again), and only the release reports the incomplete run. */
static void test_incomplete_run_fails_at_release_not_at_stop(void)
{
    char reason[WF_RESULT_REASON_MAX];

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Modem_harness_configure_total_frames(20u), WF_OK);
    set_mode(1u, 1u);
    Modem_harness_fire_tick(500u);
    WF_TEST_CHECK(Modem_harness_to_radio_count() > 0u);
    WF_TEST_STATUS(Modem_harness_component_stop(), WF_OK);
    WF_TEST_STATUS(Modem_harness_component_start(), WF_OK);
    WF_TEST_CHECK(Modem_harness_stops_refused() == 0u);
    WF_TEST_STATUS(Modem_harness_stop(), WF_OK);
    WF_TEST_CHECK(Modem_harness_result(NULL, 0u) == WF_RESULT_NONE);
    WF_TEST_STATUS(Modem_harness_release(), WF_OK);
    WF_TEST_CHECK(Modem_harness_result(reason, sizeof reason) == WF_RESULT_FAILED);
    WF_TEST_CHECK(strcmp(reason, "Modem: stopped before every frame came back (incomplete run)") == 0);
}

/* Operation reset_stats has no reply. */
static void test_reset_stats(void)
{
    ResetCmd cmd = {.reason = 1u};

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);
    Modem_harness_inject_mgmt_reset_stats(&cmd);
    Modem_harness_inject_mgmt_reset_stats(&cmd);
    WF_TEST_CHECK(Modem_get_resets(Modem_harness_self()) == 2u);
    WF_TEST_CHECK(Modem_harness_mgmt_set_mode_reply_count() == 0u);
}

void Modem_user_tests(void)
{
    Modem_harness_run("idle_until_set_mode", test_idle_until_set_mode);
    Modem_harness_run("frames_follow_the_properties", test_frames_follow_the_properties);
    Modem_harness_run("on_configure_refuses", test_on_configure_refuses);
    Modem_harness_run("complete_run", test_complete_run);
    Modem_harness_run("window_and_full_queue", test_window_and_full_queue);
    Modem_harness_run("damaged_frame_fails_the_run", test_damaged_frame_fails_the_run);
    Modem_harness_run("incomplete_run_fails_at_release_not_at_stop", test_incomplete_run_fails_at_release_not_at_stop);
    Modem_harness_run("reset_stats", test_reset_stats);
}
