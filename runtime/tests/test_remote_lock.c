/* FIX-RT R15 (review 02): the REMOTE send path does not hold the connection's short lock
 * across the user encoder and the transport's try_send.
 *
 * - wf_osal_mutex: exclusion and sleeping waiters (threads, FreeRTOS tasks); on bare metal
 *   an ownership flag whose misuse (re-entry) is counted, not waited for.
 * - With an encoder that takes 30 ms, another context reads wf_conn_pending (which takes the
 *   short lock) while the encode runs, and each read is short. On the FreeRTOS simulator the
 *   short lock is a critical section: the reader could not run at all during the encode if
 *   the lock were held. On bare metal the longest critical section is measured directly
 *   (wf_bm_stats.max_lock_held_us) and stays far below the encode time.
 * - Order per connection under concurrent committers, with the transport refusing frames
 *   now and then (so the FIFO, the flushes and the direct sends interleave): every sender's
 *   messages arrive complete and in its order, wire sequence numbers are consecutive, the
 *   transport never sees two senders at once.
 * - Policies while a send is in progress: drop_oldest never evicts the message being sent
 *   (the loan waits for the sender), return_full still reports WF_FULL with nothing lost.
 * The single-thread semantics of every policy are pinned by test_conn (all platforms).
 *
 * Built for POSIX (also under ASan and TSan), the FreeRTOS simulator (WF_TEST_FREERTOS) and
 * the bare-metal executive (WF_TEST_BAREMETAL; cooperative, so the concurrent parts run one
 * after the other there). */
#include <stdatomic.h>

#include "fake_transport.h"
#include "wf/wf_osal.h"
#include "wf_test.h"
#ifdef WF_TEST_BAREMETAL
#include "wf_bm_port.h"
#endif

#ifdef WF_TEST_BAREMETAL
#define CONCURRENT 0   /* one core, run-to-completion tasks */
#else
#define CONCURRENT 1
#endif

#define DEPTH 4u
#define SLOW_US 30000u
#define SENDERS 4u
#define PER_SENDER 3000u

TEST_STACK(g_stacks, 6);
static wf_context g_ctx[6];
static wf_event g_queue[6][8];

static void start_ctx(uint32_t i, const char *name, uint8_t priority)
{
    wf_context_config cfg = { .name = name, .priority = priority, .stack = g_stacks[i],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue[i], .queue_capacity = 8 };
    CHECK_ST(wf_context_init(&g_ctx[i], &cfg), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx[i]), WF_OK);
}

static void stop_ctx(uint32_t i) { CHECK_ST(wf_context_stop(&g_ctx[i], 2000000u), WF_OK); }

static void post(uint32_t i, wf_handler_fn fn, uint64_t arg)
{
    wf_event ev = { .fn = fn, .arg = arg };
    CHECK_ST(wf_context_post(&g_ctx[i], &ev), WF_OK);
}

/* ---- the sleeping mutex ------------------------------------------------------------ */

static wf_osal_mutex g_mutex;

#if CONCURRENT
static _Atomic uint32_t g_inside, g_overlap, g_holder_done, g_waiter_done;
static _Atomic uint64_t g_holder_released_us, g_waiter_got_us;

static void hold_mutex(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    wf_osal_mutex_acquire(&g_mutex);
    if (atomic_fetch_add(&g_inside, 1u) != 0u) {
        atomic_fetch_add(&g_overlap, 1u);
    }
    const uint64_t until = wf_now_us() + arg;
    while (wf_now_us() < until) {
        /* busy: the holder does not wait while it holds the mutex */
    }
    atomic_fetch_sub(&g_inside, 1u);
    atomic_store(&g_holder_released_us, wf_now_us());
    wf_osal_mutex_release(&g_mutex);
    atomic_store(&g_holder_done, 1u);
}

static void take_mutex(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    wf_osal_mutex_acquire(&g_mutex);
    if (atomic_fetch_add(&g_inside, 1u) != 0u) {
        atomic_fetch_add(&g_overlap, 1u);
    }
    atomic_store(&g_waiter_got_us, wf_now_us());
    atomic_fetch_sub(&g_inside, 1u);
    wf_osal_mutex_release(&g_mutex);
    atomic_store(&g_waiter_done, 1u);
}
#endif

