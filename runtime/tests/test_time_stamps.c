/* WINNF-TIME2: nanosecond send stamps. A remote connection writes them into the frame header
 * (WF_FRAME_F_STAMP_NS), the ingress reads them back, and a handler gets the stamp of the
 * message it handles with wf_time_msg_stamp; frames of an older sender (microseconds only)
 * still work, and the deadline check and the handler's now_us are unchanged.
 * Portable: runs on POSIX and as FreeRTOS tasks on the simulator. */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf/wf_time_ext.h"
#include "wf_test.h"

#define DEPTH 8u
TEST_STACK(g_stacks, 1);

typedef struct {
    _Atomic uint32_t count;
    wf_status st[16];
    wf_time stamp[16];
    uint64_t now_us[16];
    uint32_t seq[16];
} recorder;

static recorder g_rec;
static wf_context g_dst;
static wf_event g_dst_queue[32];
static fake_transport g_fake;
static WF_ALIGNAS(16) unsigned char g_pool_tx[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static WF_ALIGNAS(16) unsigned char g_pool_rx[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_scratch_tx[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];
static uint8_t g_scratch_rx[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];

static void record(void *instance, void *msg, uint64_t now_us)
{
    recorder *r = instance;
    uint32_t n = atomic_load(&r->count);
    if (n < 16u) {
        r->st[n] = wf_time_msg_stamp(&r->stamp[n]);
        r->now_us[n] = now_us;
        r->seq[n] = (msg != NULL) ? ((const test_msg *)msg)->seq : 0u;
    }
    atomic_store(&r->count, n + 1u);
}

static void timer_fn(void *instance, void *msg, uint64_t now_us)
{
    (void)msg;
    (void)now_us;
    recorder *r = instance;
    uint32_t n = atomic_load(&r->count);
    if (n < 16u) {
        r->st[n] = wf_time_msg_stamp(&r->stamp[n]);
    }
    atomic_store(&r->count, n + 1u);
}

static void init_dst(void)
{
    memset(&g_rec, 0, sizeof g_rec);
    wf_context_config cfg = { .name = "dst", .priority = 50, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_dst_queue,
                              .queue_capacity = 32 };
    CHECK_ST(wf_context_init(&g_dst, &cfg), WF_OK);
}

static void run_dst(uint32_t expect)
{
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_rec.count) >= expect, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_rec.count), expect);
}

static int64_t terminal_now(void)
{
    wf_time t;
    (void)wf_time_now(WF_TB_TERMINAL, &t);
    return t.ns;
}

static void send(wf_conn *c, uint32_t seq)
{
    void *loan = NULL;
    CHECK_ST(wf_conn_loan(c, &loan), WF_OK);
    if (loan != NULL) {
        test_msg_fill(loan, seq);
        CHECK_ST(wf_conn_commit(c, loan), WF_OK);
    }
}

/* Outside any handler there is no message stamp. */
static void test_outside_a_handler(void)
{
    wf_time t;
    CHECK_ST(wf_time_msg_stamp(&t), WF_UNAVAILABLE);
    CHECK_EQ(t.uncertainty_ns, WF_TIME_UNCERTAINTY_UNKNOWN);
    CHECK_ST(wf_time_msg_stamp(NULL), WF_INVALID);
}

/* A local queue: the handler sees its commit time in ns, and now_us is that time in us. */
static void test_local_queue(void)
{
    init_dst();
    wf_conn conn;
    wf_conn_config cfg = { .name = "local", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_tx,
                           .pool_storage_bytes = sizeof(g_pool_tx), .dst_ctx = &g_dst, .dst_handler = record,
                           .dst_instance = &g_rec };
    CHECK_ST(wf_conn_init(&conn, &cfg), WF_OK);
    int64_t t0 = terminal_now();
    send(&conn, 1u);
    int64_t t1 = terminal_now();
    run_dst(1u);
    CHECK_ST(g_rec.st[0], WF_OK);
    CHECK(g_rec.stamp[0].ns >= t0 && g_rec.stamp[0].ns <= t1);
    CHECK_EQ(g_rec.stamp[0].tb, WF_TB_TERMINAL);
    CHECK_EQ(g_rec.stamp[0].uncertainty_ns, wf_time_resolution_ns());
    CHECK_EQ(g_rec.now_us[0], (uint64_t)g_rec.stamp[0].ns / 1000u);
    test_outside_a_handler();   /* cleared after the handler: still none here */
}

