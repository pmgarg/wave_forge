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

static const XcvrEvent *last_event_of(uint8_t kind)
{
    for (uint32_t i = Transceiver_harness_events_count(); i > 0u; i--) {
        const XcvrEvent *ev = Transceiver_harness_events_at(i - 1u);
        if (ev != NULL && ev->kind == kind) {
            return ev;
        }
    }
    static const XcvrEvent none;   /* a zero event, so a failed check does not crash the test */
    return &none;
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
    tune(XCVR_MAX_PRESETS, 0u, 100000000u, 0, 1000000u, 0u, 0u);     /* no such preset: declared range 0..7 */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(1)->status == XCVR_ST_BAD_PARAM);
    WF_TEST_CHECK(Transceiver_harness_out_of_range_messages() == 1u);  /* refused by the generated check */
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
    create(6u, 0u, XCVR_WHEN_STROBED, 0u, 0u, 512u);                    /* start known at the strobe */
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == 0u);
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
    /* one packet per block at the default packet length: also the last packet of its block */
    WF_TEST_CHECK(rx != NULL && rx->flags == (XCVR_FLAG_BURST_START | XCVR_FLAG_TIME_VALID | XCVR_FLAG_LAST_PACKET));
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
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 0u);                        /* RESETTING for 10 us */
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_RESETTING);
    WF_TEST_CHECK(Transceiver_get_rx_state(Transceiver_harness_self()) == XCVR_STATE_RESETTING);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 1u);
    create(25u, 1u, XCVR_WHEN_ABSOLUTE, T0 + 50 * MS, 0u, 512u);          /* refused while resetting */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BUSY && last_error()->code == XCVR_ERR_BUSY);
    tick(T0 + 2 * MS + 10 * US);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 0u);
    tick(T0 + 2 * MS + 11 * US);                                          /* reset done */
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 1u);
    WF_TEST_CHECK(last_event_of(XCVR_EV_RESET)->time_ns == T0 + 2 * MS + 11 * US);
    WF_TEST_CHECK(last_event_of(XCVR_EV_RESET)->channel_mask == 0x01u);
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_IDLE);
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
    WF_TEST_CHECK(last_error() != NULL && last_error()->detail == 1u);    /* packets lost: the whole block */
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

/* ---- second slice: strobes, channels, state machine, error policy, AGC ------------------- */
static void create_on(uint32_t id, uint8_t direction, uint8_t mask, uint8_t when, uint64_t start_ns,
                      uint64_t delay_ns, uint32_t length)
{
    XcvrBurstReq req;
    memset(&req, 0, sizeof req);
    req.burst_id = id;
    req.direction = direction;
    req.channel_mask = mask;
    req.when = when;
    req.start_ns = start_ns;
    req.delay_ns = delay_ns;
    req.length_samples = length;
    req.tuning_preset = XCVR_NO_PRESET;
    Transceiver_harness_inject_burst_create(&req);
}

static void strobe(uint8_t mask, uint64_t time_ns)
{
    XcvrStrobe st;
    memset(&st, 0, sizeof st);
    st.channel_mask = mask;
    st.time_ns = time_ns;
    Transceiver_harness_inject_mgmt_strobe(&st);
}

/* A block of channel ch whose every I and Q sample is +-peak (the level the AGC sees). */
static void send_block_on(uint32_t burst_id, uint8_t ch, uint32_t index, int16_t peak)
{
    static XcvrSampleBlock blk;
    memset(&blk, 0, sizeof blk);
    blk.channel = ch;
    blk.burst_id = burst_id;
    blk.block_seq = index;
    blk.first_sample = (uint64_t)index * 256u;
    blk.count = 256u;
    for (uint32_t i = 0; i < 512u; i++) {
        blk.iq[i] = (int16_t)((i & 1u) != 0u ? -peak : peak);
    }
    blk.iq[0] = (int16_t)(peak - (int16_t)ch);   /* marks the channel, not above the peak */
    Transceiver_harness_inject_tx0(&blk);
}

static uint32_t errors_of(uint16_t code)
{
    uint32_t hits = 0u;
    for (uint32_t i = 0; i < Transceiver_harness_errors_count(); i++) {
        if (Transceiver_harness_errors_at(i)->code == code) {
            hits++;
        }
    }
    return hits;
}

static void test_strobed_burst_starts_at_strobe_plus_delay(void)
{
    XcvrTimeQuery q;
    up();
    create(40u, 0u, XCVR_WHEN_STROBED, 0u, 2 * MS, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == 0u);
    send_block(40u, 0u);                                                  /* no start yet: not accepted */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_UNKNOWN_BURST);
    tick(T0 + 1 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 0u);
    strobe(0x01u, 0u);                                                    /* now: T0 + 1 ms */
    WF_TEST_CHECK(events_of(XCVR_EV_STROBE) == 1u && last_event_of(XCVR_EV_STROBE)->time_ns == T0 + 1 * MS);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 1u);
    send_block(40u, 0u);
    send_block(40u, 1u);
    tick(T0 + 3 * MS - 1u);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 0u);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 1u && last_event_of(XCVR_EV_TX_STARTED)->time_ns == T0 + 3 * MS);
    tick(T0 + 3 * MS + 20 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 1u && Transceiver_harness_rx0_at(0)->time_ns == T0 + 3 * MS + 20 * US);
    memset(&q, 0, sizeof q);
    q.which = 2u;                                                         /* time of the last strobe */
    Transceiver_harness_inject_time_call(&q);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->valid);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->time_ns == T0 + 1 * MS);
    create(41u, 0u, XCVR_WHEN_RELATIVE, 0u, 2 * MS, 512u);                /* relative to the strobed one */
    WF_TEST_CHECK(last_create_ack()->status == 0 && last_create_ack()->planned_start_ns == T0 + 5 * MS + 512 * US);
}

