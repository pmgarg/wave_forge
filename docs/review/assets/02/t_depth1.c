/* keep_latest / drop_oldest on a connection with queue_depth 1 (the model schema allows 1).
 *
 * The handler is busy with message 1 (it holds the only block). The sender then sends 2 and 3.
 * Expected for keep_latest: the newest value (3) is delivered once the handler returns.
 * Expected for drop_oldest: the newest value is queued and an older undelivered one is dropped.
 *
 *   t_depth1 <policy 2|3> [depth]
 */
#include "rv.h"

typedef struct { uint32_t v; } msg_t;
static wf_conn conn;
static wf_context ctx;
static wf_event ctxq[32];
static _Alignas(16) uint8_t pool_mem[4096];
static _Atomic uint32_t in_handler, release, last_seen, calls;

static void handler(void *inst, void *m, uint64_t arg)
{
    (void)inst; (void)arg;
    atomic_store(&last_seen, ((msg_t *)m)->v);
    atomic_fetch_add(&calls, 1);
    atomic_store(&in_handler, 1);
    while (!atomic_load(&release)) wf_sleep_us(100);
}

int wf_main(int argc, char **argv)
{
    int policy = argc > 1 ? atoi(argv[1]) : 3;
    uint32_t depth = argc > 2 ? (uint32_t)atoi(argv[2]) : 1u;
    wf_runtime_init();
    wf_context_config cc = { .name = "dst", .priority = 10, .queue_storage = ctxq, .queue_capacity = 32 };
    RV_CHECK(wf_context_init(&ctx, &cc) == WF_OK, "ctx init");
    wf_conn_config k = { .name = "c", .kind = WF_CONN_LOCAL_QUEUE, .overflow = (wf_overflow)policy,
                         .msg_bytes = sizeof(msg_t), .queue_depth = depth, .pool_storage = pool_mem,
                         .pool_storage_bytes = WF_POOL_STORAGE_BYTES(sizeof(msg_t), depth), .dst_ctx = &ctx, .dst_handler = handler };
    RV_CHECK(wf_conn_init(&conn, &k) == WF_OK, "conn init");
    RV_CHECK(wf_context_start(&ctx) == WF_OK, "ctx start");

    wf_status st[8];
    msg_t m = { 1 };
    st[1] = wf_conn_send(&conn, &m);
    RV_WAIT(atomic_load(&in_handler), 2000);
    uint32_t newest = depth + 2u;
    for (uint32_t v = 2; v <= newest; v++) { m.v = v; st[v < 8 ? v : 7] = wf_conn_send(&conn, &m); fprintf(stderr, "send(%u) while the handler holds message 1 -> %s\n", v, wf_status_str(st[v < 8 ? v : 7])); }
    atomic_store(&release, 1);
    wf_sleep_us(100000);
    wf_conn_stats s; wf_conn_get_stats(&conn, &s);
    fprintf(stderr, "policy=%d depth=%u: handler calls=%u last value seen=%u (newest sent=%u); stats sent=%llu delivered=%llu full=%llu dropped=%llu\n",
            policy, depth, atomic_load(&calls), atomic_load(&last_seen), newest, (unsigned long long)s.sent,
            (unsigned long long)s.delivered, (unsigned long long)s.full, (unsigned long long)s.dropped);
    RV_CHECK(atomic_load(&last_seen) == newest, "%s with queue_depth %u: the newest value %u was not delivered (last delivered %u): the only block is "
             "held by the running handler, so the newest message is refused instead of replacing the queued one",
             policy == 3 ? "keep_latest" : "drop_oldest", depth, newest, atomic_load(&last_seen));
    RV_CHECK(wf_context_stop(&ctx, 1000000) == WF_OK, "ctx stop");
    return rv_finish("t_depth1");
}
