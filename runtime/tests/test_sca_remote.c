/* Disconnect and reconnect of a REMOTE connection whose sending end is a real transport
 * (shm_ring, unix_socket), while a sender runs in another thread. Both ends of the link
 * are in this process: a wf_conn sends, a wf_ingress polled by a timer receives. */
#include <stdatomic.h>

#include "fake_transport.h" /* the test message and its codec */
#include "wf_test.h"

TEST_STACK(g_stacks, 2);

#define DEPTH 8u
#define RING_DEPTH 16u
#define MAX_FRAME (WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE)
#define BURST 24u

static _Atomic uint32_t g_seen, g_bad, g_disorder;
static uint32_t g_last_seq;
static bool g_have_seq;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    const test_msg *m = msg;
    if (m == NULL || !test_msg_ok(m)) {
        atomic_fetch_add(&g_bad, 1u);
    } else {
        if (g_have_seq && m->seq <= g_last_seq) {
            atomic_fetch_add(&g_disorder, 1u);
        }
        g_have_seq = true;
        g_last_seq = m->seq;
    }
    atomic_fetch_add(&g_seen, 1u);
}

static WF_ALIGNAS(16) unsigned char g_tx_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static WF_ALIGNAS(16) unsigned char g_rx_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_tx_scratch[MAX_FRAME], g_rx_scratch[MAX_FRAME];
static wf_transport_state g_tx_state, g_rx_state;
static wf_conn g_conn;
static wf_ingress g_ingress;
static wf_context g_dst, g_sender;
static wf_event g_dst_queue[32], g_sender_queue[4];
static wf_timer g_poll;

static _Atomic bool g_sender_stop;
static _Atomic uint32_t g_sender_idle;
static _Atomic uint64_t g_tx_ok, g_tx_refused, g_tx_full, g_tx_other;

static void sender_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    for (uint32_t i = 0; i < BURST; i++) {
        wf_status st;
        uint32_t seq = (uint32_t)arg + i + 1u;
        if ((i & 1u) == 0u) {
            test_msg m;
            test_msg_fill(&m, seq);
            st = wf_conn_send(&g_conn, &m);
        } else {
            void *loan = NULL;
            st = wf_conn_loan(&g_conn, &loan);
            if (st == WF_OK) {
                test_msg_fill(loan, seq);
                st = wf_conn_commit(&g_conn, loan);
            }
        }
        if (st == WF_OK) {
            atomic_fetch_add(&g_tx_ok, 1u);
        } else if (st == WF_ERR_NOT_CONNECTED) {
            atomic_fetch_add(&g_tx_refused, 1u);
        } else if (st == WF_FULL) {
            atomic_fetch_add(&g_tx_full, 1u);
        } else {
            atomic_fetch_add(&g_tx_other, 1u);
        }
    }
    if (atomic_load(&g_sender_stop)) {
        atomic_store(&g_sender_idle, 1u);
        return;
    }
    wf_sleep_us(200u);
    wf_event again = { .fn = sender_handler, .arg = arg + BURST };
    if (wf_context_post(&g_sender, &again) != WF_OK) {
        atomic_store(&g_sender_idle, 1u);
    }
}

