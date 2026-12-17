/* WaveForge runtime, private declarations shared by the OS-neutral core. */
#ifndef WF_INTERNAL_H
#define WF_INTERNAL_H

#include <stdatomic.h>
#include <string.h>

#include "wf/wf.h"
#include "wf/wf_osal.h"

#define WF_STATIC_ASSERT_FITS(impl, opaque_type)                                       \
    _Static_assert(sizeof(impl) <= sizeof(opaque_type), #impl " exceeds " #opaque_type); \
    _Static_assert(_Alignof(impl) <= _Alignof(opaque_type), #impl " alignment exceeds " #opaque_type)

#define WF_NIL UINT32_MAX

/* ---- pool block header -------------------------------------------------- */
/* Sits WF_POOL_BLOCK_OVERHEAD bytes in front of every block. `next` links the
 * pool free list while the block is free and the owner's pending FIFO while it
 * is queued; `tag` carries the reference time of a queued message. */
typedef struct {
    _Atomic uint32_t next;
    _Atomic uint32_t state;
    uint64_t tag;
} wf_block_hdr;
_Static_assert(sizeof(wf_block_hdr) == WF_POOL_BLOCK_OVERHEAD, "block header size");

/* R14: `state` is one word, (loan tag << 8) | state code. The loan tag (24 bits) goes up by
 * one every time the block is handed out (acquire, or reuse of an evicted block), so a
 * wf_loan handle from an earlier loan of the same block no longer matches and its commit,
 * cancel or release is refused (stale_loan_refused) instead of acting on the new holder. */
#define WF_BLOCK_FREE 0x46u        /* 'F': in the pool */
#define WF_BLOCK_USED 0x55u        /* 'U': acquired; held by the caller */
#define WF_BLOCK_COMMITTED 0x43u   /* 'C': handed to a connection or ingress */
#define WF_BLOCK_CODE(word) ((word) & 0xFFu)
#define WF_BLOCK_TAG(word) ((word) >> 8)
#define WF_BLOCK_WORD(tag, code) ((((tag) & 0xFFFFFFu) << 8) | (code))

static inline wf_block_hdr *wf_block_hdr_of(void *block)
{
    return (wf_block_hdr *)(void *)((unsigned char *)block - WF_POOL_BLOCK_OVERHEAD);
}

bool wf_pool_contains_(const wf_pool *pool, const void *block);
uint32_t wf_pool_index_(const wf_pool *pool, const void *block);
void *wf_pool_block_(const wf_pool *pool, uint32_t index);
/* USED -> COMMITTED; false when the block is not a valid outstanding block. */
bool wf_pool_mark_committed_(wf_pool *pool, void *block);
/* R14: as above, but only for the loan `tag`; *stale is set when the block is out on a later loan. */
bool wf_pool_mark_committed_tag_(wf_pool *pool, void *block, uint32_t tag, bool *stale);
/* R14: hands an evicted (COMMITTED) block out again as a new loan: USED with the next tag. */
void wf_pool_reloan_(void *block);
void wf_pool_count_stale_(wf_pool *pool);
/* R14: loan tag of a block the caller holds. */
static inline uint32_t wf_block_loan_tag_(void *block)
{
    return WF_BLOCK_TAG(atomic_load_explicit(&wf_block_hdr_of(block)->state, memory_order_acquire));
}
/* Releases a COMMITTED (or USED) block. */
void wf_pool_release_any_(wf_pool *pool, void *block);

/* ---- message queue towards a context ---------------------------------- */
/* Shared by LOCAL_QUEUE connections, REMOTE connections (as the unsent FIFO)
 * and ingresses. It owns the block pool and a FIFO of committed blocks. When
 * dst_ctx is set, every queued block is matched by one "service" token in the
 * destination context's event queue; the token handler pops one block and
 * calls the destination handler. */
typedef struct {
    wf_pool pool;
    wf_osal_lock lock;
    uint32_t head, tail, count;   /* FIFO of block indices (guarded by lock) */
    uint32_t tokens;              /* service tokens in dst_ctx's queue or running; under the lock
                                     tokens >= count, so no queued message is without a token */
    wf_overflow overflow;
    uint64_t deadline_us;
    wf_context *dst_ctx;
    wf_handler_fn dst_handler;
    void *dst_instance;
    _Atomic uint64_t delivered, dropped, deadline_miss;
    _Atomic uint64_t dropped_at_stop;  /* part of `dropped`: abandoned when dst_ctx stopped */
} wf_mq;

wf_status wf_mq_init_(wf_mq *mq, void *storage, size_t storage_bytes, uint32_t msg_bytes, uint32_t depth,
                      wf_overflow overflow, uint64_t deadline_us, wf_context *dst_ctx,
                      wf_handler_fn dst_handler, void *dst_instance);
/* Block for a new message under the overflow policy: WF_OK, WF_FULL (return_full, or nothing
 * evictable) or WF_DROPPED (drop_new). */
wf_status wf_mq_acquire_(wf_mq *mq, void **block);
/* Queue a COMMITTED block for the destination context. Always consumes the block.
 * WF_OK, WF_FULL / WF_DROPPED (the context refused the token), WF_UNAVAILABLE. When it does
 * not return WF_OK, the block that was discarded is this one and no other message is affected. */
wf_status wf_mq_enqueue_(wf_mq *mq, void *block, uint64_t ref_time_us);
/* The event function of a service token (instance = the wf_mq). */
void wf_mq_service_(void *instance, void *msg, uint64_t arg);
/* Called by the destination context for every service token it discards when it stops:
 * the message the token stood for goes back to the pool and is counted in `dropped` and
 * `dropped_at_stop`. Afterwards the queue is empty and usable again. */
void wf_mq_abandon_token_(wf_mq *mq);
/* FIFO primitives for callers that already hold mq->lock. */
void wf_mq_push_locked_(wf_mq *mq, void *block, uint64_t ref_time_us);
void *wf_mq_peek_locked_(wf_mq *mq);
void *wf_mq_pop_locked_(wf_mq *mq);

/* ---- FIX-SCA S-08: connections made at run time (wf_conn.c, used by wf_app.c) ---- */
/* The connection carries a connection made at run time (wf_app_connect_ports). */
void wf_conn_set_external_(wf_conn *conn, bool external);
/* The instance its handler is called with now (NULL for REMOTE). */
void *wf_conn_dst_instance_(const wf_conn *conn);

/* ---- context internals -------------------------------------------------- */
struct wf_conn_impl;
/* wf_context_post without the wake-up: *wake tells whether the caller must call
 * wf_context_wake_ once it has released its own locks. Takes only the context's short
 * lock, so it may be called with another short lock held. */
wf_status wf_context_post_nowake_(wf_context *ctx, const wf_event *event, bool *wake);
void wf_context_wake_(wf_context *ctx);
/* SCA-LAST: what wf_context_set_exec would return, without changing anything. */
wf_status wf_context_exec_check_(const wf_context *ctx, uint32_t stack_bytes, uint32_t priority);
/* The flush list of the context the caller runs in, or NULL when the caller is
 * not a context thread. Only that thread may touch the list. */
struct wf_conn_impl **wf_context_current_flush_list_(void);
/* Called by the owning context thread: retry unsent REMOTE messages of every
 * listed connection; connections with nothing left (or all, when detach is
 * set) leave the list. */
void wf_conn_ctx_flush_all_(struct wf_conn_impl **list, bool detach);

/* ---- heap guard --------------------------------------------------------- */
void wf_heap_note_call_(void);   /* called by the allocator wrappers */

/* ---- misc --------------------------------------------------------------- */
void wf_app_runtime_init_(void);
/* FIX-RT R15: for the last wf_log line, how long formatting took and how long the console
 * lock was held (the write only), in ns (test_log_lock). */
void wf_log_timing_(uint64_t *format_ns, uint64_t *held_ns);

/* ---- WINNF-TIME: absolute time -> this domain's clock in us, rounded up (wf_time.c) ---- */
wf_status wf_time_to_monotonic_us_(const wf_time *t, uint64_t *us);

#endif /* WF_INTERNAL_H */
