/* FIX-SCA S-08: connections made at run time. A uses port's own sending connection is pointed
 * at another provides port of the same interface (wf_conn_retarget, wf_app_connect_ports,
 * wf_app_disconnect_port): argument and state checks, the drain rule (nothing reaches the
 * previous destination once the switch is made), retargeting while a sender runs in another
 * context, and the interplay with the model's connection table and the component life cycle. */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf_test.h"

TEST_STACK(g_stacks, 3);

#define DEPTH 8u

/* ---- two sinks, each in its own context ------------------------------------------ */
typedef struct {
    _Atomic uint32_t seen;
    _Atomic uint32_t bad;
} sink;

static sink g_a, g_b, g_c;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)arg;
    sink *s = instance;
    if (msg == NULL || !test_msg_ok(msg)) {
        atomic_fetch_add(&s->bad, 1u);
    }
    atomic_fetch_add(&s->seen, 1u);
}

/* Another handler of the same message type (a second provides port). */
static void other_handler(void *instance, void *msg, uint64_t arg)
{
    sink_handler(instance, msg, arg);
}

static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];
static wf_conn g_conn;
static wf_context g_ctx_a, g_ctx_b, g_sender;
static wf_event g_queue_a[32], g_queue_b[32], g_sender_queue[4];
static fake_transport g_fake;

static void reset_sinks(void)
{
    sink *all[] = { &g_a, &g_b, &g_c };
    for (unsigned i = 0; i < 3u; i++) {
        atomic_store(&all[i]->seen, 0u);
        atomic_store(&all[i]->bad, 0u);
    }
}

static void init_contexts(void)
{
    wf_context_config a = { .name = "ctx_a", .priority = 50, .stack = g_stacks[0], .stack_bytes = TEST_STACK_BYTES,
                            .queue_storage = g_queue_a, .queue_capacity = 32 };
    wf_context_config b = { .name = "ctx_b", .priority = 50, .stack = g_stacks[1], .stack_bytes = TEST_STACK_BYTES,
                            .queue_storage = g_queue_b, .queue_capacity = 32 };
    CHECK_ST(wf_context_init(&g_ctx_a, &a), WF_OK);
    CHECK_ST(wf_context_init(&g_ctx_b, &b), WF_OK);
    reset_sinks();
}

static void stop_contexts(void)
{
    CHECK_ST(wf_context_stop(&g_ctx_a, 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_ctx_b, 1000000u), WF_OK);
}

static wf_status send_seq(wf_conn *c, uint32_t seq)
{
    test_msg m;
    test_msg_fill(&m, seq);
    return wf_conn_send(c, &m);
}

static void local_conn(wf_conn_kind kind)
{
    wf_conn_config cfg = { .name = "out", .kind = kind, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage),
                           .dst_ctx = (kind == WF_CONN_LOCAL_QUEUE) ? &g_ctx_a : NULL,
                           .dst_handler = sink_handler, .dst_instance = &g_a };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
}

/* Every block is back in the pool when exactly DEPTH loans succeed (the connection must be enabled). */
static void check_pool_complete(wf_conn *c)
{
    void *loans[DEPTH];
    for (uint32_t i = 0; i < DEPTH; i++) {
        loans[i] = NULL;
        CHECK_ST(wf_conn_loan(c, &loans[i]), WF_OK);
    }
    void *extra = NULL;
    CHECK_ST(wf_conn_loan(c, &extra), WF_FULL);
    for (uint32_t i = 0; i < DEPTH; i++) {
        if (loans[i] != NULL) {
            CHECK_ST(wf_conn_cancel(c, loans[i]), WF_OK);
        }
    }
}

/* The provides ports of the fixture: a.in (ctx a), b.in (ctx b), b.alt (ctx b, another
 * handler), c.ctl (another interface), a.direct (no context). */
static const wf_port_entry k_a_in = { .instance = "a", .port = "in", .provides = true, .interface_id = "Push",
                                      .msg_bytes = sizeof(test_msg), .ctx = &g_ctx_a,
                                      .handler = sink_handler, .dst_instance = &g_a };
static const wf_port_entry k_b_in = { .instance = "b", .port = "in", .provides = true, .interface_id = "Push",
                                      .msg_bytes = sizeof(test_msg), .ctx = &g_ctx_b,
                                      .handler = sink_handler, .dst_instance = &g_b };