static void test_strobe_capture_time_late_and_future(void)
{
    up();
    create(42u, 0u, XCVR_WHEN_STROBED, 0u, 2 * MS, 256u);
    strobe(0x01u, T0 + 1u);                                               /* in the future: refused */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_BAD_PARAM && last_error()->detail == 1u);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 0u && events_of(XCVR_EV_STROBE) == 0u);
    strobe(0x01u, T0 - 500 * US);                                         /* captured 500 us ago */
    tick(T0 + 1500 * US);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 1u && last_event_of(XCVR_EV_TX_STARTED)->time_ns == T0 + 1500 * US);

    create(43u, 1u, XCVR_WHEN_STROBED, 0u, 10 * US, 256u);               /* receive, 10 us after the strobe */
    set_clock(T0 + 2 * MS);
    strobe(0x00u, T0 + 2 * MS - 20 * US);                                 /* captured 20 us ago: too late */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_LATE_START && last_error()->burst_id == 43u);
    WF_TEST_CHECK(last_error()->detail == 10 * US);
    WF_TEST_CHECK(Transceiver_get_late_requests(Transceiver_harness_self()) == 1u);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_RX_STARTED) == 0u);
}

static void test_strobe_matches_channels_and_overlap(void)
{
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(2u), WF_OK);
    create_on(44u, 0u, 0x02u, XCVR_WHEN_STROBED, 0u, 2 * MS, 512u);       /* waits on channel 1 */
    strobe(0x01u, 0u);                                                    /* a strobe on channel 0 only */
    tick(T0 + 5 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 0u);
    create_on(45u, 0u, 0x02u, XCVR_WHEN_ABSOLUTE, T0 + 7 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
    strobe(0x02u, 0u);                                                    /* 44 would start at 7 ms: overlap */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_OVERLAP && last_error()->burst_id == 44u);
    WF_TEST_CHECK(last_error()->detail == 45u);
    tick(T0 + 8 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 1u && last_event_of(XCVR_EV_TX_STARTED)->burst_id == 45u);
}

static void test_strobe_timeout_and_stop_while_waiting(void)
{
    XcvrBurstStop stop;
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_strobe_timeout_ns(5000000u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_strobe_timeout_ns(999u), WF_INVALID);   /* below the range */
    create(46u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 512u);
    tick(T0 + 5 * MS - 1u);
    WF_TEST_CHECK(errors_of(XCVR_ERR_STROBE_TIMEOUT) == 0u);
    tick(T0 + 5 * MS);
    WF_TEST_CHECK(errors_of(XCVR_ERR_STROBE_TIMEOUT) == 1u && last_error()->burst_id == 46u);
    WF_TEST_CHECK(last_error()->time_ns == T0 + 5 * MS && last_error()->detail == 5 * MS);
    WF_TEST_CHECK(Transceiver_get_strobe_timeouts(Transceiver_harness_self()) == 1u);
    strobe(0x01u, 0u);                                                    /* too late for 46 */
    tick(T0 + 10 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 0u);
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_IDLE);   /* report only */

    create(47u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 512u);
    memset(&stop, 0, sizeof stop);
    stop.burst_id = 47u;
    stop.after_samples = 100u;                                            /* any stop cancels a waiting burst */
    Transceiver_harness_inject_burst_stop(&stop);
    WF_TEST_CHECK(Transceiver_harness_burst_stop_reply_at(0)->status == 0);
    strobe(0x01u, 0u);
    tick(T0 + 20 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STARTED) == 0u && errors_of(XCVR_ERR_STROBE_TIMEOUT) == 1u);
}

static void test_periodic_strobe_source(void)
{
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_strobe_period_ns(10000000u), WF_OK);   /* every 10 ms */
    tick(T0);                                                             /* next strobe: T0 + 10 ms */
    create(48u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 256u);
    tick(T0 + 10 * MS - 1u);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 0u);
    tick(T0 + 10 * MS);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 1u);
    WF_TEST_CHECK(last_event_of(XCVR_EV_STROBE)->time_ns == T0 + 10 * MS);
    tick(T0 + 11 * MS);
    WF_TEST_CHECK(last_event_of(XCVR_EV_TX_STARTED)->time_ns == T0 + 11 * MS);
    create(49u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 256u);
    tick(T0 + 30 * MS + 500 * US);                                        /* serviced late: the strobe of 30 ms */
    WF_TEST_CHECK(last_event_of(XCVR_EV_STROBE)->time_ns == T0 + 30 * MS);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 2u);   /* the one of 20 ms was skipped */
    tick(T0 + 31 * MS);
    WF_TEST_CHECK(last_event_of(XCVR_EV_TX_STARTED)->burst_id == 49u);
    WF_TEST_CHECK(last_event_of(XCVR_EV_TX_STARTED)->time_ns == T0 + 31 * MS);
    WF_TEST_CHECK(events_of(XCVR_EV_STROBE) == 2u);
    create(59u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 256u);
    tick(T0 + 45 * MS);                                                   /* serviced 5 ms after the strobe of 40 ms */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_LATE_START && last_error()->burst_id == 59u);
    WF_TEST_CHECK(last_error()->detail == 4 * MS && events_of(XCVR_EV_STROBE) == 2u);   /* started nothing: no event */
    WF_TEST_STATUS(Transceiver_harness_configure_strobe_period_ns(0u), WF_OK);           /* off */
    create(69u, 0u, XCVR_WHEN_STROBED, 0u, 1 * MS, 256u);
    tick(T0 + 60 * MS);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 3u);
}

