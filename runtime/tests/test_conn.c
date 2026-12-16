/* wf_conn: the three kinds, the four overflow policies, the loan bound, deadline
 * accounting, DIRECT synchronous delivery, REMOTE framing and backpressure. */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf_test.h"

#define DEPTH 4u
TEST_STACK(g_stacks, 5);

/* ---- a recording destination ------------------------------------------------- */
#define LOG_N 64u
typedef struct {
    _Atomic uint32_t count;
    uint32_t seq[LOG_N];
    _Atomic uint32_t corrupt;
    _Atomic uint32_t wrong_ctx;
    wf_context *expect_ctx;      /* NULL: do not check */
    volatile bool in_handler;
} sink;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)arg;
    sink *s = instance;
    const test_msg *m = msg;
    s->in_handler = true;
    if (m == NULL || !test_msg_ok(m)) {
        atomic_fetch_add(&s->corrupt, 1u);
    }
    if (s->expect_ctx != NULL && !wf_context_is_current(s->expect_ctx)) {
        atomic_fetch_add(&s->wrong_ctx, 1u);
    }
    uint32_t n = atomic_load(&s->count);
    if (n < LOG_N && m != NULL) {
        s->seq[n] = m->seq;
    }
    atomic_store(&s->count, n + 1u);
    s->in_handler = false;
}

static WF_ALIGNAS(16) unsigned char g_pool_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static wf_conn g_conn;
static sink g_sink;
static wf_context g_dst;
static wf_event g_dst_queue[32];

static void send_seq(wf_conn *c, uint32_t seq, wf_status expect)
{
    test_msg m;
    test_msg_fill(&m, seq);
    CHECK_ST(wf_conn_send(c, &m), expect);
}

static void init_dst(void)
{
    wf_context_config cfg = { .name = "dst", .priority = 50, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_dst_queue,
                              .queue_capacity = 32 };
    CHECK_ST(wf_context_init(&g_dst, &cfg), WF_OK);
    memset(&g_sink, 0, sizeof(g_sink));
    g_sink.expect_ctx = &g_dst;
}

/* ---- DIRECT ------------------------------------------------------------------ */
static void test_direct(void)
{
    memset(&g_sink, 0, sizeof(g_sink));
    wf_conn_config cfg = { .name = "direct", .kind = WF_CONN_DIRECT, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .dst_handler = sink_handler,
                           .dst_instance = &g_sink };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    for (uint32_t i = 1; i <= 10u; i++) {
        void *loan = NULL;
        CHECK_ST(wf_conn_loan(&g_conn, &loan), WF_OK);
        test_msg_fill(loan, i);
        CHECK_EQ(atomic_load(&g_sink.count), i - 1u);
        CHECK_ST(wf_conn_commit(&g_conn, loan), WF_OK);
        CHECK_EQ(atomic_load(&g_sink.count), i); /* the handler ran inside commit, in this thread */
        CHECK_EQ(g_sink.seq[i - 1u], i);
    }
    CHECK_EQ(atomic_load(&g_sink.corrupt), 0);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 10);
    CHECK_EQ(st.delivered, 10);
    CHECK_EQ(st.full, 0);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.high_water, 1); /* the block went back after every call */
    CHECK_EQ(wf_conn_pending(&g_conn), 0);

    wf_conn_config bad = cfg;
    bad.dst_handler = NULL;
    wf_conn scratch;
    CHECK_ST(wf_conn_init(&scratch, &bad), WF_INVALID);
    bad = cfg;
    bad.queue_depth = 0u;
    CHECK_ST(wf_conn_init(&scratch, &bad), WF_INVALID);
    bad = cfg;
    bad.pool_storage_bytes -= 1u;
    CHECK_ST(wf_conn_init(&scratch, &bad), WF_TOO_SMALL);
}

