/* Tests of the Transceiver host loopback model (library reference logic).
 *
 * Built into the test_Transceiver executable next to the generated checks and run by
 * `wf test` (ctest). The model's clock is replaced by a fixed value
 * (Transceiver_state.clock_override_ns), so every time below is exact and the tests do not
 * depend on host scheduling.
 */
#include <string.h>

#include "Transceiver_harness.h"
#include "Transceiver_logic.h"

#define T0 1000000000ull   /* 1 s of transceiver time */
#define US 1000ull
#define MS 1000000ull

static void set_clock(uint64_t ns)
{
    Transceiver_state_of(Transceiver_harness_self())->clock_override_ns = ns;
}

static void tick(uint64_t ns)
{
    set_clock(ns);
    Transceiver_harness_fire_gate(ns / 1000u);
}

static void create(uint32_t id, uint8_t direction, uint8_t when, uint64_t start_ns, uint64_t delay_ns, uint32_t length)
{
    XcvrBurstReq req;
    memset(&req, 0, sizeof req);
    req.burst_id = id;
    req.direction = direction;
    req.channel_mask = 1u;
    req.when = when;
    req.start_ns = start_ns;
    req.delay_ns = delay_ns;
    req.length_samples = length;
    req.tuning_preset = XCVR_NO_PRESET;
    Transceiver_harness_inject_burst_create(&req);
}

static const XcvrBurstAck *last_create_ack(void)
{
    uint32_t n = Transceiver_harness_burst_create_reply_count();
    return n == 0u ? NULL : Transceiver_harness_burst_create_reply_at(n - 1u);
}

static const XcvrError *last_error(void)
{
    uint32_t n = Transceiver_harness_errors_count();
    return n == 0u ? NULL : Transceiver_harness_errors_at(n - 1u);
}

static uint32_t events_of(uint8_t kind)
{
    uint32_t hits = 0u;
    for (uint32_t i = 0; i < Transceiver_harness_events_count(); i++) {
        if (Transceiver_harness_events_at(i)->kind == kind) {
            hits++;
        }
    }
    return hits;
}

static void send_block(uint32_t burst_id, uint32_t index)
{
    static XcvrSampleBlock blk;   /* static: large, and the harness runs in one thread */
    memset(&blk, 0, sizeof blk);
    blk.burst_id = burst_id;
    blk.block_seq = index;
    blk.first_sample = (uint64_t)index * 256u;
    blk.count = 256u;
    blk.iq[0] = (int16_t)(100 + index);
    blk.iq[511] = (int16_t)(-100 - (int16_t)index);
    Transceiver_harness_inject_tx0(&blk);
}

static void tune(uint16_t preset, uint8_t apply, uint64_t carrier, int32_t gain, uint32_t rate, uint32_t bw,
                 uint64_t at_ns)
{
    XcvrTuneReq req;
    memset(&req, 0, sizeof req);
    req.preset = preset;
    req.channel_mask = 1u;
    req.apply = apply;
    req.carrier_hz = carrier;
    req.gain_mdb = gain;
    req.sample_rate_hz = rate;
    req.bandwidth_hz = bw;
    req.apply_at_ns = at_ns;
    Transceiver_harness_inject_tuning_tune(&req);
}

static void up(void)
{
    WF_TEST_STATUS(Transceiver_harness_bring_up(), WF_OK);
    set_clock(T0);
}

/* ---- tuning ---------------------------------------------------------------------------- */
static void test_tune_quantises_and_applies(void)
{
    up();
    tune(2u, 0u, 915000600u, 12340, 2000000u, 200499u, 0u);
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_count() == 1u);
    const XcvrTuneAck *ack = Transceiver_harness_tuning_tune_reply_at(0);
    WF_TEST_CHECK(ack != NULL && ack->status == 0 && ack->preset == 2u);
    WF_TEST_CHECK(ack != NULL && ack->carrier_hz == 915001000u);   /* 1 kHz steps */
    WF_TEST_CHECK(ack != NULL && ack->gain_mdb == 12500);          /* 500 mdB steps */
    WF_TEST_CHECK(ack != NULL && ack->bandwidth_hz == 200000u && ack->sample_rate_hz == 2000000u);
    WF_TEST_CHECK(ack != NULL && ack->effective_ns == T0 + 100 * US);   /* tuning_duration_ns */
    WF_TEST_CHECK(events_of(XCVR_EV_TUNED) == 1u);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 1u && Transceiver_harness_gain_at(0)->gain_mdb == 12500);

    tune(3u, 0u, 2400000000u, 80000, 1000000u, 1000000u, 0u);      /* gain above the range */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(1)->gain_mdb == 73000);
}

