/* SCA completion: connections that can be disconnected and reconnected (also while a
 * sender runs in another context), the connection table of the application manager,
 * per-component life cycle mixed with the whole-application calls, property kinds and
 * the string / struct / sequence property types, device capacity and states. */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf_test.h"

TEST_STACK(g_stacks, 3);

#define DEPTH 8u

/* ---- sink and connection fixtures -------------------------------------------- */
static _Atomic uint32_t g_seen, g_bad;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    if (msg == NULL || !test_msg_ok(msg)) {
        atomic_fetch_add(&g_bad, 1u);
    }
    atomic_fetch_add(&g_seen, 1u);
}

static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];
static wf_conn g_conn;
static wf_context g_dst, g_sender, g_sender2;
static wf_event g_dst_queue[32], g_sender_queue[4], g_sender2_queue[4];
static fake_transport g_fake;

static void init_dst(void)
{
    wf_context_config cfg = { .name = "dst", .priority = 50, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_dst_queue,
                              .queue_capacity = 32 };
    CHECK_ST(wf_context_init(&g_dst, &cfg), WF_OK);
    atomic_store(&g_seen, 0u);
    atomic_store(&g_bad, 0u);
}

static wf_status send_seq(wf_conn *c, uint32_t seq)
{
    test_msg m;
    test_msg_fill(&m, seq);
    return wf_conn_send(c, &m);
}

/* Every block is back in the pool when exactly DEPTH loans succeed. */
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

static uint64_t refused_of(const wf_conn *c)
{
    wf_conn_stats st;
    wf_conn_get_stats(c, &st);
    return st.refused;
}

/* ---- wf_conn_set_enabled: DIRECT ------------------------------------------------ */
static void test_enable_direct(void)
{
    atomic_store(&g_seen, 0u);
    atomic_store(&g_bad, 0u);
    wf_conn_config cfg = { .name = "direct", .kind = WF_CONN_DIRECT, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage), .dst_handler = sink_handler };
    CHECK(!wf_conn_enabled(NULL));
    CHECK_ST(wf_conn_set_enabled(NULL, true), WF_INVALID);
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    CHECK(wf_conn_enabled(&g_conn)); /* enabled after init, as before the switch existed */
    CHECK_ST(send_seq(&g_conn, 1u), WF_OK);
    CHECK_EQ(atomic_load(&g_seen), 1);

    /* a block loaned before the disconnect and committed after it goes back to the pool */
    void *early = NULL;
    CHECK_ST(wf_conn_loan(&g_conn, &early), WF_OK);
    test_msg_fill(early, 2u);
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    CHECK(!wf_conn_enabled(&g_conn));
    CHECK_ST(wf_conn_commit(&g_conn, early), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_conn_commit(&g_conn, early), WF_INVALID); /* ownership was taken */

    void *loan = (void *)&g_conn;
    CHECK_ST(wf_conn_loan(&g_conn, &loan), WF_ERR_NOT_CONNECTED);
    CHECK(loan == NULL);
    CHECK_ST(send_seq(&g_conn, 3u), WF_ERR_NOT_CONNECTED);
    CHECK_EQ(atomic_load(&g_seen), 1); /* the handler was not called */
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.refused, 3); /* commit, loan, send */
    CHECK_EQ(st.sent, 1);
    CHECK_EQ(st.errors, 1); /* only the second commit of a block that was no loan any more */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK); /* idempotent */

    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    check_pool_complete(&g_conn); /* nothing leaked while disconnected */
    CHECK_ST(send_seq(&g_conn, 4u), WF_OK);
    CHECK_EQ(atomic_load(&g_seen), 2);
    CHECK_EQ(atomic_load(&g_bad), 0);
    CHECK_EQ(refused_of(&g_conn), 3);
}

/* ---- LOCAL_QUEUE: what was queued before the disconnect is still delivered ------ */
static void test_enable_local_drains(void)
{
    init_dst();
    wf_conn_config cfg = { .name = "local", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage), .dst_ctx = &g_dst,
                           .dst_handler = sink_handler };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    for (uint32_t i = 0; i < 5u; i++) {
        CHECK_ST(send_seq(&g_conn, i), WF_OK); /* the context is not running yet: they wait */
    }
    CHECK_EQ(wf_conn_pending(&g_conn), 5);
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    CHECK_ST(send_seq(&g_conn, 100u), WF_ERR_NOT_CONNECTED);
    CHECK_EQ(wf_conn_pending(&g_conn), 5); /* the refused message took no block */

    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == 5u, 5000);
    CHECK_EQ(atomic_load(&g_seen), 5);
    CHECK_EQ(atomic_load(&g_bad), 0);
    CHECK_ST(send_seq(&g_conn, 101u), WF_ERR_NOT_CONNECTED);

    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK); /* reconnect */
    CHECK_ST(send_seq(&g_conn, 6u), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == 6u, 5000);
    CHECK_EQ(atomic_load(&g_seen), 6);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 6);
    CHECK_EQ(st.delivered, 6);
    CHECK_EQ(st.refused, 2);
    CHECK_EQ(st.errors, 0);
    check_pool_complete(&g_conn);
}

/* ---- REMOTE: frames waiting for the transport are still sent ------------------- */
static void test_enable_remote_flushes(void)
{
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, 64u);
    atomic_store(&g_fake.down, true); /* the peer is not there yet */
    wf_conn_config cfg = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage), .transport = &fake_transport_vtable,
                           .transport_state = &g_fake, .encode = test_msg_encode,
                           .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                           .frame_scratch = g_scratch };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_ST(send_seq(&g_conn, i), WF_OK); /* kept by the connection */
    }
    CHECK_EQ(wf_conn_pending(&g_conn), 3);
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    CHECK_ST(send_seq(&g_conn, 50u), WF_ERR_NOT_CONNECTED);
    CHECK_EQ(wf_conn_pending(&g_conn), 3);

    atomic_store(&g_fake.down, false);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK); /* accepted before the disconnect: sent */
    CHECK_EQ(fake_queued(&g_fake), 3);
    CHECK_ST(send_seq(&g_conn, 51u), WF_ERR_NOT_CONNECTED);
    CHECK_EQ(fake_queued(&g_fake), 3);

    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    CHECK_ST(send_seq(&g_conn, 3u), WF_OK);
    CHECK_EQ(fake_queued(&g_fake), 4);
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len = 0;
    for (uint32_t i = 0; i < 4u; i++) {
        CHECK(fake_take(&g_fake, frame, &len));
        CHECK_EQ(wf_rd_u32le(frame + 4), i);                          /* frame sequence has no gap */
        CHECK_EQ(wf_rd_u32le(frame + WF_FRAME_HEADER_BYTES), i);      /* and the payloads are in order */
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 4);
    CHECK_EQ(st.refused, 2);
    check_pool_complete(&g_conn);
}

/* ---- disconnect and reconnect while a sender runs in another context ------------ */
#define BURST 32u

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
            /* the loan / commit pair: the switch may fall between the two calls */
            void *loan = NULL;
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
    wf_sleep_us(200u); /* let the destination and the test thread run on every platform */
    wf_event again = { .fn = sender_handler, .instance = conn, .arg = arg + BURST };
    if (wf_context_post(&g_sender, &again) != WF_OK) {
        atomic_store(&g_sender_idle, 1u);
    }
}

