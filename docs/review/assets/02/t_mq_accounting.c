/* Multi-producer stress on ONE LOCAL_QUEUE connection with exact accounting.
 *
 *   t_mq_accounting <policy 0..3> <ctx_queue_capacity> <depth> <producers> <msgs_per_producer> [handler_delay_us]
 *
 * policy: 0 return_full, 1 drop_new, 2 drop_oldest, 3 keep_latest.
 * Invariants checked:
 *   - every commit that returned WF_OK is either delivered to the handler or counted as dropped (evicted)
 *   - nothing is delivered twice, per-producer order is kept, content is intact
 *   - loans outstanding never exceed queue_depth
 *   - after the producers stop and the queue drains, wf_conn_pending()==0 and all `depth` blocks can be loaned again
 */
#include "rv.h"

typedef struct { uint32_t producer, seq; uint64_t check; uint8_t pad[40]; } msg_t;
#define MAXP 16
static wf_conn conn;
static wf_context ctx;
static wf_event *ctxq;
static void *pool_mem;
static uint32_t depth, nprod, per_prod, handler_delay;
static int policy;
static _Atomic uint64_t delivered, bad_content, dup_or_reorder;
static _Atomic uint32_t outstanding, max_outstanding;
static uint32_t last_seq[MAXP];
static bool have_last[MAXP];
static _Atomic uint64_t n_loan_ok, n_loan_full, n_loan_dropped, n_loan_other;
static _Atomic uint64_t n_commit_ok, n_commit_full, n_commit_dropped, n_commit_other;

static uint64_t mix(uint32_t p, uint32_t s) { return ((uint64_t)p << 32 | s) * 0x9E3779B97F4A7C15ull + 7u; }

static void handler(void *inst, void *m, uint64_t arg)
{
    (void)inst; (void)arg;
    msg_t *x = m;
    if (x->producer >= nprod || x->check != mix(x->producer, x->seq)) {
        atomic_fetch_add(&bad_content, 1);
    } else {
        if (have_last[x->producer] && x->seq <= last_seq[x->producer]) atomic_fetch_add(&dup_or_reorder, 1);
        have_last[x->producer] = true;
        last_seq[x->producer] = x->seq;
    }
    if (handler_delay) wf_sleep_us(handler_delay);
    atomic_fetch_add(&delivered, 1);
}

static void *producer(void *arg)
{
    uint32_t id = (uint32_t)(uintptr_t)arg;
    for (uint32_t s = 0; s < per_prod;) {
        void *b = NULL;
        wf_status st = wf_conn_loan(&conn, &b);
        if (st == WF_OK) {
            atomic_fetch_add(&n_loan_ok, 1);
            uint32_t o = atomic_fetch_add(&outstanding, 1) + 1, m = atomic_load(&max_outstanding);
            while (o > m && !atomic_compare_exchange_weak(&max_outstanding, &m, o)) {}
            msg_t *x = b;
            x->producer = id; x->seq = s; x->check = mix(id, s);
            atomic_fetch_sub(&outstanding, 1);
            st = wf_conn_commit(&conn, b);
            if (st == WF_OK) atomic_fetch_add(&n_commit_ok, 1);
            else if (st == WF_FULL) atomic_fetch_add(&n_commit_full, 1);
            else if (st == WF_DROPPED) atomic_fetch_add(&n_commit_dropped, 1);
            else atomic_fetch_add(&n_commit_other, 1);
            s++;
        } else if (st == WF_FULL) {
            atomic_fetch_add(&n_loan_full, 1);
            sched_yield();              /* return_full: retry the same message */
            if (policy != 0) s++;       /* other policies: nothing evictable right now, give this one up */
        } else if (st == WF_DROPPED) {
            atomic_fetch_add(&n_loan_dropped, 1);
            s++;
        } else {
            atomic_fetch_add(&n_loan_other, 1);
            s++;
        }
    }
    return NULL;
}

