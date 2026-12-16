/* wf_transport_shm_ring: peer not ready, full ring, order and content, geometry/ABI
 * mismatch, stale object (restarted owner), clean close, and two processes exchanging
 * 100000 frames with a content check. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf_test.h"

#define MAX_FRAME 128u
static const wf_transport_v1 *const T = &wf_transport_shm_ring;

static wf_transport_config config(const char *endpoint, bool sender, bool owner, uint32_t depth)
{
    wf_transport_config c = { .endpoint = endpoint, .max_frame_bytes = MAX_FRAME, .queue_depth = depth,
                              .sender = sender, .owner = owner };
    return c;
}

/* Frame content derived from its number, so the receiver can check every byte. */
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

static void test_handshake_and_full(void)
{
    wf_transport_state tx, rx;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    wf_transport_config tc = config("t.handshake", true, true, 4), rc = config("t.handshake", false, false, 4);
    CHECK(T->abi_version == WF_RUNTIME_ABI);
    CHECK(T->state_bytes <= WF_TRANSPORT_STATE_MAX_BYTES);

    /* the non-owner comes first: nothing to attach to yet */
    CHECK_ST(T->init(&rx, &rc), WF_OK);
    CHECK_ST(T->start(&rx), WF_UNAVAILABLE);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);

    CHECK_ST(T->init(&tx, &tc), WF_OK);
    CHECK_ST(T->start(&tx), WF_UNAVAILABLE); /* the owner is up, its peer has not attached */
    len = make_frame(frame, 0u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_UNAVAILABLE);

    CHECK_ST(T->start(&rx), WF_OK);
    CHECK_ST(T->start(&tx), WF_OK);
    CHECK_ST(T->start(&tx), WF_OK); /* start is idempotent */
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    /* wrong direction and oversized frames are refused */
    CHECK_ST(T->try_send(&rx, frame, 30u), WF_INVALID);
    CHECK_ST(T->try_recv(&tx, got, sizeof(got), &len), WF_INVALID);
    CHECK_ST(T->try_send(&tx, frame, MAX_FRAME + 1u), WF_TOO_SMALL);

    for (uint32_t n = 0; n < 4u; n++) {
        len = make_frame(frame, n);
        CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    }
    len = make_frame(frame, 4u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_FULL); /* queue_depth frames, not one more */
    CHECK_ST(T->try_send(&tx, frame, len), WF_FULL);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 0u));
    len = make_frame(frame, 4u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    for (uint32_t n = 1; n <= 4u; n++) {
        CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
        CHECK(frame_ok(got, len, n));
    }
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    /* a receive buffer that is too small discards that frame and says so */
    len = make_frame(frame, 100u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, 8u, &len), WF_TOO_SMALL);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    wf_transport_stats st;
    CHECK_ST(T->stats(&tx, &st), WF_OK);
    CHECK_EQ(st.sent, 6);
    CHECK_EQ(st.full, 2);
    CHECK_EQ(st.unavailable, 1);
    CHECK_EQ(st.high_water, 4);
    CHECK_ST(T->stats(&rx, &st), WF_OK);
    CHECK_EQ(st.received, 5);
    CHECK_EQ(st.malformed, 1);

    /* many laps around a small ring keep order and content */
    uint32_t lap_errors = 0;
    for (uint32_t n = 0; n < 4998u; n++) {
        len = make_frame(frame, n);
        if (T->try_send(&tx, frame, len) != WF_OK) {
            lap_errors++;
        }
        if ((n % 3u) == 2u) {
            for (uint32_t k = n - 2u; k <= n; k++) {
                if (T->try_recv(&rx, got, sizeof(got), &len) != WF_OK || !frame_ok(got, len, k)) {
                    lap_errors++;
                }
            }
        }
    }
    CHECK_EQ(lap_errors, 0);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);

    /* clean close by the owner: frames already written still arrive, then UNAVAILABLE */
    len = make_frame(frame, 7u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    CHECK_ST(T->stop(&tx), WF_OK);
    CHECK_ST(T->try_send(&tx, frame, len), WF_UNAVAILABLE);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 7u));
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    CHECK_ST(T->release(&tx), WF_OK);
    CHECK_ST(T->release(&rx), WF_OK);
    CHECK_ST(T->start(&rx), WF_INVALID); /* released state is not usable */
}

