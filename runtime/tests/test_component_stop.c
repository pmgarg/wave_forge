/* Component stop in the application manager (docs/review/05-sca-and-fpga.md, S-01).
 *
 *   - a stop operation that fails leaves the component RUNNING and usable; the stop can be
 *     repeated and then succeeds
 *   - stop -> start can be repeated any number of times, also while another context keeps
 *     sending to the component; the state read by the handler is RUNNING or STOPPED, never
 *     anything else
 *   - a shutdown (wf_app_stop, wf_app_release) ends with every component RELEASED although
 *     a stop operation failed
 *
 * What the stop operation of a component quiesces is the component's business (the
 * generated code stops the instance's timers and gates its handlers); the sink below does
 * the same with one flag. */
#include <stdatomic.h>

#include "wf_test.h"

typedef struct {
    uint32_t seq;
} pdu;

typedef struct {
    _Atomic uint32_t fail_stops;   /* that many stop operations fail from now on */
    _Atomic bool open;             /* the component's own gate: handlers work while it is set */
    _Atomic uint32_t starts, stops, stop_failures;
    _Atomic uint64_t handled, ignored, bad_state;
} unit;

static unit g_src, g_sink;
static wf_component g_comp[2];
static wf_component *g_table[2];
static wf_app g_app;

static wf_status op_start(void *self)
{
    unit *u = self;
    atomic_fetch_add(&u->starts, 1u);
    atomic_store(&u->open, true);
    return WF_OK;
}

static wf_status op_stop(void *self)
{
    unit *u = self;
    uint32_t left = atomic_load(&u->fail_stops);
    if (left > 0u) {
        atomic_store(&u->fail_stops, left - 1u);
        atomic_fetch_add(&u->stop_failures, 1u);
        return WF_IO; /* nothing was quiesced: the component keeps working */
    }
    atomic_store(&u->open, false);
    atomic_fetch_add(&u->stops, 1u);
    return WF_OK;
}

static const wf_component_ops g_ops = { .start = op_start, .stop = op_stop };

static void reset(void)
{
    static const char *const ids[2] = { "src", "sink" };
    unit *const units[2] = { &g_src, &g_sink };
    for (uint32_t i = 0; i < 2u; i++) {
        memset(units[i], 0, sizeof(*units[i]));
        g_comp[i] = (wf_component){ .identifier = ids[i], .component_type = "Unit", .kind = WF_KIND_APPLICATION,
                                    .ops = &g_ops, .self = units[i], .state = WF_STATE_NEW };
        g_table[i] = &g_comp[i];
    }
    g_app = (wf_app){ .name = "stop", .components = g_table, .count = 2 };
}

