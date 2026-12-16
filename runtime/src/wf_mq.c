/* Bounded message queue towards an execution context.
 *
 * The queue owns a block pool and a FIFO of committed blocks threaded through
 * the block headers. Instead of putting the messages themselves in the
 * destination context's event queue, it posts one "service" token per queued
 * message; the token handler pops the oldest message and calls the destination
 * handler. That lets DROP_OLDEST and KEEP_LATEST discard an undelivered
 * message without reaching into the context queue. */
#include "wf_internal.h"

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
            atomic_store_explicit(&wf_block_hdr_of(victim)->state, WF_BLOCK_USED, memory_order_release);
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
static void mq_service(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    wf_mq *mq = (wf_mq *)instance;
    wf_osal_lock_acquire(&mq->lock);
    if (mq->tokens > 0u) {
        mq->tokens--;
    }
    void *block = wf_mq_pop_locked_(mq);
    wf_osal_lock_release(&mq->lock);
    if (block == NULL) {
        return; /* its message was discarded by the overflow policy */
    }
    uint64_t ref = wf_block_hdr_of(block)->tag;
    if (mq->deadline_us != 0u) {
        uint64_t now = wf_osal_now_us();
        if (now > ref && now - ref > mq->deadline_us) {
            atomic_fetch_add_explicit(&mq->deadline_miss, 1u, memory_order_relaxed);
        }
    }
    mq->dst_handler(mq->dst_instance, block, ref);
    wf_pool_release_any_(&mq->pool, block);
    atomic_fetch_add_explicit(&mq->delivered, 1u, memory_order_relaxed);
}

/* Unlinks `block` if it is still queued. Caller holds the lock. O(depth); only used
 * on the rare path where the destination context refused a token. */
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
    bool need_token;
    wf_osal_lock_acquire(&mq->lock);
    if (mq->overflow == WF_OVF_KEEP_LATEST && mq->count > 0u) {
        replaced = wf_mq_pop_locked_(mq); /* at most one undelivered message */
    }
    wf_mq_push_locked_(mq, block, ref_time_us);
    need_token = mq->tokens < mq->count;
    if (need_token) {
        mq->tokens++; /* reserved here, posted below: the post may wake the destination,
                         and nothing that can switch tasks is called under the lock */
    }
    wf_osal_lock_release(&mq->lock);
    if (replaced != NULL) {
        wf_pool_release_any_(&mq->pool, replaced);
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
    }
    if (!need_token) {
        return WF_OK;
    }
    wf_event token = { .fn = mq_service, .instance = mq, .msg = NULL, .msg_pool = NULL, .arg = 0u };
    wf_status st = wf_context_post(mq->dst_ctx, &token);
    if (st == WF_OK) {
        return WF_OK;
    }
    /* The context queue is full or the context is stopping. Give the token back and
     * take the message out again, unless an earlier token has delivered it meanwhile. */
    wf_osal_lock_acquire(&mq->lock);
    mq->tokens--;
    bool removed = remove_locked(mq, block);
    wf_osal_lock_release(&mq->lock);
    if (!removed) {
        return WF_OK;
    }
    wf_pool_release_any_(&mq->pool, block);
    if (st == WF_FULL && mq->overflow != WF_OVF_RETURN_FULL) {
        atomic_fetch_add_explicit(&mq->dropped, 1u, memory_order_relaxed);
        st = WF_DROPPED;
    }
    return st;
}