static void test_owner_receives(void)
{
    /* the other arrangement: the owner is the receiver */
    wf_transport_state tx, rx;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    wf_transport_config rc = config("t.owner_rx", false, true, 8), tc = config("t.owner_rx", true, false, 8);
    CHECK_ST(T->init(&rx, &rc), WF_OK);
    CHECK_ST(T->init(&tx, &tc), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    len = make_frame(frame, 1u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_OK); /* attaches by itself on first use */
    CHECK_ST(T->start(&rx), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 1u));
    /* the sender leaves cleanly after writing two more frames: the owner still gets them */
    for (uint32_t n = 2; n <= 3u; n++) {
        len = make_frame(frame, n);
        CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    }
    CHECK_ST(T->release(&tx), WF_OK);
    for (uint32_t n = 2; n <= 3u; n++) {
        CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
        CHECK(frame_ok(got, len, n));
    }
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    /* the sender comes back (a restarted peer process): counted as a reset, data flows again */
    CHECK_ST(T->init(&tx, &tc), WF_OK);
    CHECK_ST(T->start(&tx), WF_OK);
    len = make_frame(frame, 4u);
    CHECK_ST(T->try_send(&tx, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 4u));
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_EMPTY);
    wf_transport_stats st;
    CHECK_ST(T->stats(&rx, &st), WF_OK);
    CHECK_EQ(st.resets, 1);
    CHECK_ST(T->release(&tx), WF_OK);
    CHECK_ST(T->release(&rx), WF_OK);
}