static const wf_port_entry k_b_alt = { .instance = "b", .port = "alt", .provides = true, .interface_id = "Push",
                                       .msg_bytes = sizeof(test_msg), .ctx = &g_ctx_b,
                                       .handler = other_handler, .dst_instance = &g_b };

/* ---- wf_conn_retarget: arguments and state ------------------------------------------ */
static void test_retarget_checks(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    CHECK_ST(wf_conn_retarget(NULL, &k_b_in), WF_INVALID);
    CHECK(!wf_conn_retargeted(NULL));
    CHECK(!wf_conn_targets(NULL, NULL));
    CHECK(wf_conn_targets(&g_conn, NULL));
    CHECK(wf_conn_targets(&g_conn, &k_a_in));   /* the configured destination, named by its entry */
    CHECK(!wf_conn_targets(&g_conn, &k_b_in));
    CHECK(!wf_conn_retargeted(&g_conn));

    CHECK_ST(wf_conn_retarget(&g_conn, &k_b_in), WF_STATE);   /* enabled: disconnect first */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);

    wf_port_entry e = k_b_in;
    e.provides = false;
    CHECK_ST(wf_conn_retarget(&g_conn, &e), WF_INVALID);      /* not a provides port */
    e = k_b_in;
    e.msg_bytes = sizeof(test_msg) + 4u;
    CHECK_ST(wf_conn_retarget(&g_conn, &e), WF_INVALID);      /* another message size */
    e = k_b_in;
    e.handler = NULL;
    CHECK_ST(wf_conn_retarget(&g_conn, &e), WF_INVALID);      /* no handler */
    e = k_b_in;
    e.ctx = NULL;
    CHECK_ST(wf_conn_retarget(&g_conn, &e), WF_INVALID);      /* a queue needs a context */
    CHECK(wf_conn_targets(&g_conn, NULL));                     /* nothing changed */

    CHECK_ST(wf_conn_retarget(&g_conn, &k_a_in), WF_OK);      /* where it points already */
    CHECK_ST(wf_conn_retarget(&g_conn, &k_b_alt), WF_OK);
    CHECK(wf_conn_targets(&g_conn, &k_b_alt));
    CHECK(!wf_conn_targets(&g_conn, &k_b_in));                 /* same instance, other handler */
    CHECK(wf_conn_retargeted(&g_conn));
    CHECK_ST(wf_conn_retarget(&g_conn, NULL), WF_OK);          /* back */
    CHECK(!wf_conn_retargeted(&g_conn));

    /* REMOTE connections cannot be pointed anywhere else. */
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    wf_conn remote;
    wf_conn_config rcfg = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                            .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                            .pool_storage_bytes = sizeof(g_storage), .transport = &fake_transport_vtable,
                            .transport_state = &g_fake, .encode = test_msg_encode,
                            .max_wire_bytes = TEST_MSG_WIRE, .frame_scratch = g_scratch };
    CHECK_ST(wf_conn_init(&remote, &rcfg), WF_OK);
    CHECK_ST(wf_conn_set_enabled(&remote, false), WF_OK);
    CHECK_ST(wf_conn_retarget(&remote, &k_b_in), WF_INVALID);
    CHECK(wf_conn_targets(&remote, NULL));
    CHECK(!wf_conn_retargeted(&remote));
    local_conn(WF_CONN_LOCAL_QUEUE);   /* g_storage back to the local connection */
}

/* ---- the drain rule: no message reaches the previous destination after the switch ---- */
static void test_retarget_drains_first(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_ST(send_seq(&g_conn, i), WF_OK);   /* ctx a is not running: they wait */
    }
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    CHECK_ST(wf_conn_retarget(&g_conn, &k_b_in), WF_UNAVAILABLE);   /* 3 still queued for a */
    CHECK(wf_conn_targets(&g_conn, NULL));
    CHECK_ST(wf_context_start(&g_ctx_a), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_b), WF_OK);
    WAIT_FOR(atomic_load(&g_a.seen) == 3u && wf_conn_pending(&g_conn) == 0u, 5000);
    wf_status st = WF_UNAVAILABLE;
    for (int i = 0; i < 2000 && st == WF_UNAVAILABLE; i++) {   /* the last service call may still run */
        st = wf_conn_retarget(&g_conn, &k_b_in);
        if (st == WF_UNAVAILABLE) {
            wf_sleep_us(500u);
        }
    }
    CHECK_ST(st, WF_OK);
    CHECK(wf_conn_targets(&g_conn, &k_b_in));
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    for (uint32_t i = 0; i < 5u; i++) {
        CHECK_ST(send_seq(&g_conn, 10u + i), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_b.seen) == 5u, 5000);
    CHECK_EQ(atomic_load(&g_b.seen), 5);
    CHECK_EQ(atomic_load(&g_a.seen), 3);   /* nothing after the switch went to a */
    CHECK_EQ(atomic_load(&g_a.bad) + atomic_load(&g_b.bad), 0);

    /* and back */
    CHECK_ST(wf_conn_retarget(&g_conn, NULL), WF_STATE);   /* enabled */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    WAIT_FOR(wf_conn_retarget(&g_conn, NULL) == WF_OK, 5000);
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    CHECK_ST(send_seq(&g_conn, 99u), WF_OK);
    WAIT_FOR(atomic_load(&g_a.seen) == 4u, 5000);
    CHECK_EQ(atomic_load(&g_a.seen), 4);
    CHECK_EQ(atomic_load(&g_b.seen), 5);
    stop_contexts();
    wf_conn_stats s;
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(s.sent, 9);
    CHECK_EQ(s.delivered, 9);
    CHECK_EQ(s.dropped + s.errors, 0);
    check_pool_complete(&g_conn);
}