static void test_two_by_two_channels(void)
{
    Transceiver *self;
    up();
    self = Transceiver_harness_self();
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(5u), WF_INVALID);   /* range 1..4, generated check */
    WF_TEST_STATUS(Transceiver_harness_configure_rx_channels(0u), WF_INVALID);
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(2u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_rx_channels(2u), WF_OK);
    create_on(50u, 0u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
    create_on(51u, 0u, 0x02u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);   /* same time, other channel */
    WF_TEST_CHECK(last_create_ack()->status == 0);
    create_on(52u, 0u, 0x03u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS + 100 * US, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_OVERLAP && last_error()->detail == 50u);
    create_on(53u, 0u, 0x04u, XCVR_WHEN_ABSOLUTE, T0 + 9 * MS, 0u, 512u);  /* channel 2 does not exist */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BAD_PARAM);
    create_on(54u, 0u, 0x00u, XCVR_WHEN_ABSOLUTE, T0 + 9 * MS, 0u, 512u);  /* no channel */
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BAD_PARAM);
    create_on(55u, 1u, 0x03u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);  /* receive on both */
    WF_TEST_CHECK(last_create_ack()->status == 0);

    send_block_on(50u, 1u, 0u, 2000);                                     /* burst 50 is on channel 0 only */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_BAD_PARAM && last_error()->channel_mask == 0x02u);
    send_block_on(50u, 0u, 0u, 2000);
    send_block_on(51u, 1u, 0u, 2000);
    tick(T0 + 2 * MS);
    WF_TEST_CHECK(Transceiver_get_channel_states(self) == 0x00220022u);  /* tx 0,1 and rx 0,1 processing */
    WF_TEST_CHECK(Transceiver_get_tx_state(self) == XCVR_STATE_PROCESSING);
    tick(T0 + 2 * MS + 20 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 2u);
    const XcvrSampleBlock *a = Transceiver_harness_rx0_at(0);
    const XcvrSampleBlock *b = Transceiver_harness_rx0_at(1);
    WF_TEST_CHECK(a != NULL && b != NULL && a->channel != b->channel);
    WF_TEST_CHECK(a != NULL && a->time_ns == T0 + 2 * MS + 20 * US && a->iq[0] == (int16_t)(2000 - a->channel));
    WF_TEST_CHECK(b != NULL && b->time_ns == T0 + 2 * MS + 20 * US && b->iq[0] == (int16_t)(2000 - b->channel));
    WF_TEST_CHECK(a != NULL && b != NULL && ((a->channel == 0u && a->burst_id == 50u) || (a->channel == 1u && a->burst_id == 51u)));
    tick(T0 + 2 * MS + 512 * US);
    WF_TEST_CHECK(Transceiver_get_channel_states(self) == 0x00000000u);
}

static void test_transmit_channel_without_receive_peer(void)
{
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(2u), WF_OK); /* rx_channels stays 1 */
    create_on(56u, 0u, 0x02u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 256u);
    send_block_on(56u, 1u, 0u, 2000);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(Transceiver_get_tx_blocks(Transceiver_harness_self()) == 1u);   /* on air */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);                         /* not returned */
    WF_TEST_CHECK(Transceiver_harness_errors_count() == 0u);
}

/* Kind 9 events of one direction and channel, in order. */
static uint32_t state_trace(uint8_t direction, uint8_t mask, uint8_t *out, uint32_t max)
{
    uint32_t n = 0u;
    for (uint32_t i = 0; i < Transceiver_harness_events_count() && n < max; i++) {
        const XcvrEvent *ev = Transceiver_harness_events_at(i);
        if (ev->kind == XCVR_EV_STATE && ev->direction == direction && ev->channel_mask == mask) {
            out[n++] = ev->state;
        }
    }
    return n;
}

static void test_channel_state_events(void)
{
    XcvrReset rst;
    uint8_t tr[16];
    up();
    tune(1u, 0u, 100000000u, 0, 1000000u, 0u, 0u);                       /* TUNING until T0 + 100 us */
    tick(T0 + 100 * US);
    create(57u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    tick(T0 + 2 * MS);
    WF_TEST_CHECK(last_event_of(XCVR_EV_STATE)->time_ns == T0 + 2 * MS);
    tick(T0 + 2 * MS + 512 * US);
    memset(&rst, 0, sizeof rst);
    Transceiver_harness_inject_mgmt_reset(&rst);
    tick(T0 + 2 * MS + 512 * US + 10 * US);
    uint32_t n = state_trace(0u, 0x01u, tr, 16u);
    WF_TEST_CHECK(n == 6u);
    WF_TEST_CHECK(n == 6u && tr[0] == XCVR_STATE_TUNING && tr[1] == XCVR_STATE_IDLE && tr[2] == XCVR_STATE_PROCESSING &&
                  tr[3] == XCVR_STATE_IDLE && tr[4] == XCVR_STATE_RESETTING && tr[5] == XCVR_STATE_IDLE);
    n = state_trace(1u, 0x01u, tr, 16u);                                  /* receive: no burst */
    WF_TEST_CHECK(n == 4u && tr[0] == XCVR_STATE_TUNING && tr[1] == XCVR_STATE_IDLE &&
                  tr[2] == XCVR_STATE_RESETTING && tr[3] == XCVR_STATE_IDLE);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 1u);
}

static void test_reset_without_duration_is_immediate(void)
{
    XcvrReset rst;
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_reset_duration_ns(0u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_reset_duration_ns(100000001u), WF_INVALID);
    memset(&rst, 0, sizeof rst);
    Transceiver_harness_inject_mgmt_reset(&rst);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 1u && last_event_of(XCVR_EV_RESET)->time_ns == T0);
    WF_TEST_CHECK(events_of(XCVR_EV_STATE) == 0u);                        /* never RESETTING */
    create(58u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
}

