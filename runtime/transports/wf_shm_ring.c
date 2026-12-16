/* wf_transport_shm_ring: single-producer single-consumer ring of fixed-size
 * slots in a named POSIX shared-memory object.
 *
 * - The owner creates the object in init() and unlinks it in release(); the
 *   other end attaches in start() (or lazily from try_send/try_recv) once the
 *   object exists and is fully initialised.
 * - The data path is two atomics and a memcpy: no system call, no lock, no
 *   waiting. That makes it usable from a FreeRTOS POSIX-simulator task as well
 *   as from a plain Linux thread. The receiver polls.
 * - The header carries a magic, the layout and runtime ABI, the geometry and
 *   an epoch chosen by the owner at creation. A peer that is still mapped to
 *   an object the owner has since replaced (restart) or closed detaches and
 *   re-attaches by itself; this is counted in stats.resets.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "wf/wf.h"
#include "wf/wf_osal.h"
#include "wf_transport_util.h"

#define SHM_MAGIC 0x57465348u   /* "WFSH" */
#define SHM_STATE_MAGIC 0x57465352u
#define SHM_LAYOUT_ABI 1u
#define SHM_CACHE_LINE 64u
#define SHM_END_NONE 0u
#define SHM_END_ATTACHED 1u
#define SHM_END_CLOSED 2u
#define SHM_ATTACH_RETRY_US 1000u     /* how often a detached peer looks for the object */
#define SHM_STALE_CHECK_US 100000u    /* how often an idle or blocked peer re-validates the name */

typedef struct {
    _Atomic uint32_t magic;           /* written last by the owner */
    uint32_t layout_abi;
    uint32_t runtime_abi;
    uint32_t slot_bytes;
    uint32_t slots;                   /* power of two >= depth */
    uint32_t depth;                   /* frames the ring may hold */
    uint32_t max_frame_bytes;
    uint32_t owner_sends;
    uint64_t epoch;
    _Atomic uint32_t owner_state;
    _Atomic uint32_t peer_state;
    _Atomic uint64_t peer_epoch;      /* epoch the peer attached to */
    _Atomic uint64_t peer_generation; /* bumped on every peer attach */
    WF_ALIGNAS(64) _Atomic uint32_t head; /* written by the producer only */
    WF_ALIGNAS(64) _Atomic uint32_t tail; /* written by the consumer only */
    WF_ALIGNAS(64) unsigned char data[];
} shm_header;

_Static_assert(offsetof(shm_header, head) % SHM_CACHE_LINE == 0, "head on its own cache line");
_Static_assert(offsetof(shm_header, data) % SHM_CACHE_LINE == 0, "slots start on a cache line");

typedef struct {
    uint32_t magic;
    bool owner, sender, attached;
    int fd;
    shm_header *hdr;
    size_t map_bytes;
    uint32_t slot_bytes, slots, depth, max_frame_bytes;
    uint64_t epoch;
    uint64_t peer_generation_seen;
    uint64_t last_attach_us, last_stale_check_us;
    wf_status last_attach_status;
    _Atomic uint64_t sent, received, full, malformed, unavailable, resets;
    _Atomic uint32_t high_water;
    char name[160];
} shm_state;

_Static_assert(sizeof(shm_state) <= WF_TRANSPORT_STATE_MAX_BYTES, "shm_ring state size");
_Static_assert(_Alignof(shm_state) <= _Alignof(wf_transport_state), "shm_ring state alignment");

static uint32_t pow2_at_least(uint32_t n)
{
    uint32_t p = 1u;
    while (p < n) {
        p <<= 1;
    }
    return p;
}

static size_t object_bytes(const shm_state *s)
{
    return sizeof(shm_header) + (size_t)s->slots * s->slot_bytes;
}

