/* Loan/commit/cancel edge cases and shutdown ordering on a LOCAL_QUEUE connection.
 *   t_shutdown
 * Each numbered case prints what happened; RV_CHECK marks behaviour that loses, leaks or wedges. */
#include "rv.h"
#include "wf_internal.h"   /* only for wf_pool_get_stats on the connection's embedded pool (first member of wf_mq) */

typedef struct { uint32_t seq; uint32_t pad; } msg_t;
#define DEPTH 8u
static wf_conn conn;
static wf_context ctx;
static wf_event q[32];
static WF_ALIGNAS(16) uint8_t pool_mem[WF_POOL_STORAGE_BYTES(sizeof(msg_t), DEPTH)];
static _Atomic uint32_t delivered, slow_us, self_send_status = 99, self_stop_status = 99;
static _Atomic bool do_self_send, do_self_stop;

static void handler(void *inst, void *m, uint64_t arg)
{
    (void)inst; (void)arg; (void)m;
    if (atomic_load(&slow_us)) wf_sleep_us(atomic_load(&slow_us));
    if (atomic_exchange(&do_self_send, false)) {     /* a handler that sends to its own context */
        msg_t x = { 1000, 0 };
        atomic_store(&self_send_status, (uint32_t)wf_conn_send(&conn, &x));
    }
    if (atomic_exchange(&do_self_stop, false)) {      /* a handler that calls stop on its own context */
        atomic_store(&self_stop_status, (uint32_t)wf_context_stop(&ctx, 1000));
    }
    atomic_fetch_add(&delivered, 1);
}

static uint32_t loanable(void)
{
    void *h[DEPTH]; uint32_t n = 0;
    for (; n < DEPTH; n++) { if (wf_conn_loan(&conn, &h[n]) != WF_OK) break; }
    for (uint32_t i = 0; i < n; i++) (void)wf_conn_cancel(&conn, h[i]);
    return n;
}