static void test_tune_refuses_bad_values(void)
{
    up();
    tune(1u, 0u, 10u, 0, 1000000u, 0u, 0u);                          /* carrier below the range */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(0)->status == XCVR_ST_BAD_PARAM);
    WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_BAD_PARAM);
    tune(XCVR_MAX_PRESETS, 0u, 100000000u, 0, 1000000u, 0u, 0u);     /* no such preset */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(1)->status == XCVR_ST_BAD_PARAM);
    tune(1u, 0u, 100000000u, 0, 70000000u, 0u, 0u);                  /* rate above the range */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(2)->status == XCVR_ST_BAD_PARAM);
    WF_TEST_CHECK(events_of(XCVR_EV_TUNED) == 0u);
}

static void test_timed_and_late_tuning(void)
{
    up();
    tune(1u, 1u, 100000000u, 1000, 1000000u, 0u, T0 + 5 * MS);
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(0)->status == 0);
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(0)->effective_ns == T0 + 5 * MS + 100 * US);
    tick(T0 + 4 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TUNED) == 0u);
    tick(T0 + 5 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TUNED) == 1u);

    tune(1u, 1u, 100000000u, 1000, 1000000u, 0u, T0);                 /* in the past now */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(1)->status == XCVR_ST_LATE);
    WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_LATE_TUNING);
    WF_TEST_CHECK(last_error() != NULL && last_error()->detail == 5 * MS);
    WF_TEST_CHECK(Transceiver_get_late_requests(Transceiver_harness_self()) == 1u);
}

static void test_gain_lock_is_reported(void)
{
    XcvrGainLock lock;
    up();
    memset(&lock, 0, sizeof lock);
    lock.channel_mask = 1u;
    lock.lock = true;
    Transceiver_harness_inject_tuning_lock_gain(&lock);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 1u && Transceiver_harness_gain_at(0)->locked);
    WF_TEST_CHECK(Transceiver_harness_gain_at(0)->from_ns == T0);
}

/* ---- bursts ---------------------------------------------------------------------------- */
static void test_now_relative_and_absolute_bursts(void)
{
    up();
    create(1u, 0u, XCVR_WHEN_NOW, 0u, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == T0 + 1 * MS);
    create(2u, 0u, XCVR_WHEN_RELATIVE, 0u, 500 * US, 512u);              /* 512 samples at 1 MHz */
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == T0 + 1 * MS + 512 * US + 500 * US);
    create(3u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == T0 + 10 * MS);
    create(4u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS + 100 * US, 0u, 512u);   /* overlaps burst 3 */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_OVERLAP);
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_OVERLAP && last_error()->detail == 3u);
    create(5u, 1u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS + 100 * US, 0u, 512u);   /* receive: other direction */
    WF_TEST_CHECK(last_create_ack()->status == 0);
    create(6u, 0u, XCVR_WHEN_STROBED, 0u, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_UNSUPPORTED && last_error()->code == XCVR_ERR_UNSUPPORTED);
    create(3u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 50 * MS, 0u, 512u);           /* id already live */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BAD_PARAM);
}

static void test_half_duplex_refuses_transmit_during_receive(void)
{
    up();
    Transceiver_set_full_duplex(Transceiver_harness_self(), false);     /* a half-duplex front end */
    create(30u, 1u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
    create(31u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS + 100 * US, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_OVERLAP && last_error()->detail == 30u);
    create(32u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS + 512 * US, 0u, 512u);   /* right after it: allowed */
    WF_TEST_CHECK(last_create_ack()->status == 0);
}

static void test_late_burst_is_refused_and_reported(void)
{
    up();
    create(7u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 500 * US, 0u, 512u);          /* inside the 1 ms lead time */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_LATE);
    WF_TEST_CHECK(Transceiver_harness_errors_count() == 1u);
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_LATE_START && last_error()->burst_id == 7u);
    WF_TEST_CHECK(last_error()->time_ns == T0 && last_error()->detail == 500 * US);
    WF_TEST_CHECK(Transceiver_get_late_requests(Transceiver_harness_self()) == 1u);
    WF_TEST_STATUS(Transceiver_harness_configure_min_lead_time_ns(100000u), WF_OK);   /* 100 us lead */
    create(8u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 500 * US, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
}