/* A direct connection: the handler runs inside commit and sees the stamp; after it, none. */
static void test_direct(void)
{
    memset(&g_rec, 0, sizeof g_rec);
    wf_conn conn;
    wf_conn_config cfg = { .name = "direct", .kind = WF_CONN_DIRECT, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_tx,
                           .pool_storage_bytes = sizeof(g_pool_tx), .dst_handler = record, .dst_instance = &g_rec };
    CHECK_ST(wf_conn_init(&conn, &cfg), WF_OK);
    send(&conn, 2u);
    CHECK_EQ(atomic_load(&g_rec.count), 1);
    /* the test thread is no context on POSIX, a context-less task on FreeRTOS: no stamp */
    CHECK_ST(g_rec.st[0], WF_UNAVAILABLE);
    CHECK(g_rec.now_us[0] > 0u && g_rec.now_us[0] <= wf_now_us());
}

/* Remote -> frame -> ingress -> handler: the same nanosecond on both sides. */
static void test_remote_round_trip(void)
{
    init_dst();
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, FAKE_SLOTS);
    wf_conn tx;
    wf_conn_config tcfg = { .name = "remote", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                            .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_tx,
                            .pool_storage_bytes = sizeof(g_pool_tx), .transport = &fake_transport_vtable,
                            .transport_state = &g_fake, .encode = test_msg_encode, .max_wire_bytes = TEST_MSG_WIRE,
                            .type_hash32 = TEST_MSG_HASH, .frame_scratch = g_scratch_tx };
    CHECK_ST(wf_conn_init(&tx, &tcfg), WF_OK);
    wf_ingress rx;
    wf_ingress_config rcfg = { .name = "in", .transport = &fake_transport_vtable, .transport_state = &g_fake,
                               .decode = test_msg_decode, .msg_bytes = sizeof(test_msg),
                               .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH, .queue_depth = DEPTH,
                               .pool_storage = g_pool_rx, .pool_storage_bytes = sizeof(g_pool_rx),
                               .overflow = WF_OVF_RETURN_FULL, .dst_ctx = &g_dst, .dst_handler = record,
                               .dst_instance = &g_rec, .frame_scratch = g_scratch_rx };
    CHECK_ST(wf_ingress_init(&rx, &rcfg), WF_OK);

    int64_t t0 = terminal_now();
    send(&tx, 10u);
    int64_t t1 = terminal_now();
    /* look at the frame on the wire, then hand it to the ingress */
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len = 0u;
    CHECK(fake_take(&g_fake, frame, &len));
    wf_time wire;
    CHECK_ST(wf_frame_stamp_read(frame, len, &wire), WF_OK);
    CHECK((wf_rd_u32le(frame + 12) & WF_FRAME_F_STAMP_NS) != 0u);
    CHECK(wire.ns >= t0 && wire.ns <= t1);
    CHECK_EQ(wf_rd_u64le(frame + 16), (uint64_t)wire.ns / 1000u);   /* what an older receiver reads */
    fake_put(&g_fake, frame, len);

    /* an older sender: microseconds only, flags 0 */
    uint8_t old[FAKE_FRAME_BYTES];
    memcpy(old, frame, len);
    wf_wr_u32le(old + 4, 1u);
    wf_wr_u32le(old + 12, 0u);
    wf_wr_u64le(old + 16, 123456789u);
    fake_put(&g_fake, old, len);

    /* a damaged rest (1000): read as microseconds, still delivered */
    wf_wr_u32le(old + 4, 2u);
    wf_wr_u32le(old + 12, WF_FRAME_F_STAMP_NS | 1000u);
    wf_wr_u64le(old + 16, 555u);
    fake_put(&g_fake, old, len);

    /* a stamp above the tag's 54 bits of microseconds: held at the largest */
    wf_wr_u32le(old + 4, 3u);
    wf_wr_u32le(old + 12, 0u);
    wf_wr_u64le(old + 16, UINT64_MAX - 5u);
    fake_put(&g_fake, old, len);

    uint32_t done = 0u;
    CHECK_ST(wf_ingress_poll(&rx, 8u, &done), WF_OK);
    CHECK_EQ(done, 4);
    run_dst(4u);
    CHECK_ST(g_rec.st[0], WF_OK);
    CHECK_EQ(g_rec.stamp[0].ns, wire.ns);
    CHECK_EQ(g_rec.stamp[0].uncertainty_ns, wf_time_resolution_ns());
    CHECK_EQ(g_rec.now_us[0], (uint64_t)wire.ns / 1000u);
    CHECK_EQ(g_rec.seq[0], 10);

    uint32_t us_unc = wf_time_resolution_ns() > 1000u ? wf_time_resolution_ns() : 1000u;
    CHECK_ST(g_rec.st[1], WF_OK);
    CHECK_EQ(g_rec.stamp[1].ns, 123456789000LL);
    CHECK_EQ(g_rec.stamp[1].uncertainty_ns, us_unc);
    CHECK_EQ(g_rec.now_us[1], 123456789u);

    CHECK_ST(g_rec.st[2], WF_OK);
    CHECK_EQ(g_rec.stamp[2].ns, 555000);
    CHECK_EQ(g_rec.stamp[2].uncertainty_ns, us_unc);
    CHECK_EQ(g_rec.now_us[2], 555u);

    CHECK_ST(g_rec.st[3], WF_OK);
    CHECK_EQ(g_rec.now_us[3], (1ULL << 54) - 1u);
    CHECK_EQ(g_rec.stamp[3].uncertainty_ns, us_unc);
    wf_ingress_stats st;
    wf_ingress_get_stats(&rx, &st);
    CHECK_EQ(st.malformed, 0);
}

