/* Regression tests for the transport findings of docs/review/02-runtime-and-generated-c.md
 * (Linux only; the programs they are derived from are in docs/review/assets/02).
 *
 *   R1   shm_ring first attach: no spurious WF_VERSION, no accepted message discarded
 *        (t_first_attach_loss.c, t_shm.c epoch-race)
 *   R3   a second sender (or receiver) on a ring is refused (t_shm.c two-producers)
 *   R4   a second owner is refused while the first lives; release() removes only the
 *        object it created (t_shm.c two-owners)
 *   R9   head, tail, slot header and peer epoch from the shared header are checked
 *        (t_shm.c corrupt)
 *   R8   unix_socket: an empty record does not close the connection (t_uds.c)
 *   R18  different endpoints never share an object name
 *
 * WF_REVIEW02_LONG=1 in the environment runs the first-attach tests with the reviewer's
 * iteration counts (200000 and 20000). */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf_test.h"

#define MAX_FRAME 128u
static const wf_transport_v1 *const T = &wf_transport_shm_ring;

/* Layout of the shared header that these tests damage on purpose (layout ABI 2 of
 * runtime/transports/wf_shm_ring.c). */
#define HDR_PEER_EPOCH 48u
#define HDR_HEAD 64u
#define HDR_TAIL 128u
#define HDR_DATA 192u
#define SLOT_HEADER 8u

static bool long_run(void)
{
    const char *v = getenv("WF_REVIEW02_LONG");
    return v != NULL && v[0] != '\0' && v[0] != '0';
}

static uint32_t scaled(uint32_t normal, uint32_t longer)
{
    uint32_t n = long_run() ? longer : normal;
#if defined(__SANITIZE_THREAD__) || defined(__SANITIZE_ADDRESS__)
    if (!long_run()) {
        n /= 4u;
    }
#endif
    return n;
}

static const char *run_id(void)
{
    const char *run = getenv("WF_RUN_ID");
    return (run != NULL && run[0] != '\0') ? run : "0";
}

static wf_transport_config config(const char *endpoint, bool sender, bool owner, uint32_t depth)
{
    wf_transport_config c = { .endpoint = endpoint, .max_frame_bytes = MAX_FRAME, .queue_depth = depth,
                              .sender = sender, .owner = owner };
    return c;
}

static size_t make_frame(uint8_t *frame, uint32_t n)
{
    size_t len = WF_FRAME_HEADER_BYTES + (n % (MAX_FRAME - WF_FRAME_HEADER_BYTES + 1u));
    wf_wr_u32le(frame, n);
    for (size_t i = 4; i < len; i++) {
        frame[i] = (uint8_t)(n * 31u + i);
    }
    return len;
}

static bool frame_ok(const uint8_t *frame, size_t len, uint32_t n)
{
    uint8_t expect[MAX_FRAME];
    size_t elen = make_frame(expect, n);
    return len == elen && memcmp(frame, expect, len) == 0;
}

static bool shm_exists(const char *object)
{
    char name[512];
    (void)snprintf(name, sizeof(name), "/%s", object);
    int fd = shm_open(name, O_RDONLY, 0);
    if (fd >= 0) {
        (void)close(fd);
    }
    return fd >= 0;
}

/* ---- R1: a REMOTE connection commits while its peer attaches for the first time ---- */
typedef struct {
    uint32_t seq;
    uint32_t fill;
} fa_msg;
#define FA_DEPTH 16u
#define FA_MSGS 64u

static wf_status fa_encode(const void *m, uint8_t *b, size_t cap, size_t *len)
{
    if (cap < sizeof(fa_msg)) {
        return WF_TOO_SMALL;
    }
    memcpy(b, m, sizeof(fa_msg));
    *len = sizeof(fa_msg);
    return WF_OK;
}

static wf_transport_state g_fa_tx, g_fa_rx;
static wf_conn g_fa_conn;
static WF_ALIGNAS(16) uint8_t g_fa_pool[WF_POOL_STORAGE_BYTES(sizeof(fa_msg), FA_DEPTH)];
static uint8_t g_fa_scratch[WF_FRAME_HEADER_BYTES + sizeof(fa_msg)];
static _Atomic int g_fa_phase; /* 0 idle, 1 send, 2 exit */
static _Atomic uint32_t g_fa_committed, g_fa_commit_err, g_fa_sender_done;

static void *fa_sender(void *arg)
{
    (void)arg;
    for (;;) {
        int ph = atomic_load(&g_fa_phase);
        if (ph == 2) {
            return NULL;
        }
        if (ph != 1 || atomic_load(&g_fa_sender_done) != 0u) {
            (void)sched_yield();
            continue;
        }
        for (uint32_t s = 0; s < FA_MSGS;) {
            void *b = NULL;
            if (wf_conn_loan(&g_fa_conn, &b) != WF_OK) {
                continue; /* WF_FULL: the loan itself retries the unsent FIFO */
            }
            ((fa_msg *)b)->seq = s;
            ((fa_msg *)b)->fill = 0xABCD0000u | s;
            if (wf_conn_commit(&g_fa_conn, b) == WF_OK) {
                atomic_fetch_add(&g_fa_committed, 1u);
            } else {
                atomic_fetch_add(&g_fa_commit_err, 1u);
            }
            s++;
        }
        while (wf_conn_flush(&g_fa_conn) != WF_OK) {
        }
        atomic_store(&g_fa_sender_done, 1u);
    }
}

static bool fa_take(uint32_t *got, uint32_t *next, uint32_t *gaps)
{
    uint8_t f[64];
    size_t n = 0;
    if (T->try_recv(&g_fa_rx, f, sizeof(f), &n) != WF_OK) {
        return false;
    }
    fa_msg m;
    memcpy(&m, f + WF_FRAME_HEADER_BYTES, sizeof(m));
    if (m.seq != *next) {
        *gaps += 1u;
    }
    *next = m.seq + 1u;
    *got += 1u;
    return true;
}