/* ---- a DIRECT connection only to its own destination -------------------------------- */
static void test_direct_only_its_own(void)
{
    reset_sinks();
    local_conn(WF_CONN_DIRECT);
    wf_port_entry own = k_a_in;
    own.ctx = NULL;
    CHECK(wf_conn_targets(&g_conn, NULL));
    CHECK(wf_conn_targets(&g_conn, &own));
    CHECK(!wf_conn_targets(&g_conn, &k_b_in));
    CHECK_ST(wf_conn_retarget(&g_conn, &own), WF_STATE);       /* enabled */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    CHECK_ST(wf_conn_retarget(&g_conn, &k_b_in), WF_INVALID);  /* a direct call goes to its own peer only */
    CHECK_ST(wf_conn_retarget(&g_conn, &own), WF_OK);
    CHECK_ST(wf_conn_retarget(&g_conn, NULL), WF_OK);
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    CHECK_ST(send_seq(&g_conn, 1u), WF_OK);
    CHECK_EQ(atomic_load(&g_a.seen), 1);   /* called in this thread */
    CHECK_EQ(atomic_load(&g_b.seen), 0);
}

/* ---- switching destinations while a sender runs in another context ------------------ */
#define BURST 16u

static _Atomic bool g_sender_stop;
static _Atomic uint32_t g_sender_idle;
static _Atomic uint64_t g_tx_ok, g_tx_refused, g_tx_full, g_tx_other;

