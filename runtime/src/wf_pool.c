/* Fixed-block pool: lock-free LIFO free list (Treiber stack) with a version
 * counter against ABA. O(1) acquire and release, safe from any thread, no
 * blocking and therefore no priority inversion.
 *
 * The head of the free list is one 64-bit word: the low `index_bits` bits hold the
 * index of the first free block (all ones = empty), the rest is the version, which
 * every push and pop increments. The index field is only as wide as the pool needs,
 * so a pool of 64 blocks has a 57-bit version and a pool of a million blocks a
 * 43-bit one: the version does not come round within the life of a system. (With
 * the fixed 32/32 split used before, it wrapped after 2^32 operations on one pool.) */
#include "wf_internal.h"

#define WF_POOL_MAGIC 0x57465031u /* "WFP1" */

typedef struct {
    uint32_t magic;
    uint32_t block_bytes;
    uint32_t stride;
    uint32_t count;
    unsigned char *base;          /* first block header */
    uint32_t index_bits;          /* width of the index field of free_head */
    uint64_t index_mask;          /* (1 << index_bits) - 1; as an index it means "empty" */
    _Atomic uint64_t free_head;   /* version (high bits) | block index (low index_bits) */
    _Atomic uint32_t in_use;
    _Atomic uint32_t high_water;
    _Atomic uint64_t acquired, released, exhausted, invalid_release;
    _Atomic uint64_t stale_loan_refused; /* R14: wf_loan handles of an earlier loan, refused */
} wf_pool_impl;

WF_STATIC_ASSERT_FITS(wf_pool_impl, wf_pool);

static inline wf_pool_impl *impl(wf_pool *pool) { return (wf_pool_impl *)(void *)pool; }
static inline const wf_pool_impl *cimpl(const wf_pool *pool) { return (const wf_pool_impl *)(const void *)pool; }

static inline wf_block_hdr *hdr_at(const wf_pool_impl *p, uint32_t index)
{
    return (wf_block_hdr *)(void *)(p->base + (size_t)index * p->stride);
}

wf_status wf_pool_init(wf_pool *pool, void *storage, size_t storage_bytes, uint32_t block_bytes, uint32_t count)
{
    if (pool == NULL || storage == NULL || block_bytes == 0u || count == 0u || count == WF_NIL) {
        return WF_INVALID;
    }
    if (((uintptr_t)storage % _Alignof(wf_block_hdr)) != 0u) {
        return WF_INVALID;
    }
    if (block_bytes > UINT32_MAX - 2u * WF_POOL_BLOCK_OVERHEAD) {
        return WF_INVALID;
    }
    size_t stride = WF_ALIGN_UP((size_t)block_bytes + WF_POOL_BLOCK_OVERHEAD, 16u);
    if (storage_bytes / stride < count) {
        return WF_TOO_SMALL;
    }
    wf_pool_impl *p = impl(pool);
    memset(p, 0, sizeof(*p));
    p->block_bytes = block_bytes;
    p->stride = (uint32_t)stride;
    p->count = count;
    p->base = (unsigned char *)storage;
    p->index_bits = 1u;
    while ((((uint64_t)1u << p->index_bits) - 1u) < (uint64_t)count) {
        p->index_bits++; /* the all-ones value must not be a block index */
    }
    p->index_mask = ((uint64_t)1u << p->index_bits) - 1u;
    for (uint32_t i = 0; i < count; i++) {
        wf_block_hdr *h = hdr_at(p, i);
        atomic_init(&h->next, (i + 1u < count) ? i + 1u : WF_NIL);
        atomic_init(&h->state, WF_BLOCK_FREE);
        h->tag = 0u;
    }
    atomic_init(&p->free_head, 0u); /* version 0, index 0 */
    atomic_init(&p->in_use, 0u);
    atomic_init(&p->high_water, 0u);
    atomic_init(&p->acquired, 0u);
    atomic_init(&p->released, 0u);
    atomic_init(&p->exhausted, 0u);
    atomic_init(&p->invalid_release, 0u);
    atomic_init(&p->stale_loan_refused, 0u);
    p->magic = WF_POOL_MAGIC;
    return WF_OK;
}

bool wf_pool_contains_(const wf_pool *pool, const void *block)
{
    const wf_pool_impl *p = cimpl(pool);
    if (p->magic != WF_POOL_MAGIC || block == NULL) {
        return false;
    }
    uintptr_t first = (uintptr_t)p->base + WF_POOL_BLOCK_OVERHEAD;
    uintptr_t addr = (uintptr_t)block;
    if (addr < first) {
        return false;
    }
    uintptr_t off = addr - first;
    if ((off % p->stride) != 0u) {
        return false;
    }
    return (off / p->stride) < p->count;
}

uint32_t wf_pool_index_(const wf_pool *pool, const void *block)
{
    const wf_pool_impl *p = cimpl(pool);
    uintptr_t first = (uintptr_t)p->base + WF_POOL_BLOCK_OVERHEAD;
    return (uint32_t)(((uintptr_t)block - first) / p->stride);
}