static void test_mutex(void)
{
    CHECK_ST(wf_osal_mutex_init(&g_mutex), WF_OK);
    wf_osal_mutex_acquire(&g_mutex);   /* from wf_main: free, taken at once */
    wf_osal_mutex_release(&g_mutex);
#if CONCURRENT
    /* a holder (low priority) and a waiter (high priority): the waiter gets the mutex only
     * after the holder released it, and sleeps meanwhile */
    start_ctx(0, "holder", 10);
    start_ctx(1, "waiter", 30);
    post(0, hold_mutex, 40000u);
    WAIT_FOR(atomic_load(&g_inside) == 1u, 5000);
    post(1, take_mutex, 0u);
    WAIT_FOR(atomic_load(&g_waiter_done) == 1u && atomic_load(&g_holder_done) == 1u, 10000);
    CHECK_EQ(atomic_load(&g_waiter_done), 1);
    CHECK(atomic_load(&g_waiter_got_us) >= atomic_load(&g_holder_released_us));
    CHECK_EQ(atomic_load(&g_overlap), 0);
    stop_ctx(1);
    stop_ctx(0);
#else
    /* one core, cooperative tasks: a second acquire can only be a re-entry (from an
     * interrupt handler, say). It is counted and not waited for. */
    wf_bm_stats before, after;
    wf_bm_get_stats(&before);
    wf_osal_mutex_acquire(&g_mutex);
    wf_osal_mutex_acquire(&g_mutex);
    wf_osal_mutex_release(&g_mutex);
    wf_osal_mutex_release(&g_mutex);
    wf_bm_get_stats(&after);
    CHECK_EQ(after.mutex_reentries - before.mutex_reentries, 1);
    wf_osal_mutex_acquire(&g_mutex);   /* released twice: free again, no re-entry */
    wf_osal_mutex_release(&g_mutex);
    wf_bm_get_stats(&after);
    CHECK_EQ(after.mutex_reentries - before.mutex_reentries, 1);
#endif
    wf_osal_mutex_destroy(&g_mutex);
}

/* ---- a REMOTE connection with a slow encoder ------------------------------------------ */

static fake_transport g_fake;
static wf_conn g_conn;
static WF_ALIGNAS(16) unsigned char g_storage[WF_POOL_STORAGE_BYTES(sizeof(test_msg), 16)];
static uint8_t g_scratch[WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE];
static _Atomic uint32_t g_slow_us;          /* the next encode takes this long, then 0 */
static _Atomic uint32_t g_in_encode;
static _Atomic uint64_t g_encode_started_us, g_encode_ended_us;

static wf_status slow_encode(const void *msg, uint8_t *buf, size_t cap, size_t *len)
{
    const uint32_t slow = atomic_exchange(&g_slow_us, 0u);
    if (slow != 0u) {
        const uint64_t t0 = wf_now_us();
        atomic_store(&g_encode_started_us, t0);
        atomic_store(&g_in_encode, 1u);
        while (wf_now_us() - t0 < slow) {
            /* a long encoder: spins, as a codec does */
        }
        atomic_store(&g_encode_ended_us, wf_now_us());
        atomic_store(&g_in_encode, 0u);
    }
    return test_msg_encode(msg, buf, cap, len);
}

static void remote_conn(wf_overflow policy, uint32_t depth, uint32_t capacity, const wf_transport_v1 *tp)
{
    CHECK_ST(fake_init(&g_fake, NULL), WF_OK);
    atomic_store(&g_fake.capacity, capacity);
    atomic_store(&g_slow_us, 0u);
    wf_conn_config cfg = { .name = "r15", .kind = WF_CONN_REMOTE, .overflow = policy, .msg_bytes = sizeof(test_msg),
                           .queue_depth = depth, .pool_storage = g_storage,
                           .pool_storage_bytes = WF_POOL_STORAGE_BYTES(sizeof(test_msg), depth), .transport = tp,
                           .transport_state = &g_fake, .encode = slow_encode, .max_wire_bytes = TEST_MSG_WIRE,
                           .type_hash32 = TEST_MSG_HASH, .frame_scratch = g_scratch };
    CHECK_ST(wf_conn_init(&g_conn, &cfg), WF_OK);
}

static void send_one(uint32_t seq, wf_status expect)
{
    test_msg m;
    test_msg_fill(&m, seq);
    CHECK_ST(wf_conn_send(&g_conn, &m), expect);
}