static void test_policy_report_only_by_default(void)
{
    up();
    create(60u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 768u);
    send_block(60u, 0u);
    set_clock(T0 + 2 * MS + 300 * US);
    send_block(60u, 1u);                                                  /* late: underflow */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_UNDERFLOW);
    send_block(60u, 2u);                                                  /* the burst goes on */
    tick(T0 + 2 * MS + 300 * US);
    WF_TEST_CHECK(Transceiver_get_policy_actions(Transceiver_harness_self()) == 0u);
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_PROCESSING);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 2u);
    /* value 3 is not a reaction: treated as report only */
    WF_TEST_STATUS(Transceiver_harness_configure_error_policy(3u << 2), WF_OK);
    create(61u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 512u);
    set_clock(T0 + 5 * MS + 300 * US);
    send_block(61u, 1u);
    WF_TEST_CHECK(Transceiver_get_policy_actions(Transceiver_harness_self()) == 0u);
    WF_TEST_STATUS(Transceiver_harness_configure_error_policy(4194304u), WF_INVALID);   /* above the range */
}

static void test_policy_stop_burst_on_underflow(void)
{
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_error_policy(XCVR_POLICY_STOP_BURST << 2), WF_OK);   /* code 2 */
    create(62u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 768u);
    send_block(62u, 2u);                                                  /* held, due at 2.512 ms */
    tick(T0 + 2 * MS + 300 * US);
    send_block(62u, 0u);                                                  /* late: underflow -> stop */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_UNDERFLOW);
    WF_TEST_CHECK(Transceiver_get_policy_actions(Transceiver_harness_self()) == 1u);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u && last_event_of(XCVR_EV_TX_STOPPED)->time_ns == T0 + 2 * MS + 300 * US);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 1u);   /* the held block */
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_IDLE);
    send_block(62u, 1u);                                                  /* the burst is gone */
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_UNKNOWN_BURST);
    tick(T0 + 4 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);
}

static void test_policy_reset_channel_on_underflow(void)
{
    up();
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(2u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_error_policy(XCVR_POLICY_RESET_CHANNEL << 2), WF_OK);
    create_on(63u, 0u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    create_on(64u, 0u, 0x02u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    tick(T0 + 2 * MS + 300 * US);
    send_block_on(63u, 0u, 0u, 2000);                                     /* underflow on channel 0 */
    WF_TEST_CHECK(Transceiver_get_policy_actions(Transceiver_harness_self()) == 1u);
    WF_TEST_CHECK((Transceiver_get_channel_states(Transceiver_harness_self()) & 0xFFu) == 0x23u);   /* ch1 on, ch0 resetting */
    create_on(65u, 0u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 9 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BUSY);
    create_on(66u, 1u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 9 * MS, 0u, 512u);  /* receive side is not reset */
    WF_TEST_CHECK(last_create_ack()->status == 0);
    tick(T0 + 2 * MS + 310 * US);
    WF_TEST_CHECK(events_of(XCVR_EV_RESET) == 1u && last_event_of(XCVR_EV_RESET)->channel_mask == 0x01u);
    create_on(65u, 0u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 9 * MS, 0u, 512u);
    WF_TEST_CHECK(last_create_ack()->status == 0);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u && last_event_of(XCVR_EV_TX_STOPPED)->burst_id == 63u);
}

static void test_policy_on_overflow_and_strobe_timeout(void)
{
    up();
    /* code 3 (overflow) stops the burst, code 10 (strobe timeout) resets the channel */
    WF_TEST_STATUS(Transceiver_harness_configure_error_policy((XCVR_POLICY_STOP_BURST << 4) |
                                                              (XCVR_POLICY_RESET_CHANNEL << 18)), WF_OK);
    create(67u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    send_block(67u, 0u);
    send_block(67u, 1u);
    Transceiver_harness_rx0_set_full(true);
    tick(T0 + 2 * MS + 20 * US);
    Transceiver_harness_rx0_set_full(false);
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_OVERFLOW || errors_of(XCVR_ERR_OVERFLOW) == 1u);
    WF_TEST_CHECK(events_of(XCVR_EV_TX_STOPPED) == 1u && Transceiver_get_policy_actions(Transceiver_harness_self()) == 1u);
    tick(T0 + 3 * MS);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 0u);                 /* the second block went with the burst */

    WF_TEST_STATUS(Transceiver_harness_configure_strobe_timeout_ns(1000000u), WF_OK);
    create(68u, 1u, XCVR_WHEN_STROBED, 0u, 0u, 512u);
    tick(T0 + 4 * MS);                                                    /* timeout -> reset receive channel 0 */
    WF_TEST_CHECK(errors_of(XCVR_ERR_STROBE_TIMEOUT) == 1u);
    WF_TEST_CHECK(Transceiver_get_rx_state(Transceiver_harness_self()) == XCVR_STATE_RESETTING);
    WF_TEST_CHECK(Transceiver_get_tx_state(Transceiver_harness_self()) == XCVR_STATE_IDLE);
    WF_TEST_CHECK(Transceiver_get_policy_actions(Transceiver_harness_self()) == 2u);
}

static void test_block_level_arithmetic(void)
{
    static XcvrSampleBlock blk;
    memset(&blk, 0, sizeof blk);
    blk.count = 256u;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == INT32_MIN);             /* silence */
    blk.iq[7] = -32768;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == 0);                     /* full scale */
    blk.iq[7] = 16384;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == -6020);                 /* -6.0206 dB */
    blk.iq[7] = -8192;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == -12041);
    blk.iq[7] = 1;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == -90309);
    blk.iq[7] = 23170;                                                    /* about 1/sqrt(2) of full scale */
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) >= -3011 && xcvr_block_level_mdbfs(&blk) <= -3009);
    blk.iq[600 % 512] = 30000;                                            /* only count * 2 samples count */
    blk.count = 1u;
    WF_TEST_CHECK(xcvr_block_level_mdbfs(&blk) == INT32_MIN);
    WF_TEST_CHECK(xcvr_log2_q16(1u) == 0 && xcvr_log2_q16(2u) == 65536 && xcvr_log2_q16(0x80000000u) == 31 * 65536);
}

