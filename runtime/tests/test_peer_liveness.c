/* R20: peer liveness on shm_ring and unix_socket links.
 *
 * shm_ring: a peer whose heartbeat stops while it is still attached (a process killed with
 * SIGKILL, or hung) is reported PEER_LOST after the configured timeout and counted once; a
 * peer that closes the link in an orderly way is CLOSED, not lost; a peer that beats again
 * is ALIVE again (peer_back).
 *
 * unix_socket: the same for a hung peer, at either end of the link; in addition a peer
 * whose connection ends without a goodbye (its process died) is lost at once, without
 * waiting for the timeout, and a restarted peer that connects again is ALIVE again
 * (peer_back) even while no data is sent. A transport without heartbeat is UNSUPPORTED. */
#define _GNU_SOURCE
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf_test.h"

#define MAX_FRAME 64u
#define TIMEOUT_US 200000u
#define LONG_TIMEOUT_US 30000000u /* far longer than any wait below: a loss seen sooner is a hang-up */
static const wf_transport_v1 *const T = &wf_transport_shm_ring;
static const wf_transport_v1 *const U = &wf_transport_unix_socket;

static wf_transport_config config(const char *endpoint, bool sender, bool owner)
{
    wf_transport_config c = { .endpoint = endpoint, .max_frame_bytes = MAX_FRAME, .queue_depth = 4u,
                              .sender = sender, .owner = owner };
    return c;
}

/* Tick `w` (and beat `other` when non-NULL) until `want` or timeout. */
static wf_peer_state tick_until(wf_link_watch *w, void *other, wf_peer_state want, uint64_t timeout_us)
{
    uint64_t until = wf_now_us() + timeout_us;
    wf_peer_state st = WF_PEER_WAITING;
    while (wf_now_us() < until) {
        if (other != NULL) {
            uint64_t ignored = 0u;
            (void)T->heartbeat(other, &ignored);
        }
        st = wf_link_watch_tick(w, wf_now_us());
        if (st == want) {
            break;
        }
        wf_sleep_us(5000u);
    }
    return st;
}

static void test_hung_peer_is_lost_and_comes_back(void)
{
    static wf_transport_state owner, peer;
    wf_transport_config oc = config("r20.hung", true, true);
    wf_transport_config pc = config("r20.hung", false, false);
    CHECK_ST(T->init(&owner, &oc), WF_OK);
    CHECK_ST(T->init(&peer, &pc), WF_OK);
    CHECK_ST(T->start(&owner), WF_UNAVAILABLE);   /* no peer yet */
    CHECK_ST(T->start(&peer), WF_OK);

    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.hung", T, &owner, TIMEOUT_US), WF_OK);
    CHECK_EQ(wf_link_watch_tick(&w, wf_now_us()), WF_PEER_WAITING);   /* the peer has not beaten yet */
    CHECK_EQ(tick_until(&w, &peer, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    /* the peer stops beating but stays attached: lost after the timeout, counted once */
    CHECK_EQ(tick_until(&w, NULL, WF_PEER_LOST, 3000000u), WF_PEER_LOST);
    (void)tick_until(&w, NULL, WF_PEER_ALIVE, 2u * TIMEOUT_US);   /* stays lost */
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.state, WF_PEER_LOST);
    CHECK_EQ(ws.peer_lost, 1);
    CHECK(ws.last_seen_age_us > TIMEOUT_US);
    /* it beats again */
    CHECK_EQ(tick_until(&w, &peer, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_back, 1);
    /* an orderly close is not a loss */
    CHECK_ST(T->stop(&peer), WF_OK);
    CHECK_EQ(tick_until(&w, NULL, WF_PEER_CLOSED, 1000000u), WF_PEER_CLOSED);
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 1);
    CHECK_ST(T->release(&peer), WF_OK);
    CHECK_ST(T->release(&owner), WF_OK);
}

/* The child attaches as the receiving peer and beats until it is killed. */
static int child_peer(void)
{
    static wf_transport_state peer;
    wf_transport_config pc = config("r20.kill", false, false);
    if (T->init(&peer, &pc) != WF_OK) {
        return 2;
    }
    if (wf_transport_wait_ready(T, &peer, 10u * 1000000u) != WF_OK) {
        return 3;
    }
    for (;;) {
        uint64_t ignored = 0u;
        (void)T->heartbeat(&peer, &ignored);
        wf_sleep_us(5000u);
    }
}

static void test_killed_peer_process_is_lost(void)
{
    static wf_transport_state owner;
    wf_transport_config oc = config("r20.kill", true, true);
    CHECK_ST(T->init(&owner, &oc), WF_OK);
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        _exit(child_peer());
    }
    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.kill", T, &owner, TIMEOUT_US), WF_OK);
    CHECK_ST(wf_link_watch_register(&w), WF_OK);
    /* registered watches are ticked by wf_tick_all, as wf_app_wait does */
    uint64_t until = wf_now_us() + 10000000u;
    wf_link_watch_stats ws;
    do {
        wf_link_watch_tick_all(wf_now_us());
        wf_link_watch_get_stats(&w, wf_now_us(), &ws);
        wf_sleep_us(5000u);
    } while (ws.state != WF_PEER_ALIVE && wf_now_us() < until);
    CHECK_EQ(ws.state, WF_PEER_ALIVE);
    CHECK_EQ(kill(pid, SIGKILL), 0);
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFSIGNALED(status));
    until = wf_now_us() + 5000000u;
    do {
        wf_link_watch_tick_all(wf_now_us());
        wf_link_watch_get_stats(&w, wf_now_us(), &ws);
        wf_sleep_us(5000u);
    } while (ws.state != WF_PEER_LOST && wf_now_us() < until);
    CHECK_EQ(ws.state, WF_PEER_LOST);
    CHECK_EQ(ws.peer_lost, 1);
    wf_link_watch_unregister(&w);
    CHECK_ST(T->release(&owner), WF_OK);
}

