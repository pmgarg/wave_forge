/* wf_transport_shm_ring: single-producer single-consumer ring of fixed-size
 * slots in a named POSIX shared-memory object.
 *
 * - The owner creates the object in init() and unlinks it in release(); the
 *   other end attaches in start() (or lazily from try_send/try_recv) once the
 *   object exists and is fully initialised.
 * - The data path is a few atomics and a memcpy: no system call, no lock, no
 *   waiting. That makes it usable from a FreeRTOS POSIX-simulator task as well
 *   as from a plain Linux thread. The receiver polls.
 * - The header carries a magic, the layout and runtime ABI, the geometry and
 *   an epoch chosen by the owner at creation. A peer that is still mapped to
 *   an object the owner has since replaced (restart) or closed detaches and
 *   re-attaches by itself; this is counted in stats.resets.
 * - One owner and one peer per object. Each end holds a byte-range lock on the
 *   object for as long as it has it open (an open-file-description lock, which
 *   the kernel drops when the process dies). A second owner is refused while
 *   the first is alive and takes the name over only when it is provably dead;
 *   a second peer is refused while the first is alive (WF_STATE).
 * - Each end keeps its own ring index privately and only publishes it. What it
 *   reads from the shared header (the other end's index, the slot header) is
 *   checked before use; a value that cannot be right is counted in
 *   stats.malformed and never used to address memory.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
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
#define SHM_LAYOUT_ABI 3u   /* 3: owner_beat / peer_beat (R20) */
#define SHM_CACHE_LINE 64u
#define SHM_END_NONE 0u
#define SHM_END_ATTACHED 1u
#define SHM_END_CLOSED 2u
#define SHM_ATTACH_RETRY_US 1000u     /* how often a detached peer looks for the object */
#define SHM_STALE_CHECK_US 100000u    /* how often an idle or blocked peer re-validates the name */
#define SHM_LOG_INTERVAL_US 1000000u  /* a refused end repeats its log line at most this often */
#define SHM_SLOT_HEADER_BYTES 8u      /* u32 frame length, u32 ring index the frame was written for */
#define SHM_INDEX_START 0xFFFFFF00u   /* both indices start just below the 2^32 wrap, so every ring
                                         goes through it after 256 frames instead of after weeks */
#define SHM_LOCK_OWNER 0              /* byte of the object the owner locks */
#define SHM_LOCK_PEER 1               /* byte of the object the attached peer locks */
#define SHM_CREATE_TRIES 4            /* owner: create, or replace a dead owner's object */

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
    _Atomic uint64_t peer_epoch;      /* epoch the peer attached to; stored before peer_state */
    _Atomic uint64_t peer_generation; /* bumped on every peer attach */
    WF_ALIGNAS(64) _Atomic uint32_t head; /* written by the producer only */
    WF_ALIGNAS(64) _Atomic uint32_t tail; /* written by the consumer only */
    _Atomic uint32_t owner_pid;       /* for the log line of a refused end, and the liveness */
    _Atomic uint32_t peer_pid;        /* check on systems without open-file-description locks */
    _Atomic uint64_t owner_beat;      /* R20: heartbeat counters, each advanced by its own end */
    _Atomic uint64_t peer_beat;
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
    uint32_t index;               /* this end's own ring index: head (sender) or tail (receiver) */
    uint64_t epoch;
    uint64_t peer_generation_seen;
    uint64_t last_attach_us, last_stale_check_us, last_log_us;
    uint64_t last_fault;          /* signature of the last counted header fault, 0 = none */
    wf_status last_attach_status;
    _Atomic uint64_t sent, received, full, malformed, unavailable, resets;
    _Atomic uint32_t high_water;
    char name[160];
    /* R20: heartbeat() runs on another thread than the data path. It takes map_lock, and so
     * does every change of hdr / attached, so it never touches a mapping being replaced. */
    wf_osal_lock map_lock;
    bool map_lock_ready;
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

static void unmap_locked(shm_state *s);