/* ---- loan bound and misuse --------------------------------------------------- */
static void test_loan_bound(void)
{
    memset(&g_sink, 0, sizeof(g_sink));
    wf_conn_config cfg = { .name = "loans", .kind = WF_CONN_DIRECT, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .dst_handler = sink_handler,
                           .dst_instance = &g_sink };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    void *loans[DEPTH], *extra = NULL;
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_ST(wf_conn_loan(&g_conn, &loans[i]), WF_OK);
        test_msg_fill(loans[i], 100u + i);
    }
    CHECK_ST(wf_conn_loan(&g_conn, &extra), WF_FULL); /* queue_depth blocks are outstanding */
    CHECK(extra == NULL);
    CHECK_ST(wf_conn_cancel(&g_conn, loans[0]), WF_OK);
    CHECK_ST(wf_conn_cancel(&g_conn, loans[0]), WF_INVALID);      /* cancelled twice */
    CHECK_ST(wf_conn_commit(&g_conn, loans[0]), WF_INVALID);      /* no longer on loan */
    CHECK_ST(wf_conn_loan(&g_conn, &extra), WF_OK);
    test_msg_fill(extra, 100u);
    CHECK_ST(wf_conn_commit(&g_conn, extra), WF_OK);
    CHECK_ST(wf_conn_commit(&g_conn, extra), WF_INVALID);         /* committed twice */
    CHECK_ST(wf_conn_cancel(&g_conn, extra), WF_INVALID);         /* cancel after commit */
    test_msg local;
    CHECK_ST(wf_conn_commit(&g_conn, &local), WF_INVALID);        /* not from this connection */
    CHECK_ST(wf_conn_cancel(&g_conn, &local), WF_INVALID);
    CHECK_ST(wf_conn_loan(&g_conn, NULL), WF_INVALID);
    CHECK_ST(wf_conn_send(&g_conn, NULL), WF_INVALID);
    for (uint32_t i = 1; i < DEPTH; i++) {
        CHECK_ST(wf_conn_commit(&g_conn, loans[i]), WF_OK);
    }
    CHECK_EQ(atomic_load(&g_sink.count), DEPTH);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.full, 1);
    CHECK_EQ(st.errors, 3); /* the three rejected commits */
    CHECK_EQ(st.high_water, DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) { /* nothing leaked */
        CHECK_ST(wf_conn_loan(&g_conn, &loans[i]), WF_OK);
    }
}

/* ---- LOCAL_QUEUE and the overflow policies ------------------------------------- */
/* The destination context is initialised but not started while the test fills the
 * connection, so "the consumer is slow" is deterministic. */
static void local_case(wf_overflow policy)
{
    init_dst();
    wf_conn_config cfg = { .name = "local", .kind = WF_CONN_LOCAL_QUEUE, .overflow = policy,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .dst_ctx = &g_dst,
                           .dst_handler = sink_handler, .dst_instance = &g_sink };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
}

static void finish_local(uint32_t expect_delivered)
{
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_sink.count) >= expect_delivered && wf_conn_pending(&g_conn) == 0u, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_sink.count), expect_delivered);
    CHECK_EQ(atomic_load(&g_sink.corrupt), 0);
    CHECK_EQ(atomic_load(&g_sink.wrong_ctx), 0);
}

static void test_local_return_full(void)
{
    local_case(WF_OVF_RETURN_FULL);
    wf_conn_config bad = { .name = "bad", .kind = WF_CONN_LOCAL_QUEUE, .msg_bytes = sizeof(test_msg),
                           .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .dst_handler = sink_handler };
    wf_conn scratch;
    CHECK_ST(wf_conn_init(&scratch, &bad), WF_INVALID); /* no destination context */

    for (uint32_t i = 1; i <= DEPTH; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    CHECK_EQ(atomic_load(&g_sink.count), 0); /* queued, not called */
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    send_seq(&g_conn, 99u, WF_FULL);
    void *loan = NULL;
    CHECK_ST(wf_conn_loan(&g_conn, &loan), WF_FULL); /* queued messages count against the bound */
    finish_local(DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_EQ(g_sink.seq[i], i + 1u);
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, DEPTH);
    CHECK_EQ(st.delivered, DEPTH);
    CHECK_EQ(st.full, 2);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.high_water, DEPTH);
    wf_context_stats cs;
    wf_context_get_stats(&g_dst, &cs);
    CHECK_EQ(cs.dispatched, DEPTH);
}