static void test_transport_without_heartbeat(void)
{
    static wf_transport_state u;
    wf_transport_v1 plain = wf_transport_shm_ring;   /* a plug-in transport that has no heartbeat */
    plain.heartbeat = NULL;
    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.plain", &plain, &u, 0u), WF_OK);
    CHECK_EQ(wf_link_watch_tick(&w, wf_now_us()), WF_PEER_UNSUPPORTED);
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.timeout_us, (uint64_t)WF_PEER_TIMEOUT_MS_DEFAULT * 1000u);
    CHECK(strcmp(wf_peer_state_str(WF_PEER_LOST), "peer_lost") == 0);
    CHECK(strcmp(wf_peer_state_str(WF_PEER_UNSUPPORTED), "unsupported") == 0);
    /* both built-in transports have one */
    CHECK(wf_transport_shm_ring.heartbeat != NULL);
    CHECK(wf_transport_unix_socket.heartbeat != NULL);
}

/* ---- unix_socket ------------------------------------------------------------------ */

/* One link in this process, as generated code sets it up: the sender owns (listens). */
typedef struct {
    wf_transport_state tx, rx;
    wf_link_watch wtx, wrx;      /* the sender's view of the receiver, and the other way round */
    bool beat_tx, beat_rx;       /* this end's main thread ticks (a hung end does not) */
    bool read_rx;                /* the receiver's data path reads (a hung or stalled end does not) */
    bool data_tx;                /* the sender sends a data frame on every step */
    uint32_t frames_read;
} uds_pair;

static void pair_open(uds_pair *p, const char *endpoint, uint64_t timeout_us)
{
    memset(p, 0, sizeof(*p));
    wf_transport_config tc = config(endpoint, true, true);
    wf_transport_config rc = config(endpoint, false, false);
    CHECK_ST(U->init(&p->tx, &tc), WF_OK);
    CHECK_ST(U->init(&p->rx, &rc), WF_OK);
    CHECK_ST(U->start(&p->rx), WF_OK);   /* connects: the sender listens since init */
    CHECK_ST(U->start(&p->tx), WF_OK);   /* accepts */
    CHECK_ST(wf_link_watch_init(&p->wtx, endpoint, U, &p->tx, timeout_us), WF_OK);
    CHECK_ST(wf_link_watch_init(&p->wrx, endpoint, U, &p->rx, timeout_us), WF_OK);
    p->beat_tx = p->beat_rx = p->read_rx = true;
}