static void test_blocks_loop_back_with_exact_stamps(void)
{
    up();
    create(9u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    send_block(9u, 0u);
    send_block(9u, 1u);
    tick(T0 + 2 * MS + 19 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 1u);
    tick(T0 + 2 * MS + 20 * US);                                          /* air time + loopback delay */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 1u);
    const XcvrSampleBlock *rx = Transceiver_harness_rx0_at(0);
    WF_TEST_CHECK(rx != NULL && rx->time_ns == T0 + 2 * MS + 20 * US);
    WF_TEST_CHECK(rx != NULL && rx->flags == (XCVR_FLAG_BURST_START | XCVR_FLAG_TIME_VALID));
    WF_TEST_CHECK(rx != NULL && rx->iq[0] == 100 && rx->iq[511] == -100 && rx->count == 256u);
    tick(T0 + 2 * MS + 300 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 2u);
    rx = Transceiver_harness_rx0_at(1);
    WF_TEST_CHECK(rx != NULL && rx->time_ns == T0 + 2 * MS + 256 * US + 20 * US && rx->first_sample == 256u);
    WF_TEST_CHECK(rx != NULL && (rx->flags & XCVR_FLAG_BURST_END) != 0u);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 0u);
    tick(T0 + 2 * MS + 512 * US);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u);
    WF_TEST_CHECK(Transceiver_get_rx_blocks(Transceiver_harness_self()) == 2u);
    WF_TEST_CHECK(Transceiver_get_bursts_done(Transceiver_harness_self()) == 1u);
}

static void test_late_block_is_an_underflow(void)
{
    up();
    create(10u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    set_clock(T0 + 3 * MS);
    send_block(10u, 1u);                                                  /* air time T0 + 2.256 ms */
    WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_UNDERFLOW);
    WF_TEST_CHECK(last_error() != NULL && last_error()->detail == 744 * US);
    WF_TEST_CHECK(Transceiver_get_tx_underflows(Transceiver_harness_self()) == 1u);
    tick(T0 + 4 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);
    send_block(77u, 0u);                                                  /* no such burst */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_UNKNOWN_BURST);
}

static void test_radio_silence(void)
{
    XcvrSilence sil;
    up();
    create(11u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 512u);
    send_block(11u, 0u);
    memset(&sil, 0, sizeof sil);
    sil.on = true;
    Transceiver_harness_inject_mgmt_silence(&sil);
    WF_TEST_CHECK(events_of(XCVR_EV_SILENCE_ON) == 1u);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 1u);   /* held block dropped */
    create(12u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 20 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_SILENCED && last_error()->code == XCVR_ERR_SILENCED);
    create(13u, 1u, XCVR_WHEN_ABSOLUTE, T0 + 20 * MS, 0u, 512u);          /* receiving is still allowed */
    WF_TEST_CHECK(last_create_ack()->status == 0);
    send_block(11u, 1u);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 2u);
    tick(T0 + 6 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);
    sil.on = false;
    Transceiver_harness_inject_mgmt_silence(&sil);
    WF_TEST_CHECK(events_of(XCVR_EV_SILENCE_OFF) == 1u);
    create(14u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 30 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
}

static void test_reset_aborts_everything(void)
{
    XcvrReset rst;
    up();
    create(15u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    send_block(15u, 0u);
    tick(T0 + 2 * MS + 1 * US);                                           /* started, block still held */
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 1u);
    memset(&rst, 0, sizeof rst);
    Transceiver_harness_inject_mgmt_reset(&rst);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 1u && events_of(XCVR_EV_TX_STOPPED) == 1u);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 1u);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);
    create(16u, 0u, XCVR_WHEN_RELATIVE, 0u, 0u, 512u);                    /* no previous burst after reset */
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == T0 + 3 * MS + 1 * MS);
}