static const XcvrGainReport *last_gain(void)
{
    uint32_t n = Transceiver_harness_gain_count();
    return n == 0u ? NULL : Transceiver_harness_gain_at(n - 1u);
}

static void test_agc_attack_decay_and_lock(void)
{
    XcvrGainLock lock;
    Transceiver *self;
    up();
    self = Transceiver_harness_self();
    tune(1u, 0u, 100000000u, 30000, 1000000u, 0u, 0u);                   /* gain 30 dB */
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 1u && last_gain()->gain_mdb == 30000);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_enabled(true), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_target_mdbfs(1), WF_INVALID);
    create(70u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 0u);             /* open burst */
    send_block_on(70u, 0u, 0u, 16384);                                    /* -6.02 dBFS */
    send_block_on(70u, 0u, 1u, 16384);
    send_block_on(70u, 0u, 2u, 16384);
    tick(T0 + 2 * MS + 20 * US);
    /* level -6020 + 30000 - 30000 = -6020; target -12000: down by the attack (3000) */
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 2u && last_gain()->gain_mdb == 27000);
    WF_TEST_CHECK(last_gain()->from_ns == T0 + 2 * MS + 20 * US && !last_gain()->locked && last_gain()->channel == 0u);
    tick(T0 + 2 * MS + 276 * US);                                         /* -9020: down by the rest, 2980 */
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 3u && last_gain()->gain_mdb == 24020);
    tick(T0 + 2 * MS + 532 * US);                                         /* on target: no change */
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 3u);
    send_block_on(70u, 0u, 3u, 4096);                                     /* -18.06 dBFS: up by the decay */
    tick(T0 + 2 * MS + 788 * US);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 4u && last_gain()->gain_mdb == 24520);
    WF_TEST_CHECK(Transceiver_get_agc_changes(self) == 3u);

    memset(&lock, 0, sizeof lock);
    lock.channel_mask = 0x01u;
    lock.lock = true;                                                     /* the lock wins over the AGC */
    Transceiver_harness_inject_tuning_lock_gain(&lock);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 5u && last_gain()->locked && last_gain()->gain_mdb == 24520);
    send_block_on(70u, 0u, 4u, 4096);
    tick(T0 + 2 * MS + 1044 * US);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 5u && Transceiver_get_agc_changes(self) == 3u);
    tune(2u, 0u, 100000000u, 50000, 1000000u, 0u, 0u);                   /* tuning keeps a locked gain */
    WF_TEST_CHECK(last_gain()->gain_mdb == 24520 && last_gain()->locked);
    lock.lock = false;
    Transceiver_harness_inject_tuning_lock_gain(&lock);
    send_block_on(70u, 0u, 5u, 4096);
    tick(T0 + 2 * MS + 1300 * US);
    WF_TEST_CHECK(Transceiver_get_agc_changes(self) == 4u && last_gain()->gain_mdb == 25020);
}

static void test_agc_limits_disabled_and_per_channel(void)
{
    Transceiver *self;
    up();
    self = Transceiver_harness_self();
    WF_TEST_STATUS(Transceiver_harness_configure_tx_channels(2u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_rx_channels(2u), WF_OK);
    tune(1u, 0u, 100000000u, 1000, 1000000u, 0u, 0u);                    /* gain 1 dB on both channels */
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 2u);
    create_on(71u, 0u, 0x03u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 0u);
    send_block_on(71u, 1u, 0u, 32767);                                   /* AGC off: nothing changes */
    tick(T0 + 2 * MS + 20 * US);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 2u && Transceiver_get_agc_changes(self) == 0u);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_enabled(true), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_attack_mdb(30000u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_target_mdbfs(-60000), WF_OK);
    send_block_on(71u, 1u, 1u, 32767);                                    /* -29 dB is above -60: down, clamped at 0 */
    tick(T0 + 2 * MS + 276 * US);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 3u && last_gain()->channel == 1u && last_gain()->gain_mdb == 0);
    send_block_on(71u, 1u, 2u, 32767);                                    /* already at the minimum */
    tick(T0 + 2 * MS + 532 * US);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 3u);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_decay_mdb(30000u), WF_OK);
    WF_TEST_STATUS(Transceiver_harness_configure_agc_target_mdbfs(0), WF_OK);
    send_block_on(71u, 0u, 3u, 1);                                        /* -90 dBFS on channel 0: up, max 73 dB */
    tick(T0 + 2 * MS + 788 * US);
    WF_TEST_CHECK(last_gain()->channel == 0u && last_gain()->gain_mdb == 31000);
    send_block_on(71u, 0u, 4u, 1);
    tick(T0 + 2 * MS + 1044 * US);
    send_block_on(71u, 0u, 5u, 1);
    tick(T0 + 2 * MS + 1300 * US);
    WF_TEST_CHECK(last_gain()->gain_mdb == 73000);                        /* clamped at max_gain_mdb */
}