static void test_disconnect_while_sending(void)
{
    init_dst();
    wf_conn_config cfg = { .name = "busy", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage), .dst_ctx = &g_dst,
                           .dst_handler = sink_handler };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    wf_context_config scfg = { .name = "sender", .priority = 10, .stack = g_stacks[1],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sender_queue,
                               .queue_capacity = 4 };
    CHECK_ST(wf_context_init(&g_sender, &scfg), WF_OK);
    atomic_store(&g_sender_stop, false);
    atomic_store(&g_sender_idle, 0u);
    atomic_store(&g_tx_ok, 0u);
    atomic_store(&g_tx_refused, 0u);
    atomic_store(&g_tx_full, 0u);
    atomic_store(&g_tx_other, 0u);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    CHECK_ST(wf_context_start(&g_sender), WF_OK);
    wf_event go = { .fn = sender_handler, .instance = &g_conn, .arg = 0u };
    CHECK_ST(wf_context_post(&g_sender, &go), WF_OK);

    bool saw_refused_phase = false, saw_ok_phase = false;
    for (uint32_t round = 0; round < 60u; round++) {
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
    /* end disconnected: after the sender has stopped nothing more may arrive */
    CHECK_ST(wf_conn_set_enabled(&g_conn, false), WF_OK);
    atomic_store(&g_sender_stop, true);
    WAIT_FOR(atomic_load(&g_sender_idle) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_sender_idle), 1);
    CHECK_ST(wf_context_stop(&g_sender, 2000000u), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == atomic_load(&g_tx_ok), 5000);

    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(atomic_load(&g_tx_other), 0);
    CHECK_EQ(st.refused, atomic_load(&g_tx_refused));   /* every refusal was counted, once */
    CHECK_EQ(st.sent, atomic_load(&g_tx_ok));
    CHECK_EQ(atomic_load(&g_seen), atomic_load(&g_tx_ok)); /* every accepted message arrived */
    CHECK_EQ(st.delivered, atomic_load(&g_tx_ok));
    CHECK_EQ(atomic_load(&g_bad), 0);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.errors, 0);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK(atomic_load(&g_tx_refused) > 0u);
    CHECK(atomic_load(&g_tx_ok) > 0u);

    /* reconnect: the connection works again and no block was lost on the way */
    uint32_t before = atomic_load(&g_seen);
    CHECK_ST(send_seq(&g_conn, 7u), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_conn_set_enabled(&g_conn, true), WF_OK);
    CHECK_ST(send_seq(&g_conn, 7u), WF_OK);
    WAIT_FOR(atomic_load(&g_seen) == before + 1u, 5000);
    CHECK_EQ(atomic_load(&g_seen), before + 1u);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    check_pool_complete(&g_conn);
}

/* ---- scripted components ------------------------------------------------------ */
typedef struct {
    char tag;
    wf_status fail_initialize, fail_start, fail_stop, fail_release, test_result;
    uint32_t gain;       /* 0 */
    uint8_t channels;    /* 1: allocation total */
    int32_t power;       /* 2: allocation total, signed */
    char name[8];        /* 3: string */
    struct { uint32_t count; uint16_t items[4]; } hops; /* 4: sequence */
    struct { uint64_t freq; uint32_t bw; } chan;       /* 5: struct */
    uint32_t secret;     /* 6: configure only */
    uint32_t boot;       /* 7: execparam only */
    bool raw_name_query; /* query returns the name storage without caring about the NUL */
    uint32_t last_test;
} comp;

static char g_trace[160];
static size_t g_trace_len;

static void trace(char op, char tag)
{
    if (g_trace_len + 3u < sizeof(g_trace)) {
        g_trace[g_trace_len++] = op;
        g_trace[g_trace_len++] = tag;
        g_trace[g_trace_len++] = ' ';
        g_trace[g_trace_len] = '\0';
    }
}

static void trace_reset(void)
{
    g_trace_len = 0u;
    g_trace[0] = '\0';
}

static wf_status op_initialize(void *self) { comp *c = self; trace('I', c->tag); return c->fail_initialize; }
static wf_status op_start(void *self) { comp *c = self; trace('S', c->tag); return c->fail_start; }
static wf_status op_stop(void *self) { comp *c = self; trace('T', c->tag); return c->fail_stop; }
static wf_status op_release(void *self) { comp *c = self; trace('R', c->tag); return c->fail_release; }

static wf_status op_run_test(void *self, uint32_t test_id)
{
    comp *c = self;
    trace('X', c->tag);
    c->last_test = test_id;
    return c->test_result;
}

static void *field_of(comp *c, uint32_t index, size_t *n)
{
    switch (index) {
    case 0: *n = sizeof(c->gain); return &c->gain;
    case 1: *n = sizeof(c->channels); return &c->channels;
    case 2: *n = sizeof(c->power); return &c->power;
    case 3: *n = sizeof(c->name); return c->name;
    case 4: *n = sizeof(c->hops); return &c->hops;
    case 5: *n = sizeof(c->chan); return &c->chan;
    case 6: *n = sizeof(c->secret); return &c->secret;
    case 7: *n = sizeof(c->boot); return &c->boot;
    default: *n = 0u; return NULL;
    }
}

static wf_status op_configure(void *self, uint32_t index, const void *value, size_t bytes)
{
    size_t n = 0u;
    void *dst = field_of(self, index, &n);
    if (dst == NULL || bytes != n) {
        return WF_INVALID;
    }
    memcpy(dst, value, n);
    return WF_OK;
}

static wf_status op_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    size_t n = 0u;
    const void *src = field_of(self, index, &n);
    if (src == NULL || cap < n) {
        return WF_INVALID;
    }
    memcpy(value, src, n);
    *bytes = n;
    return WF_OK;
}

static const wf_component_ops g_ops = {
    .initialize = op_initialize, .configure = op_configure, .query = op_query, .start = op_start,
    .stop = op_stop, .release_object = op_release, .run_test = op_run_test,
};
static const wf_component_ops g_ops_no_test = {
    .initialize = op_initialize, .configure = op_configure, .query = op_query, .start = op_start,
    .stop = op_stop, .release_object = op_release,
};

static const wf_property_desc g_props[] = {
    { .id = "gain", .type = WF_T_U32, .readonly = false, .bytes = 4 },   /* kinds 0: as before */
    { .id = "channels", .type = WF_T_U8, .readonly = true, .bytes = 1, .kinds = WF_PK_ALLOCATION | WF_PK_QUERY },
    { .id = "power", .type = WF_T_I32, .readonly = true, .bytes = 4, .kinds = WF_PK_ALLOCATION },
    { .id = "name", .type = WF_T_STRING, .readonly = false, .bytes = 8, .kinds = WF_PK_CONFIGURE | WF_PK_QUERY },
    { .id = "hops", .type = WF_T_SEQUENCE, .readonly = false, .bytes = sizeof(((comp *)0)->hops),
      .kinds = WF_PK_CONFIGURE | WF_PK_QUERY, .max_count = 4 },
    { .id = "chan", .type = WF_T_STRUCT, .readonly = false, .bytes = sizeof(((comp *)0)->chan),
      .kinds = WF_PK_CONFIGURE | WF_PK_QUERY },
    { .id = "secret", .type = WF_T_U32, .readonly = false, .bytes = 4, .kinds = WF_PK_CONFIGURE },
    { .id = "boot", .type = WF_T_U32, .readonly = false, .bytes = 4, .kinds = WF_PK_EXECPARAM },
};
/* The table of a component written before `kinds` existed: positional, four fields. */
static const wf_property_desc g_old_props[] = {
    { "gain", WF_T_U32, false, 4 },
    { "channels", WF_T_U8, true, 1 },
};

