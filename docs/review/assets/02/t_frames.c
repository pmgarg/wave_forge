/* Hostile frames into a wf_ingress over a real shm_ring: wrong hash, bad lengths, truncated, huge length, replay.
 *   t_frames
 * Run under ASan/UBSan. Prints the ingress counters after each crafted frame. */
#include "rv.h"
#include <unistd.h>
typedef struct { uint32_t seq; uint16_t n; uint8_t data[32]; } msg_t;
#define WIRE_MAX 38u
#define HASH 0xC0FFEE01u
#define DEPTH 8u
static wf_status dec(const uint8_t *b, size_t len, void *out)
{
    msg_t *m = out;
    if (len < 6) return WF_INVALID;
    m->seq = wf_rd_u32le(b); m->n = wf_rd_u16le(b + 4);
    if (m->n > 32 || len != 6u + m->n) return WF_INVALID;
    memcpy(m->data, b + 6, m->n);
    return WF_OK;
}
static wf_transport_state txs, rxs;
static wf_ingress in;
static wf_context ctx; static wf_event q[32];
static WF_ALIGNAS(16) uint8_t pool_mem[WF_POOL_STORAGE_BYTES(sizeof(msg_t), DEPTH)];
static uint8_t scratch[WF_FRAME_HEADER_BYTES + WIRE_MAX];
static _Atomic uint32_t handled, last_seq_seen, bad_seen;
static void handler(void *i, void *m, uint64_t a) { (void)i; (void)a; msg_t *x = m; if (x->n > 32) atomic_fetch_add(&bad_seen, 1); atomic_store(&last_seq_seen, x->seq); atomic_fetch_add(&handled, 1); }