static uint64_t new_epoch(void)
{
    static _Atomic uint32_t counter;
    struct timespec ts;
    (void)clock_gettime(CLOCK_REALTIME, &ts);
    uint64_t e = ((uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec) ^ ((uint64_t)getpid() << 40) ^
                 ((uint64_t)atomic_fetch_add(&counter, 1u) << 56);
    return (e == 0u) ? 1u : e;
}

static void unmap(shm_state *s)
{
    if (s->hdr != NULL) {
        (void)munmap(s->hdr, s->map_bytes);
        s->hdr = NULL;
    }
    if (s->fd >= 0) {
        (void)close(s->fd);
        s->fd = -1;
    }
    s->attached = false;
}

static wf_status shm_init(void *state, const wf_transport_config *cfg)
{
    if (state == NULL || cfg == NULL || cfg->endpoint == NULL || cfg->queue_depth == 0u ||
        cfg->queue_depth > (1u << 30) || cfg->max_frame_bytes < WF_FRAME_HEADER_BYTES ||
        cfg->max_frame_bytes > (1u << 28)) {
        return WF_INVALID;
    }
    shm_state *s = (shm_state *)state;
    memset(s, 0, sizeof(*s));
    s->fd = -1;
    s->last_attach_status = WF_UNAVAILABLE;
    s->owner = cfg->owner;
    s->sender = cfg->sender;
    s->depth = cfg->queue_depth;
    s->slots = pow2_at_least(cfg->queue_depth);
    s->max_frame_bytes = cfg->max_frame_bytes;
    s->slot_bytes = (uint32_t)WF_ALIGN_UP((size_t)cfg->max_frame_bytes + 4u, 8u);
    wf_status st = wf_transport_name_(s->name, sizeof(s->name), "/wf.", cfg->endpoint);
    if (st != WF_OK) {
        return st;
    }
    s->magic = SHM_STATE_MAGIC;
    if (!s->owner) {
        return WF_OK; /* attaches in start() */
    }

    st = WF_IO;
    wf_osal_hostcall_enter();
    (void)shm_unlink(s->name); /* a previous run may have left a stale object behind */
    int fd;
    do {
        fd = shm_open(s->name, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, 0600);
    } while (fd < 0 && errno == EINTR);
    if (fd >= 0) {
        size_t bytes = object_bytes(s);
        int rc;
        do {
            rc = ftruncate(fd, (off_t)bytes);
        } while (rc != 0 && errno == EINTR);
        void *map = (rc == 0) ? mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) : MAP_FAILED;
        if (map != MAP_FAILED) {
            shm_header *h = (shm_header *)map;
            s->fd = fd;
            s->hdr = h;
            s->map_bytes = bytes;
            s->epoch = new_epoch();
            h->layout_abi = SHM_LAYOUT_ABI;
            h->runtime_abi = WF_RUNTIME_ABI;
            h->slot_bytes = s->slot_bytes;
            h->slots = s->slots;
            h->depth = s->depth;
            h->max_frame_bytes = s->max_frame_bytes;
            h->owner_sends = s->sender ? 1u : 0u;
            h->epoch = s->epoch;
            atomic_store_explicit(&h->owner_state, SHM_END_ATTACHED, memory_order_relaxed);
            atomic_store_explicit(&h->peer_state, SHM_END_NONE, memory_order_relaxed);
            atomic_store_explicit(&h->peer_epoch, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->peer_generation, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->head, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->tail, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->magic, SHM_MAGIC, memory_order_release); /* publish */
            s->attached = true;
            st = WF_OK;
        } else {
            (void)close(fd);
            (void)shm_unlink(s->name);
        }
    }
    wf_osal_hostcall_exit();
    if (st != WF_OK) {
        s->magic = 0u;
    }
    return st;
}