static void test_local_drop_new(void)
{
    local_case(WF_OVF_DROP_NEW);
    for (uint32_t i = 1; i <= DEPTH; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    send_seq(&g_conn, 5u, WF_DROPPED);
    void *loan = NULL;
    CHECK_ST(wf_conn_loan(&g_conn, &loan), WF_DROPPED); /* the policy answers at loan time */
    CHECK(loan == NULL);
    finish_local(DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_EQ(g_sink.seq[i], i + 1u); /* the first four survive */
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 2);
    CHECK_EQ(st.full, 0);
    CHECK_EQ(st.delivered, DEPTH);
}

static void test_local_drop_oldest(void)
{
    local_case(WF_OVF_DROP_OLDEST);
    for (uint32_t i = 1; i <= DEPTH + 3u; i++) {
        send_seq(&g_conn, i, WF_OK); /* the new message is always accepted */
    }
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    finish_local(DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_EQ(g_sink.seq[i], i + 4u); /* 4,5,6,7: the three oldest were discarded */
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 3);
    CHECK_EQ(st.sent, DEPTH + 3u);
    CHECK_EQ(st.delivered, DEPTH);
    CHECK_EQ(st.high_water, DEPTH);
    wf_context_stats cs;
    wf_context_get_stats(&g_dst, &cs);
    CHECK(cs.queue_high_water <= DEPTH); /* discards did not pile tokens up in the context queue */
}

static void test_local_keep_latest(void)
{
    local_case(WF_OVF_KEEP_LATEST);
    for (uint32_t i = 1; i <= 9u; i++) {
        send_seq(&g_conn, i, WF_OK);
        CHECK_EQ(wf_conn_pending(&g_conn), 1); /* never more than one undelivered message */
    }
    finish_local(1u);
    CHECK_EQ(g_sink.seq[0], 9);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 8);
    CHECK_EQ(st.delivered, 1);
    wf_context_stats cs;
    wf_context_get_stats(&g_dst, &cs);
    CHECK_EQ(cs.queue_high_water, 1);
}

/* ---- deadline ------------------------------------------------------------------ */
static void test_deadline(void)
{
    init_dst();
    wf_conn_config cfg = { .name = "deadline", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .deadline_us = 20000u, .dst_ctx = &g_dst,
                           .dst_handler = sink_handler, .dst_instance = &g_sink };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    /* three messages wait 60 ms for a context that has not started: all late */
    for (uint32_t i = 1; i <= 3u; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    wf_sleep_us(60000u);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_sink.count) == 3u, 5000);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.delivered, 3); /* late messages are still delivered, and counted */
    CHECK_EQ(st.deadline_miss, 3);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);

    /* same traffic against a running context and a deadline it cannot miss */
    init_dst();
    cfg.deadline_us = 30u * 1000000u;
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    for (uint32_t i = 1; i <= 20u; i++) {
        send_seq(&g_conn, i, WF_OK);
        WAIT_FOR(atomic_load(&g_sink.count) == i, 5000);
    }
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.delivered, 20);
    CHECK_EQ(st.deadline_miss, 0);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
}

/* ---- REMOTE ---------------------------------------------------------------------- */
static fake_transport g_fake;
static uint8_t g_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];

static void remote_case(wf_overflow policy, uint32_t transport_capacity)
{
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, transport_capacity);
    wf_conn_config cfg = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = policy,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .transport = &fake_transport_vtable,
                           .transport_state = &g_fake, .encode = test_msg_encode, .max_wire_bytes = TEST_MSG_WIRE,
                           .type_hash32 = TEST_MSG_HASH, .frame_scratch = g_scratch };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
}

/* Takes the next frame off the fake transport and checks header and payload. */
static void expect_frame(uint32_t wire_seq, uint32_t msg_seq)
{
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len = 0;
    bool got = fake_take(&g_fake, frame, &len);
    CHECK(got);
    if (!got) {
        return;
    }
    CHECK_EQ(len, WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE);
    CHECK_EQ(wf_rd_u32le(frame), TEST_MSG_HASH);
    CHECK_EQ(wf_rd_u32le(frame + 4), wire_seq);
    CHECK_EQ(wf_rd_u32le(frame + 8), TEST_MSG_WIRE);
    /* WINNF-TIME2: flags carry only the ns-stamp flag and the sub-microsecond rest */
    CHECK_EQ(wf_rd_u32le(frame + 12) & ~(0x80000000u | 0x3FFu), 0);
    CHECK((wf_rd_u32le(frame + 12) & 0x80000000u) != 0u && (wf_rd_u32le(frame + 12) & 0x3FFu) <= 999u);
    uint64_t sent_at = wf_rd_u64le(frame + 16), now = wf_now_us();
    CHECK(sent_at <= now && now - sent_at < 60u * 1000000u);
    test_msg m;
    CHECK_ST(test_msg_decode(frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &m), WF_OK);
    CHECK(test_msg_ok(&m));
    CHECK_EQ(m.seq, msg_seq);
}

