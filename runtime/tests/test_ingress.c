/* wf_ingress: valid frames, malformed frames, wrong type hash, truncated payload,
 * decode failure, sequence gaps, overflow policies, deadline accounting. */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf_test.h"

#define DEPTH 4u
TEST_STACK(g_stacks, 1);

static fake_transport g_fake;
static wf_ingress g_in;
static wf_context g_dst;
static wf_event g_dst_queue[16];
static WF_ALIGNAS(16) unsigned char g_pool_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), DEPTH)];
static uint8_t g_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];

static _Atomic uint32_t g_count, g_corrupt, g_wrong_ctx;
static uint32_t g_seq[64];
static uint64_t g_arg[64];

static void handler(void *instance, void *msg, uint64_t arg)
{
    const test_msg *m = msg;
    if (instance != &g_in || m == NULL || !test_msg_ok(m)) {
        atomic_fetch_add(&g_corrupt, 1u);
    }
    if (!wf_context_is_current(&g_dst)) {
        atomic_fetch_add(&g_wrong_ctx, 1u);
    }
    uint32_t n = atomic_load(&g_count);
    if (n < 64u && m != NULL) {
        g_seq[n] = m->seq;
        g_arg[n] = arg;
    }
    atomic_store(&g_count, n + 1u);
}

static wf_ingress_config base_config(wf_overflow policy, uint64_t deadline_us)
{
    wf_ingress_config cfg = { .name = "in", .transport = &fake_transport_vtable, .transport_state = &g_fake,
                              .decode = test_msg_decode, .msg_bytes = sizeof(test_msg),
                              .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH, .queue_depth = DEPTH,
                              .pool_storage = g_pool_storage, .pool_storage_bytes = sizeof(g_pool_storage),
                              .overflow = policy, .deadline_us = deadline_us, .dst_ctx = &g_dst,
                              .dst_handler = handler, .dst_instance = &g_in, .frame_scratch = g_scratch };
    return cfg;
}

static void setup(wf_overflow policy, uint64_t deadline_us)
{
    wf_context_config ccfg = { .name = "dst", .priority = 50, .stack = g_stacks[0],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_dst_queue,
                               .queue_capacity = 16 };
    CHECK_ST(wf_context_init(&g_dst, &ccfg), WF_OK);
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, FAKE_SLOTS);
    atomic_store(&g_count, 0u);
    atomic_store(&g_corrupt, 0u);
    atomic_store(&g_wrong_ctx, 0u);
    wf_ingress_config cfg = base_config(policy, deadline_us);
    CHECK_ST(wf_ingress_init(&g_in, &cfg), WF_OK);
}

/* Builds a frame; the knobs let a test break one thing at a time. */
static size_t build_frame(uint8_t *frame, uint32_t hash, uint32_t wire_seq, uint32_t msg_seq, uint64_t sent_at)
{
    test_msg m;
    test_msg_fill(&m, msg_seq);
    size_t len = 0;
    (void)test_msg_encode(&m, frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &len);
    wf_wr_u32le(frame, hash);
    wf_wr_u32le(frame + 4, wire_seq);
    wf_wr_u32le(frame + 8, (uint32_t)len);
    wf_wr_u32le(frame + 12, 0u);
    wf_wr_u64le(frame + 16, sent_at);
    return WF_FRAME_HEADER_BYTES + len;
}

static void put_good(uint32_t wire_seq, uint32_t msg_seq)
{
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len = build_frame(frame, TEST_MSG_HASH, wire_seq, msg_seq, wf_now_us());
    fake_put(&g_fake, frame, len);
}

static void run_dst(uint32_t expect)
{
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_count) >= expect, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_count), expect);
    CHECK_EQ(atomic_load(&g_corrupt), 0);
    CHECK_EQ(atomic_load(&g_wrong_ctx), 0);
}