static void pair_step(uds_pair *p)
{
    uint8_t frame[MAX_FRAME];
    size_t len = 0u;
    if (p->data_tx) {
        memset(frame, 0x5a, sizeof(frame));
        (void)U->try_send(&p->tx, frame, WF_FRAME_HEADER_BYTES);
    }
    while (p->read_rx && U->try_recv(&p->rx, frame, sizeof(frame), &len) == WF_OK) {
        CHECK_EQ(len, WF_FRAME_HEADER_BYTES);   /* control records never reach the caller */
        p->frames_read++;
    }
    const uint64_t now = wf_now_us();
    if (p->beat_tx) {
        (void)wf_link_watch_tick(&p->wtx, now);
    }
    if (p->beat_rx) {
        (void)wf_link_watch_tick(&p->wrx, now);
    }
}

/* Step the pair until `w` is in `want` (or timeout); returns its state. */
static wf_peer_state pair_until(uds_pair *p, wf_link_watch *w, wf_peer_state want, uint64_t timeout_us)
{
    const uint64_t until = wf_now_us() + timeout_us;
    wf_peer_state st;
    for (;;) {
        pair_step(p);
        st = (wf_peer_state)__atomic_load_n(&w->state, __ATOMIC_ACQUIRE);
        if (st == want || wf_now_us() >= until) {
            return st;
        }
        wf_sleep_us(5000u);
    }
}

static void pair_close(uds_pair *p)
{
    CHECK_ST(U->release(&p->rx), WF_OK);
    CHECK_ST(U->release(&p->tx), WF_OK);
}

static void test_uds_hung_peer_is_lost_and_comes_back(void)
{
    static uds_pair p;
    wf_link_watch_stats ws;
    pair_open(&p, "r20.uds.hung", TIMEOUT_US);
    CHECK_EQ(wf_link_watch_tick(&p.wtx, wf_now_us()), WF_PEER_WAITING);   /* connected, no beat yet */
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);

    /* the receiver hangs (neither beats nor reads) but stays connected: lost after the timeout */
    p.beat_rx = p.read_rx = false;
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_LOST, 3000000u), WF_PEER_LOST);
    (void)pair_until(&p, &p.wtx, WF_PEER_ALIVE, 2u * TIMEOUT_US);   /* stays lost */
    wf_link_watch_get_stats(&p.wtx, wf_now_us(), &ws);
    CHECK_EQ(ws.state, WF_PEER_LOST);
    CHECK_EQ(ws.peer_lost, 1);
    CHECK(ws.last_seen_age_us > TIMEOUT_US);
    /* it runs again */
    p.beat_rx = p.read_rx = true;
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    wf_link_watch_get_stats(&p.wtx, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_back, 1);
    CHECK_EQ(ws.peer_lost, 1);

    /* the sender hangs while the receiver keeps reading: lost after the timeout, then back */
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    p.beat_tx = false;
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_LOST, 3000000u), WF_PEER_LOST);
    p.beat_tx = true;
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    wf_link_watch_get_stats(&p.wrx, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 1);
    CHECK_EQ(ws.peer_back, 1);

    /* a sender that sends data is alive even when its main thread does not tick */
    p.beat_tx = false;
    p.data_tx = true;
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_LOST, 4u * TIMEOUT_US), WF_PEER_ALIVE);
    CHECK(p.frames_read > 0u);
    p.data_tx = false;
    p.beat_tx = true;

    /* the sender's data path is unaffected: no control record was handed over, none counted */
    wf_transport_stats ts;
    CHECK_ST(U->stats(&p.rx, &ts), WF_OK);
    CHECK_EQ(ts.received, p.frames_read);
    CHECK_EQ(ts.malformed, 0);
    CHECK_ST(U->stats(&p.tx, &ts), WF_OK);
    CHECK_EQ(ts.sent, p.frames_read);
    CHECK_EQ(ts.malformed, 0);

    /* an orderly close by the sender is not a loss */
    CHECK_ST(U->stop(&p.tx), WF_OK);
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_CLOSED, 1000000u), WF_PEER_CLOSED);
    wf_link_watch_get_stats(&p.wrx, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 1);
    pair_close(&p);
}

