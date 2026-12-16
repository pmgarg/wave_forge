/* Test stand-in for the parts of the WaveForge runtime that the Verilated FPGA process uses.
 *
 * NOT the runtime: a minimal implementation of the declarations in runtime/include/wf/wf.h
 * that wf_pl_sim_main.cpp and cpu_side.c need (time, sleep, status strings and a POSIX
 * shared-memory SPSC ring behind wf_transport_shm_ring), so the bridge logic can be tested
 * when runtime/BUILD_READY does not exist yet. The ring layout here is private to this file
 * and is not compatible with the real runtime's ring.
 */
#define _POSIX_C_SOURCE 200809L
#include "wf/wf.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

const char *wf_status_str(wf_status status)
{
    static const char *const names[] = {"WF_OK", "WF_FULL", "WF_EMPTY", "WF_INVALID", "WF_UNAVAILABLE", "WF_TIMEOUT",
                                        "WF_STATE", "WF_EXHAUSTED", "WF_IO", "WF_TOO_SMALL", "WF_VERSION", "WF_DROPPED"};
    return (unsigned)status < sizeof names / sizeof names[0] ? names[status] : "WF_?";
}

uint64_t wf_now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

void wf_sleep_us(uint64_t us)
{
    struct timespec ts = {(time_t)(us / 1000000u), (long)(us % 1000000u) * 1000L};
    nanosleep(&ts, NULL);
}

/* The Verilated process couples the PL time counter to the terminal time (FPGA-XCVR). As in the
 * real runtime (wf_time.c), MONOTONIC and TERMINAL read CLOCK_MONOTONIC in ns; the other
 * timebases have no reference here. WF_STANDIN_NO_TIME=1 makes every read WF_UNAVAILABLE, so a
 * test can check the process's fallback to wf_now_us() (a runtime without a time service). */
wf_status wf_time_now(wf_timebase tb, wf_time *out)
{
    const char *off = getenv("WF_STANDIN_NO_TIME");
    if (out == NULL) {
        return WF_INVALID;
    }
    if ((off != NULL && off[0] == '1') || (tb != WF_TB_MONOTONIC && tb != WF_TB_TERMINAL)) {
        memset(out, 0, sizeof *out);
        out->tb = tb;
        out->uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN;
        return WF_UNAVAILABLE;
    }
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    out->ns = (int64_t)ts.tv_sec * 1000000000 + (int64_t)ts.tv_nsec;
    out->uncertainty_ns = 1u;
    out->tb = tb;
    out->flags = WF_TIME_F_MONOTONIC;
    return WF_OK;
}

wf_status wf_runtime_init(void) { return WF_OK; }
void wf_runtime_shutdown(void) {}
bool wf_heap_guard_active(void) { return false; }
uint64_t wf_heap_violations(void) { return 0u; }

void wf_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
    fflush(stdout);
}

/* ---- shared-memory SPSC ring ------------------------------------------------ */
#define RING_MAGIC 0x57465354u /* "WFST" */

typedef struct {
    _Atomic uint32_t magic;       /* set last by the owner */
    uint32_t slots;
    uint32_t slot_bytes;          /* 4-byte length + max frame, rounded up to 8 */
    _Atomic uint32_t head;        /* written by the receiver */
    _Atomic uint32_t tail;        /* written by the sender */
} ring_header;

typedef struct {
    wf_transport_config cfg;
    char name[224];
    ring_header *ring;
    size_t map_bytes;
    wf_transport_stats stats;
} ring_state;

_Static_assert(sizeof(ring_state) <= WF_TRANSPORT_STATE_MAX_BYTES, "stand-in ring state too large");

static size_t ring_bytes(uint32_t slots, uint32_t slot_bytes)
{
    return sizeof(ring_header) + (size_t)slots * slot_bytes;
}

static uint8_t *ring_slot(ring_header *r, uint32_t index)
{
    return (uint8_t *)(r + 1) + (size_t)(index % r->slots) * r->slot_bytes;
}