#define NCOMP 3u
static comp g_state[NCOMP];
static wf_component g_comp[NCOMP];
static wf_component *g_table[NCOMP];
static wf_app g_app;
static wf_connection g_links[4];
static wf_conn g_link_conn;

static void reset_app(void)
{
    static const char *ids[NCOMP] = { "dev", "modem", "ctl" };
    static const char tags[NCOMP] = { 'd', 'm', 'c' };
    memset(g_state, 0, sizeof(g_state));
    memset(g_comp, 0, sizeof(g_comp));
    memset(&g_app, 0, sizeof(g_app));
    for (uint32_t i = 0; i < NCOMP; i++) {
        g_state[i].tag = tags[i];
        g_state[i].channels = 4u;
        g_state[i].power = 10;
        g_comp[i] = (wf_component){ .identifier = ids[i], .component_type = "T",
                                    .kind = (i == 0u) ? WF_KIND_DEVICE : WF_KIND_APPLICATION, .ops = &g_ops,
                                    .self = &g_state[i], .properties = g_props,
                                    .property_count = (uint32_t)(sizeof(g_props) / sizeof(g_props[0])),
                                    .state = WF_STATE_NEW };
        g_table[i] = &g_comp[i];
    }
    g_app = (wf_app){ .name = "sca", .components = g_table, .count = NCOMP };
    trace_reset();
}

#define TRACE_IS(text) CHECK(strcmp(g_trace, (text)) == 0)

/* ---- per-component life cycle --------------------------------------------------- */
static void test_component_lifecycle(void)
{
    reset_app();
    CHECK_ST(wf_app_component_initialize(&g_app, "nobody"), WF_INVALID);
    CHECK_ST(wf_app_component_initialize(NULL, "dev"), WF_INVALID);
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_STATE);   /* not initialised */
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_release(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_run_test(&g_app, "dev", 1u), WF_STATE);
    TRACE_IS(""); /* a refused call reaches no operation */

    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_OK);
    CHECK_EQ(g_comp[0].state, WF_STATE_INITIALIZED);
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_OK);
    CHECK_EQ(g_comp[0].state, WF_STATE_RUNNING);
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_release(&g_app, "dev"), WF_STATE); /* stop first */
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_OK);
    CHECK_EQ(g_comp[0].state, WF_STATE_STOPPED);
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_OK);      /* restart */
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "dev"), WF_OK);
    CHECK_EQ(g_comp[0].state, WF_STATE_RELEASED);
    CHECK_ST(wf_app_component_release(&g_app, "dev"), WF_STATE);
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_STATE);
    TRACE_IS("Id Sd Td Sd Td Rd ");
    CHECK_EQ(g_comp[1].state, WF_STATE_NEW); /* the others were not touched */

    /* run_test: allowed while initialised, running or stopped; the state stays */
    g_state[1].test_result = WF_IO;
    CHECK_ST(wf_app_component_initialize(&g_app, "modem"), WF_OK);
    CHECK_ST(wf_app_component_run_test(&g_app, "modem", 7u), WF_IO);
    CHECK_EQ(g_state[1].last_test, 7);
    CHECK_EQ(g_comp[1].state, WF_STATE_INITIALIZED);
    g_state[1].test_result = WF_OK;
    CHECK_ST(wf_app_component_start(&g_app, "modem"), WF_OK);
    CHECK_ST(wf_app_component_run_test(&g_app, "modem", 8u), WF_OK);
    CHECK_EQ(g_comp[1].state, WF_STATE_RUNNING);
    g_comp[2].ops = &g_ops_no_test;
    CHECK_ST(wf_app_component_initialize(&g_app, "ctl"), WF_OK);
    CHECK_ST(wf_app_component_run_test(&g_app, "ctl", 1u), WF_UNAVAILABLE);

    /* a failing operation: FAILED, operational state DISABLED, still releasable */
    g_state[2].fail_start = WF_IO;
    CHECK_EQ(wf_app_operational_state(&g_app, "ctl"), WF_OPER_ENABLED);
    CHECK_ST(wf_app_component_start(&g_app, "ctl"), WF_IO);
    CHECK_EQ(g_comp[2].state, WF_STATE_FAILED);
    CHECK_EQ(wf_app_operational_state(&g_app, "ctl"), WF_OPER_DISABLED);
    CHECK_ST(wf_app_component_start(&g_app, "ctl"), WF_STATE);
    CHECK_ST(wf_app_component_run_test(&g_app, "ctl", 1u), WF_STATE);
    CHECK_ST(wf_app_component_release(&g_app, "ctl"), WF_OK);
    CHECK_EQ(g_comp[2].state, WF_STATE_RELEASED);
    CHECK_ST(wf_app_component_stop(&g_app, "modem"), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "modem"), WF_OK);

    /* the claim that serialises operations on one component: a call that arrives while
     * another one is in progress is refused and changes nothing */
    reset_app();
    g_comp[0].busy = 1u;
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_STATE);
    CHECK_EQ(g_comp[0].state, WF_STATE_NEW);
    TRACE_IS("");
    g_comp[0].busy = 0u;
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_OK);
    CHECK_EQ(g_comp[0].busy, 0);
}

