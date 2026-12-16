/* An RTOS domain and a Linux domain talking over shared-memory rings.
 *
 * This one source builds two programs:
 *   - WF_TEST_ROLE_NODE: linked with the FreeRTOS-simulator platform. A context task
 *     polls an ingress from a timer, answers every request over a REMOTE connection,
 *     and a second timer keeps time. wf_main returns when asked to stop.
 *   - otherwise: a plain Linux process (the driver, and the CTest test). It starts the
 *     node, sends requests as raw frames, checks every response frame, and checks that
 *     the node exits cleanly, both on a stop request and on SIGTERM.
 */
#define _GNU_SOURCE
#include <stdatomic.h>

#include "fake_transport.h" /* for the test message and its codec only */
#include "wf_test.h"

#define REQUESTS 20000u
#define RING_DEPTH 32u
#define MAX_FRAME (WF_FRAME_HEADER_BYTES + TEST_MSG_WIRE)
#define STOP_SEQ 0xFFFFFFF0u
#define RESPONSE_OFFSET 1000000u

#ifdef WF_TEST_ROLE_NODE
/* ===================== the FreeRTOS side ===================== */

TEST_STACK(g_stacks, 1);
static wf_context g_ctx;
static wf_event g_queue[64];
static wf_transport_state g_req_state, g_rsp_state;
static wf_ingress g_ingress;
static wf_conn g_rsp;
static wf_timer g_poll, g_beat;
static WF_ALIGNAS(16) unsigned char g_in_pool[WF_POOL_STORAGE_BYTES(sizeof(test_msg), RING_DEPTH)];
static WF_ALIGNAS(16) unsigned char g_out_pool[WF_POOL_STORAGE_BYTES(sizeof(test_msg), RING_DEPTH)];
static uint8_t g_in_scratch[MAX_FRAME], g_out_scratch[MAX_FRAME];
static wf_app g_app = { .name = "node" };
static _Atomic uint32_t g_handled, g_bad, g_beats, g_send_full;

static void on_request(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    const test_msg *req = msg;
    if (!wf_context_is_current(&g_ctx)) {
        atomic_fetch_add(&g_bad, 1u);
    }
    if (req->seq == STOP_SEQ) {
        wf_app_request_stop(&g_app);
        return;
    }
    if (!test_msg_ok(req) || req->seq != atomic_load(&g_handled)) {
        atomic_fetch_add(&g_bad, 1u);
    }
    atomic_fetch_add(&g_handled, 1u);
    void *loan = NULL;
    wf_status st;
    while ((st = wf_conn_loan(&g_rsp, &loan)) == WF_FULL) {
        atomic_fetch_add(&g_send_full, 1u); /* the Linux side is behind: wait a tick */
        wf_sleep_us(100u);
    }
    if (st != WF_OK) {
        atomic_fetch_add(&g_bad, 1u);
        return;
    }
    test_msg_fill(loan, req->seq + RESPONSE_OFFSET);
    if (wf_conn_commit(&g_rsp, loan) != WF_OK) {
        atomic_fetch_add(&g_bad, 1u);
    }
}

static void on_beat(void *instance, void *msg, uint64_t now_us)
{
    (void)instance;
    (void)msg;
    (void)now_us;
    atomic_fetch_add(&g_beats, 1u);
}