static void test_remote_return_full(void)
{
    remote_case(WF_OVF_RETURN_FULL, 2u);
    wf_conn_config bad = { .name = "bad", .kind = WF_CONN_REMOTE, .msg_bytes = sizeof(test_msg),
                           .queue_depth = DEPTH, .pool_storage = g_pool_storage,
                           .pool_storage_bytes = sizeof(g_pool_storage), .transport = &fake_transport_vtable,
                           .transport_state = &g_fake, .encode = test_msg_encode, .max_wire_bytes = TEST_MSG_WIRE };
    wf_conn scratch;
    CHECK_ST(wf_conn_init(&scratch, &bad), WF_INVALID); /* no frame_scratch */

    /* two frames go straight out; the next four wait in the connection; then loan says FULL */
    for (uint32_t i = 1; i <= 2u + DEPTH; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    CHECK_EQ(fake_queued(&g_fake), 2);
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    send_seq(&g_conn, 99u, WF_FULL);
    CHECK_ST(wf_conn_flush(&g_conn), WF_FULL);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 2u + DEPTH); /* accepted: the same count a local connection reports */
    CHECK_EQ(st.delivered, 2);     /* taken by the transport so far */
    CHECK_EQ(st.full, 1);
    CHECK_EQ(st.dropped, 0);

    /* the receiver takes frames: waiting messages follow, in order, with consecutive seq */
    expect_frame(0u, 1u);
    expect_frame(1u, 2u);
    send_seq(&g_conn, 7u, WF_OK); /* loan flushed two waiting messages and freed their blocks */
    CHECK_EQ(fake_queued(&g_fake), 2);
    expect_frame(2u, 3u);
    expect_frame(3u, 4u);
    CHECK_ST(wf_conn_flush(&g_conn), WF_FULL);
    expect_frame(4u, 5u);
    expect_frame(5u, 6u);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    expect_frame(6u, 7u);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 7);
    CHECK_EQ(st.delivered, 7);
    CHECK_EQ(st.errors, 0);
    CHECK_EQ(st.high_water, DEPTH);
    CHECK_EQ(atomic_load(&g_fake.starts), 1); /* started lazily, once */
}

static void test_remote_peer_not_ready(void)
{
    remote_case(WF_OVF_RETURN_FULL, 16u);
    atomic_store(&g_fake.down, true);
    for (uint32_t i = 1; i <= DEPTH; i++) {
        send_seq(&g_conn, i, WF_OK); /* kept until the peer shows up */
    }
    send_seq(&g_conn, 99u, WF_FULL);
    CHECK_EQ(fake_queued(&g_fake), 0);
    atomic_store(&g_fake.down, false);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    for (uint32_t i = 1; i <= DEPTH; i++) {
        expect_frame(i - 1u, i);
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, DEPTH);
    CHECK_EQ(st.errors, 0);
}

static void test_remote_drop_new(void)
{
    remote_case(WF_OVF_DROP_NEW, 2u);
    send_seq(&g_conn, 1u, WF_OK);
    send_seq(&g_conn, 2u, WF_OK);
    send_seq(&g_conn, 3u, WF_DROPPED);
    send_seq(&g_conn, 4u, WF_DROPPED);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    expect_frame(0u, 1u);
    send_seq(&g_conn, 5u, WF_OK);
    expect_frame(1u, 2u);
    expect_frame(2u, 5u);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, 3);
    CHECK_EQ(st.dropped, 2);
}

static void test_remote_drop_oldest(void)
{
    remote_case(WF_OVF_DROP_OLDEST, 1u);
    for (uint32_t i = 1; i <= 8u; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    /* 1 is in the transport; of 2..8 only the newest four are still waiting */
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    atomic_store(&g_fake.capacity, 16u);
    expect_frame(0u, 1u);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    for (uint32_t i = 0; i < DEPTH; i++) {
        expect_frame(1u + i, 5u + i);
    }
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 3);
    CHECK_EQ(st.sent, 8);          /* all eight were accepted ... */
    CHECK_EQ(st.delivered, 5);     /* ... sent == delivered + evicted, as on a local connection */
}