static uint64_t new_epoch(void)
{
    static _Atomic uint32_t counter;
    struct timespec ts;
    (void)clock_gettime(CLOCK_REALTIME, &ts);
    uint64_t e = ((uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec) ^ ((uint64_t)getpid() << 40) ^
                 ((uint64_t)atomic_fetch_add(&counter, 1u) << 56);
    return (e == 0u) ? 1u : e;
}

static void map_lock(shm_state *s)
{
    if (s->map_lock_ready) {
        wf_osal_lock_acquire(&s->map_lock);
    }
}

static void map_unlock(shm_state *s)
{
    if (s->map_lock_ready) {
        wf_osal_lock_release(&s->map_lock);
    }
}

static void unmap(shm_state *s)
{
    map_lock(s);
    unmap_locked(s);
    map_unlock(s);
}

static void unmap_locked(shm_state *s)
{
    if (s->hdr != NULL) {
        (void)munmap(s->hdr, s->map_bytes);
        s->hdr = NULL;
    }
    if (s->fd >= 0) {
        (void)close(s->fd); /* also drops this end's lock */
        s->fd = -1;
    }
    s->attached = false;
}

/* ---- one live process per end ------------------------------------------------ */

enum { END_NO_LOCKS = -1, END_BUSY = 0, END_LOCKED = 1 };

/* Takes the lock of one end without waiting. The lock belongs to the open file
 * description `fd`: it conflicts with every other open of the object, in this process
 * or another, and the kernel drops it when the last copy of `fd` is closed, which
 * includes the death of the process. END_BUSY therefore means a live holder. */
static int end_lock(int fd, int byte)
{
#ifdef F_OFD_SETLK
    struct flock fl;
    memset(&fl, 0, sizeof(fl));
    fl.l_type = F_WRLCK;
    fl.l_whence = SEEK_SET;
    fl.l_start = (off_t)byte;
    fl.l_len = 1;
    int rc;
    do {
        rc = fcntl(fd, F_OFD_SETLK, &fl);
    } while (rc != 0 && errno == EINTR);
    if (rc == 0) {
        return END_LOCKED;
    }
    return (errno == EAGAIN || errno == EACCES) ? END_BUSY : END_NO_LOCKS;
#else
    (void)fd;
    (void)byte;
    return END_NO_LOCKS;
#endif
}

/* Fallback where the lock is not available: is the recorded process still there? */
static bool pid_alive(uint32_t pid)
{
    return pid != 0u && (kill((pid_t)pid, 0) == 0 || errno == EPERM);
}

/* Does the name still refer to the object behind `fd`? */
static bool name_is_fd(const char *name, int fd)
{
    bool same = false;
    int probe;
    do {
        probe = shm_open(name, O_RDONLY | O_CLOEXEC, 0);
    } while (probe < 0 && errno == EINTR);
    if (probe >= 0) {
        struct stat a, b;
        same = fstat(probe, &a) == 0 && fstat(fd, &b) == 0 && a.st_dev == b.st_dev && a.st_ino == b.st_ino;
        (void)close(probe);
    }
    return same;
}

static uint32_t read_pid(int fd, size_t offset)
{
    uint32_t pid = 0u;
    if (pread(fd, &pid, sizeof(pid), (off_t)offset) != (ssize_t)sizeof(pid)) {
        pid = 0u;
    }
    return pid;
}

/* A refused end polls (start() once per millisecond); say why, but not every time. */
static bool log_due(shm_state *s)
{
    uint64_t now = wf_osal_now_us();
    if (s->last_log_us != 0u && now - s->last_log_us < SHM_LOG_INTERVAL_US) {
        return false;
    }
    s->last_log_us = (now == 0u) ? 1u : now;
    return true;
}

/* Counts a value in the shared header that this end's own bookkeeping proves wrong
 * (a damaged header, or a process that is not the one peer of this ring). The same
 * observation is counted once, not once per poll. */
static void header_fault(shm_state *s, uint32_t what, uint64_t value)
{
    uint64_t signature = ((uint64_t)what << 60) ^ (value * 0x9E3779B97F4A7C15u) ^ 1u;
    if (signature == 0u) {
        signature = 1u;
    }
    if (signature != s->last_fault) {
        s->last_fault = signature;
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
    }
}
#define SHM_FAULT_OWN_INDEX 1u
#define SHM_FAULT_OTHER_INDEX 2u
#define SHM_FAULT_PEER_EPOCH 3u

/* Owner: create the object, or replace the one a dead owner left behind. */
static wf_status owner_create(shm_state *s, int *fd_out, uint32_t *holder_pid)
{
    *holder_pid = 0u;
    for (int attempt = 0; attempt < SHM_CREATE_TRIES; attempt++) {
        int fd;
        do {
            fd = shm_open(s->name, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, 0600);
        } while (fd < 0 && errno == EINTR);
        if (fd >= 0) {
            if (end_lock(fd, SHM_LOCK_OWNER) == END_BUSY) {
                /* Another owner opened the new object and locked it first: it has won,
                 * and the object is no longer ours to remove. */
                (void)close(fd);
                return WF_STATE;
            }
            *fd_out = fd;
            return WF_OK;
        }
        if (errno != EEXIST) {
            return WF_IO;
        }
        do {
            fd = shm_open(s->name, O_RDWR | O_CLOEXEC, 0);
        } while (fd < 0 && errno == EINTR);
        if (fd < 0) {
            if (errno == ENOENT) {
                continue; /* it has just been removed: try to create again */
            }
            return WF_IO; /* e.g. an object of another user that this process may not open */
        }
        int locked = end_lock(fd, SHM_LOCK_OWNER);
        uint32_t pid = read_pid(fd, offsetof(shm_header, owner_pid));
        if (locked == END_BUSY || (locked == END_NO_LOCKS && pid_alive(pid))) {
            *holder_pid = pid;
            (void)close(fd);
            return WF_STATE; /* a live owner holds this endpoint */
        }
        /* The previous owner is dead (the kernel dropped its lock, or its process is
         * gone). Remove its object, unless the name already refers to another one. */
        if (name_is_fd(s->name, fd)) {
            (void)shm_unlink(s->name);
        }
        (void)close(fd);
    }
    return WF_STATE; /* other processes keep creating and removing this name */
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
    s->slot_bytes = (uint32_t)WF_ALIGN_UP((size_t)cfg->max_frame_bytes + SHM_SLOT_HEADER_BYTES, 8u);
    wf_status st = wf_transport_name_(s->name, sizeof(s->name), "/wf.", cfg->endpoint);
    if (st != WF_OK) {
        return st;
    }
    if (wf_osal_lock_init(&s->map_lock) != WF_OK) {
        return WF_IO;
    }
    s->map_lock_ready = true;
    s->magic = SHM_STATE_MAGIC;
    if (!s->owner) {
        return WF_OK; /* attaches in start() */
    }

    uint32_t holder_pid = 0u;
    int fd = -1;
    wf_osal_hostcall_enter();
    st = owner_create(s, &fd, &holder_pid);
    if (st == WF_OK) {
        st = WF_IO;
        size_t bytes = object_bytes(s);
        int rc;
        do {
            rc = ftruncate(fd, (off_t)bytes);
        } while (rc != 0 && errno == EINTR);
        void *map = (rc == 0) ? mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) : MAP_FAILED;
        if (map != MAP_FAILED) {
            shm_header *h = (shm_header *)map;
            map_lock(s);
            s->fd = fd;
            s->hdr = h;
            s->map_bytes = bytes;
            map_unlock(s);
            s->epoch = new_epoch();
            s->index = SHM_INDEX_START;
            h->layout_abi = SHM_LAYOUT_ABI;
            h->runtime_abi = WF_RUNTIME_ABI;
            h->slot_bytes = s->slot_bytes;
            h->slots = s->slots;
            h->depth = s->depth;
            h->max_frame_bytes = s->max_frame_bytes;
            h->owner_sends = s->sender ? 1u : 0u;
            h->epoch = s->epoch;
            atomic_store_explicit(&h->owner_pid, (uint32_t)getpid(), memory_order_relaxed);
            atomic_store_explicit(&h->peer_pid, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->owner_state, SHM_END_ATTACHED, memory_order_relaxed);
            atomic_store_explicit(&h->peer_state, SHM_END_NONE, memory_order_relaxed);
            atomic_store_explicit(&h->peer_epoch, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->peer_generation, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->head, SHM_INDEX_START, memory_order_relaxed);
            atomic_store_explicit(&h->tail, SHM_INDEX_START, memory_order_relaxed);
            atomic_store_explicit(&h->owner_beat, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->peer_beat, 0u, memory_order_relaxed);
            atomic_store_explicit(&h->magic, SHM_MAGIC, memory_order_release); /* publish */
            map_lock(s);
            s->attached = true;
            map_unlock(s);
            st = WF_OK;
        } else {
            if (name_is_fd(s->name, fd)) {
                (void)shm_unlink(s->name);
            }
            (void)close(fd);
        }
    }
    wf_osal_hostcall_exit();
    if (st != WF_OK) {
        if (st == WF_STATE) {
            wf_log("wf: shm_ring %s: this endpoint already has a live owner (pid %lu); a second owner is refused",
                   s->name, (unsigned long)holder_pid);
        }
        s->magic = 0u;
        s->map_lock_ready = false;   /* R20: nothing else holds the lock of a failed init */
        wf_osal_lock_destroy(&s->map_lock);
    }
    return st;
}