int wf_main(int argc, char **argv)
{
    bool idle = (argc > 1 && strcmp(argv[1], "idle") == 0);
    CHECK_ST(wf_runtime_init(), WF_OK);

    wf_transport_config req_cfg = { .endpoint = "fr.req", .max_frame_bytes = MAX_FRAME, .queue_depth = RING_DEPTH,
                                    .sender = false, .owner = false };
    wf_transport_config rsp_cfg = { .endpoint = "fr.rsp", .max_frame_bytes = MAX_FRAME, .queue_depth = RING_DEPTH,
                                    .sender = true, .owner = true };
    CHECK_ST(wf_transport_shm_ring.init(&g_req_state, &req_cfg), WF_OK);
    CHECK_ST(wf_transport_shm_ring.init(&g_rsp_state, &rsp_cfg), WF_OK);

    wf_context_config ccfg = { .name = "node", .priority = 50, .stack = g_stacks[0], .stack_bytes = TEST_STACK_BYTES,
                               .queue_storage = g_queue, .queue_capacity = 64, .strict_heap = true };
    CHECK_ST(wf_context_init(&g_ctx, &ccfg), WF_OK);
    wf_ingress_config icfg = { .name = "req", .transport = &wf_transport_shm_ring, .transport_state = &g_req_state,
                               .decode = test_msg_decode, .msg_bytes = sizeof(test_msg),
                               .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                               .queue_depth = RING_DEPTH, .pool_storage = g_in_pool,
                               .pool_storage_bytes = sizeof(g_in_pool), .overflow = WF_OVF_RETURN_FULL,
                               .dst_ctx = &g_ctx, .dst_handler = on_request, .frame_scratch = g_in_scratch };
    wf_conn_config rcfg = { .name = "rsp", .kind = WF_CONN_REMOTE, .overflow = WF_OVF_RETURN_FULL,
                            .msg_bytes = sizeof(test_msg), .queue_depth = RING_DEPTH, .pool_storage = g_out_pool,
                            .pool_storage_bytes = sizeof(g_out_pool), .transport = &wf_transport_shm_ring,
                            .transport_state = &g_rsp_state, .encode = test_msg_encode,
                            .max_wire_bytes = TEST_MSG_WIRE, .type_hash32 = TEST_MSG_HASH,
                            .frame_scratch = g_out_scratch };
    CHECK_ST(wf_ingress_init(&g_ingress, &icfg), WF_OK);
    CHECK_ST(wf_conn_init(&g_rsp, &rcfg), WF_OK);
    wf_timer_config poll = { .name = "poll", .period_us = 500u, .overrun = WF_OVERRUN_SKIP,
                             .fn = wf_ingress_poll_handler, .instance = &g_ingress };
    wf_timer_config beat = { .name = "beat", .period_us = 1000u, .overrun = WF_OVERRUN_COALESCE, .fn = on_beat };
    CHECK_ST(wf_timer_init(&g_poll, &g_ctx, &poll), WF_OK);
    CHECK_ST(wf_timer_init(&g_beat, &g_ctx, &beat), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    CHECK_ST(wf_timer_start(&g_poll), WF_OK);
    CHECK_ST(wf_timer_start(&g_beat), WF_OK);

    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_app_wait(&g_app, 60000u), WF_OK);
    uint64_t ran_us = wf_now_us() - t0;
    wf_wait_reason reason = wf_app_wait_reason();

    CHECK_ST(wf_timer_stop(&g_poll), WF_OK);
    CHECK_ST(wf_timer_stop(&g_beat), WF_OK);
    CHECK_ST(wf_context_stop(&g_ctx, 2000000u), WF_OK);
    (void)wf_conn_flush(&g_rsp);

    wf_ingress_stats is;
    wf_conn_stats cs;
    wf_context_stats xs;
    wf_ingress_get_stats(&g_ingress, &is);
    wf_conn_get_stats(&g_rsp, &cs);
    wf_context_get_stats(&g_ctx, &xs);
    uint32_t beats = atomic_load(&g_beats);
    wf_log("node: reason=%d handled=%u received=%llu sent=%llu send_full=%u beats=%u in %llu ms "
           "timer_overruns=%llu queue_high_water=%u max_handler_us=%llu",
           (int)reason, atomic_load(&g_handled), (unsigned long long)is.received, (unsigned long long)cs.sent,
           atomic_load(&g_send_full), beats, (unsigned long long)(ran_us / 1000u),
           (unsigned long long)xs.timer_overruns, xs.queue_high_water, (unsigned long long)xs.max_handler_us);
    CHECK_EQ(atomic_load(&g_bad), 0);
    if (idle) {
        CHECK_EQ(reason, WF_WAIT_SIGNAL); /* the driver sent SIGTERM */
        CHECK_EQ(atomic_load(&g_handled), 0);
    } else {
        CHECK_EQ(reason, WF_WAIT_STOP_REQUESTED);
        CHECK_EQ(atomic_load(&g_handled), REQUESTS);
        CHECK_EQ(is.received, REQUESTS + 1u);
        CHECK_EQ(is.delivered, REQUESTS + 1u);
        CHECK_EQ(is.malformed, 0);
        CHECK_EQ(is.version_mismatch, 0);
        CHECK_EQ(is.seq_gaps, 0);
        CHECK_EQ(is.dropped, 0);
        CHECK_EQ(cs.sent, REQUESTS);
        CHECK_EQ(cs.dropped, 0);
        CHECK_EQ(cs.errors, 0);
    }
    /* the 1 ms timer kept running next to the traffic: fired or accounted for every period */
    CHECK(beats > 0u);
    CHECK((uint64_t)beats + wf_timer_missed(&g_beat) + 5u >= ran_us / 1000u);
    CHECK((uint64_t)beats <= ran_us / 1000u + wf_timer_missed(&g_beat) + 5u);
    CHECK_ST(wf_transport_shm_ring.release(&g_req_state), WF_OK);
    CHECK_ST(wf_transport_shm_ring.release(&g_rsp_state), WF_OK);
    wf_runtime_shutdown();
    return wf_test_finish(idle ? "freertos_node(idle)" : "freertos_node");
}

