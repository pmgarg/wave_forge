/* R20: peer liveness on shm_ring links. A peer whose heartbeat stops while it is still
 * attached (a process killed with SIGKILL, or hung) is reported PEER_LOST after the
 * configured timeout and counted once; a peer that closes the link in an orderly way is
 * CLOSED, not lost; a peer that beats again is ALIVE again (peer_back). */
#define _GNU_SOURCE
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf_test.h"

#define MAX_FRAME 64u
#define TIMEOUT_US 200000u
static const wf_transport_v1 *const T = &wf_transport_shm_ring;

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

static void test_unsupported_transport(void)
{
    static wf_transport_state u;
    wf_link_watch w;
    CHECK_ST(wf_link_watch_init(&w, "r20.uds", &wf_transport_unix_socket, &u, 0u), WF_OK);
    CHECK_EQ(wf_link_watch_tick(&w, wf_now_us()), WF_PEER_UNSUPPORTED);
    wf_link_watch_stats ws;
    wf_link_watch_get_stats(&w, wf_now_us(), &ws);
    CHECK_EQ(ws.timeout_us, (uint64_t)WF_PEER_TIMEOUT_MS_DEFAULT * 1000u);
    CHECK(strcmp(wf_peer_state_str(WF_PEER_LOST), "peer_lost") == 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_hung_peer_is_lost_and_comes_back);
    RUN(test_killed_peer_process_is_lost);
    RUN(test_unsupported_transport);
    wf_runtime_shutdown();
    return wf_test_finish("test_peer_liveness");
}