static void test_uds_orderly_close_by_the_receiver(void)
{
    static uds_pair p;
    pair_open(&p, "r20.uds.close", TIMEOUT_US);
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    /* queued data the receiver never reads: it gets ECONNRESET ahead of the goodbye */
    p.data_tx = true;
    p.read_rx = false;
    pair_step(&p);
    p.data_tx = false;
    p.beat_rx = false;
    CHECK_ST(U->stop(&p.rx), WF_OK);
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_CLOSED, 1000000u), WF_PEER_CLOSED);
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&p.wtx, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 0);
    /* the receiver starts again: the sender, idle, takes the new connection up itself */
    CHECK_ST(U->start(&p.rx), WF_OK);
    p.beat_rx = p.read_rx = true;
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    wf_link_watch_get_stats(&p.wtx, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 0);
    CHECK_EQ(ws.peer_back, 0);   /* back from closed, not from lost */
    /* this end stopped: its own watch reports closed */
    CHECK_ST(U->stop(&p.tx), WF_OK);
    CHECK_EQ(pair_until(&p, &p.wtx, WF_PEER_CLOSED, 1000000u), WF_PEER_CLOSED);
    pair_close(&p);
}

static void test_uds_backlog_is_no_verdict(void)
{
    static uds_pair p;
    pair_open(&p, "r20.uds.backlog", TIMEOUT_US);
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_ALIVE, 2000000u), WF_PEER_ALIVE);
    /* the receiver's data path stalls (its pool is full) with records waiting, and the sender
     * stops: the beats it sent are still in the socket, so the receiver gives no verdict */
    p.data_tx = true;
    p.read_rx = false;
    pair_step(&p);
    p.data_tx = false;
    p.beat_tx = false;
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_LOST, 4u * TIMEOUT_US), WF_PEER_ALIVE);
    /* once it reads again, the silence counts */
    p.read_rx = true;
    CHECK_EQ(pair_until(&p, &p.wrx, WF_PEER_LOST, 3000000u), WF_PEER_LOST);
    pair_close(&p);
}

static void test_uds_control_records_are_reserved(void)
{
    static uds_pair p;
    pair_open(&p, "r20.uds.ctrl", TIMEOUT_US);
    uint8_t rec[8], got[MAX_FRAME];
    size_t len = 0u;
    /* an 8-byte frame that would read as a beat is refused; any other short frame passes */
    wf_wr_u32le(rec, 0x57464842u);
    wf_wr_u32le(rec + 4, ~0x57464842u);
    CHECK_ST(U->try_send(&p.tx, rec, sizeof(rec)), WF_INVALID);
    wf_wr_u32le(rec + 4, 0x57464842u);
    CHECK_ST(U->try_send(&p.tx, rec, sizeof(rec)), WF_OK);
    CHECK_ST(U->try_recv(&p.rx, got, sizeof(got), &len), WF_OK);
    CHECK_EQ(len, 8);
    CHECK(memcmp(got, rec, 8u) == 0);
    uint64_t beat = 0u;
    CHECK_ST(U->heartbeat(NULL, &beat), WF_INVALID);
    CHECK_ST(U->heartbeat(&p.tx, NULL), WF_INVALID);
    pair_close(&p);
    CHECK_ST(U->heartbeat(&p.tx, &beat), WF_INVALID);   /* released */
}

/* heartbeat() runs on the thread in wf_app_wait while the data path runs on others: every
 * frame still arrives once and in order, and neither end is reported lost (TSan build). */
#define CC_FRAMES 20000u
static uds_pair g_cc;
static _Atomic bool g_cc_stop;
static _Atomic uint32_t g_cc_sent, g_cc_got, g_cc_bad;

static void *cc_sender(void *arg)
{
    (void)arg;
    uint8_t frame[MAX_FRAME];
    memset(frame, 0xa5, sizeof(frame));
    for (uint32_t n = 0u; n < CC_FRAMES && !atomic_load(&g_cc_stop);) {
        wf_wr_u32le(frame, n);
        if (U->try_send(&g_cc.tx, frame, 32u) == WF_OK) {
            n++;
            atomic_fetch_add(&g_cc_sent, 1u);
        } else {
            wf_sleep_us(50u);
        }
    }
    return NULL;
}