/* Non-owner: map the object if it exists, is complete and matches our geometry. */
static wf_status peer_attach(shm_state *s)
{
    wf_status st = WF_UNAVAILABLE;
    wf_osal_hostcall_enter();
    int fd;
    do {
        fd = shm_open(s->name, O_RDWR | O_CLOEXEC, 0);
    } while (fd < 0 && errno == EINTR);
    if (fd >= 0) {
        struct stat sb;
        void *map = MAP_FAILED;
        size_t bytes = 0u;
        if (fstat(fd, &sb) == 0 && (size_t)sb.st_size >= sizeof(shm_header)) {
            bytes = (size_t)sb.st_size;
            map = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        }
        if (map != MAP_FAILED) {
            shm_header *h = (shm_header *)map;
            if (atomic_load_explicit(&h->magic, memory_order_acquire) != SHM_MAGIC) {
                st = WF_UNAVAILABLE; /* the owner has not finished creating it */
            } else if (h->layout_abi != SHM_LAYOUT_ABI || h->runtime_abi != WF_RUNTIME_ABI ||
                       h->slot_bytes != s->slot_bytes || h->slots != s->slots || h->depth != s->depth ||
                       h->max_frame_bytes != s->max_frame_bytes || h->owner_sends != (s->sender ? 0u : 1u) ||
                       bytes != object_bytes(s)) {
                st = WF_VERSION;
            } else if (atomic_load_explicit(&h->owner_state, memory_order_acquire) != SHM_END_ATTACHED) {
                st = WF_UNAVAILABLE; /* closed by its owner; a new one will replace it */
            } else {
                s->fd = fd;
                s->hdr = h;
                s->map_bytes = bytes;
                s->epoch = h->epoch;
                atomic_store_explicit(&h->peer_epoch, h->epoch, memory_order_relaxed);
                atomic_fetch_add_explicit(&h->peer_generation, 1u, memory_order_relaxed);
                atomic_store_explicit(&h->peer_state, SHM_END_ATTACHED, memory_order_release);
                s->attached = true;
                st = WF_OK;
            }
            if (st != WF_OK) {
                (void)munmap(map, bytes);
            }
        }
        if (st != WF_OK) {
            (void)close(fd);
        }
    }
    wf_osal_hostcall_exit();
    return st;
}

/* Non-owner: does the name still refer to the object we have mapped? */
static bool peer_is_stale(shm_state *s)
{
    bool stale = true;
    wf_osal_hostcall_enter();
    int fd;
    do {
        fd = shm_open(s->name, O_RDONLY | O_CLOEXEC, 0);
    } while (fd < 0 && errno == EINTR);
    if (fd >= 0) {
        shm_header probe;
        ssize_t n = pread(fd, &probe, offsetof(shm_header, owner_state), 0);
        if (n == (ssize_t)offsetof(shm_header, owner_state) && probe.epoch == s->epoch) {
            stale = false;
        }
        (void)close(fd);
    }
    wf_osal_hostcall_exit();
    return stale;
}

static void peer_detach(shm_state *s)
{
    wf_osal_hostcall_enter();
    unmap(s);
    wf_osal_hostcall_exit();
    atomic_fetch_add_explicit(&s->resets, 1u, memory_order_relaxed);
}

/* Is the link usable right now? May attach (peer) as a side effect. */
static wf_status link_state(shm_state *s)
{
    if (s->owner) {
        if (!s->attached) {
            return WF_UNAVAILABLE; /* stopped */
        }
        shm_header *h = s->hdr;
        uint64_t peer_epoch = atomic_load_explicit(&h->peer_epoch, memory_order_relaxed);
        if (atomic_load_explicit(&h->peer_state, memory_order_acquire) != SHM_END_ATTACHED) {
            return WF_UNAVAILABLE;
        }
        if (peer_epoch != s->epoch) {
            return WF_VERSION;
        }
        uint64_t gen = atomic_load_explicit(&h->peer_generation, memory_order_relaxed);
        if (gen != s->peer_generation_seen) {
            if (s->peer_generation_seen != 0u) {
                atomic_fetch_add_explicit(&s->resets, 1u, memory_order_relaxed); /* the peer came back */
            }
            s->peer_generation_seen = gen;
        }
        return WF_OK;
    }
    if (!s->attached) {
        uint64_t now = wf_osal_now_us();
        if (s->last_attach_us != 0u && now - s->last_attach_us < SHM_ATTACH_RETRY_US) {
            return s->last_attach_status; /* asked a moment ago */
        }
        s->last_attach_us = now;
        s->last_attach_status = peer_attach(s);
        return s->last_attach_status;
    }
    if (atomic_load_explicit(&s->hdr->owner_state, memory_order_acquire) != SHM_END_ATTACHED) {
        return WF_UNAVAILABLE; /* closed; the caller drains and then detaches */
    }
    return WF_OK;
}