static void test_remote_keep_latest(void)
{
    remote_case(WF_OVF_KEEP_LATEST, 1u);
    for (uint32_t i = 1; i <= 6u; i++) {
        send_seq(&g_conn, i, WF_OK);
    }
    CHECK_EQ(wf_conn_pending(&g_conn), 1);
    expect_frame(0u, 1u);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    expect_frame(1u, 6u);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 4);
    CHECK_EQ(st.sent, 6);
    CHECK_EQ(st.delivered, 2);
}

/* A message committed from a context while the transport is full is retried by that
 * context on its own: nobody has to call into the connection again. */
static void commit_in_context(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    test_msg m;
    test_msg_fill(&m, (uint32_t)arg);
    (void)wf_conn_send(&g_conn, &m);
}

static void test_remote_context_retry(void)
{
    remote_case(WF_OVF_RETURN_FULL, 0u);
    init_dst();
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    for (uint32_t i = 1; i <= 3u; i++) {
        wf_event ev = { .fn = commit_in_context, .arg = i };
        CHECK_ST(wf_context_post(&g_dst, &ev), WF_OK);
    }
    WAIT_FOR(wf_conn_pending(&g_conn) == 3u, 5000);
    CHECK_EQ(wf_conn_pending(&g_conn), 3);
    wf_sleep_us(20000u);
    CHECK_EQ(fake_queued(&g_fake), 0);
    atomic_store(&g_fake.capacity, 16u); /* the receiver catches up */
    WAIT_FOR(fake_queued(&g_fake) == 3u, 5000);
    CHECK_EQ(fake_queued(&g_fake), 3);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    for (uint32_t i = 1; i <= 3u; i++) {
        expect_frame(i - 1u, i);
    }
}

/* ---- several contexts send through the same connections --------------------------- */
#define SENDERS 4u
#define PER_SENDER 5000u
static wf_context g_senders[SENDERS];
static wf_event g_sender_queue[SENDERS][2];
static wf_conn g_shared_remote, g_shared_local;
static WF_ALIGNAS(16) unsigned char g_remote_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), 8)];
static WF_ALIGNAS(16) unsigned char g_local_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), 8)];
static uint8_t g_shared_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];
static _Atomic uint32_t g_senders_done;
static _Atomic uint32_t g_frames_ok, g_frames_bad, g_send_errors;
static _Atomic uint32_t g_last_wire_seq;
static _Atomic bool g_have_wire_seq;

/* A transport that checks every frame as it arrives instead of storing it. */
static wf_status checking_try_send(void *state, const uint8_t *frame, size_t len)
{
    fake_transport *f = state;
    if (atomic_fetch_add(&f->in_send, 1u) != 0u) {
        atomic_fetch_add(&f->overlap, 1u);
    }
    test_msg m;
    uint32_t wire_seq = wf_rd_u32le(frame + 4);
    bool ok = len == WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE && wf_rd_u32le(frame) == TEST_MSG_HASH &&
              test_msg_decode(frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &m) == WF_OK && test_msg_ok(&m);
    if (atomic_load(&g_have_wire_seq) && wire_seq != atomic_load(&g_last_wire_seq) + 1u) {
        ok = false;
    }
    atomic_store(&g_last_wire_seq, wire_seq);
    atomic_store(&g_have_wire_seq, true);
    atomic_fetch_add(ok ? &g_frames_ok : &g_frames_bad, 1u);
    atomic_fetch_sub(&f->in_send, 1u);
    return WF_OK;
}

static const wf_transport_v1 checking_vtable = {
    .abi_version = WF_RUNTIME_ABI, .name = "checking", .state_bytes = sizeof(fake_transport),
    .init = fake_init, .start = fake_start, .try_send = checking_try_send, .try_recv = fake_try_recv,
    .stop = fake_stop, .release = fake_release, .stats = fake_stats,
};

static _Atomic uint32_t g_local_seen, g_local_bad;

static void counting_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    if (!test_msg_ok(msg) || !wf_context_is_current(&g_dst)) {
        atomic_fetch_add(&g_local_bad, 1u);
    }
    atomic_fetch_add(&g_local_seen, 1u);
}

