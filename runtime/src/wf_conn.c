/* Connections: the sending side of a model connection.
 *
 * DIRECT       commit calls the destination handler in the caller, then frees the block.
 * LOCAL_QUEUE  commit queues the block for the destination context (see wf_mq.c).
 * REMOTE       commit frames the message and hands it to the transport. When the
 *              transport is full or the peer is not ready the message stays in the
 *              connection's bounded FIFO and is retried, so backpressure reaches the
 *              sender through wf_conn_loan() (WF_FULL) instead of losing messages.
 *
 * FIX-RT R15, REMOTE locking: two locks with separate jobs.
 *   tx       a sleeping mutex (wf_osal_mutex), held by the one thread that frames and
 *            sends at a time. It guards frame_scratch, seq, tx_started and the transport's
 *            try_send, and it orders every change of the unsent FIFO: commit, the flushes
 *            and the eviction in loan all hold it. The user encoder runs under it only.
 *   mq.lock  the short lock (wf_osal_lock: a critical section on an RTOS), held for a few
 *            instructions: a push, peek or pop of the FIFO and the flush-list links.
 * Order: tx, then mq.lock, never the other way. Because every FIFO change happens under
 * tx, a message keeps its place in the FIFO while it is being sent (peeked, popped only
 * once the transport took it) and the decisions of commit (send now, queue, drop) are made
 * exactly as before, when one lock covered both. */
#include "wf_internal.h"
#include "wf/wf_time_ext.h"   /* WINNF-TIME2: ns frame stamps */
#include "wf_time_internal.h"

#define WF_CONN_MAGIC 0x5746434Eu /* "WFCN" */

typedef struct wf_conn_impl {
    uint32_t magic;
    bool tx_started;                  /* REMOTE: guarded by tx (FIX-RT R15) */
    bool flush_registered;            /* guarded by mq.lock */
    uint32_t seq;                     /* REMOTE: guarded by tx (FIX-RT R15) */
    wf_conn_config cfg;
    wf_mq mq;
    struct wf_conn_impl *flush_next;  /* guarded by mq.lock */
    _Atomic uint64_t sent, delivered, full, errors, refused;
    _Atomic bool enabled;             /* false while the connection is disconnected */
    _Atomic bool external;            /* FIX-SCA S-08: carries a connection made at run time */
    wf_osal_mutex tx;                 /* FIX-RT R15: REMOTE send path (see the top of the file) */
} wf_conn_impl;

WF_STATIC_ASSERT_FITS(wf_conn_impl, wf_conn);

static inline wf_conn_impl *impl(wf_conn *conn) { return (wf_conn_impl *)(void *)conn; }

