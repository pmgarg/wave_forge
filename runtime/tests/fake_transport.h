/* An in-memory wf_transport_v1 for the connection and ingress tests: a bounded
 * FIFO of frames whose capacity and availability the test controls. One side
 * sends, the other receives; the indices are atomics so a context may send while
 * the test thread watches. */
#ifndef FAKE_TRANSPORT_H
#define FAKE_TRANSPORT_H

#include <stdatomic.h>
#include <string.h>

#include "wf/wf.h"

#define FAKE_SLOTS 64u
#define FAKE_FRAME_BYTES 256u

typedef struct {
    uint8_t frames[FAKE_SLOTS][FAKE_FRAME_BYTES];
    size_t lens[FAKE_SLOTS];
    _Atomic uint32_t head, tail;      /* tail: next to read, head: next to write */
    _Atomic uint32_t capacity;        /* frames it holds before try_send says WF_FULL */
    _Atomic bool down;                /* start/try_send/try_recv return WF_UNAVAILABLE */
    _Atomic uint32_t starts, sends, recvs;
    _Atomic uint32_t in_send, overlap; /* detects two senders inside try_send at once */
} fake_transport;

static wf_status fake_init(void *state, const wf_transport_config *cfg)
{
    (void)cfg;
    memset(state, 0, sizeof(fake_transport));
    return WF_OK;
}

static wf_status fake_start(void *state)
{
    fake_transport *f = state;
    atomic_fetch_add(&f->starts, 1u);
    return atomic_load(&f->down) ? WF_UNAVAILABLE : WF_OK;
}

static wf_status fake_try_send(void *state, const uint8_t *frame, size_t len)
{
    fake_transport *f = state;
    if (atomic_fetch_add(&f->in_send, 1u) != 0u) {
        atomic_fetch_add(&f->overlap, 1u);
    }
    wf_status st = WF_OK;
    uint32_t head = atomic_load(&f->head), tail = atomic_load(&f->tail);
    if (atomic_load(&f->down)) {
        st = WF_UNAVAILABLE;
    } else if (len > FAKE_FRAME_BYTES) {
        st = WF_TOO_SMALL;
    } else if (head - tail >= atomic_load(&f->capacity) || head - tail >= FAKE_SLOTS) {
        st = WF_FULL;
    } else {
        memcpy(f->frames[head % FAKE_SLOTS], frame, len);
        f->lens[head % FAKE_SLOTS] = len;
        atomic_store(&f->head, head + 1u);
        atomic_fetch_add(&f->sends, 1u);
    }
    atomic_fetch_sub(&f->in_send, 1u);
    return st;
}

static wf_status fake_try_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    fake_transport *f = state;
    atomic_fetch_add(&f->recvs, 1u);
    if (atomic_load(&f->down)) {
        return WF_UNAVAILABLE;
    }
    uint32_t head = atomic_load(&f->head), tail = atomic_load(&f->tail);
    if (head == tail) {
        return WF_EMPTY;
    }
    size_t n = f->lens[tail % FAKE_SLOTS];
    atomic_store(&f->tail, tail + 1u);
    if (n > cap) {
        return WF_TOO_SMALL;
    }
    memcpy(frame, f->frames[tail % FAKE_SLOTS], n);
    *len = n;
    return WF_OK;
}

static wf_status fake_stop(void *state) { (void)state; return WF_OK; }
static wf_status fake_release(void *state) { (void)state; return WF_OK; }
static wf_status fake_stats(const void *state, wf_transport_stats *out)
{
    (void)state;
    memset(out, 0, sizeof(*out));
    return WF_OK;
}

static const wf_transport_v1 fake_transport_vtable = {
    .abi_version = WF_RUNTIME_ABI,
    .name = "fake",
    .state_bytes = sizeof(fake_transport),
    .init = fake_init,
    .start = fake_start,
    .try_send = fake_try_send,
    .try_recv = fake_try_recv,
    .stop = fake_stop,
    .release = fake_release,
    .stats = fake_stats,
};

static inline uint32_t fake_queued(fake_transport *f)
{
    return atomic_load(&f->head) - atomic_load(&f->tail);
}

/* Test-side helpers: put a raw frame in (ingress tests) or take one out (connection tests). */
static inline void fake_put(fake_transport *f, const uint8_t *frame, size_t len)
{
    uint32_t head = atomic_load(&f->head);
    memcpy(f->frames[head % FAKE_SLOTS], frame, len);
    f->lens[head % FAKE_SLOTS] = len;
    atomic_store(&f->head, head + 1u);
}

static inline bool fake_take(fake_transport *f, uint8_t *frame, size_t *len)
{
    uint32_t head = atomic_load(&f->head), tail = atomic_load(&f->tail);
    if (head == tail) {
        return false;
    }
    *len = f->lens[tail % FAKE_SLOTS];
    memcpy(frame, f->frames[tail % FAKE_SLOTS], *len);
    atomic_store(&f->tail, tail + 1u);
    return true;
}

/* ---- the test message and its codec ---------------------------------------- */
typedef struct {
    uint32_t seq;
    uint32_t fill;
    uint8_t data[40];
} test_msg;

#define TEST_MSG_WIRE 48u
#define TEST_MSG_HASH 0xC0FFEE42u
#define TEST_MSG_POISON 0xDEADu  /* a seq the decoder rejects */

static inline void test_msg_fill(test_msg *m, uint32_t seq)
{
    m->seq = seq;
    m->fill = seq * 2654435761u;
    for (uint32_t i = 0; i < sizeof(m->data); i++) {
        m->data[i] = (uint8_t)(seq + i * 7u);
    }
}

static inline bool test_msg_ok(const test_msg *m)
{
    if (m->fill != m->seq * 2654435761u) {
        return false;
    }
    for (uint32_t i = 0; i < sizeof(m->data); i++) {
        if (m->data[i] != (uint8_t)(m->seq + i * 7u)) {
            return false;
        }
    }
    return true;
}

static wf_status test_msg_encode(const void *msg, uint8_t *buf, size_t cap, size_t *len)
{
    const test_msg *m = msg;
    if (cap < TEST_MSG_WIRE) {
        return WF_TOO_SMALL;
    }
    wf_wr_u32le(buf, m->seq);
    wf_wr_u32le(buf + 4, m->fill);
    memcpy(buf + 8, m->data, sizeof(m->data));
    *len = TEST_MSG_WIRE;
    return WF_OK;
}

static wf_status test_msg_decode(const uint8_t *buf, size_t len, void *msg)
{
    test_msg *m = msg;
    if (len != TEST_MSG_WIRE) {
        return WF_INVALID;
    }
    m->seq = wf_rd_u32le(buf);
    m->fill = wf_rd_u32le(buf + 4);
    memcpy(m->data, buf + 8, sizeof(m->data));
    return (m->seq == TEST_MSG_POISON) ? WF_INVALID : WF_OK;
}

#endif /* FAKE_TRANSPORT_H */