static void test_r1_first_attach_loses_nothing(void)
{
    uint32_t iterations = scaled(2000u, 200000u);
    pthread_t th;
    atomic_store(&g_fa_phase, 0);
    CHECK_EQ(pthread_create(&th, NULL, fa_sender, NULL), 0);
    wf_transport_config ct = { .endpoint = "r1.attach", .max_frame_bytes = sizeof(g_fa_scratch),
                               .queue_depth = FA_DEPTH, .sender = true, .owner = true };
    wf_transport_config cr = ct;
    cr.sender = false;
    cr.owner = false;
    uint32_t lossy = 0, setup_errors = 0;
    uint64_t lost_total = 0, err_total = 0, commit_errors = 0;
    for (uint32_t i = 0; i < iterations; i++) {
        if (T->init(&g_fa_tx, &ct) != WF_OK || T->init(&g_fa_rx, &cr) != WF_OK) {
            setup_errors++;
            break;
        }
        wf_conn_config k = { .name = "c", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                             .msg_bytes = sizeof(fa_msg), .queue_depth = FA_DEPTH, .pool_storage = g_fa_pool,
                             .pool_storage_bytes = sizeof(g_fa_pool), .transport = T,
                             .transport_state = &g_fa_tx, .encode = fa_encode,
                             .max_wire_bytes = sizeof(fa_msg), .type_hash32 = 0x1234u,
                             .frame_scratch = g_fa_scratch };
        if (wf_conn_init(&g_fa_conn, &k) != WF_OK) {
            setup_errors++;
            break;
        }
        atomic_store(&g_fa_committed, 0u);
        atomic_store(&g_fa_commit_err, 0u);
        atomic_store(&g_fa_sender_done, 0u);
        atomic_store(&g_fa_phase, 1);
        for (volatile uint32_t spin = 0; spin < 3000u + (i % 500u); spin++) {
        } /* the sender fills its FIFO and starts retrying */
        uint32_t got = 0, next = 0, gaps = 0;
        uint64_t until = wf_now_us() + 5000000u;
        while (wf_now_us() < until) { /* the first call attaches the peer */
            if (!fa_take(&got, &next, &gaps) && atomic_load(&g_fa_sender_done) != 0u) {
                if (!fa_take(&got, &next, &gaps)) {
                    break;
                }
            }
        }
        atomic_store(&g_fa_phase, 0);
        while (atomic_load(&g_fa_sender_done) == 0u) {
            (void)sched_yield();
        }
        wf_conn_stats s;
        wf_conn_get_stats(&g_fa_conn, &s);
        uint32_t ok = atomic_load(&g_fa_committed);
        commit_errors += atomic_load(&g_fa_commit_err);
        if (got != ok || s.errors != 0u || gaps != 0u) {
            lossy++;
            lost_total += (uint64_t)ok - got;
            err_total += s.errors;
        }
        (void)T->release(&g_fa_rx);
        (void)T->release(&g_fa_tx);
    }
    atomic_store(&g_fa_phase, 2);
    (void)pthread_join(th, NULL);
    wf_log("R1 first attach: %u iterations x %u messages: %u lossy iteration(s), %llu message(s) lost, "
           "%llu connection error(s)",
           iterations, FA_MSGS, lossy, (unsigned long long)lost_total, (unsigned long long)err_total);
    CHECK_EQ(setup_errors, 0);
    CHECK_EQ(lossy, 0);
    CHECK_EQ(lost_total, 0);
    CHECK_EQ(err_total, 0);
    CHECK_EQ(commit_errors, 0);
}

/* R1 at transport level: the owner polls start() (as a generated process does while it
 * waits for its links) during the first attach of a matching peer. */
static wf_transport_state g_er_owner, g_er_peer;
static _Atomic int g_er_run;  /* written by the test: 0 pause, 1 poll, 2 exit */
static _Atomic int g_er_idle; /* written by the owner thread: 1 while it is outside start() */
static _Atomic uint64_t g_er_bad, g_er_polls;

static void *er_owner_thread(void *arg)
{
    (void)arg;
    for (;;) {
        int run = atomic_load(&g_er_run);
        if (run == 2) {
            break;
        }
        if (run == 1) {
            atomic_store(&g_er_idle, 0);
            wf_status s = T->start(&g_er_owner);
            atomic_fetch_add(&g_er_polls, 1u);
            if (s != WF_OK && s != WF_UNAVAILABLE) {
                atomic_fetch_add(&g_er_bad, 1u); /* WF_VERSION before the fix */
            }
        } else {
            atomic_store(&g_er_idle, 1);
            (void)sched_yield();
        }
    }
    return NULL;
}