/* ---- one control thread, no traffic ------------------------------------------- */
static void test_failed_stop_keeps_the_component_usable(void)
{
    reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);

    atomic_store(&g_sink.fail_stops, 1u);
    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_IO);       /* the operation's own status */
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);   /* as before the call */
    CHECK(wf_component_running(&g_comp[1]));
    CHECK(wf_component_stop_failed(&g_comp[1]));                  /* STOP-BUG: releasable */
    CHECK(!wf_component_stop_failed(&g_comp[0]));
    CHECK(!wf_component_stop_failed(NULL));
    CHECK_EQ(wf_app_operational_state(&g_app, "sink"), WF_OPER_ENABLED);
    CHECK(atomic_load(&g_sink.open));
    CHECK_ST(wf_app_component_start(&g_app, "sink"), WF_STATE);   /* it is running */
    CHECK_ST(wf_app_component_run_test(&g_app, "sink", 1u), WF_UNAVAILABLE); /* allowed; no such operation */

    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_OK);       /* the same call again succeeds */
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_STOPPED);
    CHECK(!wf_component_running(&g_comp[1]));
    CHECK(!wf_component_stop_failed(&g_comp[1]));                 /* cleared by the stop that worked */
    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_STATE);    /* already stopped */
    CHECK_ST(wf_app_component_start(&g_app, "sink"), WF_OK);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);

    for (uint32_t i = 0; i < 100u; i++) {                         /* repeatable */
        if (i % 10u == 3u) {
            atomic_store(&g_sink.fail_stops, 2u);
            CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_IO);
            CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_IO);
            CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);
        }
        CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_OK);
        CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_STOPPED);
        CHECK_ST(wf_app_component_start(&g_app, "sink"), WF_OK);
        CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);
    }
    CHECK_EQ(atomic_load(&g_sink.stops), 101);
    CHECK_EQ(atomic_load(&g_sink.starts), 102);
    CHECK_EQ(atomic_load(&g_sink.stop_failures), 21);

    /* a running component is not released ... */
    CHECK_ST(wf_app_component_release(&g_app, "sink"), WF_STATE);
    CHECK_ST(wf_app_release(&g_app), WF_STATE);

    /* the whole application: the failing component stays RUNNING, the other one stops */
    atomic_store(&g_sink.fail_stops, 1u);
    CHECK_ST(wf_app_stop(&g_app), WF_IO);
    CHECK_EQ(wf_component_state(&g_comp[0]), WF_STATE_STOPPED);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);                         /* what is still running: the sink */
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_STOPPED);
    CHECK_ST(wf_app_start(&g_app), WF_OK);                        /* and the application starts again */
    CHECK_EQ(wf_component_state(&g_comp[0]), WF_STATE_RUNNING);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);

    /* a stop that succeeded after a failure leaves no trace: release needs a stop again */
    atomic_store(&g_sink.fail_stops, 1u);
    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_IO);
    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_OK);
    CHECK_ST(wf_app_component_start(&g_app, "sink"), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "sink"), WF_STATE);

    /* shutdown with a stop operation that keeps failing: everything is released */
    atomic_store(&g_sink.fail_stops, 1000u);
    CHECK_ST(wf_app_stop(&g_app), WF_IO);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RUNNING);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_EQ(wf_component_state(&g_comp[0]), WF_STATE_RELEASED);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RELEASED);
    CHECK_ST(wf_app_component_start(&g_app, "sink"), WF_STATE);   /* released is final */

    /* the per-component release after a failed stop */
    reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    atomic_store(&g_sink.fail_stops, 1u);
    CHECK_ST(wf_app_component_stop(&g_app, "sink"), WF_IO);
    CHECK_ST(wf_app_component_release(&g_app, "sink"), WF_OK);
    CHECK_EQ(wf_component_state(&g_comp[1]), WF_STATE_RELEASED);
    CHECK(!wf_component_stop_failed(&g_comp[1]));                 /* released: not running */
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

/* ---- stop and start while a sender context runs --------------------------------- */
TEST_STACK(g_stacks, 2);
#define DEPTH 8u
static wf_context g_tx_ctx, g_rx_ctx;
static wf_event g_tx_queue[4], g_rx_queue[DEPTH + 2u];
static wf_conn g_conn;
static WF_ALIGNAS(16) unsigned char g_pool[WF_POOL_STORAGE_BYTES(sizeof(pdu), DEPTH)];
static _Atomic uint32_t g_sent_seq;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    unit *u = instance;
    wf_lifecycle_state s = wf_component_state(&g_comp[1]);
    if (s != WF_STATE_RUNNING && s != WF_STATE_STOPPED) {
        atomic_fetch_add(&u->bad_state, 1u); /* FAILED here was the defect */
    }
    if (atomic_load(&u->open)) {
        atomic_fetch_add(&u->handled, 1u);
    } else {
        atomic_fetch_add(&u->ignored, 1u);
    }
}

static void src_tick(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    for (uint32_t i = 0; i < 2u; i++) {
        pdu p = { .seq = atomic_fetch_add(&g_sent_seq, 1u) };
        (void)wf_conn_send(&g_conn, &p); /* drop_oldest: never blocks the sender */
    }
}

