/* Bounded message queue towards an execution context.
 *
 * The queue owns a block pool and a FIFO of committed blocks threaded through
 * the block headers. Instead of putting the messages themselves in the
 * destination context's event queue, it posts one "service" token per queued
 * message; the token handler pops the oldest message and calls the destination
 * handler. That lets DROP_OLDEST and KEEP_LATEST discard an undelivered
 * message without reaching into the context queue.
 *
 * Invariant, under the queue's lock: tokens >= count. A message is pushed and its
 * token posted in one locked step (wf_mq_enqueue_), so a queued message always has
 * a token in the destination context's queue. A token whose message was evicted
 * finds nothing and returns. */
#include "wf_internal.h"
#include "wf_time_internal.h"   /* WINNF-TIME2: the tag may carry nanoseconds above bit 54 */

wf_status wf_mq_init_(wf_mq *mq, void *storage, size_t storage_bytes, uint32_t msg_bytes, uint32_t depth,
                      wf_overflow overflow, uint64_t deadline_us, wf_context *dst_ctx,
                      wf_handler_fn dst_handler, void *dst_instance)
{
    memset(mq, 0, sizeof(*mq));
    wf_status st = wf_pool_init(&mq->pool, storage, storage_bytes, msg_bytes, depth);
    if (st != WF_OK) {
        return st;
    }
    st = wf_osal_lock_init(&mq->lock);
    if (st != WF_OK) {
        return st;
    }
    mq->head = WF_NIL;
    mq->tail = WF_NIL;
    mq->overflow = overflow;
    mq->deadline_us = deadline_us;
    mq->dst_ctx = dst_ctx;
    mq->dst_handler = dst_handler;
    mq->dst_instance = dst_instance;
    atomic_init(&mq->delivered, 0u);
    atomic_init(&mq->dropped, 0u);
    atomic_init(&mq->deadline_miss, 0u);
    atomic_init(&mq->dropped_at_stop, 0u);
    return WF_OK;
}

void wf_mq_push_locked_(wf_mq *mq, void *block, uint64_t ref_time_us)
{
    wf_block_hdr *h = wf_block_hdr_of(block);
    uint32_t index = wf_pool_index_(&mq->pool, block);
    h->tag = ref_time_us;
    atomic_store_explicit(&h->next, WF_NIL, memory_order_relaxed);
    if (mq->tail == WF_NIL) {
        mq->head = index;
    } else {
        wf_block_hdr *t = wf_block_hdr_of(wf_pool_block_(&mq->pool, mq->tail));
        atomic_store_explicit(&t->next, index, memory_order_relaxed);
    }
    mq->tail = index;
    mq->count++;
}

void *wf_mq_peek_locked_(wf_mq *mq)
{
    return (mq->head == WF_NIL) ? NULL : wf_pool_block_(&mq->pool, mq->head);
}

void *wf_mq_pop_locked_(wf_mq *mq)
{
    if (mq->head == WF_NIL) {
        return NULL;
    }
    void *block = wf_pool_block_(&mq->pool, mq->head);
    mq->head = atomic_load_explicit(&wf_block_hdr_of(block)->next, memory_order_relaxed);
    if (mq->head == WF_NIL) {
        mq->tail = WF_NIL;
    }
    mq->count--;
    return block;
}

wf_status wf_mq_acquire_(wf_mq *mq, void **block)
{
    if (wf_pool_acquire(&mq->pool, block) == WF_OK) {
        return WF_OK;
    }
    switch (mq->overflow) {
    case WF_OVF_DROP_NEW:
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
        return WF_DROPPED;
    case WF_OVF_DROP_OLDEST:
    case WF_OVF_KEEP_LATEST: {
        /* Make room by discarding the oldest message nobody has handled yet. */
        wf_osal_lock_acquire(&mq->lock);
        void *victim = wf_mq_pop_locked_(mq);
        wf_osal_lock_release(&mq->lock);
        if (victim != NULL) {
            atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
            wf_pool_reloan_(victim); /* R14: a new loan of the evicted block, with a new tag */
            *block = victim;
            return WF_OK;
        }
        /* Nothing is waiting: every block is on loan or in a handler right now. */
        return (wf_pool_acquire(&mq->pool, block) == WF_OK) ? WF_OK : WF_FULL;
    }
    case WF_OVF_RETURN_FULL:
    default:
        return WF_FULL;
    }
}