static void test_mismatch(void)
{
    wf_transport_state owner, peer;
    wf_transport_config oc = config("t.mismatch", true, true, 8);
    CHECK_ST(T->init(&owner, &oc), WF_OK);

    wf_transport_config pc = config("t.mismatch", false, false, 8);
    pc.max_frame_bytes = MAX_FRAME + 8u; /* the two ends were generated from different models */
    CHECK_ST(T->init(&peer, &pc), WF_OK);
    CHECK_ST(T->start(&peer), WF_VERSION);
    uint8_t got[MAX_FRAME + 8u];
    size_t len = 0;
    CHECK_ST(T->try_recv(&peer, got, sizeof(got), &len), WF_VERSION);
    CHECK_ST(T->release(&peer), WF_OK);

    pc = config("t.mismatch", false, false, 16); /* different depth */
    CHECK_ST(T->init(&peer, &pc), WF_OK);
    CHECK_ST(T->start(&peer), WF_VERSION);
    CHECK_ST(T->release(&peer), WF_OK);

    pc = config("t.mismatch", true, false, 8); /* both ends want to send */
    CHECK_ST(T->init(&peer, &pc), WF_OK);
    CHECK_ST(T->start(&peer), WF_VERSION);
    CHECK_ST(T->release(&peer), WF_OK);
    CHECK_ST(T->start(&owner), WF_UNAVAILABLE); /* none of them counted as attached */

    /* an object written by another ABI of the runtime: patch the version field in place.
     * (the name mirrors wf_shm_ring.c: "/wf.<endpoint>.<WF_RUN_ID>") */
    char name[128];
    const char *run = getenv("WF_RUN_ID");
    int n = snprintf(name, sizeof(name), "/wf.t.mismatch.%s", (run != NULL && run[0] != '\0') ? run : "0");
    CHECK(n > 0 && (size_t)n < sizeof(name));
    int fd = shm_open(name, O_RDWR, 0);
    CHECK(fd >= 0);
    if (fd >= 0) {
        uint32_t *words = mmap(NULL, 64, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        CHECK(words != MAP_FAILED);
        if (words != MAP_FAILED) {
            CHECK_EQ(words[2], WF_RUNTIME_ABI); /* word 2 of the header is the runtime ABI */
            words[2] = WF_RUNTIME_ABI + 1u;
            pc = config("t.mismatch", false, false, 8);
            CHECK_ST(T->init(&peer, &pc), WF_OK);
            CHECK_ST(T->start(&peer), WF_VERSION);
            CHECK_ST(T->release(&peer), WF_OK);
            words[2] = WF_RUNTIME_ABI;
            CHECK_ST(T->init(&peer, &pc), WF_OK);
            CHECK_ST(T->start(&peer), WF_OK); /* and with the right ABI the same object is accepted */
            CHECK_ST(T->start(&owner), WF_OK);
            CHECK_ST(T->release(&peer), WF_OK);
            (void)munmap(words, 64);
        }
        (void)close(fd);
    }
    CHECK_ST(T->release(&owner), WF_OK);

    wf_transport_config bad = config(NULL, true, true, 8);
    CHECK_ST(T->init(&owner, &bad), WF_INVALID);
    bad = config("t.bad", true, true, 0);
    CHECK_ST(T->init(&owner, &bad), WF_INVALID);
}

/* An owner in its own process: creates the ring, sends frame 1 once its peer is attached,
 * then waits to be killed. It never releases, like a process that crashed. */
static int child_doomed_owner(void)
{
    wf_transport_state owner;
    wf_transport_config oc = config("t.stale", true, true, 4);
    uint8_t frame[MAX_FRAME];
    if (T->init(&owner, &oc) != WF_OK) {
        return 10;
    }
    if (wf_transport_wait_ready(T, &owner, 10u * 1000000u) != WF_OK) {
        return 11;
    }
    if (T->try_send(&owner, frame, make_frame(frame, 1u)) != WF_OK) {
        return 12;
    }
    for (;;) {
        (void)pause();
    }
}

static void test_stale_epoch(void)
{
    /* The owner process dies without cleaning up and a new one takes its place: the name
     * now refers to a new object with a new epoch. The peer is still mapped to the old one. */
    wf_transport_state new_owner, peer;
    uint8_t frame[MAX_FRAME], got[MAX_FRAME];
    size_t len = 0;
    wf_transport_config oc = config("t.stale", true, true, 4), pc = config("t.stale", false, false, 4);
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        _exit(child_doomed_owner());
    }
    CHECK_ST(T->init(&peer, &pc), WF_OK);
    CHECK_ST(wf_transport_wait_ready(T, &peer, 10u * 1000000u), WF_OK);
    wf_status st = WF_EMPTY;
    uint64_t until = wf_now_us() + 10000000u;
    while ((st = T->try_recv(&peer, got, sizeof(got), &len)) == WF_EMPTY && wf_now_us() < until) {
        wf_sleep_us(500u);
    }
    CHECK_ST(st, WF_OK);
    CHECK(frame_ok(got, len, 1u));

    /* while the first owner lives, the endpoint cannot be taken over */
    CHECK_ST(T->init(&new_owner, &oc), WF_STATE);
    CHECK_EQ(kill(pid, SIGKILL), 0);
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFSIGNALED(status));

    CHECK_ST(T->init(&new_owner, &oc), WF_OK); /* the restarted owner replaces the dead one's object */
    CHECK_ST(T->start(&new_owner), WF_UNAVAILABLE);
    len = make_frame(frame, 2u);
    CHECK_ST(T->try_send(&new_owner, frame, len), WF_UNAVAILABLE);

    /* the peer notices within its re-validation interval and re-attaches by itself */
    st = WF_EMPTY;
    until = wf_now_us() + 3000000u;
    while (wf_now_us() < until) {
        st = T->try_recv(&peer, got, sizeof(got), &len);
        if (st != WF_EMPTY) {
            break;
        }
        wf_sleep_us(2000u);
    }
    CHECK_ST(st, WF_UNAVAILABLE);
    wf_transport_stats ts;
    CHECK_ST(T->stats(&peer, &ts), WF_OK);
    CHECK_EQ(ts.resets, 1);
    CHECK_ST(T->start(&peer), WF_OK);
    CHECK_ST(T->start(&new_owner), WF_OK);
    len = make_frame(frame, 3u);
    CHECK_ST(T->try_send(&new_owner, frame, len), WF_OK);
    CHECK_ST(T->try_recv(&peer, got, sizeof(got), &len), WF_OK);
    CHECK(frame_ok(got, len, 3u));
    CHECK_ST(T->release(&peer), WF_OK);
    CHECK_ST(T->release(&new_owner), WF_OK);
}