static void test_stop_start_under_traffic(void)
{
    uint32_t rounds = 300u;
    reset();
    atomic_store(&g_sent_seq, 0u);
    wf_context_config txc = { .name = "tx", .priority = 10, .stack = g_stacks[0], .stack_bytes = TEST_STACK_BYTES,
                              .queue_storage = g_tx_queue, .queue_capacity = 4 };
    wf_context_config rxc = { .name = "rx", .priority = 10, .stack = g_stacks[1], .stack_bytes = TEST_STACK_BYTES,
                              .queue_storage = g_rx_queue, .queue_capacity = DEPTH + 2u };
    CHECK_ST(wf_context_init(&g_tx_ctx, &txc), WF_OK);
    CHECK_ST(wf_context_init(&g_rx_ctx, &rxc), WF_OK);
    wf_conn_config k = { .name = "pdus", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_DROP_OLDEST,
                         .msg_bytes = sizeof(pdu), .queue_depth = DEPTH, .pool_storage = g_pool,
                         .pool_storage_bytes = sizeof(g_pool), .dst_ctx = &g_rx_ctx,
                         .dst_handler = sink_handler, .dst_instance = &g_sink };
    CHECK_ST(wf_conn_init(&g_conn, &k), WF_OK);
    static wf_timer timer;
    wf_timer_config tc = { .name = "tick", .period_us = 500u, .overrun = WF_OVERRUN_SKIP, .fn = src_tick };
    CHECK_ST(wf_timer_init(&timer, &g_tx_ctx, &tc), WF_OK);
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_ST(wf_context_start(&g_rx_ctx), WF_OK);
    CHECK_ST(wf_context_start(&g_tx_ctx), WF_OK);
    CHECK_ST(wf_timer_start(&timer), WF_OK);
    WAIT_FOR(atomic_load(&g_sink.handled) > 0u, 5000);
    CHECK(atomic_load(&g_sink.handled) > 0u);

    uint32_t wrong = 0, resumed = 0, expected_failures = 0;
    for (uint32_t i = 0; i < rounds; i++) {
        if (i % 7u == 2u) { /* this stop fails once: traffic must go on as if nothing happened */
            atomic_store(&g_sink.fail_stops, 1u);
            expected_failures++;
            wrong += (wf_app_component_stop(&g_app, "sink") != WF_IO);
            wrong += (wf_component_state(&g_comp[1]) != WF_STATE_RUNNING);
            uint64_t before = atomic_load(&g_sink.handled);
            WAIT_FOR(atomic_load(&g_sink.handled) > before, 5000);
            wrong += (atomic_load(&g_sink.handled) <= before);
        }
        wrong += (wf_app_component_stop(&g_app, "sink") != WF_OK);
        wrong += (wf_component_state(&g_comp[1]) != WF_STATE_STOPPED);
        wrong += wf_component_running(&g_comp[1]) ? 1u : 0u;
        if (i % 5u == 0u) {
            wf_sleep_us(1500u); /* messages arrive at the stopped component: they are ignored */
        }
        wrong += (wf_app_component_start(&g_app, "sink") != WF_OK);
        wrong += (wf_component_state(&g_comp[1]) != WF_STATE_RUNNING);
        if (i % 10u == 0u) { /* and it works again after the start */
            uint64_t before = atomic_load(&g_sink.handled);
            WAIT_FOR(atomic_load(&g_sink.handled) > before, 5000);
            resumed += (atomic_load(&g_sink.handled) > before);
        }
    }
    CHECK_EQ(wrong, 0);
    CHECK_EQ(resumed, rounds / 10u);
    CHECK_EQ(atomic_load(&g_sink.stops), rounds);
    CHECK_EQ(atomic_load(&g_sink.starts), rounds + 1u);
    CHECK_EQ(atomic_load(&g_sink.stop_failures), expected_failures);
    CHECK_EQ(atomic_load(&g_sink.bad_state), 0);
    CHECK(atomic_load(&g_sink.ignored) > 0u);

    CHECK_ST(wf_timer_stop(&timer), WF_OK);
    CHECK_ST(wf_context_stop(&g_tx_ctx, 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_rx_ctx, 1000000u), WF_OK);
    wf_conn_stats s;
    wf_conn_get_stats(&g_conn, &s);
    wf_log("stop/start under traffic: %u rounds, %u failed stops, sent=%llu handled=%llu ignored while stopped=%llu "
           "evicted=%llu",
           rounds, expected_failures, (unsigned long long)s.sent, (unsigned long long)atomic_load(&g_sink.handled),
           (unsigned long long)atomic_load(&g_sink.ignored), (unsigned long long)s.dropped);
    CHECK_EQ(s.delivered, atomic_load(&g_sink.handled) + atomic_load(&g_sink.ignored));
    CHECK_EQ(s.sent, s.delivered + s.dropped);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_failed_stop_keeps_the_component_usable);
    RUN(test_stop_start_under_traffic);
    wf_runtime_shutdown();
    return wf_test_finish("test_component_stop");
}