static void test_r1_owner_never_sees_version_on_first_attach(void)
{
    uint32_t iterations = scaled(4000u, 20000u);
    pthread_t th;
    atomic_store(&g_er_run, 0);
    atomic_store(&g_er_idle, 0);
    CHECK_EQ(pthread_create(&th, NULL, er_owner_thread, NULL), 0);
    wf_transport_config co = config("r1.epoch", true, true, 16), cp = config("r1.epoch", false, false, 16);
    uint32_t setup_errors = 0, not_attached = 0;
    for (uint32_t i = 0; i < iterations; i++) {
        while (atomic_load(&g_er_idle) == 0) { /* the owner thread is outside start() */
            (void)sched_yield();
        }
        if (T->init(&g_er_owner, &co) != WF_OK || T->init(&g_er_peer, &cp) != WF_OK) {
            setup_errors++;
            break;
        }
        uint64_t polls = atomic_load(&g_er_polls);
        atomic_store(&g_er_run, 1);
        while (atomic_load(&g_er_polls) == polls) { /* it is polling the unattached ring */
            (void)sched_yield();
        }
        for (volatile uint32_t spin = 0; spin < (i % 300u); spin++) {
        }
        if (T->start(&g_er_peer) != WF_OK) { /* writes its epoch, generation and state */
            not_attached++;
        }
        for (volatile uint32_t spin = 0; spin < 2000u; spin++) {
        }
        atomic_store(&g_er_run, 0);
        atomic_store(&g_er_idle, 0);
        while (atomic_load(&g_er_idle) == 0) {
            (void)sched_yield();
        }
        (void)T->release(&g_er_peer);
        (void)T->release(&g_er_owner);
    }
    atomic_store(&g_er_run, 2);
    (void)pthread_join(th, NULL);
    wf_log("R1 epoch race: %u first attaches, %llu owner polls, %llu with a status other than ok/unavailable",
           iterations, (unsigned long long)atomic_load(&g_er_polls), (unsigned long long)atomic_load(&g_er_bad));
    CHECK_EQ(setup_errors, 0);
    CHECK_EQ(not_attached, 0);
    CHECK_EQ(atomic_load(&g_er_bad), 0);
    CHECK(atomic_load(&g_er_polls) >= iterations);
}

/* ---- R3: one sender per ring ------------------------------------------------------ */
#define R3_FRAMES 30000u

/* Sends R3_FRAMES numbered frames, then stays attached until told to leave. */
static int r3_first_sender(int go_fd)
{
    wf_transport_state tx;
    wf_transport_config tc = config("r3.ring", true, false, 32);
    uint8_t frame[MAX_FRAME];
    if (T->init(&tx, &tc) != WF_OK) {
        return 10;
    }
    if (wf_transport_wait_ready(T, &tx, 20u * 1000000u) != WF_OK) {
        return 11;
    }
    uint64_t deadline = wf_now_us() + 120u * 1000000u;
    for (uint32_t n = 0; n < R3_FRAMES; n++) {
        size_t len = make_frame(frame, n);
        for (;;) {
            wf_status st = T->try_send(&tx, frame, len);
            if (st == WF_OK) {
                break;
            }
            if (st != WF_FULL || wf_now_us() > deadline) {
                return 12;
            }
            (void)sched_yield();
        }
    }
    char c;
    while (read(go_fd, &c, 1) < 0 && errno == EINTR) {
    }
    (void)T->release(&tx);
    return 0;
}

/* A second process started for the same end: every call must say WF_STATE. */
static int r3_second_sender(void)
{
    wf_transport_state tx;
    wf_transport_config tc = config("r3.ring", true, false, 32);
    uint8_t frame[MAX_FRAME];
    if (T->init(&tx, &tc) != WF_OK) {
        return 20;
    }
    if (T->start(&tx) != WF_STATE) {
        return 21;
    }
    if (wf_transport_wait_ready(T, &tx, 5u * 1000000u) != WF_STATE) { /* fails at once, no 5 s wait */
        return 22;
    }
    size_t len = make_frame(frame, 0xBADu);
    for (uint32_t i = 0; i < 300u; i++) {
        if (T->try_send(&tx, frame, len) != WF_STATE) {
            return 23;
        }
        wf_sleep_us(200u);
    }
    wf_transport_stats ts;
    (void)T->stats(&tx, &ts);
    if (ts.sent != 0u) {
        return 24;
    }
    (void)T->release(&tx);
    return 0;
}

static int wait_child(pid_t pid)
{
    int status = 0;
    if (waitpid(pid, &status, 0) != pid) {
        return -1;
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1000;
}

static void test_r3_second_sender_is_refused(void)
{
    wf_transport_state rx;
    wf_transport_config rc = config("r3.ring", false, true, 32);
    CHECK_ST(T->init(&rx, &rc), WF_OK);
    int go[2];
    CHECK_EQ(pipe(go), 0);
    pid_t first = fork();
    CHECK(first >= 0);
    if (first == 0) {
        (void)close(go[1]);
        _exit(r3_first_sender(go[0]));
    }
    (void)close(go[0]);
    CHECK_ST(wf_transport_wait_ready(T, &rx, 20u * 1000000u), WF_OK);

    uint8_t got[MAX_FRAME];
    size_t len = 0;
    uint32_t next = 0, bad = 0;
    pid_t second = -1;
    int second_code = -1;
    uint64_t deadline = wf_now_us() + 120u * 1000000u;
    while (next < R3_FRAMES && wf_now_us() < deadline) {
        wf_status st = T->try_recv(&rx, got, sizeof(got), &len);
        if (st == WF_OK) {
            if (!frame_ok(got, len, next)) {
                bad++;
            }
            next++;
            if (next == 100u) { /* the first sender is attached and sending: start a second one */
                second = fork();
                if (second == 0) {
                    (void)close(go[1]);
                    _exit(r3_second_sender());
                }
            }
        } else if (st == WF_EMPTY) {
            (void)sched_yield();
        } else {
            bad++;
            break;
        }
    }
    CHECK(second > 0);
    if (second > 0) {
        second_code = wait_child(second);
    }
    CHECK_EQ(second_code, 0);       /* start, wait_ready and every try_send returned WF_STATE */
    CHECK_EQ(next, R3_FRAMES);      /* the stream of the first sender is complete and in order */
    CHECK_EQ(bad, 0);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY); /* nothing from the second */
    wf_transport_stats ts;
    CHECK_ST(T->stats(&rx, &ts), WF_OK);
    CHECK_EQ(ts.received, R3_FRAMES);
    CHECK_EQ(ts.malformed, 0);

    /* the same in one process: the end is taken while the first sender lives ... */
    wf_transport_state p2;
    wf_transport_config tc = config("r3.ring", true, false, 32);
    CHECK_ST(T->init(&p2, &tc), WF_OK);
    CHECK_ST(T->start(&p2), WF_STATE);
    /* ... and free again when it has gone */
    CHECK_EQ(write(go[1], "x", 1), 1);
    CHECK_EQ(wait_child(first), 0);
    (void)close(go[1]);
    wf_status st = WF_STATE;
    uint64_t until = wf_now_us() + 5000000u;
    while ((st = T->start(&p2)) != WF_OK && wf_now_us() < until) {
        wf_sleep_us(1000u);
    }
    CHECK_ST(st, WF_OK);
    uint8_t frame[MAX_FRAME];
    len = make_frame(frame, 7u);
    CHECK_ST(T->try_send(&p2, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 7u));
    CHECK_ST(T->stats(&rx, &ts), WF_OK);
    CHECK_EQ(ts.resets, 1); /* the owner saw a new peer generation */

    /* a second receiver on the other kind of ring is refused in the same way */
    wf_transport_state otx, r1, r2;
    wf_transport_config oc = config("r3.rx", true, true, 8), pc = config("r3.rx", false, false, 8);
    CHECK_ST(T->init(&otx, &oc), WF_OK);
    CHECK_ST(T->init(&r1, &pc), WF_OK);
    CHECK_ST(T->init(&r2, &pc), WF_OK);
    CHECK_ST(T->start(&r1), WF_OK);
    CHECK_ST(T->start(&r2), WF_STATE);
    CHECK_ST(T->try_recv(&r2, got, sizeof(got), &len), WF_STATE);
    CHECK_ST(T->release(&r2), WF_OK);
    CHECK_ST(T->release(&r1), WF_OK);
    CHECK_ST(T->release(&otx), WF_OK);
    CHECK_ST(T->release(&p2), WF_OK);
    CHECK_ST(T->release(&rx), WF_OK);
}