static void sender_handler(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    wf_conn *conn = instance;
    for (uint32_t i = 0; i < BURST; i++) {
        wf_status st;
        if ((i & 1u) == 0u) {
            st = send_seq(conn, (uint32_t)arg + i);
        } else {
            void *loan = NULL;   /* the switch may fall between loan and commit */
            st = wf_conn_loan(conn, &loan);
            if (st == WF_OK) {
                test_msg_fill(loan, (uint32_t)arg + i);
                st = wf_conn_commit(conn, loan);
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
    wf_event again = { .fn = sender_handler, .instance = conn, .arg = arg + BURST };
    if (wf_context_post(&g_sender, &again) != WF_OK) {
        atomic_store(&g_sender_idle, 1u);
    }
}

/* A marker posted behind everything already queued in a context: once it has run, a message
 * that was taken off the queue before the switch has been handled too, so the old sink's count
 * is final. Without this the count could still move for a message delivered before the switch
 * (handler running when the switch happened), which is correct delivery, not a leak. */
static _Atomic uint32_t g_marker_runs;

static void marker_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance; (void)msg; (void)arg;
    atomic_fetch_add(&g_marker_runs, 1u);
}

static void drain_context(wf_context *ctx)
{
    const uint32_t before = atomic_load(&g_marker_runs);
    wf_event marker = { .fn = marker_handler, .instance = NULL, .arg = 0u };
    const uint64_t until = wf_now_us() + 10000000u;
    while (wf_context_post(ctx, &marker) != WF_OK && wf_now_us() < until) {
        wf_sleep_us(250u);   /* queue full: wait for room */
    }
    WAIT_FOR(atomic_load(&g_marker_runs) != before, 10000);
}

/* Retries while messages are still queued; a deadline, not a count, so that a loaded machine
 * (sanitizers, parallel builds) does not turn a slow drain into a failure. */
static wf_status retarget_wait(const wf_port_entry *dst)
{
    const uint64_t until = wf_now_us() + 10000000u;
    wf_status st = wf_conn_retarget(&g_conn, dst);
    while (st == WF_UNAVAILABLE && wf_now_us() < until) {
        wf_sleep_us(250u);
        st = wf_conn_retarget(&g_conn, dst);
    }
    return st;
}

static void test_retarget_while_sending(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    wf_context_config scfg = { .name = "sender", .priority = 10, .stack = g_stacks[2],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sender_queue,
                               .queue_capacity = 4 };
    CHECK_ST(wf_context_init(&g_sender, &scfg), WF_OK);
    atomic_store(&g_sender_stop, false);
    atomic_store(&g_sender_idle, 0u);
    atomic_store(&g_tx_ok, 0u);
    atomic_store(&g_tx_refused, 0u);
    atomic_store(&g_tx_full, 0u);
    atomic_store(&g_tx_other, 0u);
    CHECK_ST(wf_context_start(&g_ctx_a), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_b), WF_OK);
    CHECK_ST(wf_context_start(&g_sender), WF_OK);
    wf_event go = { .fn = sender_handler, .instance = &g_conn, .arg = 0u };
    CHECK_ST(wf_context_post(&g_sender, &go), WF_OK);

    const wf_port_entry *targets[3] = { &k_b_in, &k_b_alt, NULL };
    uint32_t leaks = 0u, switched = 0u, delivered_after = 0u;
    for (uint32_t round = 0; round < 30u; round++) {
        const wf_port_entry *next = targets[round % 3u];
        sink *old_sink = (round % 3u == 0u) ? &g_a : &g_b;   /* where it points now */
        CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
        if (round == 0u) {   /* the sender meets a disabled connection at least once */
            WAIT_FOR(atomic_load(&g_tx_refused) > 0u, 10000);
        }
        wf_status st = retarget_wait(next);
        CHECK_ST(st, WF_OK);
        if (st != WF_OK) {
            break;
        }
        switched++;
        /* The previous destination has everything it will get: nothing more may arrive there
         * (a and b share no counter only when the destination changes instance). Let it finish a
         * message it took off its queue before the switch first. */
        drain_context(old_sink == &g_a ? &g_ctx_a : &g_ctx_b);
        uint32_t old_seen = atomic_load(&old_sink->seen);
        sink *new_sink = (next == NULL) ? &g_a : &g_b;
        uint32_t new_seen = atomic_load(&new_sink->seen);
        CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
        WAIT_FOR(atomic_load(&new_sink->seen) > new_seen, 10000);
        delivered_after += (atomic_load(&new_sink->seen) > new_seen) ? 1u : 0u;
        if (old_sink != new_sink && atomic_load(&old_sink->seen) != old_seen) {
            leaks++;
        }
    }
    CHECK_EQ(switched, 30);
    CHECK_EQ(leaks, 0);
    CHECK_EQ(delivered_after, 30);
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    atomic_store(&g_sender_stop, true);
    WAIT_FOR(atomic_load(&g_sender_idle) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_sender_idle), 1);
    CHECK_ST(wf_context_stop(&g_sender, 2000000u), WF_OK);
    WAIT_FOR(atomic_load(&g_a.seen) + atomic_load(&g_b.seen) == atomic_load(&g_tx_ok), 5000);

    wf_conn_stats s;
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(atomic_load(&g_tx_other), 0);
    CHECK_EQ(s.sent, atomic_load(&g_tx_ok));
    CHECK_EQ(s.refused, atomic_load(&g_tx_refused));
    CHECK_EQ(atomic_load(&g_a.seen) + atomic_load(&g_b.seen), atomic_load(&g_tx_ok));   /* none lost */
    CHECK_EQ(s.delivered, atomic_load(&g_tx_ok));
    CHECK_EQ(atomic_load(&g_a.bad) + atomic_load(&g_b.bad), 0);
    CHECK_EQ(s.dropped + s.errors, 0);
    CHECK(atomic_load(&g_tx_ok) > 0u);
    CHECK(atomic_load(&g_tx_refused) > 0u);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    stop_contexts();
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    check_pool_complete(&g_conn);
}

/* ---- the application: wf_app_connect_ports / wf_app_disconnect_port ------------------- */
static wf_component g_comp[4];
static wf_component *g_table[4];
static wf_app g_app;
static wf_connection g_rows[1];
static int g_user_tag;
static wf_port_entry g_ports[6];