wf_status wf_conn_init(wf_conn *conn, const wf_conn_config *cfg)
{
    if (conn == NULL || cfg == NULL || cfg->msg_bytes == 0u || cfg->queue_depth == 0u || cfg->pool_storage == NULL) {
        return WF_INVALID;
    }
    if ((unsigned)cfg->overflow > (unsigned)WF_OVF_KEEP_LATEST) {
        return WF_INVALID;
    }
    switch (cfg->kind) {
    case WF_CONN_DIRECT:
        if (cfg->dst_handler == NULL) {
            return WF_INVALID;
        }
        break;
    case WF_CONN_LOCAL_QUEUE:
        if (cfg->dst_handler == NULL || cfg->dst_ctx == NULL) {
            return WF_INVALID;
        }
        break;
    case WF_CONN_REMOTE:
        if (cfg->transport == NULL || cfg->transport_state == NULL || cfg->encode == NULL ||
            cfg->frame_scratch == NULL || cfg->transport->try_send == NULL ||
            cfg->transport->abi_version != WF_RUNTIME_ABI) {
            return WF_INVALID;
        }
        break;
    default:
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    memset(c, 0, sizeof(*c));
    c->cfg = *cfg;
    wf_status st = wf_mq_init_(&c->mq, cfg->pool_storage, cfg->pool_storage_bytes, cfg->msg_bytes, cfg->queue_depth,
                               cfg->overflow, cfg->deadline_us,
                               (cfg->kind == WF_CONN_LOCAL_QUEUE) ? cfg->dst_ctx : NULL, cfg->dst_handler,
                               cfg->dst_instance);
    if (st != WF_OK) {
        return st;
    }
    atomic_init(&c->sent, 0u);
    atomic_init(&c->delivered, 0u);
    atomic_init(&c->full, 0u);
    atomic_init(&c->errors, 0u);
    atomic_init(&c->refused, 0u);
    atomic_init(&c->enabled, true);
    atomic_init(&c->external, false);   /* FIX-SCA S-08 */
    if (cfg->kind == WF_CONN_REMOTE) {
        st = wf_osal_mutex_init(&c->tx);   /* FIX-RT R15 */
        if (st != WF_OK) {
            return st;
        }
    }
    c->magic = WF_CONN_MAGIC;
    return WF_OK;
}

/* ---- REMOTE ------------------------------------------------------------- */

/* Frame and send one message. Caller holds tx (FIX-RT R15), which guards frame_scratch, seq
 * and tx_started; mq.lock is not held, so the encoder and try_send run with it free. */
/* commit_tag: the commit time as a block tag (wf_time_internal.h): microseconds, and the
 * nanoseconds when known (WINNF-TIME2: then the header carries them, WF_FRAME_F_STAMP_NS). */
static wf_status remote_xmit(wf_conn_impl *c, const void *msg, uint64_t commit_tag)
{
    const wf_transport_v1 *tp = c->cfg.transport;
    if (!c->tx_started) {
        wf_status st = (tp->start != NULL) ? tp->start(c->cfg.transport_state) : WF_OK;
        if (st != WF_OK) {
            return st;
        }
        c->tx_started = true;
    }
    uint8_t *frame = c->cfg.frame_scratch;
    size_t len = 0u;
    wf_status st = c->cfg.encode(msg, frame + WF_FRAME_HEADER_BYTES, c->cfg.max_wire_bytes, &len);
    if (st != WF_OK || len > c->cfg.max_wire_bytes) {
        return WF_INVALID;
    }
    wf_wr_u32le(frame + 0, c->cfg.type_hash32);
    wf_wr_u32le(frame + 4, c->seq);
    wf_wr_u32le(frame + 8, (uint32_t)len);
    wf_wr_u32le(frame + 12, 0u);
    uint64_t commit_ns;
    if (wf_tag_ns_(commit_tag, &commit_ns)) {
        wf_frame_stamp_write(frame, commit_ns);
    } else {
        wf_wr_u64le(frame + 16, wf_tag_us_(commit_tag));
    }
    st = tp->try_send(c->cfg.transport_state, frame, WF_FRAME_HEADER_BYTES + len);
    if (st == WF_OK) {
        c->seq++;
    }
    return st;
}

static inline bool retry_later(wf_status st) { return st == WF_FULL || st == WF_UNAVAILABLE; }

static inline void tx_acquire(wf_conn_impl *c) { wf_osal_mutex_acquire(&c->tx); }
static inline void tx_release(wf_conn_impl *c) { wf_osal_mutex_release(&c->tx); }

static inline uint32_t pending_locked(wf_conn_impl *c)
{
    wf_osal_lock_acquire(&c->mq.lock);
    uint32_t n = c->mq.count;
    wf_osal_lock_release(&c->mq.lock);
    return n;
}

/* Send as much of the unsent FIFO as the transport takes. Caller holds tx (FIX-RT R15): the
 * head is only peeked under mq.lock, framed and sent without it, and popped afterwards; no
 * other thread changes the FIFO meanwhile, as every change is made under tx. */
static void remote_flush_tx(wf_conn_impl *c)
{
    for (;;) {
        wf_osal_lock_acquire(&c->mq.lock);
        void *block = wf_mq_peek_locked_(&c->mq);
        wf_osal_lock_release(&c->mq.lock);
        if (block == NULL) {
            return;
        }
        wf_status st = remote_xmit(c, block, wf_block_hdr_of(block)->tag);
        if (retry_later(st)) {
            return;
        }
        wf_osal_lock_acquire(&c->mq.lock);
        (void)wf_mq_pop_locked_(&c->mq);   /* still `block`: nothing else pops under tx */
        wf_osal_lock_release(&c->mq.lock);
        wf_pool_release_any_(&c->mq.pool, block);
        if (st == WF_OK) {
            atomic_fetch_add_explicit(&c->delivered, 1u, memory_order_relaxed); /* counted as sent at commit */
        } else {
            atomic_fetch_add_explicit(&c->errors, 1u, memory_order_relaxed);
        }
    }
}

static wf_status remote_commit(wf_conn_impl *c, void *msg)
{
    uint64_t now = wf_tag_from_ns_(wf_osal_now_ns());   /* WINNF-TIME2: a tag with nanoseconds */
    wf_status st = WF_OK;
    bool release = false;
    void *replaced = NULL;
    tx_acquire(c);   /* FIX-RT R15: the FIFO cannot change until tx_release */
    wf_osal_lock_acquire(&c->mq.lock);
    const bool empty = c->mq.count == 0u;
    if (!empty) {
        /* Keep the order: older messages are still waiting for the transport. */
        if (c->cfg.overflow == WF_OVF_KEEP_LATEST) {
            replaced = wf_mq_pop_locked_(&c->mq);
        }
        wf_mq_push_locked_(&c->mq, msg, now);
    }
    wf_osal_lock_release(&c->mq.lock);
    if (empty) {
        st = remote_xmit(c, msg, now);
        if (st == WF_OK) {
            atomic_fetch_add_explicit(&c->sent, 1u, memory_order_relaxed);
            atomic_fetch_add_explicit(&c->delivered, 1u, memory_order_relaxed);
            release = true;
        } else if (!retry_later(st)) {
            atomic_fetch_add_explicit(&c->errors, 1u, memory_order_relaxed);
            release = true;
        } else if (c->cfg.overflow == WF_OVF_DROP_NEW) {
            atomic_fetch_add_explicit(&c->mq.dropped, 1u, memory_order_relaxed);
            st = WF_DROPPED;
            release = true;
        } else {
            wf_osal_lock_acquire(&c->mq.lock);
            wf_mq_push_locked_(&c->mq, msg, now);
            wf_osal_lock_release(&c->mq.lock);
            atomic_fetch_add_explicit(&c->sent, 1u, memory_order_relaxed); /* accepted; leaves later */
            st = WF_OK;
        }
    } else {
        atomic_fetch_add_explicit(&c->sent, 1u, memory_order_relaxed);
        remote_flush_tx(c);
    }
    wf_osal_lock_acquire(&c->mq.lock);
    if (c->mq.count > 0u && !c->flush_registered) {
        struct wf_conn_impl **list = wf_context_current_flush_list_();
        if (list != NULL) {
            c->flush_next = *list;
            *list = c;
            c->flush_registered = true;
        }
    }
    wf_osal_lock_release(&c->mq.lock);
    tx_release(c);
    if (replaced != NULL) {
        wf_pool_release_any_(&c->mq.pool, replaced);
        atomic_fetch_add_explicit(&c->mq.dropped, 1u, memory_order_relaxed);
    }
    if (release) {
        wf_pool_release_any_(&c->mq.pool, msg);
    }
    return st;
}

void wf_conn_ctx_flush_all_(struct wf_conn_impl **list, bool detach)
{
    struct wf_conn_impl **link = list;
    while (*link != NULL) {
        wf_conn_impl *c = *link;
        tx_acquire(c);   /* FIX-RT R15 */
        remote_flush_tx(c);
        wf_osal_lock_acquire(&c->mq.lock);
        bool leave = detach || c->mq.count == 0u;
        if (leave) {
            *link = c->flush_next;
            c->flush_next = NULL;
            c->flush_registered = false;
        } else {
            link = &c->flush_next;
        }
        wf_osal_lock_release(&c->mq.lock);
        tx_release(c);
    }
}

wf_status wf_conn_flush(wf_conn *conn)
{
    if (conn == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    if (c->cfg.kind != WF_CONN_REMOTE) {
        return WF_OK;
    }
    tx_acquire(c);   /* FIX-RT R15 */
    remote_flush_tx(c);
    bool pending = pending_locked(c) > 0u;
    tx_release(c);
    return pending ? WF_FULL : WF_OK;
}

uint32_t wf_conn_pending(const wf_conn *conn)
{
    if (conn == NULL) {
        return 0u;
    }
    wf_conn_impl *c = (wf_conn_impl *)(uintptr_t)conn;
    if (c->magic != WF_CONN_MAGIC) {
        return 0u;
    }
    wf_osal_lock_acquire(&c->mq.lock);
    uint32_t n = c->mq.count;
    wf_osal_lock_release(&c->mq.lock);
    return n;
}

/* ---- connect / disconnect ------------------------------------------------- */

wf_status wf_conn_set_enabled(wf_conn *conn, bool enabled)
{
    if (conn == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    atomic_store_explicit(&impl(conn)->enabled, enabled, memory_order_release);
    return WF_OK;
}

bool wf_conn_enabled(const wf_conn *conn)
{
    if (conn == NULL) {
        return false;
    }
    wf_conn_impl *c = (wf_conn_impl *)(uintptr_t)conn;
    return c->magic == WF_CONN_MAGIC && atomic_load_explicit(&c->enabled, memory_order_acquire);
}

/* ---- FIX-SCA S-08: connections made at run time ------------------------------ */

static inline bool valid_conn(const wf_conn *conn)
{
    return conn != NULL && ((const wf_conn_impl *)(const void *)conn)->magic == WF_CONN_MAGIC;
}

/* The destination `dst` stands for (NULL: the configured one). */
static void destination_of(const wf_conn_impl *c, const wf_port_entry *dst, wf_context **ctx,
                           wf_handler_fn *handler, void **instance)
{
    if (dst == NULL) {
        *ctx = (c->cfg.kind == WF_CONN_LOCAL_QUEUE) ? c->cfg.dst_ctx : NULL;
        *handler = c->cfg.dst_handler;
        *instance = c->cfg.dst_instance;
    } else {
        *ctx = dst->ctx;
        *handler = dst->handler;
        *instance = dst->dst_instance;
    }
}

wf_status wf_conn_retarget(wf_conn *conn, const wf_port_entry *dst)
{
    if (!valid_conn(conn)) {
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    if (c->cfg.kind == WF_CONN_REMOTE) {
        return WF_INVALID;
    }
    if (dst != NULL && (!dst->provides || dst->handler == NULL || dst->msg_bytes != c->cfg.msg_bytes)) {
        return WF_INVALID;
    }
    wf_context *ctx = NULL;
    wf_handler_fn handler = NULL;
    void *instance = NULL;
    destination_of(c, dst, &ctx, &handler, &instance);
    if (c->cfg.kind == WF_CONN_DIRECT) {
        /* commit calls cfg.dst_handler in the sender's thread; only that pairing is allowed. */
        if (handler != c->cfg.dst_handler || instance != c->cfg.dst_instance) {
            return WF_INVALID;
        }
        return atomic_load_explicit(&c->enabled, memory_order_acquire) ? WF_STATE : WF_OK;
    }
    if (ctx == NULL) {
        return WF_INVALID;
    }
    if (atomic_load_explicit(&c->enabled, memory_order_acquire)) {
        return WF_STATE;
    }
    wf_status st = WF_OK;
    wf_osal_lock_acquire(&c->mq.lock);
    if (c->mq.dst_ctx != ctx || c->mq.dst_handler != handler || c->mq.dst_instance != instance) {
        if (c->mq.count != 0u || c->mq.tokens != 0u) {
            st = WF_UNAVAILABLE; /* earlier messages still belong to the previous destination */
        } else {
            /* No token of this queue is in any context queue: the next one goes to `ctx`. A
             * service call that has already popped its message runs the handler it copied
             * under this lock (wf_mq_service_), so it is not affected. */
            c->mq.dst_ctx = ctx;
            c->mq.dst_handler = handler;
            c->mq.dst_instance = instance;
        }
    }
    wf_osal_lock_release(&c->mq.lock);
    return st;
}

bool wf_conn_targets(const wf_conn *conn, const wf_port_entry *dst)
{
    if (!valid_conn(conn)) {
        return false;
    }
    wf_conn_impl *c = (wf_conn_impl *)(uintptr_t)conn;
    if (dst != NULL && !dst->provides) {
        return false;
    }
    wf_context *ctx = NULL;
    wf_handler_fn handler = NULL;
    void *instance = NULL;
    destination_of(c, dst, &ctx, &handler, &instance);
    if (c->cfg.kind == WF_CONN_REMOTE) {
        return dst == NULL;
    }
    if (c->cfg.kind == WF_CONN_DIRECT) {
        return handler == c->cfg.dst_handler && instance == c->cfg.dst_instance;
    }
    wf_osal_lock_acquire(&c->mq.lock);
    bool same = c->mq.dst_ctx == ctx && c->mq.dst_handler == handler && c->mq.dst_instance == instance;
    wf_osal_lock_release(&c->mq.lock);
    return same;
}

bool wf_conn_retargeted(const wf_conn *conn)
{
    return valid_conn(conn) && !wf_conn_targets(conn, NULL);
}

void *wf_conn_dst_instance_(const wf_conn *conn)
{
    if (!valid_conn(conn)) {
        return NULL;
    }
    wf_conn_impl *c = (wf_conn_impl *)(uintptr_t)conn;
    if (c->cfg.kind != WF_CONN_LOCAL_QUEUE) {
        return c->cfg.kind == WF_CONN_DIRECT ? c->cfg.dst_instance : NULL;
    }
    wf_osal_lock_acquire(&c->mq.lock);
    void *instance = c->mq.dst_instance;
    wf_osal_lock_release(&c->mq.lock);
    return instance;
}

void wf_conn_set_external_(wf_conn *conn, bool external)
{
    if (valid_conn(conn)) {
        atomic_store_explicit(&impl(conn)->external, external, memory_order_release);
    }
}

bool wf_conn_external(const wf_conn *conn)
{
    return valid_conn(conn) &&
           atomic_load_explicit(&((wf_conn_impl *)(uintptr_t)conn)->external, memory_order_acquire);
}

/* A sender on another thread sees the switch at its next loan or commit. A message
 * that passed the check is accepted and delivered: it was sent before the disconnect. */
static inline bool refuse(wf_conn_impl *c)
{
    if (atomic_load_explicit(&c->enabled, memory_order_acquire)) {
        return false;
    }
    atomic_fetch_add_explicit(&c->refused, 1u, memory_order_relaxed);
    return true;
}

/* ---- loan / commit / cancel / send --------------------------------------- */

wf_status wf_conn_loan(wf_conn *conn, void **msg)
{
    if (conn == NULL || msg == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    *msg = NULL;
    const bool remote = c->cfg.kind == WF_CONN_REMOTE;
    if (remote) {
        /* Give waiting messages another chance first; this is what frees blocks. FIX-RT R15:
         * tx stays held through the acquire below, whose eviction (drop_oldest, keep_latest)
         * changes the FIFO: so it never takes a message that is being sent. */
        tx_acquire(c);
        if (pending_locked(c) > 0u) {
            remote_flush_tx(c);
        }
    }
    if (refuse(c)) {
        if (remote) {
            tx_release(c);
        }
        return WF_ERR_NOT_CONNECTED; /* nothing was taken from the pool */
    }
    wf_status st = wf_mq_acquire_(&c->mq, msg);
    if (remote) {
        tx_release(c);
    }
    if (st == WF_FULL) {
        atomic_fetch_add_explicit(&c->full, 1u, memory_order_relaxed);
    }
    return st;
}

static wf_status commit_marked(wf_conn_impl *c, void *msg);

wf_status wf_conn_commit(wf_conn *conn, void *msg)
{
    if (conn == NULL || msg == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    if (!wf_pool_mark_committed_(&c->mq.pool, msg)) {
        atomic_fetch_add_explicit(&c->errors, 1u, memory_order_relaxed);
        return WF_INVALID; /* not an outstanding loan of this connection */
    }
    return commit_marked(c, msg);
}

/* R14: commit through a tagged handle; a handle of an earlier loan does not touch the block. */
wf_status wf_conn_commit_loan(wf_conn *conn, wf_loan loan)
{
    if (conn == NULL || loan.msg == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    wf_conn_impl *c = impl(conn);
    bool stale = false;
    if (!wf_pool_mark_committed_tag_(&c->mq.pool, loan.msg, loan.tag, &stale)) {
        if (stale) {
            wf_pool_count_stale_(&c->mq.pool);
        } else {
            atomic_fetch_add_explicit(&c->errors, 1u, memory_order_relaxed);
        }
        return WF_INVALID;
    }
    return commit_marked(c, loan.msg);
}

wf_status wf_conn_loan_tagged(wf_conn *conn, wf_loan *loan)
{
    if (loan == NULL) {
        return WF_INVALID;
    }
    loan->tag = 0u;
    wf_status st = wf_conn_loan(conn, &loan->msg);
    if (st == WF_OK) {
        loan->tag = wf_block_loan_tag_(loan->msg);
    }
    return st;
}

wf_status wf_conn_cancel_loan(wf_conn *conn, wf_loan loan)
{
    if (conn == NULL || loan.msg == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    return wf_pool_release_loan(&impl(conn)->mq.pool, loan);
}

/* The block is COMMITTED and belongs to the connection from here on. */
static wf_status commit_marked(wf_conn_impl *c, void *msg)
{
    if (refuse(c)) {
        wf_pool_release_any_(&c->mq.pool, msg); /* loaned before the disconnect: the block goes home */
        return WF_ERR_NOT_CONNECTED;
    }
    switch (c->cfg.kind) {
    case WF_CONN_DIRECT: {
        atomic_fetch_add_explicit(&c->sent, 1u, memory_order_relaxed);
        const uint64_t now_ns = wf_osal_now_ns();
        const uint64_t outer = wf_context_msg_tag_();   /* WINNF-TIME2: wf_time_msg_stamp in the handler */
        wf_context_set_msg_tag_(wf_tag_from_ns_(now_ns));
        c->cfg.dst_handler(c->cfg.dst_instance, msg, now_ns / 1000u);
        wf_context_set_msg_tag_(outer);
        wf_pool_release_any_(&c->mq.pool, msg);
        atomic_fetch_add_explicit(&c->mq.delivered, 1u, memory_order_relaxed);
        return WF_OK;
    }
    case WF_CONN_LOCAL_QUEUE: {
        wf_status st = wf_mq_enqueue_(&c->mq, msg, wf_tag_from_ns_(wf_osal_now_ns()));   /* WINNF-TIME2 */
        if (st == WF_OK) {
            atomic_fetch_add_explicit(&c->sent, 1u, memory_order_relaxed);
        } else if (st == WF_FULL) {
            atomic_fetch_add_explicit(&c->full, 1u, memory_order_relaxed);
        } else if (st != WF_DROPPED) {
            atomic_fetch_add_explicit(&c->errors, 1u, memory_order_relaxed);
        }
        return st;
    }
    case WF_CONN_REMOTE:
    default:
        return remote_commit(c, msg);
    }
}

wf_status wf_conn_cancel(wf_conn *conn, void *msg)
{
    if (conn == NULL || msg == NULL || impl(conn)->magic != WF_CONN_MAGIC) {
        return WF_INVALID;
    }
    return wf_pool_release(&impl(conn)->mq.pool, msg);
}

wf_status wf_conn_send(wf_conn *conn, const void *msg)
{
    if (msg == NULL) {
        return WF_INVALID;
    }
    void *block = NULL;
    wf_status st = wf_conn_loan(conn, &block);
    if (st != WF_OK) {
        return st;
    }
    memcpy(block, msg, impl(conn)->cfg.msg_bytes);
    return wf_conn_commit(conn, block);
}

void wf_conn_get_stats(const wf_conn *conn, wf_conn_stats *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    if (conn == NULL) {
        return;
    }
    wf_conn_impl *c = (wf_conn_impl *)(uintptr_t)conn; /* atomics are loaded, not modified */
    if (c->magic != WF_CONN_MAGIC) {
        return;
    }
    wf_pool_stats ps;
    wf_pool_get_stats(&c->mq.pool, &ps);
    out->sent = atomic_load_explicit(&c->sent, memory_order_relaxed);
    out->delivered = (c->cfg.kind == WF_CONN_REMOTE)
                         ? atomic_load_explicit(&c->delivered, memory_order_relaxed)
                         : atomic_load_explicit(&c->mq.delivered, memory_order_relaxed);
    out->full = atomic_load_explicit(&c->full, memory_order_relaxed);
    out->dropped = atomic_load_explicit(&c->mq.dropped, memory_order_relaxed);
    out->deadline_miss = atomic_load_explicit(&c->mq.deadline_miss, memory_order_relaxed);
    out->errors = atomic_load_explicit(&c->errors, memory_order_relaxed);
    out->high_water = ps.high_water;
    out->refused = atomic_load_explicit(&c->refused, memory_order_relaxed);
    out->dropped_at_stop = atomic_load_explicit(&c->mq.dropped_at_stop, memory_order_relaxed);
    out->stale_loan_refused = ps.stale_loan_refused;
}