/* ---- R4: one owner per endpoint; release removes only its own object -------------- */
static int r4_second_owner_process(void)
{
    wf_transport_state b;
    wf_transport_config c = config("r4.ring", true, true, 8);
    wf_status st = T->init(&b, &c);
    if (st != WF_STATE) {
        return 30;
    }
    return (T->release(&b) == WF_INVALID) ? 0 : 31; /* a refused init leaves nothing to release */
}

static void test_r4_second_owner_is_refused(void)
{
    wf_transport_state a, b, peer;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    char object[160];
    (void)snprintf(object, sizeof(object), "wf.r4.ring.%s", run_id());
    wf_transport_config c = config("r4.ring", true, true, 8), cp = config("r4.ring", false, false, 8);
    CHECK_ST(T->init(&a, &c), WF_OK);
    CHECK(shm_exists(object));

    CHECK_ST(T->init(&b, &c), WF_STATE);          /* same process */
    CHECK_ST(T->release(&b), WF_INVALID);
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        _exit(r4_second_owner_process());         /* another process */
    }
    CHECK_EQ(wait_child(pid), 0);
    CHECK(shm_exists(object));                    /* the refused owners did not remove it */

    /* the first owner is untouched: its peer attaches and the frames arrive */
    CHECK_ST(T->init(&peer, &cp), WF_OK);
    CHECK_ST(T->start(&peer), WF_OK);
    CHECK_ST(T->start(&a), WF_OK);
    for (uint32_t n = 0; n < 5u; n++) {
        len = make_frame(frame, n);
        CHECK_ST(T->try_send(&a, frame, len), WF_OK);
        CHECK_ST(T->try_recv(&peer, got, sizeof(got), &len), WF_OK);
        CHECK(frame_ok(got, len, n));
    }
    /* a stopped owner still owns the endpoint */
    CHECK_ST(T->stop(&a), WF_OK);
    CHECK_ST(T->init(&b, &c), WF_STATE);
    CHECK_ST(T->release(&peer), WF_OK);
    CHECK_ST(T->release(&a), WF_OK);
    CHECK(!shm_exists(object));
    CHECK_ST(T->init(&b, &c), WF_OK);             /* released: the endpoint is free */
    CHECK_ST(T->release(&b), WF_OK);
    CHECK(!shm_exists(object));
}

static void test_r4_release_removes_only_its_own_object(void)
{
    wf_transport_state a;
    char object[160], name[168];
    (void)snprintf(object, sizeof(object), "wf.r4.foreign.%s", run_id());
    (void)snprintf(name, sizeof(name), "/%s", object);
    wf_transport_config c = config("r4.foreign", true, true, 8);
    CHECK_ST(T->init(&a, &c), WF_OK);
    /* somebody replaces the object behind the owner's back */
    CHECK_EQ(shm_unlink(name), 0);
    int fd = shm_open(name, O_CREAT | O_EXCL | O_RDWR, 0600);
    CHECK(fd >= 0);
    CHECK_ST(T->release(&a), WF_OK);
    CHECK(shm_exists(object)); /* not ours: left alone (it was unlinked by name before) */
    if (fd >= 0) {
        (void)close(fd);
    }
    (void)shm_unlink(name);
}