static void setup(wf_overflow ovf)
{
    wf_context_config cc = { .name = "dst", .queue_storage = q, .queue_capacity = 32 };
    wf_conn_config k = { .name = "c", .kind = WF_CONN_LOCAL_QUEUE, .overflow = ovf, .msg_bytes = sizeof(msg_t),
                         .queue_depth = DEPTH, .pool_storage = pool_mem, .pool_storage_bytes = sizeof pool_mem,
                         .dst_ctx = &ctx, .dst_handler = handler };
    RV_CHECK(wf_context_init(&ctx, &cc) == WF_OK, "ctx init");
    RV_CHECK(wf_conn_init(&conn, &k) == WF_OK, "conn init");
    atomic_store(&delivered, 0); atomic_store(&slow_us, 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    wf_runtime_init();
    void *a = NULL, *b = NULL;
    msg_t m = { 1, 0 };

    /* 1. double commit, double cancel, cancel after commit, foreign pointers */
    setup(WF_OVF_RETURN_FULL);
    wf_context_start(&ctx);
    RV_CHECK(wf_conn_loan(&conn, &a) == WF_OK, "loan");
    RV_CHECK(wf_conn_commit(&conn, a) == WF_OK, "commit");
    wf_status st = wf_conn_commit(&conn, a);
    fprintf(stderr, "1a double commit -> %s\n", wf_status_str(st));
    RV_CHECK(st == WF_INVALID || st == WF_OK /* block may already be re-loanable but is not on loan */, "double commit %s", wf_status_str(st));
    RV_CHECK(wf_conn_loan(&conn, &a) == WF_OK, "loan");
    RV_CHECK(wf_conn_cancel(&conn, a) == WF_OK, "cancel");
    st = wf_conn_cancel(&conn, a);
    fprintf(stderr, "1b double cancel -> %s\n", wf_status_str(st));
    RV_CHECK(st == WF_INVALID, "double cancel accepted");
    msg_t local;
    fprintf(stderr, "1c cancel(stack ptr) -> %s, commit(stack ptr) -> %s, cancel(block+1) -> %s\n",
            wf_status_str(wf_conn_cancel(&conn, &local)), wf_status_str(wf_conn_commit(&conn, &local)),
            wf_status_str(wf_conn_cancel(&conn, (char *)a + 1)));
    RV_CHECK(wf_conn_cancel(&conn, &local) == WF_INVALID && wf_conn_commit(&conn, &local) == WF_INVALID, "foreign pointer accepted");
    RV_CHECK(wf_conn_commit(&conn, (char *)a + 8) == WF_INVALID, "interior pointer accepted");
    RV_WAIT(delivered == 1, 1000);
    RV_CHECK(loanable() == DEPTH, "blocks leaked after case 1: %u loanable", loanable());

    /* 1d. stale handle: commit(a) delivered, block re-loaned to somebody else, then a late cancel(a) by the first owner */
    RV_CHECK(wf_conn_loan(&conn, &a) == WF_OK, "loan");
    RV_CHECK(wf_conn_commit(&conn, a) == WF_OK, "commit");
    RV_WAIT(delivered == 2, 1000);
    wf_sleep_us(2000);
    RV_CHECK(wf_conn_loan(&conn, &b) == WF_OK, "loan b");
    st = wf_conn_cancel(&conn, a);   /* a is stale; LIFO pool: b is the same block */
    fprintf(stderr, "1d stale cancel of a block now loaned to another sender (same address: %s) -> %s%s\n",
            a == b ? "yes" : "no", wf_status_str(st), (st == WF_OK && a == b) ? "  [note: the other sender's loan was silently revoked]" : "");
    if (!(st == WF_OK && a == b)) (void)wf_conn_cancel(&conn, b);

    /* 2. handler re-entrancy: send to own context from the handler; stop own context from the handler */
    atomic_store(&do_self_send, true);
    RV_CHECK(wf_conn_send(&conn, &m) == WF_OK, "send");
    RV_WAIT(atomic_load(&self_send_status) != 99, 1000);
    fprintf(stderr, "2a send to own context from handler -> %s\n", wf_status_str((wf_status)self_send_status));
    atomic_store(&do_self_stop, true);
    RV_CHECK(wf_conn_send(&conn, &m) == WF_OK, "send");
    RV_WAIT(atomic_load(&self_stop_status) != 99, 1000);
    fprintf(stderr, "2b wf_context_stop from own handler -> %s\n", wf_status_str((wf_status)self_stop_status));
    RV_CHECK(self_stop_status == WF_STATE, "self stop must be refused");

    /* 3. loan held across shutdown, commit after stop */
    RV_WAIT(wf_conn_pending(&conn) == 0, 1000);
    uint32_t before = delivered;
    RV_CHECK(wf_conn_loan(&conn, &a) == WF_OK, "loan");
    RV_CHECK(wf_context_stop(&ctx, 100000) == WF_OK, "stop");
    st = wf_conn_commit(&conn, a);
    fprintf(stderr, "3a commit after stop -> %s (delivered +%u)\n", wf_status_str(st), delivered - before);
    RV_CHECK(st == WF_UNAVAILABLE, "commit after stop returned %s", wf_status_str(st));
    RV_CHECK(loanable() == DEPTH, "block leaked by commit-after-stop: %u loanable", loanable());

    /* 4. messages in flight at stop: slow handler, queue full, stop with a short drain window, then RESTART */
    setup(WF_OVF_RETURN_FULL);
    wf_context_start(&ctx);
    atomic_store(&slow_us, 20000);
    uint32_t accepted = 0;
    for (uint32_t i = 0; i < DEPTH; i++) { m.seq = i; if (wf_conn_send(&conn, &m) == WF_OK) accepted++; }
    RV_CHECK(wf_context_stop(&ctx, 30000) == WF_OK, "stop with 30 ms drain");
    uint32_t got = delivered, pend = wf_conn_pending(&conn);
    wf_conn_stats s; wf_conn_get_stats(&conn, &s);
    wf_context_stats cs; wf_context_get_stats(&ctx, &cs);
    wf_pool_stats ps; wf_pool_get_stats((const wf_pool *)(const void *)((const unsigned char *)&conn + 0), &ps); (void)ps;
    fprintf(stderr, "4a stop with messages in flight: accepted=%u delivered=%u pending(after stop)=%u stats.dropped=%llu stats.errors=%llu ctx posted=%llu dispatched=%llu loanable=%u/%u\n",
            accepted, got, pend, (unsigned long long)s.dropped, (unsigned long long)s.errors,
            (unsigned long long)cs.posted, (unsigned long long)cs.dispatched, loanable(), DEPTH);
    RV_CHECK(accepted == got + s.dropped + s.errors + pend, "messages vanished without any counter");
    RV_CHECK(accepted == got + s.dropped + s.errors, "4a: %u accepted message(s) neither delivered nor counted as dropped after stop (still 'pending' = %u, blocks not returned)", accepted - got - (uint32_t)s.dropped, pend);
    /* restart the context (README: 'A stopped context may be started again'; wf_app allows STOPPED -> start) */
    atomic_store(&slow_us, 0);
    RV_CHECK(wf_context_start(&ctx) == WF_OK, "restart");
    wf_sleep_us(100000);
    uint32_t after_restart = delivered;
    uint32_t newly = 0, new_ok = 0;
    for (uint32_t i = 0; i < 4; i++) { m.seq = 100 + i; st = wf_conn_send(&conn, &m); if (st == WF_OK) new_ok++; }
    wf_sleep_us(300000);
    newly = delivered - after_restart;
    fprintf(stderr, "4b after restart: stale delivered while idle=%u; then %u new sends accepted, %u handler calls in 300 ms, pending=%u, loanable=%u/%u\n",
            after_restart - got, new_ok, newly, wf_conn_pending(&conn), loanable(), DEPTH);
    RV_CHECK(wf_conn_pending(&conn) == 0, "4b: after a context restart the connection is wedged: %u message(s) pending with no service token, %u of %u blocks usable",
             wf_conn_pending(&conn), loanable(), DEPTH);
    (void)wf_context_stop(&ctx, 100000);
    return rv_finish("t_shutdown");
}
