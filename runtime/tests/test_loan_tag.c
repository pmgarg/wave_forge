/* R14: loan ownership. A late commit, cancel or release through the handle of an earlier
 * loan of a block that has since been loaned again is refused and counted
 * (stale_loan_refused); the new holder keeps its block. */
#include <stdatomic.h>

#include "wf_test.h"

#define BLOCK 32u
#define COUNT 1u   /* one block, so a second loan always gets the same block back */
static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(BLOCK, COUNT)];
static wf_pool g_pool;

typedef struct {
    uint32_t value;
} msg_t;

/* written by the handler, which runs in a context thread in the eviction test */
static _Atomic uint32_t g_received;
static _Atomic uint32_t g_last_value;

static void on_msg(void *instance, void *msg, uint64_t now_us)
{
    (void)instance;
    (void)now_us;
    atomic_fetch_add(&g_received, 1u);
    atomic_store(&g_last_value, ((const msg_t *)msg)->value);
}

static void test_pool_stale_release_refused(void)
{
    CHECK_ST(wf_pool_init(&g_pool, g_storage, sizeof(g_storage), BLOCK, COUNT), WF_OK);
    wf_loan a, b;
    CHECK_ST(wf_pool_acquire_loan(&g_pool, &a), WF_OK);
    CHECK_ST(wf_pool_release_loan(&g_pool, a), WF_OK);
    CHECK_ST(wf_pool_acquire_loan(&g_pool, &b), WF_OK);   /* the same block, a new loan */
    CHECK(a.msg == b.msg);
    CHECK(a.tag != b.tag);
    /* the late release of the first loan must not take the block from the second holder */
    CHECK_ST(wf_pool_release_loan(&g_pool, a), WF_INVALID);
    wf_pool_stats st;
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.stale_loan_refused, 1);
    CHECK_EQ(st.in_use, 1);
    CHECK_EQ(st.invalid_release, 0);
    wf_loan none;
    CHECK_ST(wf_pool_acquire_loan(&g_pool, &none), WF_EXHAUSTED); /* still held by b */
    CHECK_ST(wf_pool_release_loan(&g_pool, b), WF_OK);
    /* a double release of the current loan is an invalid release, not a stale one */
    CHECK_ST(wf_pool_release_loan(&g_pool, b), WF_INVALID);
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.stale_loan_refused, 1);
    CHECK_EQ(st.invalid_release, 1);
    CHECK_EQ(st.in_use, 0);
}

static WF_ALIGNAS(16) unsigned char g_conn_storage[WF_POOL_STORAGE_BYTES(sizeof(msg_t), 1u)];

static void direct_conn(wf_conn *conn)
{
    wf_conn_config cfg;
    memset(&cfg, 0, sizeof cfg);
    cfg.name = "r14";
    cfg.kind = WF_CONN_DIRECT;
    cfg.overflow = WF_OVF_RETURN_FULL;
    cfg.msg_bytes = (uint32_t)sizeof(msg_t);
    cfg.queue_depth = 1u;
    cfg.pool_storage = g_conn_storage;
    cfg.pool_storage_bytes = sizeof g_conn_storage;
    cfg.dst_handler = on_msg;
    CHECK_ST(wf_conn_init(conn, &cfg), WF_OK);
}