static void expect_frames(uint32_t first_wire, uint32_t first_msg, uint32_t count)
{
    for (uint32_t i = 0; i < count; i++) {
        uint8_t frame[FAKE_FRAME_BYTES];
        size_t len = 0;
        const bool got = fake_take(&g_fake, frame, &len);
        CHECK(got);
        if (!got) {
            return;
        }
        test_msg m;
        CHECK_EQ(wf_rd_u32le(frame + 4), first_wire + i);
        CHECK_ST(test_msg_decode(frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &m), WF_OK);
        CHECK(test_msg_ok(&m));
        CHECK_EQ(m.seq, first_msg + i);
    }
}

static _Atomic uint32_t g_job_done;
static _Atomic uint32_t g_job_status;

#if CONCURRENT
static void commit_slow(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    atomic_store(&g_slow_us, SLOW_US);
    test_msg m;
    test_msg_fill(&m, (uint32_t)arg);
    atomic_store(&g_job_status, (uint32_t)wf_conn_send(&g_conn, &m));
    atomic_store(&g_job_done, 1u);
}
#endif

static void flush_slow(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    atomic_store(&g_slow_us, SLOW_US);
    atomic_store(&g_job_status, (uint32_t)wf_conn_flush(&g_conn));
    atomic_store(&g_job_done, 1u);
}

#if CONCURRENT
/* The prober: reads wf_conn_pending (short lock) every 200 us while an encode runs. */
static _Atomic uint32_t g_probes, g_probe_stop;
static _Atomic uint64_t g_probe_max_us;

static void probe(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    while (atomic_load(&g_probe_stop) == 0u) {
        if (atomic_load(&g_in_encode) != 0u) {
            const uint64_t t0 = wf_now_us();
            (void)wf_conn_pending(&g_conn);
            const uint64_t took = wf_now_us() - t0;
            if (atomic_load(&g_in_encode) != 0u) {   /* the whole read fell inside the encode */
                atomic_fetch_add(&g_probes, 1u);
            }
            if (took > atomic_load(&g_probe_max_us)) {
                atomic_store(&g_probe_max_us, took);
            }
        }
        wf_sleep_us(200u);
    }
}
#endif

static void test_short_lock_is_free_during_a_slow_encode(void)
{
    remote_conn(WF_OVF_RETURN_FULL, DEPTH, 16u, &fake_transport_vtable);
#if CONCURRENT
    start_ctx(0, "sender", 10);
    start_ctx(1, "prober", 40);   /* higher priority: preempts the encoder on an RTOS */
    post(1, probe, 0u);
    atomic_store(&g_job_done, 0u);
    post(0, commit_slow, 7u);
    WAIT_FOR(atomic_load(&g_job_done) == 1u, 10000);
    atomic_store(&g_probe_stop, 1u);
    stop_ctx(1);
    stop_ctx(0);
    CHECK_EQ(atomic_load(&g_job_status), WF_OK);
    CHECK(atomic_load(&g_encode_ended_us) - atomic_load(&g_encode_started_us) >= SLOW_US);
    /* the short lock was taken and given back while the encoder ran (with the lock held
     * across the encode: never; usually dozens of times, at least once on a loaded host) */
    CHECK(atomic_load(&g_probes) >= 1u);
    CHECK(atomic_load(&g_probe_max_us) < 5000u);
    wf_log("r15: %u reads of the short lock during a %u us encode, the longest took %lu us",
           (unsigned)atomic_load(&g_probes), (unsigned)SLOW_US, (unsigned long)atomic_load(&g_probe_max_us));
#else
    send_one(7u, WF_OK);   /* warm-up: the first send starts the transport */
    expect_frames(0u, 7u, 1u);
    atomic_store(&g_slow_us, SLOW_US);
    send_one(8u, WF_OK);
    wf_bm_stats st;
    wf_bm_get_stats(&st);
    CHECK(atomic_load(&g_encode_ended_us) - atomic_load(&g_encode_started_us) >= SLOW_US);
    /* interrupts would have been masked for the whole encode before; now only briefly */
    CHECK(st.max_lock_held_us < 2000u);
    wf_log("r15: longest critical section %lu us around a %u us encode", (unsigned long)st.max_lock_held_us,
           (unsigned)SLOW_US);
#endif
}

/* ---- order under concurrent committers -------------------------------------------------- */