static void test_init_validation(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    wf_ingress scratch;
    wf_ingress_config cfg = base_config(WF_OVF_RETURN_FULL, 0u);
    cfg.decode = NULL;
    CHECK_ST(wf_ingress_init(&scratch, &cfg), WF_INVALID);
    cfg = base_config(WF_OVF_RETURN_FULL, 0u);
    cfg.dst_ctx = NULL;
    CHECK_ST(wf_ingress_init(&scratch, &cfg), WF_INVALID);
    cfg = base_config(WF_OVF_RETURN_FULL, 0u);
    cfg.frame_scratch = NULL;
    CHECK_ST(wf_ingress_init(&scratch, &cfg), WF_INVALID);
    cfg = base_config(WF_OVF_RETURN_FULL, 0u);
    cfg.pool_storage_bytes = 8u;
    CHECK_ST(wf_ingress_init(&scratch, &cfg), WF_TOO_SMALL);
    memset(&scratch, 0, sizeof(scratch));
    uint32_t done = 7u;
    CHECK_ST(wf_ingress_poll(&scratch, 1u, &done), WF_INVALID);
    CHECK_EQ(done, 0);
}

static void test_valid_frames(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    uint32_t done = 99u;
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK); /* nothing there: fine */
    CHECK_EQ(done, 0);
    uint64_t t0 = wf_now_us();
    for (uint32_t i = 0; i < 3u; i++) {
        put_good(i, 10u + i);
    }
    CHECK_ST(wf_ingress_poll(&g_in, 2u, &done), WF_OK); /* max_msgs is respected */
    CHECK_EQ(done, 2);
    CHECK_EQ(fake_queued(&g_fake), 1);
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK);
    CHECK_EQ(done, 1);
    CHECK_EQ(atomic_load(&g_count), 0); /* decoded and queued; the handler runs in its context */
    run_dst(3u);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_EQ(g_seq[i], 10u + i);
        CHECK(g_arg[i] >= t0 && g_arg[i] <= wf_now_us()); /* arg is the sender's send time */
    }
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 3);
    CHECK_EQ(st.delivered, 3);
    CHECK_EQ(st.malformed, 0);
    CHECK_EQ(st.version_mismatch, 0);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.seq_gaps, 0);
    CHECK_EQ(st.deadline_miss, 0);
    CHECK_EQ(atomic_load(&g_fake.starts), 1);
}

static void test_bad_frames(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len;

    put_good(0u, 1u);
    /* shorter than a header */
    memset(frame, 0xEE, sizeof(frame));
    fake_put(&g_fake, frame, 10u);
    /* another message type (or another version of this one) */
    len = build_frame(frame, TEST_MSG_HASH ^ 1u, 1u, 2u, wf_now_us());
    fake_put(&g_fake, frame, len);
    /* header promises more payload than the frame carries */
    len = build_frame(frame, TEST_MSG_HASH, 1u, 3u, wf_now_us());
    fake_put(&g_fake, frame, len - 5u);
    /* header promises less payload than the frame carries */
    len = build_frame(frame, TEST_MSG_HASH, 2u, 4u, wf_now_us());
    wf_wr_u32le(frame + 8, TEST_MSG_WIRE - 8u);
    fake_put(&g_fake, frame, len);
    /* payload_len beyond the largest encoding of the type */
    len = build_frame(frame, TEST_MSG_HASH, 3u, 5u, wf_now_us());
    wf_wr_u32le(frame + 8, 0x7FFFFFFFu);
    fake_put(&g_fake, frame, len);
    /* a well-formed frame the decoder rejects */
    len = build_frame(frame, TEST_MSG_HASH, 4u, TEST_MSG_POISON, wf_now_us());
    fake_put(&g_fake, frame, len);
    /* an empty frame */
    fake_put(&g_fake, frame, 0u);
    put_good(5u, 6u);

    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_OK);
    CHECK_EQ(done, 2);
    CHECK_EQ(fake_queued(&g_fake), 0); /* bad frames are consumed, not retried forever */
    run_dst(2u);
    CHECK_EQ(g_seq[0], 1);
    CHECK_EQ(g_seq[1], 6);
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 9);
    CHECK_EQ(st.delivered, 2);
    CHECK_EQ(st.malformed, 6);
    CHECK_EQ(st.version_mismatch, 1);
    CHECK_EQ(st.seq_gaps, 0);
    /* no block leaked on any error path: a full burst still fits */
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    for (uint32_t i = 0; i < DEPTH; i++) {
        put_good(6u + i, 20u + i);
    }
    CHECK_ST(wf_ingress_poll(&g_in, DEPTH, &done), WF_OK);
    CHECK_EQ(done, DEPTH);
    WAIT_FOR(atomic_load(&g_count) == 2u + DEPTH, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_count), 2u + DEPTH);
}