/* ---- whole-application calls mixed with per-component calls -------------------- */
static void test_mixed_lifecycle(void)
{
    reset_app();
    CHECK_ST(wf_app_component_initialize(&g_app, "modem"), WF_OK);
    trace_reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);  /* the two that are still new */
    TRACE_IS("Id Ic ");
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE); /* nothing left to initialise */
    for (uint32_t i = 0; i < NCOMP; i++) {
        CHECK_EQ(g_comp[i].state, WF_STATE_INITIALIZED);
        CHECK_EQ(g_comp[i].busy, 0);
    }

    CHECK_ST(wf_app_component_start(&g_app, "modem"), WF_OK);
    trace_reset();
    CHECK_ST(wf_app_start(&g_app), WF_OK);       /* skips the one that runs already */
    TRACE_IS("Sd Sc ");
    CHECK_ST(wf_app_start(&g_app), WF_STATE);
    for (uint32_t i = 0; i < NCOMP; i++) {
        CHECK_EQ(g_comp[i].state, WF_STATE_RUNNING);
    }

    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_STATE);  /* two are still running */
    trace_reset();
    CHECK_ST(wf_app_stop(&g_app), WF_OK);        /* reverse order, running ones only */
    TRACE_IS("Tc Tm ");
    CHECK_ST(wf_app_stop(&g_app), WF_STATE);

    CHECK_ST(wf_app_component_start(&g_app, "ctl"), WF_OK); /* restart one, then all */
    trace_reset();
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    TRACE_IS("Sd Sm ");
    CHECK_ST(wf_app_stop(&g_app), WF_OK);

    CHECK_ST(wf_app_component_release(&g_app, "modem"), WF_OK);
    trace_reset();
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    TRACE_IS("Rc Rd ");
    CHECK_ST(wf_app_release(&g_app), WF_STATE);
    CHECK_ST(wf_app_initialize(&g_app), WF_STATE); /* released components do not come back */
    for (uint32_t i = 0; i < NCOMP; i++) {
        CHECK_EQ(g_comp[i].state, WF_STATE_RELEASED);
        CHECK_EQ(g_comp[i].busy, 0);
    }

    /* roll-back of a failing wf_app_initialize touches only what that call initialised */
    reset_app();
    g_state[2].fail_initialize = WF_EXHAUSTED;
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_OK);
    trace_reset();
    CHECK_ST(wf_app_initialize(&g_app), WF_EXHAUSTED);
    TRACE_IS("Im Ic Rm ");
    CHECK_EQ(g_comp[0].state, WF_STATE_INITIALIZED);
    CHECK_EQ(g_comp[1].state, WF_STATE_RELEASED);
    CHECK_EQ(g_comp[2].state, WF_STATE_FAILED);
    CHECK_ST(wf_app_start(&g_app), WF_STATE);    /* not startable as a whole any more */
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_OK); /* the healthy one still is */
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);     /* dev and the failed one */

    /* roll-back of a failing wf_app_start leaves a component alone that ran before */
    reset_app();
    g_state[2].fail_start = WF_IO;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_OK);
    trace_reset();
    CHECK_ST(wf_app_start(&g_app), WF_IO);
    TRACE_IS("Sm Sc Tm ");
    CHECK_EQ(g_comp[0].state, WF_STATE_RUNNING);
    CHECK_EQ(g_comp[1].state, WF_STATE_STOPPED);
    CHECK_EQ(g_comp[2].state, WF_STATE_FAILED);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);

    /* the plain sequence, as generated code has always used it */
    reset_app();
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    TRACE_IS("Id Im Ic Sd Sm Sc Tc Tm Td Rc Rm Rd ");
}

/* ---- the connection table --------------------------------------------------------- */
static void init_link_conn(void)
{
    atomic_store(&g_seen, 0u);
    atomic_store(&g_bad, 0u);
    wf_conn_config cfg = { .name = "link", .kind = WF_CONN_DIRECT, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_storage,
                           .pool_storage_bytes = sizeof(g_storage), .dst_handler = sink_handler };
    CHECK_ST(wf_conn_init(&g_link_conn, &cfg), WF_OK);
    g_links[0] = (wf_connection){ .id = "c_ctl_modem", .from_instance = "ctl", .from_port = "out",
                                  .to_instance = "modem", .to_port = "in", .conn = &g_link_conn };
    /* only the receiving end is in this process: the sender "far" lives elsewhere */
    g_links[1] = (wf_connection){ .id = "c_far_dev", .from_instance = "far", .from_port = "out",
                                  .to_instance = "dev", .to_port = "in", .conn = NULL };
    g_links[2] = (wf_connection){ .id = "c_dev_modem", .from_instance = "dev", .from_port = "status",
                                  .to_instance = "modem", .to_port = "status", .conn = NULL };
    g_app.connections = g_links;
    g_app.connection_count = 3u;
}

static void test_connection_table(void)
{
    /* no table: the functions say so and the life cycle is what it was */
    reset_app();
    CHECK(wf_app_find_connection(&g_app, "c_ctl_modem") == NULL);
    CHECK_ST(wf_app_connect(&g_app, "c_ctl_modem"), WF_INVALID);
    CHECK_ST(wf_app_disconnect(&g_app, "c_ctl_modem"), WF_INVALID);
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);

    reset_app();
    init_link_conn();
    CHECK(wf_app_find_connection(&g_app, "c_ctl_modem") == &g_links[0]);
    CHECK(wf_app_find_connection(&g_app, "c_dev_modem") == &g_links[2]);
    CHECK(wf_app_find_connection(&g_app, "nothing") == NULL);
    CHECK(wf_app_find_connection(&g_app, NULL) == NULL);
    CHECK(wf_app_find_connection(NULL, "c_ctl_modem") == NULL);
    CHECK_ST(wf_app_connect(&g_app, "nothing"), WF_INVALID);
    CHECK_ST(wf_app_disconnect(&g_app, "nothing"), WF_INVALID);
    CHECK_ST(wf_app_connect(&g_app, "c_ctl_modem"), WF_STATE); /* its components are not initialised */
    CHECK(!g_links[0].connected);

    CHECK_ST(wf_app_initialize(&g_app), WF_OK); /* the manager connects the table */
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK(g_links[i].connected);
    }
    CHECK(wf_conn_enabled(&g_link_conn));
    CHECK_ST(send_seq(&g_link_conn, 1u), WF_OK);
    CHECK_ST(wf_app_connect(&g_app, "c_ctl_modem"), WF_OK); /* already connected */

    CHECK_ST(wf_app_start(&g_app), WF_OK);
    CHECK_ST(wf_app_disconnect(&g_app, "c_ctl_modem"), WF_OK); /* while running */
    CHECK(!g_links[0].connected);
    CHECK(g_links[1].connected);
    CHECK(!wf_conn_enabled(&g_link_conn));
    CHECK_ST(send_seq(&g_link_conn, 2u), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_app_disconnect(&g_app, "c_ctl_modem"), WF_OK); /* already disconnected */
    CHECK_EQ(refused_of(&g_link_conn), 1);
    CHECK_ST(wf_app_connect(&g_app, "c_ctl_modem"), WF_OK);     /* reconnect */
    CHECK(g_links[0].connected);
    CHECK_ST(send_seq(&g_link_conn, 3u), WF_OK);
    CHECK_EQ(atomic_load(&g_seen), 2);

    /* an entry without a sending end here only records the state */
    CHECK_ST(wf_app_disconnect(&g_app, "c_far_dev"), WF_OK);
    CHECK(!g_links[1].connected);
    CHECK_ST(wf_app_connect(&g_app, "c_far_dev"), WF_OK);
    CHECK(g_links[1].connected);

    /* releasing one component closes its connections, and only those */
    CHECK_ST(wf_app_stop(&g_app), WF_OK);
    CHECK_ST(wf_app_component_release(&g_app, "ctl"), WF_OK);
    CHECK(!g_links[0].connected);
    CHECK(g_links[1].connected);
    CHECK(g_links[2].connected);
    CHECK(!wf_conn_enabled(&g_link_conn));
    CHECK_ST(wf_app_connect(&g_app, "c_ctl_modem"), WF_STATE); /* one end is gone */
    CHECK_ST(wf_app_connect(&g_app, "c_dev_modem"), WF_OK);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK(!g_links[i].connected);
    }
    CHECK_ST(send_seq(&g_link_conn, 4u), WF_ERR_NOT_CONNECTED);
    CHECK_ST(wf_conn_set_enabled(&g_link_conn, true), WF_OK);
    check_pool_complete(&g_link_conn);

    /* component by component: a connection opens when its last local end is initialised */
    reset_app();
    init_link_conn();
    CHECK_ST(wf_app_component_initialize(&g_app, "ctl"), WF_OK);
    CHECK(!g_links[0].connected); /* modem is still new */
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_OK);
    CHECK(g_links[1].connected);  /* its other end is not in this process */
    CHECK(!g_links[2].connected);
    CHECK_ST(wf_app_component_initialize(&g_app, "modem"), WF_OK);
    CHECK(g_links[0].connected);
    CHECK(g_links[2].connected);
    CHECK_ST(wf_app_release(&g_app), WF_OK);

    /* a failing wf_app_initialize leaves nothing connected */
    reset_app();
    init_link_conn();
    g_state[2].fail_initialize = WF_IO;
    CHECK_ST(wf_app_initialize(&g_app), WF_IO);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK(!g_links[i].connected);
    }
}

