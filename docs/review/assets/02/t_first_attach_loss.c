/* A REMOTE connection (owner = sender, as generated code does) keeps committing while its peer attaches for the
 * first time. README: "messages committed before the peer exists are not lost".
 *   t_first_attach_loss [iterations=20000]
 * Counts iterations in which a committed message (commit returned WF_OK) never reaches the peer. */
#include "rv.h"
#include <unistd.h>
typedef struct { uint32_t seq; uint32_t fill; } msg_t;
#define DEPTH 16u
#define MSGS 64u
static wf_status enc(const void *m, uint8_t *b, size_t cap, size_t *len) { if (cap < sizeof(msg_t)) return WF_TOO_SMALL; memcpy(b, m, sizeof(msg_t)); *len = sizeof(msg_t); return WF_OK; }
static wf_transport_state tx_state, rx_state;
static wf_conn conn;
static WF_ALIGNAS(16) uint8_t pool_mem[WF_POOL_STORAGE_BYTES(sizeof(msg_t), DEPTH)];
static uint8_t scratch[WF_FRAME_HEADER_BYTES + sizeof(msg_t)];
static _Atomic int phase;            /* 0 idle, 1 send, 2 exit */
static _Atomic uint32_t committed_ok, commit_err, sender_done;

static void *sender(void *arg)
{
    (void)arg;
    for (;;) {
        int ph = atomic_load(&phase);
        if (ph == 2) return NULL;
        if (ph != 1 || atomic_load(&sender_done)) { sched_yield(); continue; }
        for (uint32_t s = 0; s < MSGS;) {
            void *b = NULL;
            wf_status st = wf_conn_loan(&conn, &b);
            if (st != WF_OK) continue;                 /* WF_FULL: the loan itself retries the unsent FIFO */
            ((msg_t *)b)->seq = s; ((msg_t *)b)->fill = 0xABCD0000u | s;
            st = wf_conn_commit(&conn, b);
            if (st == WF_OK) atomic_fetch_add(&committed_ok, 1); else atomic_fetch_add(&commit_err, 1);
            s++;
        }
        while (wf_conn_flush(&conn) != WF_OK) {}
        atomic_store(&sender_done, 1);
    }
}

int wf_main(int argc, char **argv)
{
    int iterations = argc > 1 ? atoi(argv[1]) : 20000;
    char rid[32]; snprintf(rid, sizeof rid, "rv%d", (int)getpid()); setenv("WF_RUN_ID", rid, 1);
    wf_runtime_init();
    pthread_t th; pthread_create(&th, NULL, sender, NULL);
    wf_transport_config ct = { .endpoint = "review02.attach", .max_frame_bytes = sizeof scratch, .queue_depth = DEPTH, .sender = true, .owner = true };
    wf_transport_config cr = ct; cr.sender = false; cr.owner = false;
    int lossy = 0; uint64_t lost_total = 0, err_total = 0;
    for (int i = 0; i < iterations; i++) {
        RV_CHECK(wf_transport_shm_ring.init(&tx_state, &ct) == WF_OK, "tx init");
        RV_CHECK(wf_transport_shm_ring.init(&rx_state, &cr) == WF_OK, "rx init");
        wf_conn_config k = { .name = "c", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL, .msg_bytes = sizeof(msg_t), .queue_depth = DEPTH,
                             .pool_storage = pool_mem, .pool_storage_bytes = sizeof pool_mem, .transport = &wf_transport_shm_ring,
                             .transport_state = &tx_state, .encode = enc, .max_wire_bytes = sizeof(msg_t), .type_hash32 = 0x1234, .frame_scratch = scratch };
        RV_CHECK(wf_conn_init(&conn, &k) == WF_OK, "conn init");
        atomic_store(&committed_ok, 0); atomic_store(&commit_err, 0); atomic_store(&sender_done, 0);
        atomic_store(&phase, 1);
        for (volatile int spin = 0; spin < 3000 + (i % 500); spin++) {}       /* sender fills its FIFO and starts retrying */
        uint32_t got = 0, next = 0, gaps = 0; uint8_t f[64]; size_t n;
        uint64_t until = wf_now_us() + 2000000;
        while (wf_now_us() < until) {                                          /* first call attaches the peer */
            wf_status st = wf_transport_shm_ring.try_recv(&rx_state, f, sizeof f, &n);
            if (st == WF_OK) { msg_t m; memcpy(&m, f + WF_FRAME_HEADER_BYTES, sizeof m); if (m.seq != next) gaps += m.seq - next; next = m.seq + 1; got++; }
            else if (atomic_load(&sender_done)) { if (wf_transport_shm_ring.try_recv(&rx_state, f, sizeof f, &n) != WF_OK) break; else { msg_t m; memcpy(&m, f + WF_FRAME_HEADER_BYTES, sizeof m); if (m.seq != next) gaps += m.seq - next; next = m.seq + 1; got++; } }
        }
        atomic_store(&phase, 0);
        while (!atomic_load(&sender_done)) {}
        wf_conn_stats s; wf_conn_get_stats(&conn, &s);
        uint32_t ok = atomic_load(&committed_ok);
        if (got != ok || s.errors != 0) {
            lossy++; lost_total += ok - got; err_total += s.errors;
            if (lossy <= 5) fprintf(stderr, "  iteration %d: %u commits returned ok, peer received %u (payload seq gaps %u); conn stats sent=%llu errors=%llu\n",
                                    i, ok, got, gaps, (unsigned long long)s.sent, (unsigned long long)s.errors);
        }
        wf_transport_shm_ring.release(&rx_state); wf_transport_shm_ring.release(&tx_state);
    }
    atomic_store(&phase, 2); pthread_join(th, NULL);
    fprintf(stderr, "first-attach: %d iterations x %u messages: %d iteration(s) lost a message that commit had accepted (%llu messages, conn.errors total %llu)\n",
            iterations, MSGS, lossy, (unsigned long long)lost_total, (unsigned long long)err_total);
    RV_CHECK(lossy == 0, "messages accepted by wf_conn_commit were discarded during the peer's first attach");
    return rv_finish("t_first_attach_loss");
}