/* ---- two processes ------------------------------------------------------------- */
#define FRAMES 100000u

static int child_sender(void)
{
    wf_transport_state tx;
    wf_transport_config tc = config("t.fork", true, false, 64);
    uint8_t frame[MAX_FRAME];
    if (T->init(&tx, &tc) != WF_OK) {
        return 10;
    }
    if (wf_transport_wait_ready(T, &tx, 10u * 1000000u) != WF_OK) {
        return 11;
    }
    uint64_t deadline = wf_now_us() + 120u * 1000000u;
    for (uint32_t n = 0; n < FRAMES; n++) {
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
    wf_transport_stats st;
    (void)T->stats(&tx, &st);
    if (st.sent != FRAMES) {
        return 13;
    }
    (void)T->release(&tx);
    return 0;
}

static void test_two_processes(void)
{
    wf_transport_state rx;
    wf_transport_config rc = config("t.fork", false, true, 64);
    CHECK_ST(T->init(&rx, &rc), WF_OK);
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        _exit(child_sender());
    }
    CHECK_ST(wf_transport_wait_ready(T, &rx, 10u * 1000000u), WF_OK);
    uint8_t got[MAX_FRAME];
    size_t len = 0;
    uint32_t next = 0, bad = 0;
    uint64_t deadline = wf_now_us() + 120u * 1000000u;
    while (next < FRAMES && wf_now_us() < deadline) {
        wf_status st = T->try_recv(&rx, got, sizeof(got), &len);
        if (st == WF_OK) {
            if (!frame_ok(got, len, next)) {
                bad++;
            }
            next++;
        } else if (st == WF_EMPTY) {
            (void)sched_yield();
        } else if (st == WF_UNAVAILABLE) {
            break; /* the sender left and the ring is drained */
        } else {
            bad++;
            break;
        }
    }
    CHECK_EQ(next, FRAMES);
    CHECK_EQ(bad, 0);
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFEXITED(status));
    CHECK_EQ(WEXITSTATUS(status), 0);
    /* the sender has released its end: once drained the link reports the peer as gone */
    CHECK_ST(T->try_recv(&rx, got, sizeof(got), &len), WF_UNAVAILABLE);
    wf_transport_stats st;
    CHECK_ST(T->stats(&rx, &st), WF_OK);
    CHECK_EQ(st.received, FRAMES);
    CHECK_EQ(st.malformed, 0);
    CHECK(st.high_water >= 1u && st.high_water <= 64u);
    CHECK_ST(T->release(&rx), WF_OK);
    /* the owner unlinked the object */
    char name[128];
    const char *run = getenv("WF_RUN_ID");
    (void)snprintf(name, sizeof(name), "/wf.t.fork.%s", (run != NULL && run[0] != '\0') ? run : "0");
    int fd = shm_open(name, O_RDONLY, 0);
    CHECK(fd < 0);
    if (fd >= 0) {
        (void)close(fd);
    }
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_two_processes); /* first: fork before this process has other threads */
    RUN(test_handshake_and_full);
    RUN(test_owner_receives);
    RUN(test_mismatch);
    RUN(test_stale_epoch);
    wf_runtime_shutdown();
    return wf_test_finish("test_shm_ring");
}