static _Atomic uint32_t g_tx_calls, g_frames_ok, g_frames_bad, g_disorder;
static _Atomic uint32_t g_next_per_sender[SENDERS];
static _Atomic uint32_t g_last_wire;
static _Atomic bool g_have_wire;
static _Atomic uint32_t g_senders_done, g_send_errors;

/* Takes every frame but every 7th call, which it refuses (WF_FULL); checks each frame. */
static wf_status flaky_try_send(void *state, const uint8_t *frame, size_t len)
{
    fake_transport *f = state;
    if (atomic_fetch_add(&f->in_send, 1u) != 0u) {
        atomic_fetch_add(&f->overlap, 1u);
    }
    wf_status st = WF_OK;
    if (atomic_fetch_add(&g_tx_calls, 1u) % 7u == 6u) {
        st = WF_FULL;
    } else {
        test_msg m;
        const uint32_t wire = wf_rd_u32le(frame + 4);
        bool ok = len == WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE &&
                  test_msg_decode(frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &m) == WF_OK && test_msg_ok(&m);
        if (atomic_load(&g_have_wire) && wire != atomic_load(&g_last_wire) + 1u) {
            ok = false;
        }
        atomic_store(&g_last_wire, wire);
        atomic_store(&g_have_wire, true);
        if (ok) {
            const uint32_t sender = m.seq / 1000000u, n = m.seq % 1000000u;
            if (sender >= SENDERS || atomic_load(&g_next_per_sender[sender]) != n) {
                atomic_fetch_add(&g_disorder, 1u);
            } else {
                atomic_store(&g_next_per_sender[sender], n + 1u);
            }
        }
        atomic_fetch_add(ok ? &g_frames_ok : &g_frames_bad, 1u);
    }
    atomic_fetch_sub(&f->in_send, 1u);
    return st;
}

static const wf_transport_v1 flaky_vtable = {
    .abi_version = WF_RUNTIME_ABI, .name = "flaky", .state_bytes = sizeof(fake_transport),
    .init = fake_init, .start = fake_start, .try_send = flaky_try_send, .try_recv = fake_try_recv,
    .stop = fake_stop, .release = fake_release, .stats = fake_stats,
};

static void sender(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    for (uint32_t n = 0; n < PER_SENDER; n++) {
        test_msg m;
        test_msg_fill(&m, (uint32_t)(arg * 1000000u + n));
        wf_status st;
        while ((st = wf_conn_send(&g_conn, &m)) == WF_FULL) {
            wf_sleep_us(50u);   /* return_full: the same message again, later */
        }
        if (st != WF_OK) {
            atomic_fetch_add(&g_send_errors, 1u);
        }
    }
    atomic_fetch_add(&g_senders_done, 1u);
}

static void test_order_under_concurrent_committers(void)
{
    remote_conn(WF_OVF_RETURN_FULL, 8u, 16u, &flaky_vtable);
    static const char *names[SENDERS] = { "s0", "s1", "s2", "s3" };
    static const uint8_t prio[SENDERS] = { 10, 20, 10, 30 };
    for (uint32_t s = 0; s < SENDERS; s++) {
        start_ctx(s, names[s], prio[s]);
        post(s, sender, s);
    }
    WAIT_FOR(atomic_load(&g_senders_done) == SENDERS, 120000);
    WAIT_FOR(atomic_load(&g_frames_ok) == SENDERS * PER_SENDER, 10000);   /* the contexts flush the rest */
    for (uint32_t s = 0; s < SENDERS; s++) {
        stop_ctx(s);
    }
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    CHECK_EQ(atomic_load(&g_senders_done), SENDERS);
    CHECK_EQ(atomic_load(&g_send_errors), 0);
    CHECK_EQ(atomic_load(&g_frames_ok), SENDERS * PER_SENDER);
    CHECK_EQ(atomic_load(&g_frames_bad), 0);       /* complete frames, consecutive wire seq */
    CHECK_EQ(atomic_load(&g_disorder), 0);         /* each sender's messages in its order */
    CHECK_EQ(atomic_load(&g_fake.overlap), 0);     /* one sender in try_send at a time */
    for (uint32_t s = 0; s < SENDERS; s++) {
        CHECK_EQ(atomic_load(&g_next_per_sender[s]), PER_SENDER);
    }
    CHECK(atomic_load(&g_tx_calls) > SENDERS * PER_SENDER);   /* refusals happened */
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, SENDERS * PER_SENDER);
    CHECK_EQ(st.delivered, SENDERS * PER_SENDER);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.errors, 0);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
}