int wf_main(int argc, char **argv)
{
    if (argc < 6) { fprintf(stderr, "usage: %s policy ctxq depth producers per_producer [delay_us]\n", argv[0]); return 2; }
    policy = atoi(argv[1]);
    uint32_t qcap = (uint32_t)atoi(argv[2]);
    depth = (uint32_t)atoi(argv[3]); nprod = (uint32_t)atoi(argv[4]); per_prod = (uint32_t)atoi(argv[5]);
    handler_delay = argc > 6 ? (uint32_t)atoi(argv[6]) : 0;
    if (nprod > MAXP) return 2;
    wf_runtime_init();
    ctxq = calloc(qcap, sizeof *ctxq);
    size_t pbytes = WF_POOL_STORAGE_BYTES(sizeof(msg_t), depth);
    pool_mem = aligned_alloc(16, WF_ALIGN_UP(pbytes, 16));
    wf_context_config cc = { .name = "dst", .priority = 10, .queue_storage = ctxq, .queue_capacity = qcap };
    RV_CHECK(wf_context_init(&ctx, &cc) == WF_OK, "ctx init");
    wf_conn_config k = { .name = "c", .kind = WF_CONN_LOCAL_QUEUE, .overflow = (wf_overflow)policy,
                         .msg_bytes = sizeof(msg_t), .queue_depth = depth, .pool_storage = pool_mem,
                         .pool_storage_bytes = pbytes, .dst_ctx = &ctx, .dst_handler = handler };
    RV_CHECK(wf_conn_init(&conn, &k) == WF_OK, "conn init");
    RV_CHECK(wf_context_start(&ctx) == WF_OK, "ctx start");

    pthread_t th[MAXP];
    for (uint32_t i = 0; i < nprod; i++) pthread_create(&th[i], NULL, producer, (void *)(uintptr_t)i);
    for (uint32_t i = 0; i < nprod; i++) pthread_join(th[i], NULL);

    /* quiesce: nothing is sent any more; whatever was accepted must now be delivered */
    RV_WAIT(wf_conn_pending(&conn) == 0, 3000);
    wf_sleep_us(200000);
    uint32_t pending = wf_conn_pending(&conn);
    wf_conn_stats s; wf_conn_get_stats(&conn, &s);
    wf_context_stats cs; wf_context_get_stats(&ctx, &cs);
    uint64_t ok = n_commit_ok, del = delivered;
    uint64_t evicted = s.dropped - n_loan_dropped - n_commit_dropped;
    fprintf(stderr, "policy=%d ctxq=%u depth=%u producers=%u: loan ok=%llu full=%llu dropped=%llu other=%llu | commit ok=%llu full=%llu dropped=%llu other=%llu\n",
            policy, qcap, depth, nprod, (unsigned long long)n_loan_ok, (unsigned long long)n_loan_full, (unsigned long long)n_loan_dropped,
            (unsigned long long)n_loan_other, (unsigned long long)ok, (unsigned long long)n_commit_full,
            (unsigned long long)n_commit_dropped, (unsigned long long)n_commit_other);
    fprintf(stderr, "  handler delivered=%llu  stats: sent=%llu delivered=%llu full=%llu dropped=%llu errors=%llu high_water=%u pending=%u | ctx post_full=%llu\n",
            (unsigned long long)del, (unsigned long long)s.sent, (unsigned long long)s.delivered, (unsigned long long)s.full,
            (unsigned long long)s.dropped, (unsigned long long)s.errors, s.high_water, pending, (unsigned long long)cs.post_full);

    RV_CHECK(bad_content == 0, "%llu corrupted messages", (unsigned long long)bad_content);
    RV_CHECK(dup_or_reorder == 0, "%llu duplicated or reordered messages", (unsigned long long)dup_or_reorder);
    RV_CHECK(max_outstanding <= depth, "loans outstanding %u > depth %u", max_outstanding, depth);
    RV_CHECK(s.high_water <= depth, "high water %u > depth %u", s.high_water, depth);
    RV_CHECK(pending == 0, "%u message(s) accepted (commit returned ok) but still undelivered 200 ms after the last send", pending);
    RV_CHECK(ok == del + evicted, "accounting: commit_ok=%llu != delivered=%llu + evicted=%llu (lost %lld)",
             (unsigned long long)ok, (unsigned long long)del, (unsigned long long)evicted, (long long)(ok - del - evicted));
    RV_CHECK(s.sent == ok, "stats.sent=%llu != commits that returned ok=%llu", (unsigned long long)s.sent, (unsigned long long)ok);
    RV_CHECK(s.delivered == del, "stats.delivered=%llu != handler calls=%llu", (unsigned long long)s.delivered, (unsigned long long)del);

    /* no block leaked: all `depth` blocks must be loanable now (only meaningful when nothing is pending) */
    if (pending == 0) {
        void **held = calloc(depth, sizeof *held);
        uint32_t got = 0;
        /* return_full semantics for the probe regardless of policy: count plain successes */
        for (uint32_t i = 0; i < depth; i++) { void *b = NULL; if (wf_conn_loan(&conn, &b) == WF_OK && b) held[got++] = b; else break; }
        RV_CHECK(got == depth, "only %u of %u blocks loanable after drain: %u leaked", got, depth, depth - got);
        for (uint32_t i = 0; i < got; i++) RV_CHECK(wf_conn_cancel(&conn, held[i]) == WF_OK, "cancel");
        free(held);
    }
    RV_CHECK(wf_context_stop(&ctx, 1000000) == WF_OK, "ctx stop");
    return rv_finish("t_mq_accounting");
}