/* ---- property kinds and the new property types ----------------------------------- */
static void test_property_kinds(void)
{
    reset_app();
    uint32_t u32 = 0u;
    uint8_t u8 = 0u;
    size_t got = 0u;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);

    /* kinds == 0: exactly the old rules */
    u32 = 77u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "gain", &u32, sizeof(u32)), WF_OK);
    u32 = 0u;
    CHECK_ST(wf_app_query(&g_app, "dev", "gain", &u32, sizeof(u32), &got), WF_OK);
    CHECK_EQ(u32, 77);
    CHECK_EQ(got, 4);

    /* allocation + query, read-only */
    u8 = 9u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "channels", &u8, sizeof(u8)), WF_INVALID);
    CHECK_ST(wf_app_query(&g_app, "dev", "channels", &u8, sizeof(u8), &got), WF_OK);
    CHECK_EQ(u8, 4);
    /* allocation only: neither configurable nor queryable */
    int32_t i32 = 3;
    CHECK_ST(wf_app_configure(&g_app, "dev", "power", &i32, sizeof(i32)), WF_INVALID);
    CHECK_ST(wf_app_query(&g_app, "dev", "power", &i32, sizeof(i32), &got), WF_INVALID);
    CHECK_EQ(g_state[0].power, 10);
    /* configure only */
    u32 = 5u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "secret", &u32, sizeof(u32)), WF_OK);
    CHECK_EQ(g_state[0].secret, 5);
    CHECK_ST(wf_app_query(&g_app, "dev", "secret", &u32, sizeof(u32), &got), WF_INVALID);
    /* execparam only, not read-only: still no configure and no query */
    CHECK_ST(wf_app_configure(&g_app, "dev", "boot", &u32, sizeof(u32)), WF_INVALID);
    CHECK_ST(wf_app_query(&g_app, "dev", "boot", &u32, sizeof(u32), &got), WF_INVALID);
    CHECK_EQ(g_state[0].boot, 0);

    /* string: fixed size, terminated inside its storage */
    char text[8] = { 'r', 'a', 'd', 'i', 'o', '\0', 'x', 'x' };
    CHECK_ST(wf_app_configure(&g_app, "dev", "name", text, sizeof(text)), WF_OK);
    CHECK(strcmp(g_state[0].name, "radio") == 0);
    CHECK_ST(wf_app_configure(&g_app, "dev", "name", "abc", 4u), WF_INVALID);       /* not the full buffer */
    char unterminated[8] = { 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h' };
    CHECK_ST(wf_app_configure(&g_app, "dev", "name", unterminated, sizeof(unterminated)), WF_INVALID);
    CHECK(strcmp(g_state[0].name, "radio") == 0);
    char out[8];
    memset(out, 'z', sizeof(out));
    CHECK_ST(wf_app_query(&g_app, "dev", "name", out, sizeof(out), &got), WF_OK);
    CHECK(strcmp(out, "radio") == 0);
    CHECK_EQ(got, 8);
    CHECK_ST(wf_app_query(&g_app, "dev", "name", out, 7u, &got), WF_TOO_SMALL);
    memcpy(g_state[0].name, unterminated, sizeof(unterminated)); /* a component that forgot the NUL */
    CHECK_ST(wf_app_query(&g_app, "dev", "name", out, sizeof(out), &got), WF_OK);
    CHECK_EQ(out[7], '\0');
    CHECK(memcmp(out, "abcdefg", 7u) == 0);

    /* sequence: the count is checked against the capacity */
    struct { uint32_t count; uint16_t items[4]; } hops = { .count = 3u, .items = { 11u, 12u, 13u, 0u } };
    CHECK_ST(wf_app_configure(&g_app, "dev", "hops", &hops, sizeof(hops)), WF_OK);
    CHECK_EQ(g_state[0].hops.count, 3);
    CHECK_EQ(g_state[0].hops.items[2], 13);
    hops.count = 4u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "hops", &hops, sizeof(hops)), WF_OK);
    hops.count = 5u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "hops", &hops, sizeof(hops)), WF_INVALID);
    CHECK_EQ(g_state[0].hops.count, 4);
    CHECK_ST(wf_app_configure(&g_app, "dev", "hops", &hops, sizeof(hops) - 2u), WF_INVALID);
    memset(&hops, 0, sizeof(hops));
    CHECK_ST(wf_app_query(&g_app, "dev", "hops", &hops, sizeof(hops), &got), WF_OK);
    CHECK_EQ(hops.count, 4);
    CHECK_EQ(got, sizeof(hops));

    /* struct: copied as a block */
    struct { uint64_t freq; uint32_t bw; } chan;
    memset(&chan, 0, sizeof(chan));
    chan.freq = 2400000000u;
    chan.bw = 1000000u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "chan", &chan, sizeof(chan)), WF_OK);
    CHECK_EQ(g_state[0].chan.freq, 2400000000ll);
    memset(&chan, 0, sizeof(chan));
    CHECK_ST(wf_app_query(&g_app, "dev", "chan", &chan, sizeof(chan), &got), WF_OK);
    CHECK_EQ(chan.bw, 1000000);
    CHECK_ST(wf_app_release(&g_app), WF_OK);

    /* a table from before the field existed (positional initialisers, kinds zero) */
    reset_app();
    g_comp[0].properties = g_old_props;
    g_comp[0].property_count = 2u;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    u32 = 8u;
    CHECK_ST(wf_app_configure(&g_app, "dev", "gain", &u32, sizeof(u32)), WF_OK);
    CHECK_ST(wf_app_query(&g_app, "dev", "gain", &u32, sizeof(u32), &got), WF_OK);
    CHECK_ST(wf_app_configure(&g_app, "dev", "channels", &u8, sizeof(u8)), WF_INVALID); /* read-only */
    CHECK_ST(wf_app_query(&g_app, "dev", "channels", &u8, sizeof(u8), &got), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_INVALID); /* no allocation kind */
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_UNLOCKED);
    CHECK_EQ(wf_app_operational_state(&g_app, "dev"), WF_OPER_ENABLED);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