/* Called on the slow paths only (ring full or empty). */
static bool peer_lost_object(shm_state *s)
{
    if (s->owner || !s->attached) {
        return false;
    }
    uint64_t now = wf_osal_now_us();
    if (now - s->last_stale_check_us < SHM_STALE_CHECK_US) {
        return false;
    }
    s->last_stale_check_us = now;
    return peer_is_stale(s);
}

static wf_status shm_start(void *state)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || s->magic != SHM_STATE_MAGIC) {
        return WF_INVALID;
    }
    if (s->owner && s->hdr != NULL && !s->attached) {
        atomic_store_explicit(&s->hdr->owner_state, SHM_END_ATTACHED, memory_order_release); /* restart */
        s->attached = true;
    }
    if (!s->owner) {
        s->last_attach_us = 0u; /* an explicit start always tries */
    }
    wf_status st = link_state(s);
    if (st == WF_UNAVAILABLE && !s->owner && s->attached) {
        peer_detach(s); /* mapped to an object its owner closed */
    }
    return st;
}

static wf_status shm_try_send(void *state, const uint8_t *frame, size_t len)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || s->magic != SHM_STATE_MAGIC || frame == NULL || !s->sender) {
        return WF_INVALID;
    }
    if (len > s->max_frame_bytes) {
        return WF_TOO_SMALL;
    }
    wf_status st = link_state(s);
    if (st != WF_OK) {
        if (st == WF_UNAVAILABLE && !s->owner && s->attached) {
            peer_detach(s);
        }
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return st;
    }
    shm_header *h = s->hdr;
    uint32_t head = atomic_load_explicit(&h->head, memory_order_relaxed);
    uint32_t tail = atomic_load_explicit(&h->tail, memory_order_acquire);
    uint32_t used = head - tail;
    if (used >= s->depth) {
        atomic_fetch_add_explicit(&s->full, 1u, memory_order_relaxed);
        if (peer_lost_object(s)) {
            peer_detach(s);
            atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
            return WF_UNAVAILABLE;
        }
        return WF_FULL;
    }
    unsigned char *slot = h->data + (size_t)(head & (s->slots - 1u)) * s->slot_bytes;
    uint32_t len32 = (uint32_t)len;
    memcpy(slot, &len32, sizeof(len32));
    memcpy(slot + 4, frame, len);
    atomic_store_explicit(&h->head, head + 1u, memory_order_release);
    atomic_fetch_add_explicit(&s->sent, 1u, memory_order_relaxed);
    if (used + 1u > atomic_load_explicit(&s->high_water, memory_order_relaxed)) {
        atomic_store_explicit(&s->high_water, used + 1u, memory_order_relaxed);
    }
    return WF_OK;
}