static void test_conn_late_cancel_after_commit(void)
{
    wf_conn conn;
    direct_conn(&conn);
    atomic_store(&g_received, 0u);
    wf_loan first, second;
    CHECK_ST(wf_conn_loan_tagged(&conn, &first), WF_OK);
    ((msg_t *)first.msg)->value = 1u;
    CHECK_ST(wf_conn_commit_loan(&conn, first), WF_OK);     /* delivered, block back in the pool */
    CHECK_EQ(atomic_load(&g_received), 1);
    CHECK_ST(wf_conn_loan_tagged(&conn, &second), WF_OK);   /* another sender gets the same block */
    CHECK(second.msg == first.msg);
    ((msg_t *)second.msg)->value = 2u;
    /* late cancel and late commit through the first handle: refused, counted, block untouched */
    CHECK_ST(wf_conn_cancel_loan(&conn, first), WF_INVALID);
    CHECK_ST(wf_conn_commit_loan(&conn, first), WF_INVALID);
    CHECK_EQ(atomic_load(&g_received), 1);
    wf_conn_stats cs;
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 2);
    CHECK_EQ(cs.errors, 0);
    /* the second holder still owns its block and its data */
    CHECK_EQ(((msg_t *)second.msg)->value, 2);
    CHECK_ST(wf_conn_commit_loan(&conn, second), WF_OK);
    CHECK_EQ(atomic_load(&g_received), 2);
    CHECK_EQ(atomic_load(&g_last_value), 2);
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.sent, 2);
    CHECK_EQ(cs.delivered, 2);
}

static void test_conn_late_cancel_after_cancel(void)
{
    wf_conn conn;
    direct_conn(&conn);
    wf_loan first, second;
    CHECK_ST(wf_conn_loan_tagged(&conn, &first), WF_OK);
    CHECK_ST(wf_conn_cancel_loan(&conn, first), WF_OK);
    CHECK_ST(wf_conn_loan_tagged(&conn, &second), WF_OK);
    CHECK(second.msg == first.msg);
    CHECK_ST(wf_conn_cancel_loan(&conn, first), WF_INVALID);   /* stale: refused */
    wf_loan third;
    CHECK_ST(wf_conn_loan_tagged(&conn, &third), WF_FULL);     /* the block is still on loan */
    CHECK_ST(wf_conn_cancel_loan(&conn, second), WF_OK);
    wf_conn_stats cs;
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 1);
}

static void test_plain_pointer_api_unchanged(void)
{
    /* the pointer calls keep their meaning: double cancel and foreign pointers are WF_INVALID */
    wf_conn conn;
    direct_conn(&conn);
    void *p = NULL;
    CHECK_ST(wf_conn_loan(&conn, &p), WF_OK);
    CHECK_ST(wf_conn_cancel(&conn, p), WF_OK);
    CHECK_ST(wf_conn_cancel(&conn, p), WF_INVALID);
    CHECK_ST(wf_conn_loan(&conn, &p), WF_OK);
    ((msg_t *)p)->value = 7u;
    CHECK_ST(wf_conn_commit(&conn, p), WF_OK);
    CHECK_EQ(atomic_load(&g_last_value), 7);
}

/* drop_oldest hands the oldest waiting block out again as a new loan: the handle the first
 * sender kept for it is stale from then on. The destination context is not started, so the
 * committed messages stay queued. */
TEST_STACK(g_stack, 1);
static wf_event g_events[8];
static WF_ALIGNAS(16) unsigned char g_q_storage[WF_POOL_STORAGE_BYTES(sizeof(msg_t), 2u)];