static void test_stop_bounds_or_ends_a_burst(void)
{
    XcvrBurstStop stop;
    up();
    create(17u, 1u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 0u);             /* open receive burst */
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_RX_STARTED) == 1u);
    memset(&stop, 0, sizeof stop);
    stop.burst_id = 17u;
    Transceiver_harness_inject_burst_stop(&stop);
    WF_TEST_CHECK(Transceiver_harness_burst_stop_reply_count() == 1u);
    WF_TEST_CHECK(Transceiver_harness_burst_stop_reply_at(0)->status == 0);
    WF_TEST_CHECK(events_of(XCVR_EV_RX_STOPPED) == 1u);

    create(18u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS, 0u, 0u);            /* open transmit burst */
    stop.burst_id = 18u;
    stop.after_samples = 1000u;                                           /* 1 ms at 1 MHz */
    Transceiver_harness_inject_burst_stop(&stop);
    WF_TEST_CHECK(Transceiver_harness_burst_stop_reply_at(1)->planned_start_ns == T0 + 11 * MS);
    tick(T0 + 10 * MS);
    tick(T0 + 11 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u);

    stop.burst_id = 99u;
    Transceiver_harness_inject_burst_stop(&stop);
    WF_TEST_CHECK(Transceiver_harness_burst_stop_reply_at(2)->status == XCVR_ST_UNKNOWN);
}

static void test_time_access(void)
{
    XcvrTimeQuery q;
    up();
    memset(&q, 0, sizeof q);
    Transceiver_harness_inject_time_call(&q);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->valid);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->time_ns == T0);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->uncertainty_ns == 1000u);
    q.which = 1u;
    Transceiver_harness_inject_time_call(&q);
    WF_TEST_CHECK(!Transceiver_harness_time_call_reply_at(1)->valid);      /* no burst started yet */
    create(19u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    tick(T0 + 2 * MS + 5 * US);
    Transceiver_harness_inject_time_call(&q);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(2)->valid);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(2)->time_ns == T0 + 2 * MS);

    /* time_coupling 2: the transceiver timebase of the runtime follows terminal time. */
    wf_time terminal, xcvr;
    WF_TEST_STATUS(wf_time_now(WF_TB_TERMINAL, &terminal), WF_OK);
    WF_TEST_STATUS(wf_time_now(WF_TB_XCVR0, &xcvr), WF_OK);
    WF_TEST_CHECK(xcvr.ns >= terminal.ns && xcvr.ns - terminal.ns < 1000000000);
}

static void test_receive_queue_full_is_an_overflow(void)
{
    up();
    create(20u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 256u);
    send_block(20u, 0u);
    Transceiver_harness_rx0_set_full(true);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(Transceiver_get_rx_overflows(Transceiver_harness_self()) == 1u);
    WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_OVERFLOW);
    Transceiver_harness_rx0_set_full(false);
}

static void test_channel_group_state(void)
{
    Transceiver *self;
    up();
    self = Transceiver_harness_self();
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_IDLE);
    tune(1u, 0u, 100000000u, 0, 1000000u, 0u, 0u);                      /* settles at T0 + 100 us */
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_TUNING);
    WF_TEST_CHECK(Transceiver_get_rx_state(self) == XCVR_STATE_TUNING);
    tick(T0 + 100 * US);
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_IDLE);
    create(21u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    tick(T0 + 2 * MS);
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_PROCESSING);
    WF_TEST_CHECK(Transceiver_get_rx_state(self) == XCVR_STATE_IDLE);
    tick(T0 + 2 * MS + 512 * US);
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_IDLE);
}

void Transceiver_user_tests(void)
{
    Transceiver_harness_run("tune_quantises_and_applies", test_tune_quantises_and_applies);
    Transceiver_harness_run("tune_refuses_bad_values", test_tune_refuses_bad_values);
    Transceiver_harness_run("timed_and_late_tuning", test_timed_and_late_tuning);
    Transceiver_harness_run("gain_lock_is_reported", test_gain_lock_is_reported);
    Transceiver_harness_run("now_relative_and_absolute_bursts", test_now_relative_and_absolute_bursts);
    Transceiver_harness_run("half_duplex_refuses_transmit_during_receive", test_half_duplex_refuses_transmit_during_receive);
    Transceiver_harness_run("late_burst_is_refused_and_reported", test_late_burst_is_refused_and_reported);
    Transceiver_harness_run("blocks_loop_back_with_exact_stamps", test_blocks_loop_back_with_exact_stamps);
    Transceiver_harness_run("late_block_is_an_underflow", test_late_block_is_an_underflow);
    Transceiver_harness_run("radio_silence", test_radio_silence);
    Transceiver_harness_run("reset_aborts_everything", test_reset_aborts_everything);
    Transceiver_harness_run("stop_bounds_or_ends_a_burst", test_stop_bounds_or_ends_a_burst);
    Transceiver_harness_run("time_access", test_time_access);
    Transceiver_harness_run("receive_queue_full_is_an_overflow", test_receive_queue_full_is_an_overflow);
    Transceiver_harness_run("channel_group_state", test_channel_group_state);
}