#else
/* ===================== the Linux side ===================== */
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

static const wf_transport_v1 *const T = &wf_transport_shm_ring;
static wf_transport_state g_req, g_rsp;

static pid_t spawn_node(const char *path, const char *mode)
{
    pid_t pid = fork();
    if (pid == 0) {
        if (mode != NULL) {
            execl(path, path, mode, (char *)NULL);
        } else {
            execl(path, path, (char *)NULL);
        }
        _exit(127);
    }
    return pid;
}

static int wait_exit(pid_t pid, uint64_t timeout_us)
{
    uint64_t until = wf_now_us() + timeout_us;
    int status = 0;
    for (;;) {
        pid_t r = waitpid(pid, &status, WNOHANG);
        if (r == pid) {
            return WIFEXITED(status) ? WEXITSTATUS(status) : 1000 + (WIFSIGNALED(status) ? WTERMSIG(status) : 0);
        }
        if (r < 0 || wf_now_us() > until) {
            (void)kill(pid, SIGKILL);
            (void)waitpid(pid, &status, 0);
            return -1;
        }
        wf_sleep_us(2000u);
    }
}

static void open_links(void)
{
    wf_transport_config req_cfg = { .endpoint = "fr.req", .max_frame_bytes = MAX_FRAME, .queue_depth = RING_DEPTH,
                                    .sender = true, .owner = true };
    wf_transport_config rsp_cfg = { .endpoint = "fr.rsp", .max_frame_bytes = MAX_FRAME, .queue_depth = RING_DEPTH,
                                    .sender = false, .owner = false };
    CHECK_ST(T->init(&g_req, &req_cfg), WF_OK);
    CHECK_ST(T->init(&g_rsp, &rsp_cfg), WF_OK);
}

static void close_links(void)
{
    CHECK_ST(T->release(&g_req), WF_OK);
    CHECK_ST(T->release(&g_rsp), WF_OK);
}

static size_t request_frame(uint8_t *frame, uint32_t wire_seq, uint32_t msg_seq)
{
    test_msg m;
    size_t len = 0;
    test_msg_fill(&m, msg_seq);
    (void)test_msg_encode(&m, frame + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &len);
    wf_wr_u32le(frame, TEST_MSG_HASH);
    wf_wr_u32le(frame + 4, wire_seq);
    wf_wr_u32le(frame + 8, (uint32_t)len);
    wf_wr_u32le(frame + 12, 0u);
    wf_wr_u64le(frame + 16, wf_now_us());
    return WF_FRAME_HEADER_BYTES + len;
}

static const char *g_node_path;