/* ---- R9: values read from the shared header are checked --------------------------- */
static unsigned char *map_object(const char *object, size_t *bytes)
{
    char name[256];
    (void)snprintf(name, sizeof(name), "/%s", object);
    int fd = shm_open(name, O_RDWR, 0);
    if (fd < 0) {
        return NULL;
    }
    struct stat sb;
    void *m = MAP_FAILED;
    if (fstat(fd, &sb) == 0) {
        *bytes = (size_t)sb.st_size;
        m = mmap(NULL, *bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    }
    (void)close(fd);
    return (m == MAP_FAILED) ? NULL : m;
}

static uint32_t rd32(const unsigned char *p)
{
    uint32_t v;
    memcpy(&v, p, sizeof(v));
    return v;
}
static void wr32(unsigned char *p, uint32_t v) { memcpy(p, &v, sizeof(v)); }

typedef struct {
    wf_transport_state tx, rx;
    uint32_t sent, last_delivered, delivered, wrong;
    bool have_last;
} ring_pair;

/* Receive whatever the ring gives. A delivered frame must be intact and newer than
 * everything delivered before: no duplicate, no stale frame, no reordering. */
static void pair_drain(ring_pair *p)
{
    uint8_t got[MAX_FRAME];
    size_t len = 0;
    for (uint32_t i = 0; i < 64u; i++) {
        wf_status st = T->try_recv(&p->rx, got, sizeof(got), &len);
        if (st == WF_OK) {
            uint32_t n = wf_rd_u32le(got);
            if (!frame_ok(got, len, n) || n >= p->sent || (p->have_last && n <= p->last_delivered)) {
                p->wrong++;
            }
            p->have_last = true;
            p->last_delivered = n;
            p->delivered++;
        } else if (st != WF_INVALID) {
            break; /* empty, or waiting for the sender to republish */
        }
    }
}

static wf_status pair_send(ring_pair *p)
{
    uint8_t frame[MAX_FRAME];
    size_t len = make_frame(frame, p->sent);
    wf_status st = T->try_send(&p->tx, frame, len);
    if (st == WF_OK) {
        p->sent++;
    }
    return st;
}

static void test_r9_damaged_header_is_contained(void)
{
    static ring_pair p;
    memset(&p, 0, sizeof(p));
    const uint32_t depth = 8u;
    char object[160];
    (void)snprintf(object, sizeof(object), "wf.r9.ring.%s", run_id());
    wf_transport_config tc = config("r9.ring", true, true, depth), rc = config("r9.ring", false, false, depth);
    CHECK_ST(T->init(&p.tx, &tc), WF_OK);
    CHECK_ST(T->init(&p.rx, &rc), WF_OK);
    CHECK_ST(T->start(&p.rx), WF_OK);
    CHECK_ST(T->start(&p.tx), WF_OK);
    size_t bytes = 0;
    unsigned char *h = map_object(object, &bytes);
    CHECK(h != NULL);
    if (h == NULL) {
        return;
    }
    uint8_t got[MAX_FRAME];
    size_t len = 0;
    wf_transport_stats ts;

    /* 1. a head that is behind the receiver: nothing is read, nothing is lost */
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_ST(pair_send(&p), WF_OK);
    }
    uint32_t tail = rd32(h + HDR_TAIL), head = rd32(h + HDR_HEAD);
    CHECK_EQ(head - tail, 3);
    wr32(h + HDR_HEAD, tail - 5u);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    CHECK_ST(T->stats(&p.rx, &ts), WF_OK);
    CHECK_EQ(ts.malformed, 1);             /* counted once, not once per poll */
    CHECK_ST(pair_send(&p), WF_OK);        /* the sender republishes its own count */
    CHECK_ST(T->stats(&p.tx, &ts), WF_OK);
    CHECK_EQ(ts.malformed, 1);             /* and has noticed that its head was overwritten */
    pair_drain(&p);
    CHECK_EQ(p.delivered, 4);
    CHECK_EQ(p.wrong, 0);

    /* 2. a head far ahead: the receiver gives up what it cannot trust and never reads
     *    beyond the ring; the sender follows and the link works again */
    CHECK_ST(pair_send(&p), WF_OK);
    wr32(h + HDR_HEAD, rd32(h + HDR_TAIL) + 0x40000000u);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_INVALID);
    CHECK_EQ(len, 0);
    for (uint32_t i = 0; i < 4u; i++) {
        CHECK_ST(pair_send(&p), WF_OK);
    }
    pair_drain(&p);
    CHECK_EQ(p.wrong, 0);
    CHECK_EQ(p.last_delivered, p.sent - 1u);
    CHECK_EQ(p.delivered, 8);              /* 4 + the 4 sent after the damage; one frame was given up */

    /* 3. a head inside the window but beyond what was written: the slots there were not
     *    written for these positions and are never delivered */
    CHECK_ST(pair_send(&p), WF_OK);
    wr32(h + HDR_HEAD, rd32(h + HDR_TAIL) + 5u);
    uint32_t before = p.delivered;
    pair_drain(&p);
    CHECK_EQ(p.delivered, before + 1u);    /* the one real frame, not five */
    CHECK_EQ(p.wrong, 0);
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_ST(pair_send(&p), WF_OK);
    }
    pair_drain(&p);
    CHECK_EQ(p.delivered, before + 4u);
    CHECK_EQ(p.wrong, 0);

    /* 4. a tail that claims the ring is empty while it is full: the sender overwrites
     *    unread slots, and the receiver refuses them instead of delivering mixed data */
    for (uint32_t i = 0; i < depth; i++) {
        CHECK_ST(pair_send(&p), WF_OK);
    }
    CHECK_ST(pair_send(&p), WF_FULL);
    wr32(h + HDR_TAIL, rd32(h + HDR_HEAD));
    CHECK_ST(pair_send(&p), WF_OK);
    pair_drain(&p);
    CHECK_EQ(p.wrong, 0);
    for (uint32_t i = 0; i < 3u; i++) {
        (void)pair_send(&p);
        pair_drain(&p);
    }
    CHECK_EQ(p.wrong, 0);
    CHECK_EQ(p.last_delivered, p.sent - 1u);

    /* 5. slot header: an impossible length and a wrong position are skipped */
    uint32_t slot_bytes = (uint32_t)WF_ALIGN_UP(MAX_FRAME + SLOT_HEADER, 8u);
    CHECK_ST(pair_send(&p), WF_OK);
    CHECK_ST(pair_send(&p), WF_OK);
    CHECK_ST(pair_send(&p), WF_OK);
    tail = rd32(h + HDR_TAIL);
    wr32(h + HDR_DATA + (size_t)(tail & (depth - 1u)) * slot_bytes, 0xFFFFFFFFu);
    wr32(h + HDR_DATA + (size_t)((tail + 1u) & (depth - 1u)) * slot_bytes + 4u, tail + 77u);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_INVALID);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_INVALID);
    CHECK_ST(T->try_recv(&p.rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, p.sent - 1u));
    p.last_delivered = p.sent - 1u;

    /* 6. peer epoch: the owner reports the link as unavailable, never WF_VERSION (which
     *    makes a connection discard what it holds), and recovers when it is repaired */
    uint64_t epoch;
    memcpy(&epoch, h + HDR_PEER_EPOCH, sizeof(epoch));
    uint64_t wrong_epoch = epoch ^ 0x5A5A5A5AA5A5A5A5u;
    memcpy(h + HDR_PEER_EPOCH, &wrong_epoch, sizeof(wrong_epoch));
    CHECK_ST(pair_send(&p), WF_UNAVAILABLE);
    CHECK_ST(T->start(&p.tx), WF_UNAVAILABLE);
    memcpy(h + HDR_PEER_EPOCH, &epoch, sizeof(epoch));
    CHECK_ST(pair_send(&p), WF_OK);
    pair_drain(&p);
    CHECK_EQ(p.wrong, 0);
    CHECK_EQ(p.last_delivered, p.sent - 1u);

    /* 7. random damage to both indices during traffic: whatever happens, no frame is
     *    delivered twice, out of order or with content that was never sent */
    uint32_t rounds = scaled(20000u, 200000u), lcg = 12345u, stuck = 0;
    for (uint32_t r = 0; r < rounds; r++) {
        lcg = lcg * 1664525u + 1013904223u;
        uint32_t kind = (lcg >> 24) % 16u, value = lcg;
        if (kind < 4u) {
            static const uint32_t near[] = { 0u, 1u, 2u, 7u, 8u, 9u, 0xFFFFFFFFu, 0xFFFFFFF8u };
            uint32_t base = rd32(h + ((kind & 1u) ? HDR_TAIL : HDR_HEAD));
            value = (kind < 2u) ? base + near[(lcg >> 8) % 8u] : value;
            wr32(h + ((lcg & 0x10000u) ? HDR_HEAD : HDR_TAIL), value);
        }
        (void)pair_send(&p);
        if ((lcg & 3u) != 0u) {
            pair_drain(&p);
        }
    }
    CHECK_EQ(p.wrong, 0);
    /* the damage has stopped: the link must carry traffic again */
    uint32_t delivered_before = p.delivered, sent_ok = 0;
    for (uint32_t i = 0; i < 200u && sent_ok < 20u; i++) {
        if (pair_send(&p) == WF_OK) {
            sent_ok++;
        } else {
            stuck++;
        }
        pair_drain(&p);
    }
    pair_drain(&p);
    CHECK_EQ(sent_ok, 20);
    CHECK(p.delivered >= delivered_before + 20u - depth);
    CHECK_EQ(p.last_delivered, p.sent - 1u);
    CHECK_EQ(p.wrong, 0);
    CHECK_ST(T->stats(&p.rx, &ts), WF_OK);
    wf_log("R9: %u rounds of index damage: sent=%u delivered=%u wrong=%u receiver malformed=%llu stuck=%u",
           rounds, p.sent, p.delivered, p.wrong, (unsigned long long)ts.malformed, stuck);
    CHECK(ts.malformed > 0u);

    (void)munmap(h, bytes);
    CHECK_ST(T->release(&p.rx), WF_OK);
    CHECK_ST(T->release(&p.tx), WF_OK);
}