static void sender_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    for (uint32_t n = 0; n < PER_SENDER; n++) {
        test_msg m;
        test_msg_fill(&m, (uint32_t)(arg * 1000000u + n));
        if (wf_conn_send(&g_shared_remote, &m) != WF_OK) {
            atomic_fetch_add(&g_send_errors, 1u);
        }
        void *loan = NULL;
        wf_status st;
        while ((st = wf_conn_loan(&g_shared_local, &loan)) == WF_FULL) {
            wf_sleep_us(50u); /* backpressure from the destination context */
        }
        if (st != WF_OK) {
            atomic_fetch_add(&g_send_errors, 1u);
            continue;
        }
        test_msg_fill(loan, (uint32_t)(arg * 1000000u + n));
        if (wf_conn_commit(&g_shared_local, loan) != WF_OK) {
            atomic_fetch_add(&g_send_errors, 1u);
        }
    }
    atomic_fetch_add(&g_senders_done, 1u);
}

static void test_concurrent_senders(void)
{
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    init_dst();
    wf_conn_config remote = { .name = "shared_remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                              .msg_bytes = sizeof(test_msg), .queue_depth = 8, .pool_storage = g_remote_storage,
                              .pool_storage_bytes = sizeof(g_remote_storage), .transport = &checking_vtable,
                              .transport_state = &g_fake, .encode = test_msg_encode,
                              .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                              .frame_scratch = g_shared_scratch };
    wf_conn_config local = { .name = "shared_local", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                             .msg_bytes = sizeof(test_msg), .queue_depth = 8, .pool_storage = g_local_storage,
                             .pool_storage_bytes = sizeof(g_local_storage), .dst_ctx = &g_dst,
                             .dst_handler = counting_handler };
    CHECK_ST(wf_conn_init(&g_shared_remote, &remote), WF_OK);
    CHECK_ST(wf_conn_init(&g_shared_local, &local), WF_OK);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    static const char *names[SENDERS] = { "send0", "send1", "send2", "send3" };
    for (uint32_t s = 0; s < SENDERS; s++) {
        wf_context_config cfg = { .name = names[s], .priority = 10, .stack = g_stacks[1u + s],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sender_queue[s],
                                  .queue_capacity = 2 };
        CHECK_ST(wf_context_init(&g_senders[s], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_senders[s]), WF_OK);
        wf_event go = { .fn = sender_handler, .arg = s };
        CHECK_ST(wf_context_post(&g_senders[s], &go), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_senders_done) == SENDERS, 60000);
    WAIT_FOR(atomic_load(&g_local_seen) == SENDERS * PER_SENDER, 10000);
    for (uint32_t s = 0; s < SENDERS; s++) {
        CHECK_ST(wf_context_stop(&g_senders[s], 1000000u), WF_OK);
    }
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_senders_done), SENDERS);
    CHECK_EQ(atomic_load(&g_send_errors), 0);
    CHECK_EQ(atomic_load(&g_frames_ok), SENDERS * PER_SENDER);
    CHECK_EQ(atomic_load(&g_frames_bad), 0);          /* no frame was built by two senders at once */
    CHECK_EQ(atomic_load(&g_fake.overlap), 0);        /* and the transport saw one sender at a time */
    CHECK_EQ(atomic_load(&g_local_seen), SENDERS * PER_SENDER);
    CHECK_EQ(atomic_load(&g_local_bad), 0);
    wf_conn_stats st;
    wf_conn_get_stats(&g_shared_local, &st);
    CHECK_EQ(st.sent, SENDERS * PER_SENDER);
    CHECK_EQ(st.delivered, SENDERS * PER_SENDER);
    CHECK_EQ(st.dropped, 0);
    CHECK(st.high_water <= 8u); /* loans plus queued messages never exceeded queue_depth */
    wf_conn_get_stats(&g_shared_remote, &st);
    CHECK_EQ(st.sent, SENDERS * PER_SENDER);
    CHECK(st.high_water <= 8u);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_direct);
    RUN(test_loan_bound);
    RUN(test_local_return_full);
    RUN(test_local_drop_new);
    RUN(test_local_drop_oldest);
    RUN(test_local_keep_latest);
    RUN(test_deadline);
    RUN(test_remote_return_full);
    RUN(test_remote_peer_not_ready);
    RUN(test_remote_drop_new);
    RUN(test_remote_drop_oldest);
    RUN(test_remote_keep_latest);
    RUN(test_remote_context_retry);
    RUN(test_concurrent_senders);
    wf_runtime_shutdown();
    return wf_test_finish("test_conn");
}
