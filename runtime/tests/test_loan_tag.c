/* R14: loan ownership. A late commit, cancel or release through the handle of an earlier
 * loan of a block that has since been loaned again is refused and counted
 * (stale_loan_refused); the new holder keeps its block. */
#include "wf_test.h"

#define BLOCK 32u
#define COUNT 1u   /* one block, so a second loan always gets the same block back */
static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(BLOCK, COUNT)];
static wf_pool g_pool;

typedef struct {
    uint32_t value;
} msg_t;

static uint32_t g_received;
static uint32_t g_last_value;

static void on_msg(void *instance, void *msg, uint64_t now_us)
{
    (void)instance;
    (void)now_us;
    g_received++;
    g_last_value = ((const msg_t *)msg)->value;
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
    g_received = 0u;
    wf_loan first, second;
    CHECK_ST(wf_conn_loan_tagged(&conn, &first), WF_OK);
    ((msg_t *)first.msg)->value = 1u;
    CHECK_ST(wf_conn_commit_loan(&conn, first), WF_OK);     /* delivered, block back in the pool */
    CHECK_EQ(g_received, 1);
    CHECK_ST(wf_conn_loan_tagged(&conn, &second), WF_OK);   /* another sender gets the same block */
    CHECK(second.msg == first.msg);
    ((msg_t *)second.msg)->value = 2u;
    /* late cancel and late commit through the first handle: refused, counted, block untouched */
    CHECK_ST(wf_conn_cancel_loan(&conn, first), WF_INVALID);
    CHECK_ST(wf_conn_commit_loan(&conn, first), WF_INVALID);
    CHECK_EQ(g_received, 1);
    wf_conn_stats cs;
    wf_conn_get_stats(&conn, &cs);
    CHECK_EQ(cs.stale_loan_refused, 2);
    CHECK_EQ(cs.errors, 0);
    /* the second holder still owns its block and its data */
    CHECK_EQ(((msg_t *)second.msg)->value, 2);
    CHECK_ST(wf_conn_commit_loan(&conn, second), WF_OK);
    CHECK_EQ(g_received, 2);
    CHECK_EQ(g_last_value, 2);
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
    CHECK_EQ(g_last_value, 7);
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
    wf_runtime_shutdown();
    return wf_test_finish("test_loan_tag");
}