static wf_status shm_try_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || s->magic != SHM_STATE_MAGIC || frame == NULL || len == NULL || s->sender) {
        return WF_INVALID;
    }
    *len = 0u;
    if (!s->attached) {
        wf_status st = link_state(s); /* a detached peer tries to attach; a stopped owner stays down */
        if (!s->attached) {
            atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
            return st;
        }
    }
    shm_header *h = s->hdr;
    uint32_t tail = atomic_load_explicit(&h->tail, memory_order_relaxed);
    uint32_t head = atomic_load_explicit(&h->head, memory_order_acquire);
    if (head == tail) {
        wf_status st = link_state(s);
        bool lost = (st == WF_OK) && peer_lost_object(s);
        if (st == WF_OK && !lost) {
            return WF_EMPTY;
        }
        /* The other end has gone. It wrote its last frames before it said so, so look
         * once more: frames already in the ring are still delivered. */
        head = atomic_load_explicit(&h->head, memory_order_acquire);
        if (head == tail) {
            if (!s->owner && (st == WF_UNAVAILABLE || lost)) {
                peer_detach(s);
                st = WF_UNAVAILABLE;
            }
            atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
            return st;
        }
    }
    const unsigned char *slot = h->data + (size_t)(tail & (s->slots - 1u)) * s->slot_bytes;
    uint32_t len32;
    memcpy(&len32, slot, sizeof(len32)); /* read once: the other process could rewrite it */
    wf_status st = WF_OK;
    if (len32 > s->max_frame_bytes) {
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
        st = WF_INVALID;
    } else if (len32 > cap) {
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
        st = WF_TOO_SMALL;
    } else {
        memcpy(frame, slot + 4, len32);
        *len = len32;
        atomic_fetch_add_explicit(&s->received, 1u, memory_order_relaxed);
    }
    uint32_t used = head - tail;
    if (used > atomic_load_explicit(&s->high_water, memory_order_relaxed)) {
        atomic_store_explicit(&s->high_water, used, memory_order_relaxed);
    }
    atomic_store_explicit(&h->tail, tail + 1u, memory_order_release); /* a bad slot is skipped */
    return st;
}

static wf_status shm_stop(void *state)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || s->magic != SHM_STATE_MAGIC) {
        return WF_INVALID;
    }
    if (s->hdr != NULL && s->attached) {
        if (s->owner) {
            atomic_store_explicit(&s->hdr->owner_state, SHM_END_CLOSED, memory_order_release);
            s->attached = false; /* the mapping stays until release() */
        } else {
            atomic_store_explicit(&s->hdr->peer_state, SHM_END_CLOSED, memory_order_release);
            wf_osal_hostcall_enter();
            unmap(s);
            wf_osal_hostcall_exit();
        }
    }
    return WF_OK;
}

static wf_status shm_release(void *state)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || s->magic != SHM_STATE_MAGIC) {
        return WF_INVALID;
    }
    (void)shm_stop(state);
    wf_osal_hostcall_enter();
    unmap(s);
    if (s->owner) {
        (void)shm_unlink(s->name);
    }
    wf_osal_hostcall_exit();
    s->magic = 0u;
    return WF_OK;
}

static wf_status shm_stats(const void *state, wf_transport_stats *out)
{
    if (state == NULL || out == NULL) {
        return WF_INVALID;
    }
    shm_state *s = (shm_state *)(uintptr_t)state; /* atomics are loaded, not modified */
    memset(out, 0, sizeof(*out));
    out->sent = atomic_load_explicit(&s->sent, memory_order_relaxed);
    out->received = atomic_load_explicit(&s->received, memory_order_relaxed);
    out->full = atomic_load_explicit(&s->full, memory_order_relaxed);
    out->malformed = atomic_load_explicit(&s->malformed, memory_order_relaxed);
    out->unavailable = atomic_load_explicit(&s->unavailable, memory_order_relaxed);
    out->resets = atomic_load_explicit(&s->resets, memory_order_relaxed);
    out->high_water = atomic_load_explicit(&s->high_water, memory_order_relaxed);
    return WF_OK;
}

const wf_transport_v1 wf_transport_shm_ring = {
    .abi_version = WF_RUNTIME_ABI,
    .name = "shm_ring",
    .state_bytes = sizeof(shm_state),
    .init = shm_init,
    .start = shm_start,
    .try_send = shm_try_send,
    .try_recv = shm_try_recv,
    .stop = shm_stop,
    .release = shm_release,
    .stats = shm_stats,
};