/* Non-owner: map the object if it exists, is complete and matches our geometry, and
 * no other live peer is attached to it. */
static wf_status peer_attach(shm_state *s)
{
    wf_status st = WF_UNAVAILABLE;
    uint32_t holder_pid = 0u;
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
                int locked = end_lock(fd, SHM_LOCK_PEER);
                uint32_t pid = atomic_load_explicit(&h->peer_pid, memory_order_relaxed);
                if (locked == END_BUSY ||
                    (locked == END_NO_LOCKS && pid != (uint32_t)getpid() && pid_alive(pid) &&
                     atomic_load_explicit(&h->peer_state, memory_order_acquire) == SHM_END_ATTACHED)) {
                    holder_pid = pid;
                    st = WF_STATE; /* one peer per ring: a second one would corrupt the stream */
                } else {
                    map_lock(s);
                    s->fd = fd;
                    s->hdr = h;
                    s->map_bytes = bytes;
                    map_unlock(s);
                    s->epoch = h->epoch;
                    /* Continue where the previous peer of this ring stopped. A ring whose
                     * indices cannot both be right is emptied. */
                    uint32_t head = atomic_load_explicit(&h->head, memory_order_acquire);
                    uint32_t tail = atomic_load_explicit(&h->tail, memory_order_acquire);
                    if (head - tail > s->depth) {
                        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
                        if (s->sender) {
                            head = tail;
                            atomic_store_explicit(&h->head, head, memory_order_release);
                        } else {
                            tail = head;
                            atomic_store_explicit(&h->tail, tail, memory_order_release);
                        }
                    }
                    s->index = s->sender ? head : tail;
                    s->last_fault = 0u;
                    atomic_store_explicit(&h->peer_pid, (uint32_t)getpid(), memory_order_relaxed);
                    /* The owner reads peer_state first and peer_epoch after it, so the
                     * epoch must be in place before ATTACHED is published. */
                    atomic_store_explicit(&h->peer_epoch, h->epoch, memory_order_release);
                    atomic_fetch_add_explicit(&h->peer_generation, 1u, memory_order_release);
                    atomic_store_explicit(&h->peer_state, SHM_END_ATTACHED, memory_order_release);
                    map_lock(s);
                    s->attached = true;
                    map_unlock(s);
                    st = WF_OK;
                }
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
    if (st == WF_STATE && log_due(s)) {
        wf_log("wf: shm_ring %s: another live process (pid %lu) is attached to this end; a second %s is refused",
               s->name, (unsigned long)holder_pid, s->sender ? "sender" : "receiver");
    }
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

/* Owner: count a peer that attached again (stats.resets). */
static void owner_note_generation(shm_state *s)
{
    uint64_t gen = atomic_load_explicit(&s->hdr->peer_generation, memory_order_relaxed);
    if (gen != s->peer_generation_seen) {
        if (s->peer_generation_seen != 0u) {
            atomic_fetch_add_explicit(&s->resets, 1u, memory_order_relaxed); /* the peer came back */
        }
        s->peer_generation_seen = gen;
    }
}

/* Is the link usable right now? May attach (peer) as a side effect. */
static wf_status link_state(shm_state *s)
{
    if (s->owner) {
        if (!s->attached) {
            return WF_UNAVAILABLE; /* stopped */
        }
        shm_header *h = s->hdr;
        /* State first, epoch second: the peer stores its epoch before it publishes
         * ATTACHED, so an attached peer always shows the epoch it attached to. Read the
         * other way round, a first attach in between gave the old epoch with the new
         * state, and a matching peer looked like a mismatch. */
        if (atomic_load_explicit(&h->peer_state, memory_order_acquire) != SHM_END_ATTACHED) {
            return WF_UNAVAILABLE;
        }
        uint64_t peer_epoch = atomic_load_explicit(&h->peer_epoch, memory_order_acquire);
        if (peer_epoch != s->epoch) {
            /* Not a geometry or ABI mismatch (the peer checks those against this
             * object before it attaches) but a header that somebody damaged. The link is
             * unusable until it is repaired; nothing is reported that would make a
             * connection give up the messages it holds. */
            header_fault(s, SHM_FAULT_PEER_EPOCH, peer_epoch);
            return WF_UNAVAILABLE;
        }
        owner_note_generation(s);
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
        map_lock(s);
        s->attached = true;
        map_unlock(s);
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
    uint32_t head = s->index; /* our own count; the shared copy is only what we published */
    uint32_t shared = atomic_load_explicit(&h->head, memory_order_relaxed);
    if (shared != head) {
        /* Only this end writes head: a second sender, or a damaged header. */
        header_fault(s, SHM_FAULT_OWN_INDEX, shared);
        atomic_store_explicit(&h->head, head, memory_order_release);
    }
    uint32_t tail = atomic_load_explicit(&h->tail, memory_order_acquire);
    uint32_t used = head - tail;
    if (used > s->depth) {
        /* The receiver cannot have taken more than was sent, nor can more than depth
         * frames be waiting: this is not a tail that fits what this end has sent. */
        header_fault(s, SHM_FAULT_OTHER_INDEX, tail);
        if ((int32_t)(tail - head) > 0) {
            /* The receiver is ahead (it skipped forward after it saw a head that was not
             * ours). Follow it: indices only ever move forward, so nothing that was
             * delivered can be delivered again. The positions in between stay unwritten. */
            head = tail;
            s->index = head;
            atomic_store_explicit(&h->head, head, memory_order_release);
            used = 0u;
        }
        /* otherwise the receiver is too far behind: it skips forward when it looks */
    }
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
    memcpy(slot + 4, &head, sizeof(head));
    memcpy(slot + SHM_SLOT_HEADER_BYTES, frame, len);
    s->index = head + 1u;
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
    if (s->owner) {
        owner_note_generation(s); /* a receiving owner reads whatever is in the ring, peer or not */
    }
    uint32_t tail = s->index; /* our own count; the shared copy is only what we published */
    uint32_t shared = atomic_load_explicit(&h->tail, memory_order_relaxed);
    if (shared != tail) {
        /* Only this end writes tail: a second receiver, or a damaged header. */
        header_fault(s, SHM_FAULT_OWN_INDEX, shared);
        atomic_store_explicit(&h->tail, tail, memory_order_release);
    }
    uint32_t head = atomic_load_explicit(&h->head, memory_order_acquire);
    uint32_t used = head - tail;
    bool behind = false;
    if (used > s->depth) {
        /* More than depth frames cannot be waiting, and head cannot be behind tail: this
         * is not a head that fits what this end has received. Nothing is read on the
         * strength of it. Indices only ever move forward, so that a frame that was
         * delivered can never be delivered again. */
        if ((int32_t)used > 0) {
            /* Far ahead: whatever lies between is given up (counted), the sender follows. */
            atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
            s->index = head;
            atomic_store_explicit(&h->tail, head, memory_order_release);
            return WF_INVALID;
        }
        header_fault(s, SHM_FAULT_OTHER_INDEX, head);
        behind = true; /* wait: the sender republishes its count, or follows our tail */
    }
    if (used == 0u || behind) {
        wf_status st = link_state(s);
        bool lost = (st == WF_OK) && peer_lost_object(s);
        if (st == WF_OK && !lost) {
            if (!behind) {
                return WF_EMPTY;
            }
            atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
            return WF_UNAVAILABLE;
        }
        /* The other end has gone. It wrote its last frames before it said so, so look
         * once more: frames already in the ring are still delivered. */
        head = atomic_load_explicit(&h->head, memory_order_acquire);
        used = head - tail;
        if (used == 0u || used > s->depth) {
            if (!s->owner && (st == WF_UNAVAILABLE || lost)) {
                peer_detach(s);
                st = WF_UNAVAILABLE;
            }
            atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
            return st;
        }
    }
    const unsigned char *slot = h->data + (size_t)(tail & (s->slots - 1u)) * s->slot_bytes;
    uint32_t len32, written_for;
    memcpy(&len32, slot, sizeof(len32)); /* read once: the other process could rewrite it */
    memcpy(&written_for, slot + 4, sizeof(written_for));
    wf_status st = WF_OK;
    if (len32 > s->max_frame_bytes || written_for != tail) {
        /* An impossible length, or a slot that was not written for this position
         * (stale content, a second sender): never delivered. */
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
        st = WF_INVALID;
    } else if (len32 > cap) {
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
        st = WF_TOO_SMALL;
    } else {
        memcpy(frame, slot + SHM_SLOT_HEADER_BYTES, len32);
        /* A sender that respects the ring never touches an unread slot. Check that this
         * one was not rewritten under the copy before the frame is handed out. */
        uint32_t len_after, written_after;
        memcpy(&len_after, slot, sizeof(len_after));
        memcpy(&written_after, slot + 4, sizeof(written_after));
        if (len_after != len32 || written_after != tail) {
            atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
            st = WF_INVALID;
        } else {
            *len = len32;
            atomic_fetch_add_explicit(&s->received, 1u, memory_order_relaxed);
        }
    }
    if (used > atomic_load_explicit(&s->high_water, memory_order_relaxed)) {
        atomic_store_explicit(&s->high_water, used, memory_order_relaxed);
    }
    s->index = tail + 1u;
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
            map_lock(s);
            s->attached = false; /* the mapping and the owner's lock stay until release() */
            map_unlock(s);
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
    /* Remove the name only while it still refers to the object this owner created: if
     * the object has been replaced, the name belongs to somebody else. */
    if (s->owner && s->fd >= 0 && name_is_fd(s->name, s->fd)) {
        (void)shm_unlink(s->name);
    }
    unmap(s);
    wf_osal_hostcall_exit();
    s->magic = 0u;
    if (s->map_lock_ready) {
        s->map_lock_ready = false;
        wf_osal_lock_destroy(&s->map_lock);
    }
    return WF_OK;
}

/* R20: advance this end's beat, read the other end's. WF_UNAVAILABLE while no peer is
 * attached or after an orderly close (that end set its state to CLOSED). A peer killed
 * with SIGKILL stays ATTACHED in the header: its beat stops, and the watch reports it lost. */
static wf_status shm_heartbeat(void *state, uint64_t *peer_beat)
{
    shm_state *s = (shm_state *)state;
    if (s == NULL || peer_beat == NULL || s->magic != SHM_STATE_MAGIC || !s->map_lock_ready) {
        return WF_INVALID;
    }
    *peer_beat = 0u;
    wf_status st = WF_UNAVAILABLE;
    wf_osal_lock_acquire(&s->map_lock);
    if (s->hdr != NULL && s->attached) {
        shm_header *h = s->hdr;
        if (s->owner) {
            atomic_fetch_add_explicit(&h->owner_beat, 1u, memory_order_relaxed);
            if (atomic_load_explicit(&h->peer_state, memory_order_acquire) == SHM_END_ATTACHED) {
                *peer_beat = atomic_load_explicit(&h->peer_beat, memory_order_relaxed);
                st = WF_OK;
            }
        } else {
            atomic_fetch_add_explicit(&h->peer_beat, 1u, memory_order_relaxed);
            if (atomic_load_explicit(&h->owner_state, memory_order_acquire) == SHM_END_ATTACHED) {
                *peer_beat = atomic_load_explicit(&h->owner_beat, memory_order_relaxed);
                st = WF_OK;
            }
        }
    }
    wf_osal_lock_release(&s->map_lock);
    return st;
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
    .heartbeat = shm_heartbeat,
};