/* ---- capacity, usage, admin and operational state -------------------------------- */
static void test_capacity(void)
{
    reset_app();
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_STATE); /* not initialised */
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_UNLOCKED);
    CHECK_EQ(wf_app_operational_state(&g_app, "dev"), WF_OPER_ENABLED);
    CHECK_EQ(wf_app_usage_state(&g_app, "nobody"), WF_USAGE_IDLE);
    CHECK_EQ(wf_app_admin_state(&g_app, "nobody"), WF_ADMIN_LOCKED);
    CHECK_EQ(wf_app_operational_state(&g_app, "nobody"), WF_OPER_DISABLED);

    CHECK_ST(wf_app_allocate_capacity(&g_app, "nobody", "channels", 1u), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "nothing", 1u), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", NULL, 1u), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "gain", 1u), WF_INVALID);   /* not an allocation property */
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "gain", 1u), WF_INVALID);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "channels", 1u), WF_ERR_CAPACITY); /* nothing allocated */

    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 0u), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 3u), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 2u), WF_ERR_CAPACITY); /* 1 left */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", UINT64_MAX), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_ERR_CAPACITY);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE); /* power is still free */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "power", 10u), WF_OK); /* total read without the query kind */
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_BUSY);
    CHECK_EQ(wf_app_usage_state(&g_app, "modem"), WF_USAGE_IDLE);  /* per component */
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "power", 11u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "power", 4u), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE);

    /* the total follows the property value; a negative value is no capacity */
    g_state[0].power = -5;
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "power", 1u), WF_ERR_CAPACITY);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_BUSY);
    g_state[0].power = 10;

    /* admin state: locking a device in use shuts it down first */
    CHECK_ST(wf_app_set_admin_state(&g_app, "nobody", WF_ADMIN_LOCKED), WF_INVALID);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_SHUTTING_DOWN), WF_INVALID);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", (wf_admin_state)9), WF_INVALID);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_LOCKED), WF_OK);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_SHUTTING_DOWN);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "power", 1u), WF_STATE);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "power", 6u), WF_OK);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_SHUTTING_DOWN); /* channels still held */
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "channels", 4u), WF_OK);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_LOCKED);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_STATE);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_UNLOCKED), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_OK);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_LOCKED), WF_OK);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_UNLOCKED), WF_OK); /* cancels the shutdown */
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_UNLOCKED);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "channels", 1u), WF_OK);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_UNLOCKED);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_LOCKED), WF_OK);  /* idle: locked at once */
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_LOCKED);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_UNLOCKED), WF_OK);
    /* the admin state gates allocation only */
    CHECK_ST(wf_app_set_admin_state(&g_app, "modem", WF_ADMIN_LOCKED), WF_OK);
    CHECK_ST(wf_app_component_start(&g_app, "modem"), WF_OK);
    CHECK_ST(wf_app_component_stop(&g_app, "modem"), WF_OK);

    /* operational state */
    CHECK_ST(wf_app_set_operational_state(&g_app, "nobody", WF_OPER_DISABLED), WF_INVALID);
    CHECK_ST(wf_app_set_operational_state(&g_app, "dev", (wf_operational_state)5), WF_INVALID);
    CHECK_ST(wf_app_set_operational_state(&g_app, "dev", WF_OPER_DISABLED), WF_OK);
    CHECK_EQ(wf_app_operational_state(&g_app, "dev"), WF_OPER_DISABLED);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_STATE);
    CHECK_ST(wf_app_set_operational_state(&g_app, "dev", WF_OPER_ENABLED), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 2u), WF_OK);

    /* allowed while running and stopped; release clears what is allocated */
    CHECK_ST(wf_app_component_start(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_OK);
    CHECK_ST(wf_app_component_stop(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "channels", 1u), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "channels", 1u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "channels", 1u), WF_STATE);
    for (uint32_t i = 0; i < WF_CAPACITY_SLOTS; i++) {
        CHECK_EQ(g_comp[0].capacity_used[i], 0);
    }
}

/* More allocation properties than the manager tracks, a non-integer one, no query operation. */
static wf_status many_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    (void)self;
    uint32_t v = 100u + index;
    if (cap < sizeof(v)) {
        return WF_INVALID;
    }
    memcpy(value, &v, sizeof(v));
    *bytes = sizeof(v);
    return WF_OK;
}

static const wf_component_ops g_many_ops = { .query = many_query };
static const wf_component_ops g_blind_ops = { .initialize = op_initialize };
static const char *const g_many_ids[WF_CAPACITY_SLOTS + 3u] = {
    "plain", "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8", "a9", "a10", "a11", "a12", "a13", "a14",
    "a15", "a16", "text",
};
static wf_property_desc g_many_props[WF_CAPACITY_SLOTS + 3u];

/* SCA-FINAL (S-06): the built-in capacity of a device without an integer allocation property:
 * the distinct instances the connection table connects to it. */
static const wf_property_desc g_plain_props[] = {
    { .id = "gain", .type = WF_T_U32, .readonly = false, .bytes = 4 },
    { .id = "name", .type = WF_T_STRING, .readonly = false, .bytes = 8, .kinds = WF_PK_ALLOCATION },
};