/* ---- declared field ranges: enforced by the generated receive shim ---------------------- */
static void test_out_of_range_requests_are_answered(void)
{
    XcvrTimeQuery q;
    XcvrGainLock lock;
    XcvrStrobe st;
    static XcvrSampleBlock blk;
    up();
    create_on(80u, 2u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 512u);  /* direction 2: outside 0..1 */
    WF_TEST_CHECK(Transceiver_harness_out_of_range_messages() == 1u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BAD_PARAM && last_create_ack()->burst_id == 80u);
    WF_TEST_CHECK(last_error()->code == XCVR_ERR_BAD_PARAM && last_error()->burst_id == 80u);
    create_on(81u, 0u, 0x10u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 512u);  /* channel_mask above 15 */
    create_on(82u, 0u, 0x01u, 4u, T0 + 5 * MS, 0u, 512u);                  /* when 4 */
    WF_TEST_CHECK(Transceiver_harness_out_of_range_messages() == 3u);
    WF_TEST_CHECK(Transceiver_harness_burst_create_reply_count() == 3u);
    WF_TEST_CHECK(last_create_ack()->status == XCVR_ST_BAD_PARAM);
    create_on(80u, 0u, 0x01u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 512u);  /* in range: accepted */
    WF_TEST_CHECK(last_create_ack()->status == 0 && Transceiver_harness_out_of_range_messages() == 3u);

    tune(1u, 3u, 100000000u, 0, 1000000u, 0u, 0u);                       /* apply 3 */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(0)->status == XCVR_ST_BAD_PARAM);
    tune(1u, 0u, 100000000u, 0, 0u, 0u, 0u);                             /* sample rate 0 */
    WF_TEST_CHECK(Transceiver_harness_tuning_tune_reply_at(1)->status == XCVR_ST_BAD_PARAM);
    WF_TEST_CHECK(events_of(XCVR_EV_TUNED) == 0u && Transceiver_harness_out_of_range_messages() == 5u);

    memset(&q, 0, sizeof q);
    q.which = 3u;                                                         /* no such time */
    Transceiver_harness_inject_time_call(&q);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_count() == 1u && !Transceiver_harness_time_call_reply_at(0)->valid);
    WF_TEST_CHECK(Transceiver_harness_time_call_reply_at(0)->which == 3u);

    memset(&lock, 0, sizeof lock);
    lock.channel_mask = 0x20u;
    lock.lock = true;
    Transceiver_harness_inject_tuning_lock_gain(&lock);
    WF_TEST_CHECK(Transceiver_harness_gain_count() == 0u);               /* nothing locked */
    memset(&st, 0, sizeof st);
    st.channel_mask = 0x80u;
    Transceiver_harness_inject_mgmt_strobe(&st);
    WF_TEST_CHECK(Transceiver_get_strobes(Transceiver_harness_self()) == 0u);

    memset(&blk, 0, sizeof blk);
    blk.burst_id = 80u;
    blk.count = 257u;                                                     /* more than a block holds */
    Transceiver_harness_inject_tx0(&blk);
    blk.count = 256u;
    blk.channel = 4u;                                                     /* channel above 3 */
    Transceiver_harness_inject_tx0(&blk);
    WF_TEST_CHECK(Transceiver_get_tx_discarded(Transceiver_harness_self()) == 2u);
    WF_TEST_CHECK(Transceiver_harness_out_of_range_messages() == 10u);
    WF_TEST_CHECK(errors_of(XCVR_ERR_BAD_PARAM) == 10u);
}

/* ---- receive packets (TS-0008 RxPacketsLengthControl, XCVR-LAST) ---------------------- */
static void set_packet_length(uint32_t length)
{
    XcvrRxPacketLength req;
    memset(&req, 0, sizeof req);
    req.length = length;
    Transceiver_harness_inject_rx_packets_set_length(&req);
}

static const XcvrRxPacketAck *last_packet_ack(void)
{
    uint32_t n = Transceiver_harness_rx_packets_set_length_reply_count();
    return n == 0u ? NULL : Transceiver_harness_rx_packets_set_length_reply_at(n - 1u);
}

/* A block whose sample j of the burst is (I, Q) = (j + 1, -(j + 1)), count samples. */
static void send_ramp_block(uint32_t burst_id, uint32_t index, uint16_t count)
{
    static XcvrSampleBlock blk;
    memset(&blk, 0, sizeof blk);
    blk.burst_id = burst_id;
    blk.block_seq = index;
    blk.first_sample = (uint64_t)index * 256u;
    blk.count = count;
    for (uint32_t i = 0; i < 256u; i++) {
        const int16_t v = (int16_t)(blk.first_sample + i + 1u);
        blk.iq[2u * i] = v;
        blk.iq[2u * i + 1u] = (int16_t)-v;
    }
    Transceiver_harness_inject_tx0(&blk);
}

/* rx0 message `at` is the packet of `count` samples from burst sample `first`, stamped at
 * start + first / rate (1 MHz) + the loopback delay (20 us), with the ramp, zero after count. */
static bool packet_is(uint32_t at, uint64_t start, uint64_t first, uint16_t count, uint8_t flags)
{
    const XcvrSampleBlock *rx = Transceiver_harness_rx0_at(at);
    if (rx == NULL || rx->first_sample != first || rx->count != count || rx->flags != flags ||
        rx->time_ns != start + first * US + 20 * US) {
        return false;
    }
    for (uint32_t i = 0; i < 256u; i++) {
        const int16_t want = i < count ? (int16_t)(first + i + 1u) : 0;
        if (rx->iq[2u * i] != want || rx->iq[2u * i + 1u] != (int16_t)-want) {
            return false;
        }
    }
    return true;
}