void *wf_pool_block_(const wf_pool *pool, uint32_t index)
{
    const wf_pool_impl *p = cimpl(pool);
    return p->base + (size_t)index * p->stride + WF_POOL_BLOCK_OVERHEAD;
}

wf_status wf_pool_acquire(wf_pool *pool, void **block)
{
    if (pool == NULL || block == NULL) {
        return WF_INVALID;
    }
    wf_pool_impl *p = impl(pool);
    if (p->magic != WF_POOL_MAGIC) {
        return WF_INVALID;
    }
    uint64_t old = atomic_load_explicit(&p->free_head, memory_order_acquire);
    uint32_t index;
    for (;;) {
        if ((old & p->index_mask) == p->index_mask) {
            atomic_fetch_add_explicit(&p->exhausted, 1u, memory_order_relaxed);
            *block = NULL;
            return WF_EXHAUSTED;
        }
        index = (uint32_t)(old & p->index_mask);
        /* A stale `next` is harmless: the version check makes the exchange fail. */
        uint32_t next = atomic_load_explicit(&hdr_at(p, index)->next, memory_order_relaxed);
        uint64_t desired = (((old >> p->index_bits) + 1u) << p->index_bits) |
                           ((next == WF_NIL) ? p->index_mask : (uint64_t)next);
        if (atomic_compare_exchange_weak_explicit(&p->free_head, &old, desired, memory_order_acq_rel,
                                                  memory_order_acquire)) {
            break;
        }
    }
    wf_block_hdr *h = hdr_at(p, index);
    /* R14: a new loan, a new tag (only this caller can touch the block now). */
    uint32_t word = atomic_load_explicit(&h->state, memory_order_relaxed);
    atomic_store_explicit(&h->state, WF_BLOCK_WORD(WF_BLOCK_TAG(word) + 1u, WF_BLOCK_USED), memory_order_release);
    uint32_t used = atomic_fetch_add_explicit(&p->in_use, 1u, memory_order_relaxed) + 1u;
    uint32_t hw = atomic_load_explicit(&p->high_water, memory_order_relaxed);
    while (used > hw &&
           !atomic_compare_exchange_weak_explicit(&p->high_water, &hw, used, memory_order_relaxed,
                                                  memory_order_relaxed)) {
    }
    atomic_fetch_add_explicit(&p->acquired, 1u, memory_order_relaxed);
    *block = (unsigned char *)h + WF_POOL_BLOCK_OVERHEAD;
    return WF_OK;
}

static void push_free(wf_pool_impl *p, uint32_t index)
{
    wf_block_hdr *h = hdr_at(p, index);
    /* Count down first so in_use never overshoots the capacity. */
    atomic_fetch_sub_explicit(&p->in_use, 1u, memory_order_relaxed);
    uint64_t old = atomic_load_explicit(&p->free_head, memory_order_acquire);
    for (;;) {
        uint64_t first = old & p->index_mask;
        atomic_store_explicit(&h->next, (first == p->index_mask) ? WF_NIL : (uint32_t)first, memory_order_relaxed);
        uint64_t desired = (((old >> p->index_bits) + 1u) << p->index_bits) | index;
        if (atomic_compare_exchange_weak_explicit(&p->free_head, &old, desired, memory_order_acq_rel,
                                                  memory_order_acquire)) {
            break;
        }
    }
    atomic_fetch_add_explicit(&p->released, 1u, memory_order_relaxed);
}

/* State change from code `from` to code `to`, keeping the loan tag. With check_tag, only when
 * the block carries `tag`; *stale tells a block that is out on another loan (same state code,
 * other tag) from one that is not on loan at all. */
static bool transition(_Atomic uint32_t *state, uint32_t from, uint32_t to, bool check_tag, uint32_t tag,
                       bool *stale)
{
    uint32_t word = atomic_load_explicit(state, memory_order_acquire);
    for (;;) {
        if (WF_BLOCK_CODE(word) != from) {
            if (stale != NULL) {
                /* not on loan in that state: a handle of an earlier loan when the tag differs */
                *stale = check_tag && WF_BLOCK_TAG(word) != (tag & 0xFFFFFFu);
            }
            return false;
        }
        if (check_tag && WF_BLOCK_TAG(word) != (tag & 0xFFFFFFu)) {
            if (stale != NULL) {
                *stale = true;
            }
            return false;
        }
        if (atomic_compare_exchange_weak_explicit(state, &word, WF_BLOCK_WORD(WF_BLOCK_TAG(word), to),
                                                  memory_order_acq_rel, memory_order_acquire)) {
            return true;
        }
    }
}