static void *cc_receiver(void *arg)
{
    (void)arg;
    uint8_t frame[MAX_FRAME];
    size_t len = 0u;
    for (uint32_t expect = 0u; expect < CC_FRAMES && !atomic_load(&g_cc_stop);) {
        if (U->try_recv(&g_cc.rx, frame, sizeof(frame), &len) == WF_OK) {
            if (len != 32u || wf_rd_u32le(frame) != expect) {
                atomic_fetch_add(&g_cc_bad, 1u);
            }
            expect++;
            atomic_fetch_add(&g_cc_got, 1u);
        } else {
            wf_sleep_us(50u);
        }
    }
    return NULL;
}

static void test_uds_heartbeat_alongside_the_data_path(void)
{
    pair_open(&g_cc, "r20.uds.threads", TIMEOUT_US);
    pthread_t a, b;
    CHECK(pthread_create(&a, NULL, cc_sender, NULL) == 0);
    CHECK(pthread_create(&b, NULL, cc_receiver, NULL) == 0);
    const uint64_t until = wf_now_us() + 20000000u;
    while (atomic_load(&g_cc_got) < CC_FRAMES && wf_now_us() < until) {
        const uint64_t now = wf_now_us();
        (void)wf_link_watch_tick(&g_cc.wtx, now);
        (void)wf_link_watch_tick(&g_cc.wrx, now);
        wf_sleep_us(1000u);
    }
    atomic_store(&g_cc_stop, true);
    (void)pthread_join(a, NULL);
    (void)pthread_join(b, NULL);
    CHECK_EQ(atomic_load(&g_cc_sent), CC_FRAMES);
    CHECK_EQ(atomic_load(&g_cc_got), CC_FRAMES);
    CHECK_EQ(atomic_load(&g_cc_bad), 0);
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&g_cc.wtx, wf_now_us(), &ws);
    CHECK_EQ(ws.state, WF_PEER_ALIVE);
    CHECK_EQ(ws.peer_lost, 0);
    wf_link_watch_get_stats(&g_cc.wrx, wf_now_us(), &ws);
    CHECK_EQ(ws.state, WF_PEER_ALIVE);
    CHECK_EQ(ws.peer_lost, 0);
    CHECK(ws.beats_seen > 0u);
    wf_transport_stats ts;
    CHECK_ST(U->stats(&g_cc.rx, &ts), WF_OK);
    CHECK_EQ(ts.received, CC_FRAMES);
    CHECK_EQ(ts.malformed, 0);
    pair_close(&g_cc);
}

/* A child process runs one end of a unix_socket link until it is killed: it ticks its
 * heartbeat and, as the receiver, reads. */
static int child_uds_end(const char *endpoint, bool sender)
{
    static wf_transport_state s;
    wf_transport_config c = config(endpoint, sender, sender);
    if (U->init(&s, &c) != WF_OK) {
        return 2;
    }
    for (;;) {
        uint64_t ignored = 0u;
        uint8_t frame[MAX_FRAME];
        size_t len = 0u;
        (void)U->heartbeat(&s, &ignored);
        if (!sender) {
            while (U->try_recv(&s, frame, sizeof(frame), &len) == WF_OK) {
            }
        }
        wf_sleep_us(5000u);
    }
}

static pid_t spawn_uds_end(const char *endpoint, bool sender)
{
    fflush(NULL);
    pid_t pid = fork();
    if (pid == 0) {
        _exit(child_uds_end(endpoint, sender));
    }
    return pid;
}

static void kill_child(pid_t pid)
{
    CHECK_EQ(kill(pid, SIGKILL), 0);
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFSIGNALED(status));
}

/* Tick registered watches (and read `rx` when non-NULL) until `w` is in `want`. */
static wf_peer_state tick_all_until(wf_link_watch *w, void *rx, wf_peer_state want, uint64_t timeout_us)
{
    const uint64_t until = wf_now_us() + timeout_us;
    wf_link_watch_stats ws;
    for (;;) {
        if (rx != NULL) {
            uint8_t frame[MAX_FRAME];
            size_t len = 0u;
            while (U->try_recv(rx, frame, sizeof(frame), &len) == WF_OK) {
            }
        }
        wf_link_watch_tick_all(wf_now_us());
        wf_link_watch_get_stats(w, wf_now_us(), &ws);
        if (ws.state == want || wf_now_us() >= until) {
            return ws.state;
        }
        wf_sleep_us(5000u);
    }
}