/* The indices start just below 2^32, so every ring goes through the wrap. */
static void test_ring_wraps(void)
{
    static ring_pair p;
    memset(&p, 0, sizeof(p));
    char object[160];
    (void)snprintf(object, sizeof(object), "wf.r9.wrap.%s", run_id());
    wf_transport_config tc = config("r9.wrap", true, true, 16), rc = config("r9.wrap", false, false, 16);
    CHECK_ST(T->init(&p.tx, &tc), WF_OK);
    CHECK_ST(T->init(&p.rx, &rc), WF_OK);
    CHECK_ST(T->start(&p.rx), WF_OK);
    CHECK_ST(T->start(&p.tx), WF_OK);
    size_t bytes = 0;
    unsigned char *h = map_object(object, &bytes);
    CHECK(h != NULL);
    if (h != NULL) {
        CHECK(rd32(h + HDR_HEAD) > 0xFFFF0000u); /* not yet wrapped */
    }
    uint32_t full = 0;
    for (uint32_t round = 0; round < 2000u; round++) {
        uint32_t burst = 1u + round % 19u;
        for (uint32_t i = 0; i < burst; i++) {
            wf_status st = pair_send(&p);
            if (st == WF_FULL) {
                full++;
            } else {
                CHECK_ST(st, WF_OK);
            }
        }
        pair_drain(&p);
    }
    CHECK(p.sent > 10000u);
    CHECK_EQ(p.delivered, p.sent);
    CHECK_EQ(p.wrong, 0);
    CHECK(full > 0u);
    if (h != NULL) {
        CHECK(rd32(h + HDR_HEAD) < 0xFFFF0000u); /* wrapped */
        CHECK_EQ(rd32(h + HDR_HEAD), rd32(h + HDR_TAIL));
        (void)munmap(h, bytes);
    }
    wf_transport_stats ts;
    CHECK_ST(T->stats(&p.rx, &ts), WF_OK);
    CHECK_EQ(ts.malformed, 0);
    CHECK_ST(T->release(&p.rx), WF_OK);
    CHECK_ST(T->release(&p.tx), WF_OK);
}

