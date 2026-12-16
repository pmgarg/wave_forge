/* Ingress: the receiving side of a REMOTE connection.
 *
 * poll() pulls frames from the transport without blocking, validates the
 * header, decodes into a block of the ingress pool and queues the block for
 * the destination context under the connection's overflow policy. */
#include "wf_internal.h"
#include "wf/wf_time_ext.h"   /* WINNF-TIME2: ns frame stamps */
#include "wf_time_internal.h"

#define WF_INGRESS_MAGIC 0x5746494Eu /* "WFIN" */

typedef struct {
    uint32_t magic;
    atomic_flag busy;             /* one poller at a time: frame_scratch is not shared */
    bool rx_started;
    bool have_seq;
    uint32_t last_seq;
    wf_ingress_config cfg;
    wf_mq mq;
    _Atomic uint64_t received, malformed, version_mismatch, seq_gaps, seq_backwards;
} wf_ingress_impl;

WF_STATIC_ASSERT_FITS(wf_ingress_impl, wf_ingress);

static inline wf_ingress_impl *impl(wf_ingress *in) { return (wf_ingress_impl *)(void *)in; }

wf_status wf_ingress_init(wf_ingress *in, const wf_ingress_config *cfg)
{
    if (in == NULL || cfg == NULL || cfg->transport == NULL || cfg->transport_state == NULL ||
        cfg->transport->try_recv == NULL || cfg->transport->abi_version != WF_RUNTIME_ABI ||
        cfg->decode == NULL || cfg->msg_bytes == 0u || cfg->queue_depth == 0u || cfg->pool_storage == NULL ||
        cfg->dst_ctx == NULL || cfg->dst_handler == NULL || cfg->frame_scratch == NULL ||
        (unsigned)cfg->overflow > (unsigned)WF_OVF_KEEP_LATEST) {
        return WF_INVALID;
    }
    wf_ingress_impl *g = impl(in);
    memset(g, 0, sizeof(*g));
    g->cfg = *cfg;
    wf_status st = wf_mq_init_(&g->mq, cfg->pool_storage, cfg->pool_storage_bytes, cfg->msg_bytes, cfg->queue_depth,
                               cfg->overflow, cfg->deadline_us, cfg->dst_ctx, cfg->dst_handler, cfg->dst_instance);
    if (st != WF_OK) {
        return st;
    }
    atomic_flag_clear(&g->busy);
    atomic_init(&g->received, 0u);
    atomic_init(&g->malformed, 0u);
    atomic_init(&g->version_mismatch, 0u);
    atomic_init(&g->seq_gaps, 0u);
    atomic_init(&g->seq_backwards, 0u);
    g->magic = WF_INGRESS_MAGIC;
    return WF_OK;
}