static void exercise(const wf_transport_v1 *tp, const char *endpoint, bool sender_owns)
{
    atomic_store(&g_seen, 0u);
    atomic_store(&g_bad, 0u);
    atomic_store(&g_disorder, 0u);
    g_have_seq = false;
    atomic_store(&g_sender_stop, false);
    atomic_store(&g_sender_idle, 0u);
    atomic_store(&g_tx_ok, 0u);
    atomic_store(&g_tx_refused, 0u);
    atomic_store(&g_tx_full, 0u);
    atomic_store(&g_tx_other, 0u);

    wf_transport_config tc = { .endpoint = endpoint, .max_frame_bytes = MAX_FRAME, .queue_depth = RING_DEPTH,
                               .sender = true, .owner = sender_owns };
    wf_transport_config rc = tc;
    rc.sender = false;
    rc.owner = !sender_owns;
    if (sender_owns) {
        CHECK_ST(tp->init(&g_tx_state, &tc), WF_OK);
        CHECK_ST(tp->init(&g_rx_state, &rc), WF_OK);
    } else {
        CHECK_ST(tp->init(&g_rx_state, &rc), WF_OK);
        CHECK_ST(tp->init(&g_tx_state, &tc), WF_OK);
    }

    wf_context_config dcfg = { .name = "dst", .priority = 50, .stack = g_stacks[0],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_dst_queue,
                               .queue_capacity = 32 };
    wf_context_config scfg = { .name = "sender", .priority = 10, .stack = g_stacks[1],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sender_queue,
                               .queue_capacity = 4 };
    CHECK_ST(wf_context_init(&g_dst, &dcfg), WF_OK);
    CHECK_ST(wf_context_init(&g_sender, &scfg), WF_OK);
    wf_conn_config ccfg = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                            .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_tx_storage,
                            .pool_storage_bytes = sizeof(g_tx_storage), .transport = tp,
                            .transport_state = &g_tx_state, .encode = test_msg_encode,
                            .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                            .frame_scratch = g_tx_scratch };
    wf_ingress_config icfg = { .name = "ingress", .transport = tp, .transport_state = &g_rx_state,
                               .decode = test_msg_decode, .msg_bytes = sizeof(test_msg),
                               .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                               .queue_depth = DEPTH, .pool_storage = g_rx_storage,
                               .pool_storage_bytes = sizeof(g_rx_storage), .overflow = WF_OVF_RETURN_FULL,
                               .dst_ctx = &g_dst, .dst_handler = sink_handler, .frame_scratch = g_rx_scratch };
    CHECK_ST(wf_conn_init(&g_conn, &ccfg), WF_OK);
    CHECK_ST(wf_ingress_init(&g_ingress, &icfg), WF_OK);
    wf_timer_config pcfg = { .name = "poll", .period_us = 500u, .fn = wf_ingress_poll_handler,
                             .instance = &g_ingress };
    CHECK_ST(wf_timer_init(&g_poll, &g_dst, &pcfg), WF_OK);
    CHECK_ST(wf_timer_start(&g_poll), WF_OK);

    /* disconnected before anything was sent: nothing reaches the transport */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    test_msg first;
    test_msg_fill(&first, 0u);
    CHECK_ST(wf_conn_send(&g_conn, &first), WF_ERR_NOT_CONNECTED);
    wf_transport_stats ts;
    CHECK_ST(tp->stats(&g_tx_state, &ts), WF_OK);
    CHECK_EQ(ts.sent, 0);
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);

    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    CHECK_ST(wf_context_start(&g_sender), WF_OK);
    wf_event go = { .fn = sender_handler, .arg = 0u };
    CHECK_ST(wf_context_post(&g_sender, &go), WF_OK);

    bool saw_refused_phase = false, saw_ok_phase = false;
    for (uint32_t round = 0; round < 40u; round++) {
        uint64_t ok0 = atomic_load(&g_tx_ok), ref0 = atomic_load(&g_tx_refused);
        CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
        WAIT_FOR(atomic_load(&g_tx_refused) > ref0, 2000);
        saw_refused_phase = saw_refused_phase || atomic_load(&g_tx_refused) > ref0;
        CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
        WAIT_FOR(atomic_load(&g_tx_ok) > ok0, 2000);
        saw_ok_phase = saw_ok_phase || atomic_load(&g_tx_ok) > ok0;
    }
    CHECK(saw_refused_phase);
    CHECK(saw_ok_phase);

    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    atomic_store(&g_sender_stop, true);
    WAIT_FOR(atomic_load(&g_sender_idle) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_sender_idle), 1);
    CHECK_ST(wf_context_stop(&g_sender, 2000000u), WF_OK);
    /* what was accepted before the disconnect still goes out and arrives */
    WAIT_FOR(wf_conn_flush(&g_conn) == WF_OK, 5000);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == atomic_load(&g_tx_ok), 5000);

    wf_conn_stats cs;
    wf_conn_get_stats(&g_conn, &cs);
    wf_ingress_stats is;
    wf_ingress_get_stats(&g_ingress, &is);
    CHECK_EQ(atomic_load(&g_tx_other), 0);
    CHECK_EQ(cs.refused, atomic_load(&g_tx_refused) + 1u); /* plus the one before the start */
    CHECK_EQ(cs.sent, atomic_load(&g_tx_ok));
    CHECK_EQ(cs.errors, 0);
    CHECK_EQ(cs.dropped, 0);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK_EQ(atomic_load(&g_seen), atomic_load(&g_tx_ok));
    CHECK_EQ(is.received, atomic_load(&g_tx_ok));
    CHECK_EQ(is.seq_gaps, 0);      /* refused messages consumed no frame sequence number */
    CHECK_EQ(is.malformed, 0);
    CHECK_EQ(is.dropped, 0);
    CHECK_EQ(atomic_load(&g_bad), 0);
    CHECK_EQ(atomic_load(&g_disorder), 0);
    CHECK(atomic_load(&g_tx_refused) > 0u);
    CHECK(atomic_load(&g_tx_ok) > 0u);
    CHECK_ST(tp->stats(&g_tx_state, &ts), WF_OK);
    CHECK_EQ(ts.sent, atomic_load(&g_tx_ok));

    /* reconnect */
    uint32_t before = atomic_load(&g_seen);
    test_msg last;
    test_msg_fill(&last, 0x7FFFFFF0u);
    CHECK_ST(wf_conn_send(&g_conn, &last), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    CHECK_ST(wf_conn_send(&g_conn, &last), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == before + 1u, 5000);
    CHECK_EQ(atomic_load(&g_seen), before + 1u);
    CHECK_EQ(atomic_load(&g_bad), 0);

    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    /* every sending block is home */
    void *loans[DEPTH];
    for (uint32_t i = 0; i < DEPTH; i++) {
        loans[i] = NULL;
        CHECK_ST(wf_conn_loan(&g_conn, &loans[i]), WF_OK);
    }
    for (uint32_t i = 0; i < DEPTH; i++) {
        if (loans[i] != NULL) {
            CHECK_ST(wf_conn_cancel(&g_conn, loans[i]), WF_OK);
        }
    }
    CHECK_ST(tp->stop(&g_tx_state), WF_OK);
    CHECK_ST(tp->stop(&g_rx_state), WF_OK);
    CHECK_ST(tp->release(&g_tx_state), WF_OK);
    CHECK_ST(tp->release(&g_rx_state), WF_OK);
}

static void test_shm_ring_sender(void) { exercise(&wf_transport_shm_ring, "sca.remote.shm", true); }
static void test_unix_socket_sender(void) { exercise(&wf_transport_unix_socket, "sca.remote.uds", false); }

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_shm_ring_sender);
    RUN(test_unix_socket_sender);
    wf_runtime_shutdown();
    return wf_test_finish("test_sca_remote");
}