/* Runs in the destination context, once per token. */
void wf_mq_service_(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    wf_mq *mq = (wf_mq *)instance;
    wf_osal_lock_acquire(&mq->lock);
    if (mq->tokens > 0u) {
        mq->tokens--;
    }
    void *block = wf_mq_pop_locked_(mq);
    /* FIX-SCA S-08: the destination is read with the message, under the lock, so that
     * wf_conn_retarget can change it once nothing is queued. */
    wf_handler_fn handler = mq->dst_handler;
    void *dst_instance = mq->dst_instance;
    wf_osal_lock_release(&mq->lock);
    if (block == NULL) {
        return; /* its message was discarded by the overflow policy */
    }
    const uint64_t tag = wf_block_hdr_of(block)->tag;
    uint64_t ref = wf_tag_us_(tag);   /* WINNF-TIME2: microseconds, as before */
    if (mq->deadline_us != 0u) {
        uint64_t now = wf_osal_now_us();
        if (now > ref && now - ref > mq->deadline_us) {
            atomic_fetch_add_explicit(&mq->deadline_miss, 1u, memory_order_relaxed);
        }
    }
    const uint64_t outer = wf_context_msg_tag_();   /* WINNF-TIME2: wf_time_msg_stamp in the handler */
    wf_context_set_msg_tag_(tag);
    handler(dst_instance, block, ref);
    wf_context_set_msg_tag_(outer);
    wf_pool_release_any_(&mq->pool, block);
    atomic_fetch_add_explicit(&mq->delivered, 1u, memory_order_relaxed);
}

/* The destination context stopped with this token still in its queue: the message the
 * token stood for will not be handled. It is given up here, in the open: back to the pool
 * and counted, so that the connection is exact and usable when the context starts again. */
void wf_mq_abandon_token_(wf_mq *mq)
{
    wf_osal_lock_acquire(&mq->lock);
    if (mq->tokens > 0u) {
        mq->tokens--;
    }
    void *block = wf_mq_pop_locked_(mq);
    wf_osal_lock_release(&mq->lock);
    if (block != NULL) {
        wf_pool_release_any_(&mq->pool, block);
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
        atomic_fetch_add_explicit(&mq->dropped_at_stop, 1u, memory_order_relaxed);
    }
}

/* Unlinks `block` if it is queued. Caller holds the lock. O(depth); only used on the
 * rare path where the destination context refused a token. */
static bool remove_locked(wf_mq *mq, void *block)
{
    uint32_t target = wf_pool_index_(&mq->pool, block);
    uint32_t prev = WF_NIL;
    for (uint32_t i = mq->head; i != WF_NIL;) {
        wf_block_hdr *h = wf_block_hdr_of(wf_pool_block_(&mq->pool, i));
        uint32_t next = atomic_load_explicit(&h->next, memory_order_relaxed);
        if (i == target) {
            if (prev == WF_NIL) {
                mq->head = next;
            } else {
                wf_block_hdr *ph = wf_block_hdr_of(wf_pool_block_(&mq->pool, prev));
                atomic_store_explicit(&ph->next, next, memory_order_relaxed);
            }
            if (mq->tail == target) {
                mq->tail = prev;
            }
            mq->count--;
            return true;
        }
        prev = i;
        i = next;
    }
    return false;
}

wf_status wf_mq_enqueue_(wf_mq *mq, void *block, uint64_t ref_time_us)
{
    void *replaced = NULL;
    wf_status st = WF_OK;
    bool wake = false;
    wf_context *dst_ctx = NULL;   /* FIX-SCA S-08: read under the lock (wf_conn_retarget) */
    wf_osal_lock_acquire(&mq->lock);
    dst_ctx = mq->dst_ctx;
    if (mq->overflow == WF_OVF_KEEP_LATEST && mq->count > 0u) {
        replaced = wf_mq_pop_locked_(mq); /* at most one undelivered message */
    }
    wf_mq_push_locked_(mq, block, ref_time_us);
    if (mq->tokens < mq->count) {
        /* The token is posted while the queue is still locked, so the message and its
         * token appear together or not at all. If the context refuses the token (its
         * queue is full, or it is stopping), the message taken out again is this one: no
         * other sender can have relied on a token that was never posted. Posting takes
         * only the context's own short lock; the wake-up, which may switch tasks, is
         * made after both locks are released. */
        wf_event token = { .fn = wf_mq_service_, .instance = mq, .msg = NULL, .msg_pool = NULL, .arg = 0u };
        st = wf_context_post_nowake_(dst_ctx, &token, &wake);
        if (st == WF_OK) {
            mq->tokens++;
        } else {
            (void)remove_locked(mq, block);
        }
    }
    wf_osal_lock_release(&mq->lock);
    if (wake) {
        wf_context_wake_(dst_ctx);
    }
    if (replaced != NULL) {
        wf_pool_release_any_(&mq->pool, replaced);
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
    }
    if (st == WF_OK) {
        return WF_OK;
    }
    wf_pool_release_any_(&mq->pool, block);
    if (st == WF_FULL && mq->overflow != WF_OVF_RETURN_FULL) {
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
        st = WF_DROPPED;
    }
    return st;
}