static wf_status poll_locked(wf_ingress_impl *g, uint32_t max_msgs, uint32_t *done)
{
    const wf_transport_v1 *tp = g->cfg.transport;
    if (!g->rx_started) {
        wf_status st = (tp->start != NULL) ? tp->start(g->cfg.transport_state) : WF_OK;
        if (st != WF_OK) {
            return st;
        }
        g->rx_started = true;
    }
    uint8_t *frame = g->cfg.frame_scratch;
    const size_t cap = (size_t)WF_FRAME_HEADER_BYTES + g->cfg.max_wire_bytes;

    for (uint32_t i = 0; i < max_msgs; i++) {
        /* Reserve room before taking a frame so RETURN_FULL leaves it in the transport
         * and the sender sees the backpressure. */
        void *block = NULL;
        if (wf_pool_acquire(&g->mq.pool, &block) != WF_OK) {
            block = NULL;
            if (g->cfg.overflow == WF_OVF_RETURN_FULL) {
                return WF_FULL;
            }
        }
        size_t len = 0u;
        wf_status st = tp->try_recv(g->cfg.transport_state, frame, cap, &len);
        if (st != WF_OK) {
            if (block != NULL) {
                (void)wf_pool_release(&g->mq.pool, block);
            }
            if (st == WF_EMPTY) {
                return WF_OK;
            }
            if (st == WF_TOO_SMALL || st == WF_INVALID) {
                /* an oversized or damaged frame was discarded by the transport */
                atomic_fetch_add_explicit(&g->received, 1u, memory_order_relaxed);
                atomic_fetch_add_explicit(&g->malformed, 1u, memory_order_relaxed);
                continue;
            }
            return st;
        }
        atomic_fetch_add_explicit(&g->received, 1u, memory_order_relaxed);

        bool ok = false;
        uint32_t payload_len = 0u;
        if (len < WF_FRAME_HEADER_BYTES) {
            atomic_fetch_add_explicit(&g->malformed, 1u, memory_order_relaxed);
        } else if (wf_rd_u32le(frame) != g->cfg.type_hash32) {
            atomic_fetch_add_explicit(&g->version_mismatch, 1u, memory_order_relaxed);
        } else {
            uint32_t seq = wf_rd_u32le(frame + 4);
            if (g->have_seq && seq != g->last_seq + 1u) {
                atomic_fetch_add_explicit(&g->seq_gaps, 1u, memory_order_relaxed);
                /* Same or older number (modulo 2^32): a replay, a reordering or a restarted
                 * peer. Flagged, not rejected (R13): a peer that restarts at 0 must not be
                 * cut off, and the frame header carries no authentication to tell them apart. */
                if ((int32_t)(seq - g->last_seq) <= 0) {
                    atomic_fetch_add_explicit(&g->seq_backwards, 1u, memory_order_relaxed);
                }
            }
            g->have_seq = true;
            g->last_seq = seq;
            payload_len = wf_rd_u32le(frame + 8);
            if (payload_len > g->cfg.max_wire_bytes || (size_t)payload_len != len - WF_FRAME_HEADER_BYTES) {
                atomic_fetch_add_explicit(&g->malformed, 1u, memory_order_relaxed);
            } else {
                ok = true;
            }
        }
        if (ok && block == NULL) {
            /* Pool exhausted under a dropping policy. */
            if (g->cfg.overflow == WF_OVF_DROP_NEW) {
                atomic_fetch_add_explicit(&g->mq.dropped, 1u, memory_order_relaxed);
                ok = false;
            } else if (wf_mq_acquire_(&g->mq, &block) != WF_OK) {
                block = NULL;
                atomic_fetch_add_explicit(&g->mq.dropped, 1u, memory_order_relaxed);
                ok = false;
            }
        }
        if (ok && g->cfg.decode(frame + WF_FRAME_HEADER_BYTES, payload_len, block) != WF_OK) {
            atomic_fetch_add_explicit(&g->malformed, 1u, memory_order_relaxed);
            ok = false;
        }
        if (!ok) {
            if (block != NULL) {
                (void)wf_pool_release(&g->mq.pool, block);
            }
            continue;
        }
        (void)wf_pool_mark_committed_(&g->mq.pool, block);
        /* WINNF-TIME2: the sender's stamp, with nanoseconds when the header carries them
         * (WF_FRAME_F_STAMP_NS); else microseconds as before (a value above the tag's 54 bits
         * of microseconds, 570 years, is held at the largest). */
        uint64_t tag = wf_rd_u64le(frame + 16);
        wf_time stamp;
        if ((wf_rd_u32le(frame + 12) & WF_FRAME_F_STAMP_NS) != 0u &&
            wf_frame_stamp_read(frame, len, &stamp) == WF_OK && stamp.ns >= 0) {
            tag = wf_tag_from_ns_((uint64_t)stamp.ns);
        } else if (tag > WF_TAG_US_MASK) {
            tag = WF_TAG_US_MASK;
        }
        st = wf_mq_enqueue_(&g->mq, block, tag);
        if (st == WF_OK) {
            if (done != NULL) {
                (*done)++;
            }
        } else if (st != WF_DROPPED) {
            /* the destination context refused the message (queue full or stopping) */
            atomic_fetch_add_explicit(&g->mq.dropped, 1u, memory_order_relaxed);
        }
    }
    return WF_OK;
}

wf_status wf_ingress_poll(wf_ingress *in, uint32_t max_msgs, uint32_t *done)
{
    if (done != NULL) {
        *done = 0u;
    }
    if (in == NULL || impl(in)->magic != WF_INGRESS_MAGIC) {
        return WF_INVALID;
    }
    wf_ingress_impl *g = impl(in);
    if (atomic_flag_test_and_set_explicit(&g->busy, memory_order_acquire)) {
        return WF_OK; /* another thread is polling right now */
    }
    wf_status st = poll_locked(g, max_msgs, done);
    atomic_flag_clear_explicit(&g->busy, memory_order_release);
    return st;
}

void wf_ingress_poll_handler(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    wf_ingress *in = (wf_ingress *)instance;
    if (in != NULL && impl(in)->magic == WF_INGRESS_MAGIC) {
        (void)wf_ingress_poll(in, impl(in)->cfg.queue_depth, NULL);
    }
}

void wf_ingress_get_stats(const wf_ingress *in, wf_ingress_stats *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    if (in == NULL) {
        return;
    }
    wf_ingress_impl *g = (wf_ingress_impl *)(uintptr_t)in; /* atomics are loaded, not modified */
    if (g->magic != WF_INGRESS_MAGIC) {
        return;
    }
    out->received = atomic_load_explicit(&g->received, memory_order_relaxed);
    out->delivered = atomic_load_explicit(&g->mq.delivered, memory_order_relaxed);
    out->malformed = atomic_load_explicit(&g->malformed, memory_order_relaxed);
    out->version_mismatch = atomic_load_explicit(&g->version_mismatch, memory_order_relaxed);
    out->dropped = atomic_load_explicit(&g->mq.dropped, memory_order_relaxed);
    out->deadline_miss = atomic_load_explicit(&g->mq.deadline_miss, memory_order_relaxed);
    out->seq_gaps = atomic_load_explicit(&g->seq_gaps, memory_order_relaxed);
    out->seq_backwards = atomic_load_explicit(&g->seq_backwards, memory_order_relaxed);
}