static void test_users_capacity(void)
{
    reset_app();
    static wf_connection links[4];
    links[0] = (wf_connection){ .id = "a", .from_instance = "modem", .from_port = "out", .to_instance = "dev",
                                .to_port = "in" };
    links[1] = (wf_connection){ .id = "b", .from_instance = "dev", .from_port = "status", .to_instance = "modem",
                                .to_port = "status" };   /* the same user again */
    links[2] = (wf_connection){ .id = "c", .from_instance = "far", .from_port = "out", .to_instance = "dev",
                                .to_port = "in" };       /* a user in another process */
    links[3] = (wf_connection){ .id = "d", .from_instance = "ctl", .from_port = "out", .to_instance = "modem",
                                .to_port = "in" };       /* not the device's */
    g_app.connections = links;
    g_app.connection_count = 4u;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    /* a device with an integer allocation property of its own has no built-in capacity */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 1u), WF_INVALID);
    g_comp[0].properties = g_plain_props;
    g_comp[0].property_count = 2u;
    CHECK_ST(wf_app_allocate_capacity(&g_app, "modem", WF_USERS_CAPACITY_ID, 1u), WF_INVALID);   /* not a device */
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    uint64_t total = 0u;
    CHECK_ST(wf_app_capacity_total(&g_app, "dev", WF_USERS_CAPACITY_ID, &total), WF_OK);
    CHECK_EQ(total, 2u);
    CHECK_ST(wf_app_capacity_total(&g_app, "dev", "name", &total), WF_INVALID);   /* not an integer */
    CHECK_ST(wf_app_capacity_total(&g_app, "modem", WF_USERS_CAPACITY_ID, &total), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 1u), WF_OK);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE);
    CHECK_EQ(g_comp[0].capacity_used[1], 1u);   /* the slot after the one allocation property */
    uint64_t used = 9u;   /* SCA-LAST: what is allocated, read back */
    CHECK_ST(wf_app_capacity_used(&g_app, "dev", WF_USERS_CAPACITY_ID, &used), WF_OK);
    CHECK_EQ(used, 1u);
    CHECK_ST(wf_app_capacity_used(&g_app, "dev", "name", &used), WF_INVALID);   /* not an integer */
    CHECK_ST(wf_app_capacity_used(&g_app, "modem", WF_USERS_CAPACITY_ID, &used), WF_INVALID);
    CHECK_ST(wf_app_capacity_used(&g_app, "dev", WF_USERS_CAPACITY_ID, NULL), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 2u), WF_ERR_CAPACITY);   /* 2 users */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 1u), WF_OK);
    CHECK_ST(wf_app_capacity_used(&g_app, "dev", WF_USERS_CAPACITY_ID, &used), WF_OK);
    CHECK_EQ(used, 2u);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_BUSY);
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_LOCKED), WF_OK);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_SHUTTING_DOWN);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 3u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 2u), WF_OK);
    CHECK_ST(wf_app_capacity_used(&g_app, "dev", WF_USERS_CAPACITY_ID, &used), WF_OK);   /* SCA-LAST */
    CHECK_EQ(used, 0u);
    CHECK_EQ(wf_app_admin_state(&g_app, "dev"), WF_ADMIN_LOCKED);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    /* no connection: no capacity */
    g_app.connection_count = 0u;
    CHECK_ST(wf_app_set_admin_state(&g_app, "dev", WF_ADMIN_UNLOCKED), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", WF_USERS_CAPACITY_ID, 1u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

/* SCA-LAST: STACK_SIZE / PRIORITY execute options on an instance's contexts before they start. */
static wf_event g_xq[4][4];
static WF_ALIGNAS(16) uint8_t g_xstack[8192];
static WF_ALIGNAS(16) uint8_t g_xstack2[16384];   /* the contexts started here have static stacks (RTOS ports) */
static wf_context g_xctx[4];

static void xsched(int i, uint32_t *stack, uint32_t *priority)
{
    wf_context_sched s;
    CHECK_ST(wf_context_get_sched(&g_xctx[i], &s), WF_OK);
    *stack = s.requested_stack_bytes;
    *priority = s.requested_priority;
}

static void x_handler(void *instance, void *msg, uint64_t arg) { (void)instance; (void)msg; (void)arg; }

static void test_exec_options(void)
{
    reset_app();
    const wf_context_config cfg[4] = {
        { .name = "dev.a", .priority = 50u, .stack_bytes = 65536u, .queue_storage = g_xq[0], .queue_capacity = 4u },
        { .name = "dev.b", .priority = 40u, .stack_bytes = 32768u, .queue_storage = g_xq[1], .queue_capacity = 4u },
        { .name = "devx.c", .priority = 10u, .stack_bytes = 16384u, .stack = g_xstack2, .queue_storage = g_xq[2],
          .queue_capacity = 4u },
        /* static stack storage of 8192 bytes, as on an RTOS */
        { .name = "ctl.s", .priority = 20u, .stack_bytes = 8192u, .stack = g_xstack, .queue_storage = g_xq[3],
          .queue_capacity = 4u },
    };
    static wf_context *const table[4] = { &g_xctx[0], &g_xctx[1], &g_xctx[2], &g_xctx[3] };
    for (int i = 0; i < 4; i++) {
        CHECK_ST(wf_context_init(&g_xctx[i], &cfg[i]), WF_OK);
    }
    g_app.contexts = table;
    g_app.context_count = 4u;
    uint32_t stack = 0u, priority = 0u;
    wf_exec_options got;
    CHECK_ST(wf_app_exec_options(&g_app, "dev", &got), WF_OK);   /* what the SPD describes */
    CHECK(got.set_stack && got.stack_bytes == 65536u && got.set_priority && got.priority == 50u);
    CHECK_ST(wf_app_exec_options(&g_app, "nobody", &got), WF_INVALID);
    CHECK_ST(wf_app_exec_options(&g_app, "modem", &got), WF_UNAVAILABLE);   /* "devx.c" is not modem's or dev's */
    CHECK_ST(wf_app_exec_options(&g_app, "dev", NULL), WF_INVALID);

    /* the SPD's own values change nothing */
    wf_exec_options o = { .set_stack = true, .stack_bytes = 65536u, .set_priority = true, .priority = 50u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_OK);
    xsched(0, &stack, &priority);
    CHECK(stack == 65536u && priority == 50u);
    xsched(1, &stack, &priority);
    CHECK(stack == 32768u && priority == 40u);
    /* PRIORITY moves the highest, the others keep their distance; STACK_SIZE scales */
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = 131072u, .set_priority = true, .priority = 60u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_OK);
    xsched(0, &stack, &priority);
    CHECK(stack == 131072u && priority == 60u);
    xsched(1, &stack, &priority);
    CHECK(stack == 65536u && priority == 50u);
    xsched(2, &stack, &priority);
    CHECK(stack == 16384u && priority == 10u);   /* another instance's context: untouched */
    /* only one of them */
    o = (wf_exec_options){ .set_priority = true, .priority = 55u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_OK);
    xsched(1, &stack, &priority);
    CHECK(stack == 65536u && priority == 45u);
    /* refused, nothing changed: out of the model limits, or a context would leave them */
    o = (wf_exec_options){ .set_priority = true, .priority = 100u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_INVALID);
    o = (wf_exec_options){ .set_priority = true, .priority = 5u };   /* dev.b would be -5 */
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_INVALID);
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = 512u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_INVALID);
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = WF_CONTEXT_STACK_MAX + 1u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_INVALID);
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = 1024u, .set_priority = true, .priority = 99u };   /* b: 512 */
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", &o), WF_INVALID);
    xsched(0, &stack, &priority);
    CHECK(stack == 131072u && priority == 55u);
    xsched(1, &stack, &priority);
    CHECK(stack == 65536u && priority == 45u);
    CHECK_ST(wf_app_set_exec_options(&g_app, "dev", NULL), WF_INVALID);
    CHECK_ST(wf_app_set_exec_options(&g_app, "nobody", &o), WF_INVALID);
    o = (wf_exec_options){ .set_priority = true, .priority = 30u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "modem", &o), WF_UNAVAILABLE);
    /* static stack storage: smaller fits, larger does not (no heap to grow it) */
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = 16384u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "ctl", &o), WF_TOO_SMALL);
    o = (wf_exec_options){ .set_stack = true, .stack_bytes = 4096u, .set_priority = true, .priority = 30u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "ctl", &o), WF_OK);
    xsched(3, &stack, &priority);
    CHECK(stack == 4096u && priority == 30u);
    /* direct calls */
    CHECK(strcmp(wf_context_name(&g_xctx[3]), "ctl.s") == 0);
    CHECK(wf_context_name(NULL) == NULL);
    CHECK_ST(wf_context_set_exec(NULL, 4096u, 1u), WF_INVALID);
    CHECK_ST(wf_context_set_exec(&g_xctx[2], 4096u, 100u), WF_INVALID);
    CHECK_ST(wf_context_set_exec(&g_xctx[2], 1023u, 1u), WF_INVALID);
    CHECK_ST(wf_context_set_exec(&g_xctx[2], 16384u, 12u), WF_OK);
    /* once its thread exists the image runs: refused, nothing changed */
    CHECK_ST(wf_context_start(&g_xctx[2]), WF_OK);
    CHECK_ST(wf_context_set_exec(&g_xctx[2], 32768u, 13u), WF_STATE);
    wf_context_sched s;
    CHECK_ST(wf_context_get_sched(&g_xctx[2], &s), WF_OK);
    CHECK(s.started && s.requested_stack_bytes == 16384u && s.requested_priority == 12u);
    o = (wf_exec_options){ .set_priority = true, .priority = 11u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "devx", &o), WF_INVALID);   /* not a component of the app */
    CHECK_ST(wf_context_start(&g_xctx[3]), WF_OK);
    o = (wf_exec_options){ .set_priority = true, .priority = 31u };
    CHECK_ST(wf_app_set_exec_options(&g_app, "ctl", &o), WF_STATE);   /* ctl.s runs: unchanged */
    xsched(3, &stack, &priority);
    CHECK(stack == 4096u && priority == 30u);
    wf_event ev = { .fn = x_handler };
    CHECK_ST(wf_context_post(&g_xctx[3], &ev), WF_OK);
    CHECK_ST(wf_context_stop(&g_xctx[3], 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_xctx[2], 1000000u), WF_OK);
    CHECK_ST(wf_context_set_exec(&g_xctx[3], 4096u, 30u), WF_STATE);   /* stopped: it has run */
}