static void build_app(void)
{
    static const char *const ids[4] = { "u", "a", "b", "c" };
    void *selves[4] = { &g_user_tag, &g_a, &g_b, &g_c };
    memset(&g_app, 0, sizeof(g_app));
    for (unsigned i = 0; i < 4u; i++) {
        memset(&g_comp[i], 0, sizeof(g_comp[i]));
        g_comp[i].identifier = ids[i];
        g_comp[i].component_type = ids[i];
        g_comp[i].kind = WF_KIND_APPLICATION;
        g_comp[i].self = selves[i];
        g_table[i] = &g_comp[i];
    }
    g_rows[0] = (wf_connection){ .id = "c_model", .from_instance = "u", .from_port = "out", .to_instance = "a",
                                 .to_port = "in", .conn = &g_conn };
    g_ports[0] = (wf_port_entry){ .instance = "u", .port = "out", .provides = false, .interface_id = "Push",
                                  .msg_bytes = sizeof(test_msg), .conn = &g_conn, .kind = WF_CONN_LOCAL_QUEUE };
    g_ports[1] = k_a_in;
    g_ports[2] = k_b_in;
    g_ports[3] = (wf_port_entry){ .instance = "c", .port = "ctl", .provides = true, .interface_id = "Control",
                                  .msg_bytes = sizeof(test_msg), .ctx = &g_ctx_b, .handler = sink_handler,
                                  .dst_instance = &g_c };
    g_ports[4] = (wf_port_entry){ .instance = "c", .port = "big", .provides = true, .interface_id = "Push",
                                  .msg_bytes = sizeof(test_msg) + 8u, .ctx = &g_ctx_b, .handler = sink_handler,
                                  .dst_instance = &g_c };
    g_ports[5] = (wf_port_entry){ .instance = "b", .port = "back", .provides = false, .interface_id = "Push",
                                  .msg_bytes = sizeof(test_msg), .conn = NULL };
    g_app.name = "retarget";
    g_app.components = g_table;
    g_app.count = 4u;
    g_app.connections = g_rows;
    g_app.connection_count = 1u;
    g_app.ports = g_ports;
    g_app.port_count = 6u;
}

static void test_app_connect_ports(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    build_app();
    const uint64_t t = 2000000u;
    CHECK(wf_app_find_port(&g_app, "u", "out") == &g_ports[0]);
    CHECK(wf_app_find_port(&g_app, "u", "nope") == NULL);
    CHECK(wf_app_find_port(NULL, "u", "out") == NULL);

    /* before initialize: the ends are not live */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", t), WF_STATE);
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK(g_rows[0].connected);

    /* one connection per uses port: the model connection is there */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", t), WF_STATE);

    /* wrong ends */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "nope", "b", "in", t), WF_INVALID);   /* unknown port */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "nope", t), WF_INVALID);
    CHECK_ST(wf_app_connect_ports(&g_app, "a", "in", "b", "in", t), WF_INVALID);     /* from a provides port */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "back", t), WF_INVALID);  /* to a uses port */
    CHECK_ST(wf_app_connect_ports(&g_app, "b", "back", "a", "in", t), WF_INVALID);   /* no sending connection */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "c", "ctl", t), WF_INVALID);   /* another interface */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "c", "big", t), WF_INVALID);   /* another message size */
    CHECK_ST(wf_app_connect_ports(NULL, "u", "out", "b", "in", t), WF_INVALID);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(wf_conn_targets(&g_conn, NULL));

    /* a drain that does not finish in time changes nothing */
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_OK);
    CHECK_ST(send_seq(&g_conn, 1u), WF_OK);   /* ctx a is not running: it waits */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", 2000u), WF_TIMEOUT);
    CHECK(wf_conn_targets(&g_conn, NULL));
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_OK);   /* not taken: the model connection can be made */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);

    CHECK_ST(wf_context_start(&g_ctx_a), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_b), WF_OK);
    CHECK(!wf_conn_external(&g_conn));
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", t), WF_OK);   /* waits for the one queued */
    CHECK_EQ(atomic_load(&g_a.seen), 1);
    CHECK(wf_conn_external(&g_conn));
    CHECK(wf_conn_enabled(&g_conn));
    CHECK(wf_conn_targets(&g_conn, &k_b_in));
    CHECK_ST(send_seq(&g_conn, 2u), WF_OK);
    WAIT_FOR(atomic_load(&g_b.seen) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_b.seen), 1);
    CHECK_EQ(atomic_load(&g_a.seen), 1);

    /* the port carries a connection: no second one, and the model connection keeps off */
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "a", "in", t), WF_STATE);
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_STATE);
    CHECK(!g_rows[0].connected);
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);   /* leaves the run-time connection alone */
    CHECK(wf_conn_enabled(&g_conn));
    CHECK(wf_conn_targets(&g_conn, &k_b_in));

    /* end it: disabled and back at its configured destination */
    CHECK_ST(wf_app_disconnect_port(&g_app, "u", "out", t), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK(!wf_conn_external(&g_conn));
    CHECK_ST(wf_app_disconnect_port(&g_app, "u", "out", t), WF_OK);   /* nothing left: still OK */
    CHECK_ST(wf_app_disconnect_port(&g_app, "u", "nope", t), WF_INVALID);
    CHECK_ST(wf_app_disconnect_port(&g_app, "a", "in", t), WF_INVALID);   /* a provides port */
    CHECK_ST(wf_app_disconnect_port(&g_app, "b", "back", t), WF_OK);      /* no sending end here */
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_OK);
    CHECK_ST(send_seq(&g_conn, 3u), WF_OK);
    WAIT_FOR(atomic_load(&g_a.seen) == 2u, 5000);
    CHECK_EQ(atomic_load(&g_a.seen), 2);
    CHECK_EQ(atomic_load(&g_b.seen), 1);

    /* releasing the destination ends the run-time connection into it */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", t), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "b"), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK_ST(send_seq(&g_conn, 4u), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", t), WF_STATE);   /* b is released */
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_OK);
    CHECK(wf_conn_enabled(&g_conn));

    /* the release of the application ends what is left */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "a", "in", t), WF_OK);   /* its own peer, at run time */
    CHECK(wf_conn_enabled(&g_conn));
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK_EQ(atomic_load(&g_a.bad) + atomic_load(&g_b.bad) + atomic_load(&g_c.bad), 0);
    CHECK_EQ(atomic_load(&g_c.seen), 0);
    stop_contexts();
}