/* ---- policies while a send is in progress ------------------------------------------------ */

static _Atomic uint32_t g_loan_done, g_loan_status;
static _Atomic uint64_t g_loan_returned_us;
static void *g_loaned;

static void loan_one(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    void *block = NULL;
    const wf_status st = wf_conn_loan(&g_conn, &block);
    atomic_store(&g_loan_returned_us, wf_now_us());
    g_loaned = block;
    atomic_store(&g_loan_status, (uint32_t)st);
    atomic_store(&g_loan_done, 1u);
}

/* Context 0 flushes with a slow first encode; context 1 loans meanwhile. */
static void flush_and_loan(void)
{
    atomic_store(&g_job_done, 0u);
    atomic_store(&g_loan_done, 0u);
#if CONCURRENT
    start_ctx(0, "flusher", 10);
    start_ctx(1, "loaner", 30);
    post(0, flush_slow, 0u);
    WAIT_FOR(atomic_load(&g_in_encode) == 1u, 5000);
    post(1, loan_one, 0u);
    WAIT_FOR(atomic_load(&g_job_done) == 1u && atomic_load(&g_loan_done) == 1u, 10000);
    stop_ctx(1);
    stop_ctx(0);
#else
    flush_slow(NULL, NULL, 0u);
    loan_one(NULL, NULL, 0u);
#endif
}

static void test_drop_oldest_never_evicts_the_message_being_sent(void)
{
    remote_conn(WF_OVF_DROP_OLDEST, DEPTH, 0u, &fake_transport_vtable);
    for (uint32_t i = 1; i <= DEPTH; i++) {
        send_one(i, WF_OK);   /* the transport takes nothing: all wait, the pool is full */
    }
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    atomic_store(&g_fake.capacity, 16u);
    flush_and_loan();
    CHECK_EQ(atomic_load(&g_job_status), WF_OK);   /* the flush sent all four */
    CHECK_EQ(atomic_load(&g_loan_status), WF_OK);
    /* the loan waited for the sender: by then the blocks were free, nothing was evicted */
    CHECK(atomic_load(&g_loan_returned_us) >= atomic_load(&g_encode_ended_us));
    expect_frames(0u, 1u, DEPTH);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(st.delivered, DEPTH);
    CHECK_ST(wf_conn_cancel(&g_conn, g_loaned), WF_OK);
}

static void test_return_full_while_a_send_is_in_progress(void)
{
    remote_conn(WF_OVF_RETURN_FULL, DEPTH, 0u, &fake_transport_vtable);
    for (uint32_t i = 1; i <= DEPTH; i++) {
        send_one(i, WF_OK);
    }
    flush_and_loan();
    CHECK_EQ(atomic_load(&g_job_status), WF_FULL);   /* the transport still takes nothing */
    CHECK_EQ(atomic_load(&g_loan_status), WF_FULL);  /* so the loan is refused, as before */
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.full, 1);
    CHECK_EQ(st.dropped, 0);
    CHECK_EQ(wf_conn_pending(&g_conn), DEPTH);
    atomic_store(&g_fake.capacity, 16u);
    CHECK_ST(wf_conn_flush(&g_conn), WF_OK);
    expect_frames(0u, 1u, DEPTH);   /* nothing lost, in order */
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.sent, DEPTH);
    CHECK_EQ(st.delivered, DEPTH);
}

static void test_drop_new_still_drops_at_commit(void)
{
    /* drop_new: a frame the transport refuses at commit is dropped there, as before */
    remote_conn(WF_OVF_DROP_NEW, DEPTH, 1u, &fake_transport_vtable);
    send_one(1u, WF_OK);
    send_one(2u, WF_DROPPED);
    expect_frames(0u, 1u, 1u);
    wf_conn_stats st;
    wf_conn_get_stats(&g_conn, &st);
    CHECK_EQ(st.dropped, 1);
    CHECK_EQ(st.sent, 1);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_mutex);
    RUN(test_short_lock_is_free_during_a_slow_encode);
    RUN(test_order_under_concurrent_committers);
    RUN(test_drop_oldest_never_evicts_the_message_being_sent);
    RUN(test_return_full_while_a_send_is_in_progress);
    RUN(test_drop_new_still_drops_at_commit);
    wf_runtime_shutdown();
    return wf_test_finish("test_remote_lock");
}