static void test_capacity_limits(void)
{
    reset_app();
    uint32_t n = WF_CAPACITY_SLOTS + 3u;
    for (uint32_t i = 0; i < n; i++) {
        g_many_props[i] = (wf_property_desc){ .id = g_many_ids[i], .type = WF_T_U32, .readonly = true, .bytes = 4,
                                              .kinds = (i == 0u) ? WF_PK_QUERY : (WF_PK_ALLOCATION | WF_PK_QUERY) };
    }
    g_many_props[n - 1u].type = WF_T_STRING; /* allocation kind on a type that cannot count */
    g_comp[0].properties = g_many_props;
    g_comp[0].property_count = n;
    g_comp[0].ops = &g_many_ops;
    CHECK_ST(wf_app_component_initialize(&g_app, "dev"), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "plain", 1u), WF_INVALID);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "a0", 101u), WF_OK);   /* property 1: total 101 */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "a0", 1u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "a15", 116u), WF_OK);  /* the last tracked one */
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "a15", 1u), WF_ERR_CAPACITY);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "a16", 1u), WF_EXHAUSTED);
    CHECK_ST(wf_app_deallocate_capacity(&g_app, "dev", "a16", 1u), WF_EXHAUSTED);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "dev", "text", 1u), WF_INVALID);
    CHECK_EQ(g_comp[0].capacity_used[0], 101);
    CHECK_EQ(g_comp[0].capacity_used[15], 116);
    CHECK_EQ(g_comp[0].capacity_used[1], 0);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_ACTIVE);
    CHECK_ST(wf_app_component_release(&g_app, "dev"), WF_OK);

    /* a component without a query operation cannot tell its total */
    g_comp[1].ops = &g_blind_ops;
    CHECK_ST(wf_app_component_initialize(&g_app, "modem"), WF_OK);
    CHECK_ST(wf_app_allocate_capacity(&g_app, "modem", "channels", 1u), WF_UNAVAILABLE);
    CHECK_EQ(wf_app_usage_state(&g_app, "modem"), WF_USAGE_IDLE);
    CHECK_ST(wf_app_component_release(&g_app, "modem"), WF_OK);
}

/* Two contexts fight over one unit of capacity: it is never handed out twice. */
#define FIGHT_ROUNDS 4000u
static _Atomic uint32_t g_holders, g_double, g_fight_done, g_fight_got, g_fight_bad;

static void fight_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    for (uint32_t i = 0; i < FIGHT_ROUNDS; i++) {
        wf_status st = wf_app_allocate_capacity(&g_app, "dev", "channels", 1u);
        if (st == WF_OK) {
            if (atomic_fetch_add(&g_holders, 1u) != 0u) {
                atomic_fetch_add(&g_double, 1u);
            }
            atomic_fetch_add(&g_fight_got, 1u);
            (void)wf_app_usage_state(&g_app, "dev");
            atomic_fetch_sub(&g_holders, 1u);
            if (wf_app_deallocate_capacity(&g_app, "dev", "channels", 1u) != WF_OK) {
                atomic_fetch_add(&g_fight_bad, 1u);
            }
        } else if (st != WF_ERR_CAPACITY) {
            atomic_fetch_add(&g_fight_bad, 1u);
        }
        if ((i & 63u) == 0u) {
            wf_sleep_us(100u); /* give the other context a turn on every platform */
        }
    }
    atomic_fetch_add(&g_fight_done, 1u);
}

static void test_capacity_concurrent(void)
{
    reset_app();
    g_state[0].channels = 1u;
    CHECK_ST(wf_app_initialize(&g_app), WF_OK);
    atomic_store(&g_holders, 0u);
    atomic_store(&g_double, 0u);
    atomic_store(&g_fight_done, 0u);
    atomic_store(&g_fight_got, 0u);
    atomic_store(&g_fight_bad, 0u);
    wf_context_config a = { .name = "alloc_a", .priority = 10, .stack = g_stacks[1],
                            .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sender_queue,
                            .queue_capacity = 4 };
    wf_context_config b = a;
    b.name = "alloc_b";
    b.stack = g_stacks[2];
    b.queue_storage = g_sender2_queue;
    CHECK_ST(wf_context_init(&g_sender, &a), WF_OK);
    CHECK_ST(wf_context_init(&g_sender2, &b), WF_OK);
    wf_event go = { .fn = fight_handler };
    CHECK_ST(wf_context_post(&g_sender, &go), WF_OK);
    CHECK_ST(wf_context_post(&g_sender2, &go), WF_OK);
    CHECK_ST(wf_context_start(&g_sender), WF_OK);
    CHECK_ST(wf_context_start(&g_sender2), WF_OK);
    WAIT_FOR(atomic_load(&g_fight_done) == 2u, 60000);
    CHECK_EQ(atomic_load(&g_fight_done), 2);
    CHECK_ST(wf_context_stop(&g_sender, 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_sender2, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_double), 0);
    CHECK_EQ(atomic_load(&g_fight_bad), 0);
    CHECK(atomic_load(&g_fight_got) > 0u);
    CHECK_EQ(g_comp[0].capacity_used[0], 0);
    CHECK_EQ(wf_app_usage_state(&g_app, "dev"), WF_USAGE_IDLE);
    CHECK_ST(wf_app_release(&g_app), WF_OK);
}

static void test_status_strings(void)
{
    CHECK(strcmp(wf_status_str(WF_ERR_NOT_CONNECTED), "not_connected") == 0);
    CHECK(strcmp(wf_status_str(WF_ERR_CAPACITY), "capacity") == 0);
    CHECK_EQ(WF_ERR_NOT_CONNECTED, 12);
    CHECK_EQ(WF_ERR_CAPACITY, 13);
    CHECK_EQ(WF_DROPPED, 11); /* the existing codes did not move */
    CHECK_EQ(WF_T_STRING, WF_T_F64 + 1);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    (void)test_msg_decode; /* this file only sends */
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_status_strings);
    RUN(test_enable_direct);
    RUN(test_enable_local_drains);
    RUN(test_enable_remote_flushes);
    RUN(test_disconnect_while_sending);
    RUN(test_component_lifecycle);
    RUN(test_mixed_lifecycle);
    RUN(test_connection_table);
    RUN(test_property_kinds);
    RUN(test_capacity);
    RUN(test_capacity_limits);
    RUN(test_users_capacity);   /* SCA-FINAL */
    RUN(test_exec_options);     /* SCA-LAST */
    RUN(test_capacity_concurrent);
    wf_runtime_shutdown();
    return wf_test_finish("test_sca");
}