static void test_seq_gaps(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    put_good(100u, 1u); /* the first frame sets the baseline whatever its number */
    put_good(101u, 2u);
    put_good(105u, 3u); /* 102..104 lost: one gap */
    put_good(106u, 4u);
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 4u, &done), WF_OK);
    CHECK_EQ(done, 4);
    /* all queue_depth blocks are waiting for the context: poll reports that it has no room */
    CHECK_ST(wf_ingress_poll(&g_in, 4u, &done), WF_FULL);
    run_dst(4u);
    put_good(106u, 5u); /* repeated number */
    put_good(0u, 6u);   /* sender restarted */
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK);
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.seq_gaps, 3);
    CHECK_EQ(st.received, 6);
    /* 0xFFFFFFFF -> 0 is consecutive */
    setup(WF_OVF_RETURN_FULL, 0u);
    put_good(0xFFFFFFFFu, 1u);
    put_good(0u, 2u);
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK);
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.seq_gaps, 0);
}

/* R13: backward jumps (replay, reordering, restarted peer) are counted on their own as
 * seq_backwards; they stay part of seq_gaps and are still delivered (flagged, not rejected). */
static void test_r13_seq_backwards(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    put_good(10u, 1u);
    put_good(11u, 2u);
    put_good(11u, 3u);  /* replay of the same number: backwards */
    put_good(14u, 4u);  /* 12..13 lost: forward gap only */
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 4u, &done), WF_OK);
    CHECK_EQ(done, 4);
    run_dst(4u);
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 4);
    CHECK_EQ(st.delivered, 4);      /* the replayed frame is delivered: flagged, not rejected */
    CHECK_EQ(st.seq_gaps, 2);
    CHECK_EQ(st.seq_backwards, 1);

    setup(WF_OVF_RETURN_FULL, 0u);
    put_good(6u, 1u);
    put_good(5u, 2u);   /* older: backwards */
    put_good(6u, 3u);   /* consecutive to 5 */
    put_good(0u, 4u);   /* restarted sender: backwards */
    CHECK_ST(wf_ingress_poll(&g_in, 4u, &done), WF_OK);
    CHECK_EQ(done, 4);
    run_dst(4u);
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.delivered, 4);
    CHECK_EQ(st.seq_gaps, 2);
    CHECK_EQ(st.seq_backwards, 2);

    /* the wrap 0xFFFFFFFF -> 0 is consecutive, 0 -> 0xFFFFFFFF is one step back */
    setup(WF_OVF_RETURN_FULL, 0u);
    put_good(0xFFFFFFFFu, 1u);
    put_good(0u, 2u);
    put_good(0xFFFFFFFFu, 3u);
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK);
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.seq_gaps, 1);
    CHECK_EQ(st.seq_backwards, 1);
}

static void test_overflow_return_full(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    for (uint32_t i = 0; i < 7u; i++) {
        put_good(i, 1u + i);
    }
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_FULL);
    CHECK_EQ(done, DEPTH);
    CHECK_EQ(fake_queued(&g_fake), 3); /* the rest stays in the transport: backpressure, no loss */
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_FULL);
    CHECK_EQ(done, 0);
    run_dst(DEPTH);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_OK);
    CHECK_EQ(done, 3);
    WAIT_FOR(atomic_load(&g_count) == 7u, 5000);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    for (uint32_t i = 0; i < 7u; i++) {
        CHECK_EQ(g_seq[i], 1u + i);
    }
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 7);
    CHECK_EQ(st.delivered, 7);
    CHECK_EQ(st.dropped, 0);
}