/* ---- R18: different endpoints, different objects ----------------------------------- */
static void test_r18_names_do_not_collide(void)
{
    wf_transport_state a, b, pa, pb;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    char object[400];
    /* "a/b" and "a_b" used to give the same name; with one of them replacing the other */
    wf_transport_config ca = config("r18.a/b", true, true, 4), cb = config("r18.a_b", true, true, 4);
    CHECK_ST(T->init(&a, &ca), WF_OK);
    CHECK_ST(T->init(&b, &cb), WF_OK); /* WF_STATE if the names were the same */
    (void)snprintf(object, sizeof(object), "wf.r18.a%%2Fb.%s", run_id());
    CHECK(shm_exists(object));
    (void)snprintf(object, sizeof(object), "wf.r18.a_b.%s", run_id());
    CHECK(shm_exists(object));
    wf_transport_config cpa = config("r18.a/b", false, false, 4), cpb = config("r18.a_b", false, false, 4);
    CHECK_ST(T->init(&pa, &cpa), WF_OK);
    CHECK_ST(T->init(&pb, &cpb), WF_OK);
    CHECK_ST(T->start(&pa), WF_OK);
    CHECK_ST(T->start(&pb), WF_OK);
    len = make_frame(frame, 1u);
    CHECK_ST(T->try_send(&a, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&pb, got, sizeof(got), &len), WF_EMPTY); /* not on the other ring */
    CHECK_ST(T->try_recv(&pa, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 1u));
    CHECK_ST(T->release(&pa), WF_OK);
    CHECK_ST(T->release(&pb), WF_OK);
    CHECK_ST(T->release(&a), WF_OK);
    CHECK_ST(T->release(&b), WF_OK);

    /* other pairs that the old replacement folded together, '%' itself included */
    static const char *const pairs[][2] = {
        { "r18 x", "r18_x" }, { "r18%2Fx", "r18/x" }, { "r18:x", "r18;x" }, { "r18~x", "r18_x~" },
    };
    for (size_t i = 0; i < sizeof(pairs) / sizeof(pairs[0]); i++) {
        ca = config(pairs[i][0], true, true, 4);
        cb = config(pairs[i][1], true, true, 4);
        CHECK_ST(T->init(&a, &ca), WF_OK);
        CHECK_ST(T->init(&b, &cb), WF_OK);
        CHECK_ST(T->release(&a), WF_OK);
        CHECK_ST(T->release(&b), WF_OK);
    }

    /* names too long for the object name: shortened, still different, still stable */
    static char long_a[301], long_b[301];
    memset(long_a, 'k', 300);
    memset(long_b, 'k', 300);
    long_a[299] = 'A';
    long_b[299] = 'B'; /* they differ in the last character only, far beyond the cut */
    ca = config(long_a, true, true, 4);
    cb = config(long_b, true, true, 4);
    CHECK_ST(T->init(&a, &ca), WF_OK);
    CHECK_ST(T->init(&b, &cb), WF_OK);
    cpa = config(long_a, false, false, 4);
    CHECK_ST(T->init(&pa, &cpa), WF_OK);
    CHECK_ST(T->start(&pa), WF_OK);            /* the peer derives the same shortened name */
    len = make_frame(frame, 2u);
    CHECK_ST(T->try_send(&b, frame, len), WF_UNAVAILABLE); /* b's ring has no peer: pa is on a's */
    CHECK_ST(T->try_send(&a, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&pa, got, sizeof(got), &len), WF_OK);
    wf_transport_state again;
    CHECK_ST(T->init(&again, &ca), WF_STATE);  /* the same long endpoint is the same object */
    CHECK_ST(T->release(&pa), WF_OK);
    CHECK_ST(T->release(&a), WF_OK);
    CHECK_ST(T->release(&b), WF_OK);

    /* unix_socket uses the same names: both owners can listen */
    const wf_transport_v1 *U = &wf_transport_unix_socket;
    wf_transport_state ua, ub;
    wf_transport_config ua_cfg = { .endpoint = "r18.u/x", .max_frame_bytes = MAX_FRAME, .queue_depth = 4,
                                   .sender = false, .owner = true };
    wf_transport_config ub_cfg = ua_cfg;
    ub_cfg.endpoint = "r18.u_x";
    CHECK_ST(U->init(&ua, &ua_cfg), WF_OK);
    CHECK_ST(U->init(&ub, &ub_cfg), WF_OK);    /* WF_STATE (address in use) if the names were the same */
    CHECK_ST(U->release(&ua), WF_OK);
    CHECK_ST(U->release(&ub), WF_OK);
}

/* ---- R8: unix_socket and an empty record ------------------------------------------ */
static int raw_connect(const char *endpoint)
{
    struct sockaddr_un a;
    memset(&a, 0, sizeof(a));
    a.sun_family = AF_UNIX;
    int n = snprintf(a.sun_path + 1, sizeof(a.sun_path) - 1u, "wf.%s.%s", endpoint, run_id());
    int fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
    if (fd < 0) {
        return -1;
    }
    if (connect(fd, (struct sockaddr *)&a, (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1u + (size_t)n)) !=
        0) {
        (void)close(fd);
        return -1;
    }
    return fd;
}

static wf_status uds_recv_one(void *st, uint8_t *buf, size_t cap, size_t *len)
{
    const wf_transport_v1 *U = &wf_transport_unix_socket;
    wf_status s = WF_EMPTY;
    for (int i = 0; i < 2000 && (s == WF_EMPTY || s == WF_UNAVAILABLE); i++) {
        s = U->try_recv(st, buf, cap, len);
        if (s == WF_EMPTY || s == WF_UNAVAILABLE) {
            wf_sleep_us(500u);
        }
    }
    return s;
}