static void test_exchange(void)
{
    open_links();
    pid_t pid = spawn_node(g_node_path, NULL);
    CHECK(pid > 0);
    CHECK_ST(wf_transport_wait_ready(T, &g_req, 20u * 1000000u), WF_OK);
    CHECK_ST(wf_transport_wait_ready(T, &g_rsp, 20u * 1000000u), WF_OK);

    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    uint32_t sent = 0, received = 0, bad = 0;
    size_t pending_len = 0;
    uint64_t t0 = wf_now_us(), deadline = t0 + 90u * 1000000u, worst_us = 0;
    while (received < REQUESTS && wf_now_us() < deadline) {
        bool progress = false;
        if (sent < REQUESTS) {
            if (pending_len == 0u) {
                pending_len = request_frame(frame, sent, sent);
            }
            wf_status st = T->try_send(&g_req, frame, pending_len);
            if (st == WF_OK) {
                sent++;
                pending_len = 0u;
                progress = true;
            } else if (st != WF_FULL) {
                bad++;
                break;
            }
        }
        size_t len = 0;
        wf_status st = T->try_recv(&g_rsp, got, sizeof(got), &len);
        if (st == WF_OK) {
            /* the frame was built by wf_conn inside a FreeRTOS task: check all of it */
            test_msg m;
            uint64_t sent_at = wf_rd_u64le(got + 16), now = wf_now_us();
            if (len != MAX_FRAME || wf_rd_u32le(got) != TEST_MSG_HASH || wf_rd_u32le(got + 4) != received ||
                wf_rd_u32le(got + 8) != TEST_MSG_WIRE || (wf_rd_u32le(got + 12) & ~0x800003FFu) != 0u /* WINNF-TIME2: ns stamp flag + rest */ || sent_at > now ||
                test_msg_decode(got + WF_FRAME_HEADER_BYTES, TEST_MSG_WIRE, &m) != WF_OK || !test_msg_ok(&m) ||
                m.seq != received + RESPONSE_OFFSET) {
                bad++;
            } else if (now - sent_at > worst_us) {
                worst_us = now - sent_at; /* both processes read the same monotonic clock */
            }
            received++;
            progress = true;
        } else if (st != WF_EMPTY) {
            bad++;
            break;
        }
        if (!progress) {
            wf_sleep_us(100u);
        }
    }
    uint64_t took_ms = (wf_now_us() - t0) / 1000u;
    CHECK_EQ(sent, REQUESTS);
    CHECK_EQ(received, REQUESTS);
    CHECK_EQ(bad, 0);
    wf_log("driver: %u round trips in %llu ms, worst response transit %llu us", received,
           (unsigned long long)took_ms, (unsigned long long)worst_us);

    /* ask the node to stop; its exit code carries its own checks */
    size_t len = request_frame(frame, REQUESTS, STOP_SEQ);
    wf_status st;
    uint64_t until = wf_now_us() + 5000000u;
    while ((st = T->try_send(&g_req, frame, len)) == WF_FULL && wf_now_us() < until) {
        wf_sleep_us(500u);
    }
    CHECK_ST(st, WF_OK);
    CHECK_EQ(wait_exit(pid, 30u * 1000000u), 0);
    wf_transport_stats ts;
    CHECK_ST(T->stats(&g_rsp, &ts), WF_OK);
    CHECK_EQ(ts.received, REQUESTS);
    CHECK_EQ(ts.malformed, 0);
    close_links();
}

static void test_sigterm(void)
{
    open_links();
    pid_t pid = spawn_node(g_node_path, "idle");
    CHECK(pid > 0);
    /* both links up means the node's start-up task got through its wiring */
    CHECK_ST(wf_transport_wait_ready(T, &g_req, 20u * 1000000u), WF_OK);
    CHECK_ST(wf_transport_wait_ready(T, &g_rsp, 20u * 1000000u), WF_OK);
    wf_sleep_us(50000u);
    CHECK_EQ(kill(pid, SIGTERM), 0);
    CHECK_EQ(wait_exit(pid, 15u * 1000000u), 0); /* wf_main returned and the process exited with its value */
    close_links();
}

int wf_main(int argc, char **argv)
{
    CHECK_ST(wf_runtime_init(), WF_OK);
    if (argc < 2) {
        wf_log("usage: %s <path to the FreeRTOS node executable>", argv[0]);
        return 2;
    }
    g_node_path = argv[1];
    RUN(test_exchange);
    RUN(test_sigterm);
    wf_runtime_shutdown();
    return wf_test_finish("test_freertos_sim");
}
#endif
