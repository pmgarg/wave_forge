/* wf_pool: exhaustion, double release, foreign pointer, high-water, multi-thread stress. */
#include <stdatomic.h>

#include "wf_test.h"

#define BLOCK 48u
#define COUNT 8u
static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(BLOCK, COUNT)];
static wf_pool g_pool;

static void test_init_validation(void)
{
    wf_pool p;
    CHECK_ST(wf_pool_init(NULL, g_storage, sizeof(g_storage), BLOCK, COUNT), WF_INVALID);
    CHECK_ST(wf_pool_init(&p, NULL, sizeof(g_storage), BLOCK, COUNT), WF_INVALID);
    CHECK_ST(wf_pool_init(&p, g_storage, sizeof(g_storage), 0u, COUNT), WF_INVALID);
    CHECK_ST(wf_pool_init(&p, g_storage, sizeof(g_storage), BLOCK, 0u), WF_INVALID);
    CHECK_ST(wf_pool_init(&p, g_storage, sizeof(g_storage) - 1u, BLOCK, COUNT), WF_TOO_SMALL);
    CHECK_ST(wf_pool_init(&p, g_storage + 1, sizeof(g_storage) - 1u, BLOCK, 1u), WF_INVALID); /* misaligned */
    void *b = NULL;
    wf_pool zero;
    memset(&zero, 0, sizeof(zero));
    CHECK_ST(wf_pool_acquire(&zero, &b), WF_INVALID); /* never initialised */
}

static void test_exhaustion_and_reuse(void)
{
    CHECK_ST(wf_pool_init(&g_pool, g_storage, sizeof(g_storage), BLOCK, COUNT), WF_OK);
    void *blocks[COUNT];
    for (uint32_t i = 0; i < COUNT; i++) {
        CHECK_ST(wf_pool_acquire(&g_pool, &blocks[i]), WF_OK);
        CHECK(blocks[i] != NULL);
        CHECK(((uintptr_t)blocks[i] % 16u) == 0u);
        memset(blocks[i], (int)(0xA0u + i), BLOCK); /* the whole block is writable */
        for (uint32_t j = 0; j < i; j++) {
            CHECK(blocks[i] != blocks[j]);
        }
    }
    void *extra = (void *)&g_pool;
    CHECK_ST(wf_pool_acquire(&g_pool, &extra), WF_EXHAUSTED);
    CHECK(extra == NULL);
    for (uint32_t i = 0; i < COUNT; i++) {
        const unsigned char *p = blocks[i];
        CHECK(p[0] == (unsigned char)(0xA0u + i) && p[BLOCK - 1u] == (unsigned char)(0xA0u + i));
    }
    wf_pool_stats st;
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.capacity, COUNT);
    CHECK_EQ(st.in_use, COUNT);
    CHECK_EQ(st.high_water, COUNT);
    CHECK_EQ(st.exhausted, 1);
    CHECK_ST(wf_pool_release(&g_pool, blocks[3]), WF_OK);
    CHECK_ST(wf_pool_acquire(&g_pool, &extra), WF_OK);
    CHECK(extra == blocks[3]); /* LIFO reuse */
    for (uint32_t i = 0; i < COUNT; i++) {
        CHECK_ST(wf_pool_release(&g_pool, blocks[i]), WF_OK);
    }
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.in_use, 0);
    CHECK_EQ(st.high_water, COUNT);
    CHECK_EQ(st.acquired, COUNT + 1u);
    CHECK_EQ(st.released, COUNT + 1u);
}

static void test_invalid_release(void)
{
    CHECK_ST(wf_pool_init(&g_pool, g_storage, sizeof(g_storage), BLOCK, COUNT), WF_OK);
    void *a = NULL;
    CHECK_ST(wf_pool_acquire(&g_pool, &a), WF_OK);
    CHECK_ST(wf_pool_release(&g_pool, a), WF_OK);
    CHECK_ST(wf_pool_release(&g_pool, a), WF_INVALID);                       /* double release */
    int local = 0;
    CHECK_ST(wf_pool_release(&g_pool, &local), WF_INVALID);                  /* foreign pointer */
    CHECK_ST(wf_pool_release(&g_pool, NULL), WF_INVALID);
    CHECK_ST(wf_pool_acquire(&g_pool, &a), WF_OK);
    CHECK_ST(wf_pool_release(&g_pool, (unsigned char *)a + 8), WF_INVALID);  /* inside a block */
    CHECK_ST(wf_pool_release(&g_pool, g_storage + sizeof(g_storage)), WF_INVALID); /* one past the end */
    CHECK_ST(wf_pool_release(&g_pool, a), WF_OK);
    wf_pool_stats st;
    wf_pool_get_stats(&g_pool, &st);
    CHECK_EQ(st.invalid_release, 5);
    CHECK_EQ(st.in_use, 0);
    /* the free list survived the abuse: every block can still be taken exactly once */
    void *blocks[COUNT];
    for (uint32_t i = 0; i < COUNT; i++) {
        CHECK_ST(wf_pool_acquire(&g_pool, &blocks[i]), WF_OK);
    }
    CHECK_ST(wf_pool_acquire(&g_pool, &a), WF_EXHAUSTED);
    for (uint32_t i = 0; i < COUNT; i++) {
        CHECK_ST(wf_pool_release(&g_pool, blocks[i]), WF_OK);
    }
}