static size_t frame(uint8_t *f, uint32_t hash, uint32_t seq, uint32_t plen_field, uint32_t flags, uint32_t mseq, uint16_t n, size_t actual_payload)
{
    wf_wr_u32le(f, hash); wf_wr_u32le(f + 4, seq); wf_wr_u32le(f + 8, plen_field); wf_wr_u32le(f + 12, flags); wf_wr_u64le(f + 16, wf_now_us());
    wf_wr_u32le(f + 24, mseq); wf_wr_u16le(f + 28, n);
    for (size_t i = 6; i < actual_payload && i < WIRE_MAX; i++) f[24 + i] = (uint8_t)i;
    return 24 + actual_payload;
}
static void show(const char *what, wf_status send_st)
{
    uint32_t done = 0; wf_status ps = wf_ingress_poll(&in, 16, &done);
    wf_sleep_us(3000);
    wf_ingress_stats s; wf_ingress_get_stats(&in, &s);
    fprintf(stderr, "%-58s try_send=%-9s poll=%-5s received=%llu delivered=%llu malformed=%llu version_mismatch=%llu dropped=%llu seq_gaps=%llu handled=%u\n", what,
            wf_status_str(send_st), wf_status_str(ps), (unsigned long long)s.received, (unsigned long long)s.delivered, (unsigned long long)s.malformed,
            (unsigned long long)s.version_mismatch, (unsigned long long)s.dropped, (unsigned long long)s.seq_gaps, atomic_load(&handled));
}
int wf_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    char rid[32]; snprintf(rid, sizeof rid, "rv%d", (int)getpid()); setenv("WF_RUN_ID", rid, 1);
    wf_runtime_init();
    const wf_transport_v1 *T = &wf_transport_shm_ring;
    wf_transport_config ct = { .endpoint = "review02.frames", .max_frame_bytes = sizeof scratch, .queue_depth = DEPTH, .sender = true, .owner = true };
    wf_transport_config cr = ct; cr.sender = false; cr.owner = false;
    RV_CHECK(T->init(&txs, &ct) == WF_OK && T->init(&rxs, &cr) == WF_OK, "init");
    wf_context_config cc = { .name = "dst", .queue_storage = q, .queue_capacity = 32 };
    wf_context_init(&ctx, &cc); wf_context_start(&ctx);
    wf_ingress_config ic = { .name = "in", .transport = T, .transport_state = &rxs, .decode = dec, .msg_bytes = sizeof(msg_t), .max_wire_bytes = WIRE_MAX,
                             .type_hash32 = HASH, .queue_depth = DEPTH, .pool_storage = pool_mem, .pool_storage_bytes = sizeof pool_mem,
                             .overflow = WF_OVF_RETURN_FULL, .dst_ctx = &ctx, .dst_handler = handler, .frame_scratch = scratch };
    RV_CHECK(wf_ingress_init(&in, &ic) == WF_OK, "ingress init");
    uint32_t d = 0; (void)wf_ingress_poll(&in, 1, &d); (void)T->start(&txs);
    static uint8_t f[4096]; size_t n; wf_ingress_stats s;

    n = frame(f, HASH, 0, 16, 0, 1, 10, 16);              show("1 valid frame (seq 0)", T->try_send(&txs, f, n));
    RV_CHECK(handled == 1, "valid frame not delivered");
    n = frame(f, HASH ^ 1, 1, 16, 0, 2, 10, 16);          show("2 wrong type hash", T->try_send(&txs, f, n));
    n = frame(f, HASH, 2, 17, 0, 3, 10, 16);              show("3 payload_len field larger than the frame", T->try_send(&txs, f, n));
    n = frame(f, HASH, 3, 10, 0, 4, 10, 16);              show("4 payload_len field smaller than the frame (trailing)", T->try_send(&txs, f, n));
    n = frame(f, HASH, 4, 0xFFFFFFFFu, 0, 5, 10, 16);     show("5 payload_len = 0xFFFFFFFF", T->try_send(&txs, f, n));
    n = frame(f, HASH, 5, 16, 0, 6, 10, 16);              show("6 truncated to 23 bytes", T->try_send(&txs, f, 23));
    show("7 zero-length frame", T->try_send(&txs, f, 0));
    n = frame(f, HASH, 6, 16, 0, 7, 4000, 16);            show("8 message length field 4000 (decode must refuse)", T->try_send(&txs, f, n));
    n = frame(f, HASH, 7, 39, 0, 8, 33, 39);              show("9 payload one byte above max_wire_bytes (transport limit)", T->try_send(&txs, f, n));
    wf_ingress_get_stats(&in, &s);
    RV_CHECK(handled == 1 && bad_seen == 0, "a malformed frame reached the handler (handled=%u)", atomic_load(&handled));
    RV_CHECK(s.malformed == 6 && s.version_mismatch == 1, "malformed=%llu (want 6) version_mismatch=%llu (want 1)", (unsigned long long)s.malformed, (unsigned long long)s.version_mismatch);

    n = frame(f, HASH, 8, 16, 0xDEADBEEF, 9, 10, 16);     show("10 flags = 0xDEADBEEF (wf.h: flags is 0)", T->try_send(&txs, f, n));
    uint32_t h10 = handled;
    n = frame(f, HASH, 9, 16, 0, 10, 10, 16);             show("11 valid frame seq 9", T->try_send(&txs, f, n));
    show("12 the same frame again (replay, seq 9)", T->try_send(&txs, f, n));
    n = frame(f, HASH, 3, 16, 0, 11, 10, 16);             show("13 old frame (seq 3, goes backwards)", T->try_send(&txs, f, n));
    wf_ingress_get_stats(&in, &s);
    fprintf(stderr, "   -> unknown flags delivered: %s; replayed frame delivered: %s; stale frame delivered: %s (seq_gaps=%llu is the only trace)\n",
            h10 == 2 ? "yes" : "no", handled >= 4 ? "yes" : "no", handled >= 5 ? "yes" : "no", (unsigned long long)s.seq_gaps);

    /* no block leaked by the rejected frames: DEPTH more valid frames must all get through */
    uint32_t before = handled;
    for (uint32_t i = 0; i < DEPTH; i++) { n = frame(f, HASH, 100 + i, 16, 0, 100 + i, 10, 16); RV_CHECK(T->try_send(&txs, f, n) == WF_OK, "send"); }
    (void)wf_ingress_poll(&in, 64, &d); wf_sleep_us(20000); (void)wf_ingress_poll(&in, 64, &d); wf_sleep_us(20000);
    RV_CHECK(handled - before == DEPTH, "after the hostile frames only %u of %u valid frames were delivered (block leak?)", handled - before, DEPTH);
    wf_context_stop(&ctx, 100000); T->release(&rxs); T->release(&txs);
    return rv_finish("t_frames");
}
