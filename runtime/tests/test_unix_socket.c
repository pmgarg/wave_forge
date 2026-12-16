/* wf_transport_unix_socket: connect/accept order, frames in both record sizes, empty,
 * peer loss and reconnect, abstract and filesystem addresses. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#include "wf_test.h"

#define MAX_FRAME 512u
static const wf_transport_v1 *const T = &wf_transport_unix_socket;

static size_t make_frame(uint8_t *frame, uint32_t n, size_t len)
{
    wf_wr_u32le(frame, n);
    for (size_t i = 4; i < len; i++) {
        frame[i] = (uint8_t)(n * 17u + i);
    }
    return len;
}

static bool frame_ok(const uint8_t *frame, size_t len, uint32_t n, size_t expect_len)
{
    uint8_t expect[MAX_FRAME];
    (void)make_frame(expect, n, expect_len);
    return len == expect_len && memcmp(frame, expect, len) == 0;
}

static void exercise(const char *endpoint, const wf_unix_socket_config *plugin)
{
    wf_transport_state tx, rx;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    /* the receiver owns (listens); the sender connects */
    wf_transport_config rc = { .endpoint = endpoint, .max_frame_bytes = MAX_FRAME, .queue_depth = 8,
                               .sender = false, .owner = true, .plugin_config = plugin };
    wf_transport_config tc = rc;
    tc.sender = true;
    tc.owner = false;

    CHECK_ST(T->init(&tx, &tc), WF_OK);
    CHECK_ST(T->start(&tx), WF_UNAVAILABLE); /* nobody listens yet */
    CHECK_ST(T->try_send(&tx, frame, 32u), WF_UNAVAILABLE);
    CHECK_ST(T->init(&rx, &rc), WF_OK);
    CHECK_ST(T->start(&rx), WF_UNAVAILABLE); /* listening, nobody connected yet */
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    CHECK_ST(T->start(&tx), WF_OK);
    CHECK_ST(T->start(&rx), WF_OK);
    CHECK_ST(T->start(&rx), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    static const size_t sizes[] = { WF_FRAME_HEADER_BYTES, 100u, MAX_FRAME, 25u };
    for (uint32_t n = 0; n < 4u; n++) {
        CHECK_ST(T->try_send(&tx, frame, make_frame(frame, n, sizes[n])), WF_OK);
    }
    for (uint32_t n = 0; n < 4u; n++) {
        CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
        CHECK(frame_ok(got, len, n, sizes[n])); /* record boundaries are preserved */
    }
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);
    CHECK_ST(T->try_send(&tx, frame, MAX_FRAME + 1u), WF_TOO_SMALL);
    CHECK_ST(T->try_send(&tx, frame, make_frame(frame, 9u, 200u)), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, 50u, &len), WF_TOO_SMALL); /* too long for the buffer: discarded */
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    /* nonblocking send: with nobody reading, the socket buffer fills and send reports FULL */
    uint32_t accepted = 0;
    wf_status st = WF_OK;
    for (uint32_t n = 0; n < 100000u; n++) {
        st = T->try_send(&tx, frame, make_frame(frame, n, MAX_FRAME));
        if (st != WF_OK) {
            break;
        }
        accepted++;
    }
    CHECK_ST(st, WF_FULL);
    CHECK(accepted > 0u);
    uint32_t drained = 0, bad = 0;
    while (T->try_recv(&rx, got, sizeof(got), &len) == WF_OK) {
        if (!frame_ok(got, len, drained, MAX_FRAME)) {
            bad++;
        }
        drained++;
    }
    CHECK_EQ(drained, accepted);
    CHECK_EQ(bad, 0);

    /* the sender goes away: the receiver sees UNAVAILABLE and accepts a new connection */
    CHECK_ST(T->try_send(&tx, frame, make_frame(frame, 5u, 64u)), WF_OK);
    CHECK_ST(T->release(&tx), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK); /* what was sent before still arrives */
    CHECK(frame_ok(got, len, 5u, 64u));
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    CHECK_ST(T->init(&tx, &tc), WF_OK);
    CHECK_ST(T->try_send(&tx, frame, make_frame(frame, 6u, 64u)), WF_OK); /* connects on first use */
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 6u, 64u));

    /* the receiver goes away: the sender sees UNAVAILABLE */
    CHECK_ST(T->release(&rx), WF_OK);
    st = WF_OK;
    for (uint32_t n = 0; n < 4u && st == WF_OK; n++) {
        st = T->try_send(&tx, frame, make_frame(frame, n, 64u));
    }
    CHECK_ST(st, WF_UNAVAILABLE);
    wf_transport_stats stats;
    CHECK_ST(T->stats(&tx, &stats), WF_OK);
    CHECK(stats.unavailable >= 1u);
    CHECK_ST(T->release(&tx), WF_OK);
}

static void test_abstract(void)
{
    exercise("t.uds.abstract", NULL);
    wf_unix_socket_config none = { .directory = NULL };
    exercise("t.uds.abstract2", &none);
}

static void test_filesystem(void)
{
    char dir[] = "/tmp/wfuds.XXXXXX";
    CHECK(mkdtemp(dir) != NULL);
    wf_unix_socket_config cfg = { .directory = dir };
    exercise("t.uds.path", &cfg);
    /* the owner removed its socket file, so the directory is empty again */
    CHECK_EQ(rmdir(dir), 0);
}

static void test_validation(void)
{
    wf_transport_state s;
    wf_transport_config bad = { .endpoint = NULL, .max_frame_bytes = MAX_FRAME, .queue_depth = 8 };
    CHECK_ST(T->init(&s, &bad), WF_INVALID);
    memset(&s, 0, sizeof(s));
    CHECK_ST(T->start(&s), WF_INVALID);
    CHECK(T->abi_version == WF_RUNTIME_ABI);
    CHECK(T->state_bytes <= WF_TRANSPORT_STATE_MAX_BYTES);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_validation);
    RUN(test_abstract);
    RUN(test_filesystem);
    wf_runtime_shutdown();
    return wf_test_finish("test_unix_socket");
}