/* ---- stress: several contexts hammer one small pool ---------------------- */
#define WORKERS 4u
#define ROUNDS 50000u
#define STRESS_COUNT 6u
static WF_ALIGNAS(16) unsigned char g_stress_storage[WF_POOL_STORAGE_BYTES(BLOCK, STRESS_COUNT)];
static wf_pool g_stress_pool;
static wf_context g_workers[WORKERS];
static wf_event g_queues[WORKERS][4];
TEST_STACK(g_stacks, WORKERS);
static _Atomic uint32_t g_done;
static _Atomic uint32_t g_corrupt;
static _Atomic uint64_t g_got, g_empty;

static void stress_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    unsigned char mark = (unsigned char)(arg + 1u);
    void *held[2] = { NULL, NULL };
    for (uint32_t i = 0; i < ROUNDS; i++) {
        uint32_t slot = i & 1u;
        if (held[slot] != NULL) {
            const unsigned char *p = held[slot];
            for (uint32_t k = 0; k < BLOCK; k++) {
                if (p[k] != mark) {
                    atomic_fetch_add(&g_corrupt, 1u); /* someone else was given our block */
                    break;
                }
            }
            if (wf_pool_release(&g_stress_pool, held[slot]) != WF_OK) {
                atomic_fetch_add(&g_corrupt, 1u);
            }
            held[slot] = NULL;
        }
        if (wf_pool_acquire(&g_stress_pool, &held[slot]) == WF_OK) {
            memset(held[slot], mark, BLOCK);
            atomic_fetch_add(&g_got, 1u);
        } else {
            held[slot] = NULL;
            atomic_fetch_add(&g_empty, 1u);
        }
    }
    for (uint32_t slot = 0; slot < 2u; slot++) {
        if (held[slot] != NULL && wf_pool_release(&g_stress_pool, held[slot]) != WF_OK) {
            atomic_fetch_add(&g_corrupt, 1u);
        }
    }
    atomic_fetch_add(&g_done, 1u);
}

static void test_multithread_stress(void)
{
    CHECK_ST(wf_pool_init(&g_stress_pool, g_stress_storage, sizeof(g_stress_storage), BLOCK, STRESS_COUNT), WF_OK);
    static const char *names[WORKERS] = { "pool0", "pool1", "pool2", "pool3" };
    for (uint32_t w = 0; w < WORKERS; w++) {
        wf_context_config cfg = { .name = names[w], .priority = 10, .stack = g_stacks[w],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queues[w],
                                  .queue_capacity = 4 };
        CHECK_ST(wf_context_init(&g_workers[w], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_workers[w]), WF_OK);
    }
    for (uint32_t w = 0; w < WORKERS; w++) {
        wf_event ev = { .fn = stress_handler, .arg = w };
        CHECK_ST(wf_context_post(&g_workers[w], &ev), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_done) == WORKERS, 60000);
    CHECK_EQ(atomic_load(&g_done), WORKERS);
    for (uint32_t w = 0; w < WORKERS; w++) {
        CHECK_ST(wf_context_stop(&g_workers[w], 1000000u), WF_OK);
    }
    CHECK_EQ(atomic_load(&g_corrupt), 0);
    wf_pool_stats st;
    wf_pool_get_stats(&g_stress_pool, &st);
    CHECK_EQ(st.in_use, 0);
    CHECK_EQ(st.acquired, atomic_load(&g_got));
    CHECK_EQ(st.released, st.acquired);
    CHECK_EQ(st.exhausted, atomic_load(&g_empty));
    CHECK_EQ(st.invalid_release, 0);
    CHECK(st.high_water >= 2u && st.high_water <= STRESS_COUNT);
    CHECK(st.acquired > ROUNDS); /* the workers really did overlap on the pool */
    /* all blocks are back and distinct */
    void *blocks[STRESS_COUNT];
    for (uint32_t i = 0; i < STRESS_COUNT; i++) {
        CHECK_ST(wf_pool_acquire(&g_stress_pool, &blocks[i]), WF_OK);
        for (uint32_t j = 0; j < i; j++) {
            CHECK(blocks[i] != blocks[j]);
        }
    }
    void *none = NULL;
    CHECK_ST(wf_pool_acquire(&g_stress_pool, &none), WF_EXHAUSTED);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_init_validation);
    RUN(test_exhaustion_and_reuse);
    RUN(test_invalid_release);
    RUN(test_multithread_stress);
    CHECK(!wf_heap_guard_active()); /* this binary is not linked with the wrappers */
    CHECK_EQ(wf_heap_alloc_count(), 0);
    wf_runtime_shutdown();
    return wf_test_finish("test_pool");
}