static void test_uds_killed_receiver_is_lost_at_once_and_comes_back(void)
{
    static wf_transport_state tx;
    wf_transport_config tc = config("r20.uds.kill_rx", true, true);
    CHECK_ST(U->init(&tx, &tc), WF_OK);   /* listens */
    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.uds.kill_rx", U, &tx, LONG_TIMEOUT_US), WF_OK);
    CHECK_ST(wf_link_watch_register(&w), WF_OK);
    wf_link_watch_stats ws;
    for (uint32_t round = 1u; round <= 2u; round++) {
        pid_t pid = spawn_uds_end("r20.uds.kill_rx", false);
        CHECK(pid > 0);
        /* the sender sends nothing: its heartbeat alone accepts the (new) receiver */
        CHECK_EQ(tick_all_until(&w, NULL, WF_PEER_ALIVE, 10000000u), WF_PEER_ALIVE);
        wf_link_watch_get_stats(&w, wf_now_us(), &ws);
        CHECK_EQ(ws.peer_back, round - 1u);
        kill_child(pid);
        const uint64_t t0 = wf_now_us();
        CHECK_EQ(tick_all_until(&w, NULL, WF_PEER_LOST, 5000000u), WF_PEER_LOST);
        CHECK(wf_now_us() - t0 < 5000000u);   /* the hang-up, not the 30 s timeout */
        wf_link_watch_get_stats(&w, wf_now_us(), &ws);
        CHECK_EQ(ws.peer_lost, round);
        /* stays lost while nobody connects */
        CHECK_EQ(tick_all_until(&w, NULL, WF_PEER_ALIVE, 100000u), WF_PEER_LOST);
    }
    wf_transport_stats ts;
    CHECK_ST(U->stats(&tx, &ts), WF_OK);
    CHECK_EQ(ts.resets, 1);   /* the second receiver */
    wf_link_watch_unregister(&w);
    CHECK_ST(U->release(&tx), WF_OK);
}

static void test_uds_killed_sender_is_lost_at_once(void)
{
    static wf_transport_state rx;
    pid_t pid = spawn_uds_end("r20.uds.kill_tx", true);
    CHECK(pid > 0);
    wf_transport_config rc = config("r20.uds.kill_tx", false, false);
    CHECK_ST(U->init(&rx, &rc), WF_OK);
    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.uds.kill_tx", U, &rx, LONG_TIMEOUT_US), WF_OK);
    CHECK_ST(wf_link_watch_register(&w), WF_OK);
    CHECK_EQ(tick_all_until(&w, &rx, WF_PEER_ALIVE, 10000000u), WF_PEER_ALIVE);
    kill_child(pid);
    CHECK_EQ(tick_all_until(&w, &rx, WF_PEER_LOST, 5000000u), WF_PEER_LOST);
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 1);
    /* the receiver's data path saw the end of the stream too */
    uint8_t frame[MAX_FRAME];
    size_t len = 0u;
    CHECK_ST(U->try_recv(&rx, frame, sizeof(frame), &len), WF_UNAVAILABLE);
    /* not reported twice while the sender is away */
    CHECK_EQ(tick_all_until(&w, &rx, WF_PEER_ALIVE, 100000u), WF_PEER_LOST);
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.peer_lost, 1);
    wf_link_watch_unregister(&w);
    CHECK_ST(U->release(&rx), WF_OK);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_hung_peer_is_lost_and_comes_back);
    RUN(test_killed_peer_process_is_lost);
    RUN(test_transport_without_heartbeat);
    RUN(test_uds_hung_peer_is_lost_and_comes_back);
    RUN(test_uds_orderly_close_by_the_receiver);
    RUN(test_uds_backlog_is_no_verdict);
    RUN(test_uds_control_records_are_reserved);
    RUN(test_uds_heartbeat_alongside_the_data_path);
    RUN(test_uds_killed_receiver_is_lost_at_once_and_comes_back);
    RUN(test_uds_killed_sender_is_lost_at_once);
    wf_runtime_shutdown();
    return wf_test_finish("test_peer_liveness");
}