static void test_overflow_drop_new(void)
{
    setup(WF_OVF_DROP_NEW, 0u);
    for (uint32_t i = 0; i < 7u; i++) {
        put_good(i, 1u + i);
    }
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_OK);
    CHECK_EQ(done, DEPTH);
    CHECK_EQ(fake_queued(&g_fake), 0);
    run_dst(DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_EQ(g_seq[i], 1u + i);
    }
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 7);
    CHECK_EQ(st.dropped, 3);
    CHECK_EQ(st.delivered, DEPTH);
}

static void test_overflow_drop_oldest(void)
{
    setup(WF_OVF_DROP_OLDEST, 0u);
    for (uint32_t i = 0; i < 7u; i++) {
        put_good(i, 1u + i);
    }
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_OK);
    CHECK_EQ(done, 7);
    run_dst(DEPTH);
    for (uint32_t i = 0; i < DEPTH; i++) {
        CHECK_EQ(g_seq[i], 4u + i);
    }
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.dropped, 3);
    CHECK_EQ(st.delivered, DEPTH);
}

static void test_overflow_keep_latest(void)
{
    setup(WF_OVF_KEEP_LATEST, 0u);
    for (uint32_t i = 0; i < 7u; i++) {
        put_good(i, 1u + i);
    }
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 32u, &done), WF_OK);
    run_dst(1u);
    CHECK_EQ(g_seq[0], 7);
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.received, 7);
    CHECK_EQ(st.dropped, 6);
    CHECK_EQ(st.delivered, 1);
}

static void test_deadline(void)
{
    setup(WF_OVF_RETURN_FULL, 20000u);
    uint8_t frame[FAKE_FRAME_BYTES];
    size_t len = build_frame(frame, TEST_MSG_HASH, 0u, 1u, wf_now_us() - 500000u); /* sent 0.5 s ago */
    fake_put(&g_fake, frame, len);
    len = build_frame(frame, TEST_MSG_HASH, 1u, 2u, wf_now_us() + 5u * 1000000u); /* cannot be late yet */
    fake_put(&g_fake, frame, len);
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_OK);
    CHECK_EQ(done, 2);
    run_dst(2u);
    wf_ingress_stats st;
    wf_ingress_get_stats(&g_in, &st);
    CHECK_EQ(st.delivered, 2);
    CHECK_EQ(st.deadline_miss, 1);
}

static void test_peer_not_ready_and_poll_handler(void)
{
    setup(WF_OVF_RETURN_FULL, 0u);
    atomic_store(&g_fake.down, true);
    uint32_t done = 0;
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_UNAVAILABLE);
    put_good(0u, 1u);
    put_good(1u, 2u);
    CHECK_ST(wf_ingress_poll(&g_in, 8u, &done), WF_UNAVAILABLE);
    CHECK_EQ(done, 0);
    atomic_store(&g_fake.down, false);
    /* a timer in the destination context polls the ingress: the usual wiring */
    wf_timer timer;
    wf_timer_config tcfg = { .name = "poll", .period_us = 2000u, .overrun = WF_OVERRUN_SKIP,
                             .fn = wf_ingress_poll_handler, .instance = &g_in };
    CHECK_ST(wf_timer_init(&timer, &g_dst, &tcfg), WF_OK);
    CHECK_ST(wf_timer_start(&timer), WF_OK);
    CHECK_ST(wf_context_start(&g_dst), WF_OK);
    WAIT_FOR(atomic_load(&g_count) == 2u, 5000);
    put_good(2u, 3u);
    WAIT_FOR(atomic_load(&g_count) == 3u, 5000);
    CHECK_ST(wf_timer_stop(&timer), WF_OK);
    CHECK_ST(wf_context_stop(&g_dst, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_count), 3);
    CHECK_EQ(g_seq[2], 3);
    CHECK_EQ(atomic_load(&g_corrupt), 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_init_validation);
    RUN(test_valid_frames);
    RUN(test_bad_frames);
    RUN(test_seq_gaps);
    RUN(test_r13_seq_backwards);
    RUN(test_overflow_return_full);
    RUN(test_overflow_drop_new);
    RUN(test_overflow_drop_oldest);
    RUN(test_overflow_keep_latest);
    RUN(test_deadline);
    RUN(test_peer_not_ready_and_poll_handler);
    wf_runtime_shutdown();
    return wf_test_finish("test_ingress");
}