static void test_packet_length_splits_blocks(void)
{
    Transceiver *self;
    XcvrBurstStop stop;
    const uint8_t tv = XCVR_FLAG_TIME_VALID;
    up();
    self = Transceiver_harness_self();
    WF_TEST_CHECK(Transceiver_get_rx_packet_length(self) == 256u);       /* the default: one packet per block */
    set_packet_length(100u);
    WF_TEST_CHECK(Transceiver_harness_rx_packets_set_length_reply_count() == 1u);
    WF_TEST_CHECK(last_packet_ack()->status == 0 && last_packet_ack()->length == 100u);
    WF_TEST_CHECK(Transceiver_get_rx_packet_length(self) == 100u);
    WF_TEST_CHECK(Transceiver_harness_errors_count() == 0u);

    create(90u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 512u);
    send_ramp_block(90u, 0u, 256u);
    send_ramp_block(90u, 1u, 256u);
    tick(T0 + 2 * MS + 20 * US);                                          /* the first block: 100 + 100 + 56 */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 3u);
    WF_TEST_CHECK(packet_is(0u, T0 + 2 * MS, 0u, 100u, (uint8_t)(tv | XCVR_FLAG_BURST_START)));
    WF_TEST_CHECK(packet_is(1u, T0 + 2 * MS, 100u, 100u, tv));
    WF_TEST_CHECK(packet_is(2u, T0 + 2 * MS, 200u, 56u, (uint8_t)(tv | XCVR_FLAG_LAST_PACKET)));
    WF_TEST_CHECK(Transceiver_harness_rx0_at(1)->burst_id == 90u && Transceiver_harness_rx0_at(1)->block_seq == 0u);
    WF_TEST_CHECK(Transceiver_get_rx_blocks(self) == 1u && Transceiver_get_tx_blocks(self) == 1u);
    tick(T0 + 2 * MS + 276 * US);                                         /* the second: the burst end on its last packet */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 6u);
    WF_TEST_CHECK(packet_is(3u, T0 + 2 * MS, 256u, 100u, tv));
    WF_TEST_CHECK(packet_is(4u, T0 + 2 * MS, 356u, 100u, tv));
    WF_TEST_CHECK(packet_is(5u, T0 + 2 * MS, 456u, 56u, (uint8_t)(tv | XCVR_FLAG_BURST_END | XCVR_FLAG_LAST_PACKET)));
    WF_TEST_CHECK(Transceiver_harness_rx0_at(5)->block_seq == 1u);
    WF_TEST_CHECK(Transceiver_get_rx_blocks(self) == 2u);

    /* a block cut by a stop: 300 samples of a 512-sample burst leave 44 in the second block */
    set_packet_length(32u);
    create(91u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 10 * MS, 0u, 512u);
    send_ramp_block(91u, 0u, 256u);
    send_ramp_block(91u, 1u, 256u);
    memset(&stop, 0, sizeof stop);
    stop.burst_id = 91u;
    stop.after_samples = 300u;
    Transceiver_harness_inject_burst_stop(&stop);
    tick(T0 + 10 * MS + 276 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 6u + 8u + 2u);       /* 256 / 32 = 8, then 32 + 12 */
    WF_TEST_CHECK(packet_is(6u, T0 + 10 * MS, 0u, 32u, (uint8_t)(tv | XCVR_FLAG_BURST_START)));
    WF_TEST_CHECK(packet_is(13u, T0 + 10 * MS, 224u, 32u, (uint8_t)(tv | XCVR_FLAG_LAST_PACKET)));
    WF_TEST_CHECK(packet_is(14u, T0 + 10 * MS, 256u, 32u, tv));
    WF_TEST_CHECK(packet_is(15u, T0 + 10 * MS, 288u, 12u, (uint8_t)(tv | XCVR_FLAG_BURST_END | XCVR_FLAG_LAST_PACKET)));
    WF_TEST_CHECK(Transceiver_get_rx_blocks(self) == 4u && Transceiver_get_rx_overflows(self) == 0u);
}

static void test_packet_length_applies_from_the_next_block(void)
{
    Transceiver *self;
    XcvrReset rst;
    up();
    self = Transceiver_harness_self();
    create(92u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 768u);
    send_ramp_block(92u, 0u, 256u);
    send_ramp_block(92u, 1u, 256u);
    send_ramp_block(92u, 2u, 3u);                                         /* a short last block */
    tick(T0 + 2 * MS + 20 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 1u);                 /* released at the length 256 */
    set_packet_length(128u);                                              /* the held blocks take the new length */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 1u);
    tick(T0 + 2 * MS + 276 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 3u);
    WF_TEST_CHECK(packet_is(1u, T0 + 2 * MS, 256u, 128u, XCVR_FLAG_TIME_VALID));
    WF_TEST_CHECK(packet_is(2u, T0 + 2 * MS, 384u, 128u, XCVR_FLAG_TIME_VALID | XCVR_FLAG_LAST_PACKET));
    set_packet_length(1u);                                                /* one sample per packet */
    memset(&rst, 0, sizeof rst);
    Transceiver_harness_inject_mgmt_reset(&rst);                          /* a reset keeps the length */
    WF_TEST_CHECK(Transceiver_get_rx_packet_length(self) == 1u);
    tick(T0 + 3 * MS);
    create(93u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 5 * MS, 0u, 3u);
    send_ramp_block(93u, 0u, 3u);
    tick(T0 + 5 * MS + 20 * US);
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 6u);
    WF_TEST_CHECK(packet_is(3u, T0 + 5 * MS, 0u, 1u, XCVR_FLAG_TIME_VALID | XCVR_FLAG_BURST_START));
    WF_TEST_CHECK(packet_is(4u, T0 + 5 * MS, 1u, 1u, XCVR_FLAG_TIME_VALID));
    WF_TEST_CHECK(packet_is(5u, T0 + 5 * MS, 2u, 1u,
                            XCVR_FLAG_TIME_VALID | XCVR_FLAG_BURST_END | XCVR_FLAG_LAST_PACKET));
    set_packet_length(256u);
    WF_TEST_CHECK(last_packet_ack()->status == 0 && Transceiver_get_rx_packet_length(self) == 256u);
}