/* The deadline check reads the microseconds of a nanosecond tag: a late message is a miss. */
static void test_deadline_with_ns_tags(void)
{
    init_dst();
    wf_conn conn;
    wf_conn_config cfg = { .name = "late", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                           .msg_bytes = sizeof(test_msg), .queue_depth = DEPTH, .pool_storage = g_pool_tx,
                           .pool_storage_bytes = sizeof(g_pool_tx), .dst_ctx = &g_dst, .dst_handler = record,
                           .dst_instance = &g_rec, .deadline_us = 50000u };
    CHECK_ST(wf_conn_init(&conn, &cfg), WF_OK);
    send(&conn, 1u);
    wf_sleep_us(150000u);   /* the context is not running yet: the message waits 150 ms */
    run_dst(1u);
    wf_conn_stats st;
    wf_conn_get_stats(&conn, &st);
    CHECK_EQ(st.deadline_miss, 1);
    /* and an early one is not (50 ms leaves room for a loaded simulator) */
    memset(&g_rec, 0, sizeof g_rec);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    send(&conn, 2u);
    WAIT_FOR(atomic_load(&g_rec.count) >= 1u, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    wf_conn_get_stats(&conn, &st);
    CHECK_EQ(st.deadline_miss, 1);
}

/* A timer handler has no message stamp. */
static void test_timer_has_none(void)
{
    init_dst();
    wf_timer timer;
    wf_timer_config tcfg = { .name = "t", .period_us = 0u, .fn = timer_fn, .instance = &g_rec, .oneshot = true };
    CHECK_ST(wf_timer_init(&timer, &g_dst, &tcfg), WF_OK);
    CHECK_ST(wf_timer_start(&timer), WF_OK);
    run_dst(1u);
    CHECK_ST(g_rec.st[0], WF_UNAVAILABLE);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_outside_a_handler);
    RUN(test_local_queue);
    RUN(test_direct);
    RUN(test_remote_round_trip);
    RUN(test_deadline_with_ns_tags);
    RUN(test_timer_has_none);
    wf_runtime_shutdown();
    return wf_test_finish("test_time_stamps");
}