static wf_status ring_init(void *state, const wf_transport_config *cfg)
{
    ring_state *s = state;
    size_t n = 0;

    if (cfg == NULL || cfg->endpoint == NULL || cfg->queue_depth == 0u || cfg->max_frame_bytes == 0u) {
        return WF_INVALID;
    }
    memset(s, 0, sizeof *s);
    s->cfg = *cfg;
    {
        /* like the runtime: WF_RUN_ID is appended to every endpoint name */
        const char *run = getenv("WF_RUN_ID");

        n = (size_t)snprintf(s->name, sizeof s->name, "/wfstandin_%s.%s", cfg->endpoint, (run != NULL && run[0] != '\0') ? run : "0");
    }
    if (n >= sizeof s->name) {
        return WF_TOO_SMALL;
    }
    for (char *c = s->name + 1; *c; c++) {
        if (*c == '/') {
            *c = '_';
        }
    }
    if (cfg->owner) {
        const uint32_t slots = cfg->queue_depth + 1u;
        const uint32_t slot_bytes = (uint32_t)WF_ALIGN_UP(4u + cfg->max_frame_bytes, 8u);
        int fd;

        shm_unlink(s->name);
        fd = shm_open(s->name, O_CREAT | O_EXCL | O_RDWR, 0600);
        if (fd < 0) {
            return WF_IO;
        }
        s->map_bytes = ring_bytes(slots, slot_bytes);
        if (ftruncate(fd, (off_t)s->map_bytes) != 0) {
            close(fd);
            shm_unlink(s->name);
            return WF_IO;
        }
        s->ring = mmap(NULL, s->map_bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        if (s->ring == MAP_FAILED) {
            s->ring = NULL;
            shm_unlink(s->name);
            return WF_IO;
        }
        s->ring->slots = slots;
        s->ring->slot_bytes = slot_bytes;
        atomic_store(&s->ring->head, 0u);
        atomic_store(&s->ring->tail, 0u);
        atomic_store(&s->ring->magic, RING_MAGIC);
    }
    return WF_OK;
}

static wf_status ring_start(void *state)
{
    ring_state *s = state;
    struct stat st;
    ring_header *probe;
    int fd;

    if (s->ring != NULL) {
        return WF_OK;
    }
    fd = shm_open(s->name, O_RDWR, 0600);
    if (fd < 0) {
        return WF_UNAVAILABLE;
    }
    if (fstat(fd, &st) != 0 || (size_t)st.st_size < sizeof(ring_header)) {
        close(fd);
        return WF_UNAVAILABLE;
    }
    probe = mmap(NULL, (size_t)st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (probe == MAP_FAILED) {
        return WF_IO;
    }
    if (atomic_load(&probe->magic) != RING_MAGIC || ring_bytes(probe->slots, probe->slot_bytes) > (size_t)st.st_size) {
        munmap(probe, (size_t)st.st_size);
        return WF_UNAVAILABLE;
    }
    s->ring = probe;
    s->map_bytes = (size_t)st.st_size;
    return WF_OK;
}

static wf_status ring_try_send(void *state, const uint8_t *frame, size_t len)
{
    ring_state *s = state;
    ring_header *r = s->ring;
    uint32_t head, tail, used;
    uint8_t *slot;

    if (r == NULL) {
        s->stats.unavailable++;
        return WF_UNAVAILABLE;
    }
    if (len + 4u > r->slot_bytes) {
        return WF_TOO_SMALL;
    }
    head = atomic_load(&r->head);
    tail = atomic_load(&r->tail);
    used = tail - head;
    if (used >= r->slots - 1u) {
        s->stats.full++;
        return WF_FULL;
    }
    slot = ring_slot(r, tail);
    wf_wr_u32le(slot, (uint32_t)len);
    memcpy(slot + 4, frame, len);
    atomic_store(&r->tail, tail + 1u);
    s->stats.sent++;
    if (used + 1u > s->stats.high_water) {
        s->stats.high_water = used + 1u;
    }
    return WF_OK;
}

static wf_status ring_try_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    ring_state *s = state;
    ring_header *r = s->ring;
    uint32_t head, tail, n;
    const uint8_t *slot;

    if (r == NULL) {
        return WF_UNAVAILABLE;
    }
    head = atomic_load(&r->head);
    tail = atomic_load(&r->tail);
    if (head == tail) {
        return WF_EMPTY;
    }
    slot = ring_slot(r, head);
    n = wf_rd_u32le(slot);
    if (n > cap) {
        atomic_store(&r->head, head + 1u);
        s->stats.malformed++;
        return WF_TOO_SMALL;
    }
    memcpy(frame, slot + 4, n);
    *len = n;
    atomic_store(&r->head, head + 1u);
    s->stats.received++;
    return WF_OK;
}

static wf_status ring_stop(void *state)
{
    (void)state;
    return WF_OK;
}

static wf_status ring_release(void *state)
{
    ring_state *s = state;

    if (s->ring != NULL) {
        munmap(s->ring, s->map_bytes);
        s->ring = NULL;
    }
    if (s->cfg.owner) {
        shm_unlink(s->name);
    }
    return WF_OK;
}

static wf_status ring_stats(const void *state, wf_transport_stats *out)
{
    const ring_state *s = state;

    *out = s->stats;
    return WF_OK;
}

const wf_transport_v1 wf_transport_shm_ring = {
    .abi_version = WF_RUNTIME_ABI,
    .name = "shm_ring(stand-in)",
    .state_bytes = sizeof(ring_state),
    .init = ring_init,
    .start = ring_start,
    .try_send = ring_try_send,
    .try_recv = ring_try_recv,
    .stop = ring_stop,
    .release = ring_release,
    .stats = ring_stats,
};