static void test_packet_length_refused_outside_its_range(void)
{
    Transceiver *self;
    XcvrRxPacketLength req;
    const uint32_t bad[] = {0u, 257u, 1000u, 0xFFFFFFFFu};
    up();
    self = Transceiver_harness_self();
    set_packet_length(64u);
    for (uint32_t i = 0; i < 4u; i++) {
        set_packet_length(bad[i]);                                        /* refused by the generated check */
        WF_TEST_CHECK(Transceiver_harness_rx_packets_set_length_reply_count() == 2u + i);
        WF_TEST_CHECK(last_packet_ack()->status == XCVR_ST_BAD_PARAM && last_packet_ack()->length == 64u);
        WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_BAD_PARAM && last_error()->detail == 0u);
        WF_TEST_CHECK(last_error() != NULL && last_error()->channel_mask == 0u && last_error()->time_ns == T0);
    }
    WF_TEST_CHECK(Transceiver_harness_out_of_range_messages() == 4u);
    WF_TEST_CHECK(errors_of(XCVR_ERR_BAD_PARAM) == 4u);
    /* the handler refuses them too, whatever calls it */
    memset(&req, 0, sizeof req);
    req.length = 300u;
    xcvr_on_set_packet_length(self, &req);
    WF_TEST_CHECK(last_packet_ack()->status == XCVR_ST_BAD_PARAM && last_packet_ack()->length == 64u);
    WF_TEST_CHECK(errors_of(XCVR_ERR_BAD_PARAM) == 5u && Transceiver_get_rx_packet_length(self) == 64u);
    set_packet_length(256u);                                              /* the bounds are accepted */
    WF_TEST_CHECK(last_packet_ack()->status == 0 && last_packet_ack()->length == 256u);
    set_packet_length(1u);
    WF_TEST_CHECK(last_packet_ack()->status == 0 && last_packet_ack()->length == 1u);
}

static void test_packet_overflow_and_agc_per_block(void)
{
    Transceiver *self;
    up();
    self = Transceiver_harness_self();
    tune(1u, 0u, 100000000u, 30000, 1000000u, 0u, 0u);                   /* gain 30 dB */
    WF_TEST_STATUS(Transceiver_harness_configure_agc_enabled(true), WF_OK);
    set_packet_length(64u);
    create(94u, 0u, XCVR_WHEN_ABSOLUTE, T0 + 2 * MS, 0u, 0u);
    send_block_on(94u, 0u, 0u, 16384);                                    /* -6.02 dBFS */
    send_block_on(94u, 0u, 1u, 16384);
    tick(T0 + 2 * MS + 20 * US);
    /* four packets, one AGC step for the whole block (as with one packet per block) */
    WF_TEST_CHECK(Transceiver_harness_rx0_count() == 4u);
    WF_TEST_CHECK(Transceiver_get_agc_changes(self) == 1u && last_gain()->gain_mdb == 27000);
    WF_TEST_CHECK(last_gain()->from_ns == T0 + 2 * MS + 20 * US);
    /* rx0 full: the four packets of the next block are lost, reported once */
    Transceiver_harness_rx0_set_full(true);
    tick(T0 + 2 * MS + 276 * US);
    Transceiver_harness_rx0_set_full(false);
    WF_TEST_CHECK(Transceiver_get_rx_overflows(self) == 1u && Transceiver_get_rx_blocks(self) == 1u);
    WF_TEST_CHECK(last_error() != NULL && last_error()->code == XCVR_ERR_OVERFLOW && last_error()->detail == 4u);
    WF_TEST_CHECK(last_error() != NULL && last_error()->time_ns == T0 + 2 * MS + 276 * US);
    WF_TEST_CHECK(Transceiver_get_agc_changes(self) == 1u);               /* nothing delivered: no AGC step */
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
    Transceiver_harness_run("strobed_burst_starts_at_strobe_plus_delay", test_strobed_burst_starts_at_strobe_plus_delay);
    Transceiver_harness_run("strobe_capture_time_late_and_future", test_strobe_capture_time_late_and_future);
    Transceiver_harness_run("strobe_matches_channels_and_overlap", test_strobe_matches_channels_and_overlap);
    Transceiver_harness_run("strobe_timeout_and_stop_while_waiting", test_strobe_timeout_and_stop_while_waiting);
    Transceiver_harness_run("periodic_strobe_source", test_periodic_strobe_source);
    Transceiver_harness_run("two_by_two_channels", test_two_by_two_channels);
    Transceiver_harness_run("transmit_channel_without_receive_peer", test_transmit_channel_without_receive_peer);
    Transceiver_harness_run("channel_state_events", test_channel_state_events);
    Transceiver_harness_run("reset_without_duration_is_immediate", test_reset_without_duration_is_immediate);
    Transceiver_harness_run("policy_report_only_by_default", test_policy_report_only_by_default);
    Transceiver_harness_run("policy_stop_burst_on_underflow", test_policy_stop_burst_on_underflow);
    Transceiver_harness_run("policy_reset_channel_on_underflow", test_policy_reset_channel_on_underflow);
    Transceiver_harness_run("policy_on_overflow_and_strobe_timeout", test_policy_on_overflow_and_strobe_timeout);
    Transceiver_harness_run("block_level_arithmetic", test_block_level_arithmetic);
    Transceiver_harness_run("agc_attack_decay_and_lock", test_agc_attack_decay_and_lock);
    Transceiver_harness_run("agc_limits_disabled_and_per_channel", test_agc_limits_disabled_and_per_channel);
    Transceiver_harness_run("out_of_range_requests_are_answered", test_out_of_range_requests_are_answered);
    Transceiver_harness_run("packet_length_splits_blocks", test_packet_length_splits_blocks);
    Transceiver_harness_run("packet_length_applies_from_the_next_block", test_packet_length_applies_from_the_next_block);
    Transceiver_harness_run("packet_length_refused_outside_its_range", test_packet_length_refused_outside_its_range);
    Transceiver_harness_run("packet_overflow_and_agc_per_block", test_packet_overflow_and_agc_per_block);
}