static void test_evicted_block_reloaned_makes_old_handle_stale(void)
{
    wf_context ctx;
    wf_context_config cc = { .name = "r14_dst", .priority = 20, .stack = g_stack[0],
                             .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_events, .queue_capacity = 8u };
    CHECK_ST(wf_context_init(&ctx, &cc), WF_OK);
    wf_conn conn;
    wf_conn_config k = { .name = "r14q", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_DROP_OLDEST,
                         .msg_bytes = sizeof(msg_t), .queue_depth = 2u, .pool_storage = g_q_storage,
                         .pool_storage_bytes = sizeof g_q_storage, .dst_ctx = &ctx, .dst_handler = on_msg };
    CHECK_ST(wf_conn_init(&conn, &k), WF_OK);
    wf_loan a, b, c;
    CHECK_ST(wf_conn_loan_tagged(&conn, &a), WF_OK);
    ((msg_t *)a.msg)->value = 1u;
    CHECK_ST(wf_conn_commit_loan(&conn, a), WF_OK);
    CHECK_ST(wf_conn_loan_tagged(&conn, &b), WF_OK);
    ((msg_t *)b.msg)->value = 2u;
    CHECK_ST(wf_conn_commit_loan(&conn, b), WF_OK);
    CHECK_ST(wf_conn_loan_tagged(&conn, &c), WF_OK);   /* evicts the oldest: a's block */
    CHECK(c.msg == a.msg);
    CHECK(c.tag != a.tag);
    CHECK_ST(wf_conn_cancel_loan(&conn, a), WF_INVALID);
    CHECK_ST(wf_conn_commit_loan(&conn, a), WF_INVALID);
    wf_conn_stats cs;
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 2);
    CHECK_EQ(cs.dropped, 1);
    CHECK_ST(wf_conn_cancel_loan(&conn, c), WF_OK);    /* the holder of the new loan still owns it */
    CHECK_ST(wf_conn_cancel_loan(&conn, c), WF_INVALID);
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 2);
    /* b is still waiting: start the context, let it be delivered, stop */
    atomic_store(&g_received, 0u);
    CHECK_ST(wf_context_start(&ctx), WF_OK);
    WAIT_FOR(atomic_load(&g_received) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_received), 1);
    CHECK_EQ(atomic_load(&g_last_value), 2);
    CHECK_ST(wf_context_stop(&ctx, 1000000u), WF_OK);
}

static void test_null_and_foreign_handles(void)
{
    wf_conn conn;
    direct_conn(&conn);
    wf_loan none = { NULL, 0u };
    CHECK_ST(wf_conn_loan_tagged(&conn, NULL), WF_INVALID);
    CHECK_ST(wf_conn_loan_tagged(NULL, &none), WF_INVALID);
    CHECK_ST(wf_conn_commit_loan(&conn, none), WF_INVALID);
    CHECK_ST(wf_conn_cancel_loan(&conn, none), WF_INVALID);
    msg_t outside;
    wf_loan foreign = { &outside, 1u };
    CHECK_ST(wf_conn_cancel_loan(&conn, foreign), WF_INVALID);
    CHECK_ST(wf_conn_commit_loan(&conn, foreign), WF_INVALID);
    wf_conn_stats cs;
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 0);   /* foreign pointers are invalid, not stale */
    CHECK_ST(wf_pool_acquire_loan(NULL, &none), WF_INVALID);
    CHECK_ST(wf_pool_acquire_loan(&g_pool, NULL), WF_INVALID);
    CHECK_ST(wf_pool_release_loan(NULL, none), WF_INVALID);
}

/* The tag is 24 bits: it wraps without disturbing the state of the block. */
static void test_tag_wraps(void)
{
    CHECK_ST(wf_pool_init(&g_pool, g_storage, sizeof(g_storage), BLOCK, COUNT), WF_OK);
    wf_loan first, l;
    CHECK_ST(wf_pool_acquire_loan(&g_pool, &first), WF_OK);
    CHECK_ST(wf_pool_release_loan(&g_pool, first), WF_OK);
    for (uint32_t i = 0; i < (1u << 24) - 1u; i++) {
        if (wf_pool_acquire_loan(&g_pool, &l) != WF_OK || wf_pool_release_loan(&g_pool, l) != WF_OK) {
            CHECK(false);
            break;
        }
    }
    CHECK_ST(wf_pool_acquire_loan(&g_pool, &l), WF_OK);
    CHECK(l.tag == first.tag);   /* 2^24 loans later: the documented limit */
    CHECK(l.tag <= 0xFFFFFFu);
    CHECK_ST(wf_pool_release_loan(&g_pool, l), WF_OK);
    wf_pool_stats st;
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.in_use, 0);
    CHECK_EQ(st.invalid_release, 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_pool_stale_release_refused);
    RUN(test_conn_late_cancel_after_commit);
    RUN(test_conn_late_cancel_after_cancel);
    RUN(test_plain_pointer_api_unchanged);
    RUN(test_evicted_block_reloaned_makes_old_handle_stale);
    RUN(test_null_and_foreign_handles);
    RUN(test_tag_wraps);
    wf_runtime_shutdown();
    return wf_test_finish("test_loan_tag");
}