static void test_r8_empty_record_keeps_the_connection(void)
{
    const wf_transport_v1 *U = &wf_transport_unix_socket;
    static wf_transport_state rx;
    static uint8_t buf[128], big[256];
    size_t len = 0;
    wf_transport_stats ts;
    wf_transport_config cr = { .endpoint = "r8.uds", .max_frame_bytes = 64, .queue_depth = 8, .sender = false,
                               .owner = true };
    CHECK_ST(U->init(&rx, &cr), WF_OK);
    int c = raw_connect("r8.uds");
    CHECK(c >= 0);
    memset(big, 0x55, sizeof(big));
    CHECK_EQ(send(c, big, 5, 0), 5);
    CHECK_ST(uds_recv_one(&rx, buf, 64, &len), WF_OK);
    CHECK_EQ(len, 5);

    /* an empty record with a valid one right behind it, from a peer that stays connected */
    CHECK_EQ(send(c, big, 0, 0), 0);
    CHECK_EQ(send(c, big, 30, 0), 30);
    wf_sleep_us(2000u);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_INVALID); /* counted, the connection stays */
    CHECK_EQ(len, 0);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_OK);
    CHECK_EQ(len, 30);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_EMPTY);
    CHECK_ST(U->stats(&rx, &ts), WF_OK);
    CHECK_EQ(ts.malformed, 1);
    CHECK_EQ(ts.received, 2);
    CHECK_EQ(ts.resets, 0);

    /* empty records, a valid record, then the peer closes: the valid record still arrives */
    CHECK_EQ(send(c, big, 0, 0), 0);
    CHECK_EQ(send(c, big, 0, 0), 0);
    CHECK_EQ(send(c, big, 40, 0), 40);
    (void)close(c);
    wf_sleep_us(2000u);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_OK);
    CHECK_EQ(len, 40);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_UNAVAILABLE); /* now the stream has ended */
    CHECK_ST(U->stats(&rx, &ts), WF_OK);
    CHECK_EQ(ts.malformed, 3);
    CHECK_EQ(ts.received, 3);

    /* a new peer is accepted afterwards */
    c = raw_connect("r8.uds");
    CHECK(c >= 0);
    CHECK_EQ(send(c, big, 24, 0), 24);
    CHECK_ST(uds_recv_one(&rx, buf, 64, &len), WF_OK);
    CHECK_EQ(len, 24);

    /* one direction per link, as on shm_ring */
    CHECK_ST(U->try_send(&rx, big, 24), WF_INVALID);

    /* stop() stops: no new peer is accepted until start() */
    CHECK_ST(U->stop(&rx), WF_OK);
    (void)close(c);
    c = raw_connect("r8.uds"); /* queued by the kernel, not accepted */
    if (c >= 0) {
        (void)send(c, big, 24, MSG_DONTWAIT);
    }
    wf_sleep_us(2000u);
    CHECK_ST(U->try_recv(&rx, buf, 64, &len), WF_UNAVAILABLE);
    CHECK_EQ(len, 0);
    CHECK_ST(U->start(&rx), (c >= 0) ? WF_OK : WF_UNAVAILABLE);
    if (c >= 0) {
        CHECK_ST(uds_recv_one(&rx, buf, 64, &len), WF_OK);
        CHECK_EQ(len, 24);
        (void)close(c);
    }
    CHECK_ST(U->release(&rx), WF_OK);
}

/* R11: a context without a static stack gets the model's stack_bytes (raised to a floor of
 * PTHREAD_STACK_MIN plus a margin), not a fixed 256 KiB. Sanitizer builds keep 256 KiB. */
#include "wf/wf_osal.h"
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
#define R11_SANITIZED 1
#elif defined(__has_feature)
#if __has_feature(address_sanitizer) || __has_feature(thread_sanitizer)
#define R11_SANITIZED 1
#endif
#endif
#ifndef R11_SANITIZED
#define R11_SANITIZED 0
#endif

static void r11_measure(void *arg)
{
    size_t *out = (size_t *)arg;
    pthread_attr_t attr;
    *out = 0;
    if (pthread_getattr_np(pthread_self(), &attr) == 0) {
        (void)pthread_attr_getstacksize(&attr, out);
        (void)pthread_attr_destroy(&attr);
    }
}

static size_t r11_stack_of(uint32_t stack_bytes)
{
    wf_osal_thread th;
    size_t got = 0;
    wf_osal_thread_config cfg = { .name = "r11", .priority = 0, .stack = NULL, .stack_bytes = stack_bytes };
    CHECK_ST(wf_osal_thread_create(&th, &cfg, r11_measure, &got), WF_OK);
    CHECK_ST(wf_osal_thread_join(&th, 5000000u), WF_OK);
    return got;
}

static void test_r11_stack_bytes_is_the_real_stack(void)
{
    /* small first: glibc hands a cached, larger stack to a later thread that asks for less */
    size_t small = r11_stack_of(8192u);
    size_t big = r11_stack_of(192u * 1024u);
    CHECK(big >= 192u * 1024u);
    CHECK(small >= (size_t)PTHREAD_STACK_MIN);
    if (!R11_SANITIZED) {
        CHECK(big < 256u * 1024u);      /* before R11 every such stack was 256 KiB */
        CHECK(small < 128u * 1024u);
    }
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    /* first: these fork, before the process has other threads */
    RUN(test_r3_second_sender_is_refused);
    RUN(test_r4_second_owner_is_refused);
    RUN(test_r4_release_removes_only_its_own_object);
    RUN(test_r9_damaged_header_is_contained);
    RUN(test_ring_wraps);
    RUN(test_r18_names_do_not_collide);
    RUN(test_r8_empty_record_keeps_the_connection);
    RUN(test_r1_owner_never_sees_version_on_first_attach);
    RUN(test_r1_first_attach_loses_nothing);
    RUN(test_r11_stack_bytes_is_the_real_stack);
    wf_runtime_shutdown();
    return wf_test_finish("test_review02_transports");
}