wf_status wf_pool_release(wf_pool *pool, void *block)
{
    if (pool == NULL) {
        return WF_INVALID;
    }
    wf_pool_impl *p = impl(pool);
    if (p->magic != WF_POOL_MAGIC) {
        return WF_INVALID;
    }
    if (!wf_pool_contains_(pool, block)) {
        atomic_fetch_add_explicit(&p->invalid_release, 1u, memory_order_relaxed);
        return WF_INVALID;
    }
    uint32_t index = wf_pool_index_(pool, block);
    if (!transition(&hdr_at(p, index)->state, WF_BLOCK_USED, WF_BLOCK_FREE, false, 0u, NULL)) {
        atomic_fetch_add_explicit(&p->invalid_release, 1u, memory_order_relaxed);
        return WF_INVALID;
    }
    push_free(p, index);
    return WF_OK;
}

/* R14: the same as wf_pool_release, for one loan only. A handle of an earlier loan of the
 * block (the block was committed or released and handed out again since) is refused and
 * counted in stale_loan_refused; the current holder keeps its block. */
wf_status wf_pool_release_loan(wf_pool *pool, wf_loan loan)
{
    if (pool == NULL) {
        return WF_INVALID;
    }
    wf_pool_impl *p = impl(pool);
    if (p->magic != WF_POOL_MAGIC) {
        return WF_INVALID;
    }
    if (!wf_pool_contains_(pool, loan.msg)) {
        atomic_fetch_add_explicit(&p->invalid_release, 1u, memory_order_relaxed);
        return WF_INVALID;
    }
    uint32_t index = wf_pool_index_(pool, loan.msg);
    bool stale = false;
    if (!transition(&hdr_at(p, index)->state, WF_BLOCK_USED, WF_BLOCK_FREE, true, loan.tag, &stale)) {
        if (stale) {
            atomic_fetch_add_explicit(&p->stale_loan_refused, 1u, memory_order_relaxed);
        } else {
            atomic_fetch_add_explicit(&p->invalid_release, 1u, memory_order_relaxed);
        }
        return WF_INVALID;
    }
    push_free(p, index);
    return WF_OK;
}

wf_status wf_pool_acquire_loan(wf_pool *pool, wf_loan *loan)
{
    if (loan == NULL) {
        return WF_INVALID;
    }
    loan->msg = NULL;
    loan->tag = 0u;
    wf_status st = wf_pool_acquire(pool, &loan->msg);
    if (st == WF_OK) {
        loan->tag = wf_block_loan_tag_(loan->msg);
    }
    return st;
}

void wf_pool_count_stale_(wf_pool *pool)
{
    atomic_fetch_add_explicit(&impl(pool)->stale_loan_refused, 1u, memory_order_relaxed);
}

bool wf_pool_mark_committed_(wf_pool *pool, void *block)
{
    if (!wf_pool_contains_(pool, block)) {
        return false;
    }
    return transition(&wf_block_hdr_of(block)->state, WF_BLOCK_USED, WF_BLOCK_COMMITTED, false, 0u, NULL);
}

bool wf_pool_mark_committed_tag_(wf_pool *pool, void *block, uint32_t tag, bool *stale)
{
    if (!wf_pool_contains_(pool, block)) {
        return false;
    }
    return transition(&wf_block_hdr_of(block)->state, WF_BLOCK_USED, WF_BLOCK_COMMITTED, true, tag, stale);
}

void wf_pool_reloan_(void *block)
{
    wf_block_hdr *h = wf_block_hdr_of(block);
    uint32_t word = atomic_load_explicit(&h->state, memory_order_relaxed);
    atomic_store_explicit(&h->state, WF_BLOCK_WORD(WF_BLOCK_TAG(word) + 1u, WF_BLOCK_USED), memory_order_release);
}

void wf_pool_release_any_(wf_pool *pool, void *block)
{
    wf_pool_impl *p = impl(pool);
    uint32_t index = wf_pool_index_(pool, block);
    wf_block_hdr *h = hdr_at(p, index);
    uint32_t word = atomic_load_explicit(&h->state, memory_order_relaxed);
    atomic_store_explicit(&h->state, WF_BLOCK_WORD(WF_BLOCK_TAG(word), WF_BLOCK_FREE), memory_order_release);
    push_free(p, index);
}

void wf_pool_get_stats(const wf_pool *pool, wf_pool_stats *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    if (pool == NULL) {
        return;
    }
    wf_pool_impl *p = (wf_pool_impl *)(uintptr_t)cimpl(pool); /* atomics are loaded, not modified */
    if (p->magic != WF_POOL_MAGIC) {
        return;
    }
    out->capacity = p->count;
    out->in_use = atomic_load_explicit(&p->in_use, memory_order_relaxed);
    out->high_water = atomic_load_explicit(&p->high_water, memory_order_relaxed);
    out->acquired = atomic_load_explicit(&p->acquired, memory_order_relaxed);
    out->released = atomic_load_explicit(&p->released, memory_order_relaxed);
    out->exhausted = atomic_load_explicit(&p->exhausted, memory_order_relaxed);
    out->invalid_release = atomic_load_explicit(&p->invalid_release, memory_order_relaxed);
    out->stale_loan_refused = atomic_load_explicit(&p->stale_loan_refused, memory_order_relaxed);
}