/* Releasing the sending component ends its run-time connection. */
static void test_release_of_sender(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    build_app();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_a), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_b), WF_OK);
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", 2000000u), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "u"), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK(!g_rows[0].connected);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    stop_contexts();
}

/* A release that cannot wait: the destination still has messages queued. The connection stays
 * disabled and marked until wf_app_disconnect_port has pointed it back. */
static void test_release_with_queued_messages(void)
{
    init_contexts();
    local_conn(WF_CONN_LOCAL_QUEUE);
    build_app();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx_a), WF_OK);   /* ctx b stays stopped for now */
    CHECK_ST(wf_app_disconnect(&g_app, "c_model"), WF_OK);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "b", "in", 2000000u), WF_OK);
    CHECK_ST(send_seq(&g_conn, 1u), WF_OK);
    CHECK_ST(send_seq(&g_conn, 2u), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "b"), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK(wf_conn_external(&g_conn));          /* not pointed back: two messages wait for b */
    CHECK(wf_conn_targets(&g_conn, &k_b_in));
    CHECK_ST(send_seq(&g_conn, 3u), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_STATE);
    CHECK_ST(wf_app_connect_ports(&g_app, "u", "out", "a", "in", 2000000u), WF_STATE);
    CHECK_ST(wf_app_disconnect_port(&g_app, "u", "out", 2000u), WF_TIMEOUT);
    CHECK(wf_conn_external(&g_conn));
    CHECK_ST(wf_context_start(&g_ctx_b), WF_OK);   /* accepted before the release: delivered */
    CHECK_ST(wf_app_disconnect_port(&g_app, "u", "out", 2000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_b.seen), 2);
    CHECK(!wf_conn_external(&g_conn));
    CHECK(!wf_conn_retargeted(&g_conn));
    CHECK_ST(wf_app_connect(&g_app, "c_model"), WF_OK);
    CHECK_ST(send_seq(&g_conn, 4u), WF_OK);
    WAIT_FOR(atomic_load(&g_a.seen) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_a.seen), 1);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    stop_contexts();
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    (void)test_msg_decode; /* this file only sends */
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_retarget_checks);
    RUN(test_retarget_drains_first);
    RUN(test_direct_only_its_own);
    RUN(test_retarget_while_sending);
    RUN(test_app_connect_ports);
    RUN(test_release_of_sender);
    RUN(test_release_with_queued_messages);
    wf_runtime_shutdown();
    return wf_test_finish("test_conn_retarget");
}
