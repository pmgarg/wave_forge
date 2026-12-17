/* WaveForge runtime, public C11 API (ABI 1).
 *
 * This header is the contract between generated code and the runtime library.
 * Generated code uses only what is declared here and never touches the bytes
 * inside the opaque objects. Every object is caller-allocated (static storage):
 * the runtime never calls malloc, on any target.
 *
 * The lifecycle is SCA-shaped: a component exposes initialize / configure /
 * query / start / stop / releaseObject, and an application manager drives a
 * static assembly through those operations in a defined order.
 */
#ifndef WF_H
#define WF_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define WF_RUNTIME_ABI 1u

/* Structs of this header grow by appending fields, and a field that an initialiser
 * leaves out is zero, which always selects the earlier behaviour. Tables written with
 * positional initialisers before a field was appended must keep compiling under
 * -Wextra -Werror, so this one warning is switched off for files that include wf.h.
 * New code should use designated initialisers. */
#if defined(__GNUC__)
#pragma GCC diagnostic ignored "-Wmissing-field-initializers"
#endif
#define WF_ALIGN_UP(n, a) ((((size_t)(n)) + ((size_t)(a) - 1u)) / (size_t)(a) * (size_t)(a))
#ifdef __cplusplus
#define WF_ALIGNAS(n) alignas(n)
#else
#define WF_ALIGNAS(n) _Alignas(n)
#endif

/* ---- status ----------------------------------------------------------- */
typedef enum {
    WF_OK = 0,
    WF_FULL = 1,        /* bounded queue or pool is full. From loan and post: nothing was taken.
                         * From wf_conn_commit and wf_conn_send: the message was discarded and
                         * counted; the loaned block is gone either way (see wf_conn_commit) */
    WF_EMPTY = 2,
    WF_INVALID = 3,     /* bad argument, malformed message, stale handle */
    WF_UNAVAILABLE = 4, /* peer not ready or lost */
    WF_TIMEOUT = 5,
    WF_STATE = 6,       /* operation not allowed in the current lifecycle state */
    WF_EXHAUSTED = 7,
    WF_IO = 8,
    WF_TOO_SMALL = 9,
    WF_VERSION = 10,    /* ABI or message type hash mismatch */
    WF_DROPPED = 11,    /* accepted by policy but discarded (drop_new, drop_oldest, keep_latest) */
    WF_ERR_NOT_CONNECTED = 12, /* the connection is disconnected (wf_conn_set_enabled / wf_app_disconnect) */
    WF_ERR_CAPACITY = 13       /* allocate: not enough capacity left; deallocate: more than is allocated */
} wf_status;

const char *wf_status_str(wf_status status);

/* ---- time ------------------------------------------------------------- */
uint64_t wf_now_us(void);            /* monotonic microseconds */
void wf_sleep_us(uint64_t us);       /* never call from a handler on a strict path */

/* ---- heap guard ------------------------------------------------------- */
/* Counts allocator calls when the program is linked with the runtime's allocation
 * wrappers (the `wf_heap_guard` target, see runtime/README.md).
 *
 * Counted: every call to malloc, calloc, realloc, aligned_alloc, posix_memalign and
 * free (of a non-NULL pointer) made by code that is linked into the executable: the
 * runtime, generated code, user code, static libraries, the RTOS kernel of a simulator
 * build. A violation is such a call made after wf_heap_freeze() by a thread that is
 * marked strict; calls from other threads are counted but are not violations.
 *
 * Not counted: calls made inside shared libraries on their own behalf (libc allocating
 * thread-local storage in pthread_create, stdio buffers, a C++ runtime), memory obtained
 * without these functions (mmap, brk; libc maps the thread stack when a context has no
 * static stack), and nothing at all when the wrappers are not linked.
 *
 * So a count of 0 says "the code linked into this executable called no allocator",
 * not "the heap of the process did not change". */
void wf_heap_freeze(void);
void wf_heap_thaw(void);
bool wf_heap_frozen(void);
void wf_heap_thread_strict(bool strict);   /* marks the calling thread */
uint64_t wf_heap_guard_calls(void);        /* allocator calls seen by the guard, as defined above */
uint64_t wf_heap_guard_violations(void);   /* of those: made by a strict thread after the freeze */
uint64_t wf_heap_alloc_count(void);        /* older name of wf_heap_guard_calls(), same value */
uint64_t wf_heap_violations(void);         /* older name of wf_heap_guard_violations(), same value */
bool wf_heap_guard_active(void);           /* false when wrappers are not linked */

/* ---- fixed-block pool ------------------------------------------------- */
#define WF_POOL_OPAQUE_BYTES 128u
#define WF_POOL_BLOCK_OVERHEAD 16u
#define WF_POOL_STORAGE_BYTES(block_bytes, count) \
    ((size_t)(count) * WF_ALIGN_UP((size_t)(block_bytes) + WF_POOL_BLOCK_OVERHEAD, 16u))

typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_POOL_OPAQUE_BYTES]; } wf_pool;

typedef struct {
    uint32_t capacity, in_use, high_water;
    uint64_t acquired, released, exhausted, invalid_release;
    uint64_t stale_loan_refused; /* R14: wf_loan handles of an earlier loan, refused (appended) */
} wf_pool_stats;

/* R14: a loan handle. `tag` names this one loan of the block: the block's tag goes up every
 * time it is handed out, so a late release / commit / cancel through a handle of an earlier
 * loan (the block was committed or cancelled and loaned again since) is refused with
 * WF_INVALID and counted in stale_loan_refused; the block stays with its current holder.
 * The plain pointer calls (wf_pool_release, wf_conn_commit, wf_conn_cancel) cannot tell one
 * loan of a block from the next and act on whoever holds it now. The tag is 24 bits wide:
 * a handle exactly 2^24 loans of the same block old is not recognised as stale. */
typedef struct {
    void *msg;      /* the block, as from wf_pool_acquire / wf_conn_loan */
    uint32_t tag;
} wf_loan;

wf_status wf_pool_init(wf_pool *pool, void *storage, size_t storage_bytes, uint32_t block_bytes, uint32_t count);
wf_status wf_pool_acquire(wf_pool *pool, void **block);   /* WF_EXHAUSTED when empty; safe from any thread */
wf_status wf_pool_release(wf_pool *pool, void *block);    /* WF_INVALID on foreign or double release */
void wf_pool_get_stats(const wf_pool *pool, wf_pool_stats *out);
wf_status wf_pool_acquire_loan(wf_pool *pool, wf_loan *loan);  /* R14: wf_pool_acquire with a tagged handle */
wf_status wf_pool_release_loan(wf_pool *pool, wf_loan loan);   /* R14: WF_INVALID and counted when stale */

/* ---- execution contexts ----------------------------------------------- */
/* A context is one thread (Linux) or task (RTOS) running a dispatch loop over
 * a bounded event queue. Handlers and timers of a component run in the
 * context the model assigns them to. */
typedef void (*wf_handler_fn)(void *instance, void *msg, uint64_t arg);

typedef struct {
    wf_handler_fn fn;
    void *instance;
    void *msg;          /* loaned pool block or NULL */
    wf_pool *msg_pool;  /* when non-NULL the context releases msg after fn returns */
    uint64_t arg;
} wf_event;

#define WF_CONTEXT_OPAQUE_BYTES 1024u
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_CONTEXT_OPAQUE_BYTES]; } wf_context;

typedef struct {
    const char *name;
    uint8_t priority;           /* 0..99, higher runs first; mapped per OS */
    uint32_t stack_bytes;
    void *stack;                /* static stack storage; may be NULL on Linux */
    wf_event *queue_storage;    /* array of queue_capacity events */
    uint32_t queue_capacity;
    const int *affinity;        /* CPU ids or NULL */
    uint32_t affinity_count;
    bool strict_heap;           /* mark the thread strict for the heap guard */
} wf_context_config;

typedef struct {
    uint64_t dispatched, posted, post_full, timer_fired, timer_overruns;
    uint32_t queue_high_water;
    uint64_t max_handler_us;
} wf_context_stats;

wf_status wf_context_init(wf_context *ctx, const wf_context_config *cfg);
wf_status wf_context_start(wf_context *ctx);
wf_status wf_context_post(wf_context *ctx, const wf_event *event);   /* nonblocking, any thread */
wf_status wf_context_stop(wf_context *ctx, uint64_t timeout_us);     /* drain bounded, then join */
bool wf_context_is_current(const wf_context *ctx);
void wf_context_get_stats(const wf_context *ctx, wf_context_stats *out);

/* ---- timers ----------------------------------------------------------- */
typedef enum { WF_OVERRUN_SKIP = 0, WF_OVERRUN_COALESCE = 1 } wf_overrun;

#define WF_TIMER_OPAQUE_BYTES 128u
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_TIMER_OPAQUE_BYTES]; } wf_timer;

typedef struct {
    const char *name;
    uint64_t period_us;
    wf_overrun overrun;   /* skip: missed periods are dropped, one call is made. coalesce: one extra
                           * call stands for all missed periods, directly before the call for the
                           * current period. Inside the handler wf_timer_call_missed() tells how many
                           * periods the running call stands for; wf_timer_missed() is the total. */
    wf_handler_fn fn;     /* called as fn(instance, NULL, now_us) in the owning context */
    void *instance;
    bool oneshot;         /* appended (WINNF-TIME): fire once; see wf_timer_start_at */
} wf_timer_config;

/* Timers must be initialised before their context is started. */
wf_status wf_timer_init(wf_timer *timer, wf_context *ctx, const wf_timer_config *cfg);
wf_status wf_timer_start(wf_timer *timer);
wf_status wf_timer_stop(wf_timer *timer);
uint64_t wf_timer_missed(const wf_timer *timer);  /* periods skipped or coalesced so far */

/* ---- codec helpers ---------------------------------------------------- */
typedef wf_status (*wf_encode_fn)(const void *msg, uint8_t *buf, size_t cap, size_t *len);
typedef wf_status (*wf_decode_fn)(const uint8_t *buf, size_t len, void *msg);

static inline void wf_wr_u8(uint8_t *p, uint8_t v) { p[0] = v; }
static inline void wf_wr_u16le(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static inline void wf_wr_u32le(uint8_t *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i)); }
static inline void wf_wr_u64le(uint8_t *p, uint64_t v) { for (int i = 0; i < 8; i++) p[i] = (uint8_t)(v >> (8 * i)); }
static inline uint8_t wf_rd_u8(const uint8_t *p) { return p[0]; }
static inline uint16_t wf_rd_u16le(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }
static inline uint32_t wf_rd_u32le(const uint8_t *p) { uint32_t v = 0; for (int i = 0; i < 4; i++) v |= (uint32_t)p[i] << (8 * i); return v; }
static inline uint64_t wf_rd_u64le(const uint8_t *p) { uint64_t v = 0; for (int i = 0; i < 8; i++) v |= (uint64_t)p[i] << (8 * i); return v; }

/* ---- transports (links between processes and domains) ----------------- */
/* Wire frame = 24-byte header + encoded message.
 *   u32 type_hash32 | u32 seq | u32 payload_len | u32 flags | u64 send_time_us   (little endian) */
#define WF_FRAME_HEADER_BYTES 24u
#define WF_TRANSPORT_STATE_MAX_BYTES 512u

typedef struct {
    const char *endpoint;       /* link name, unique per connection, e.g. "RefWaveform.c_app_mac" */
    uint32_t max_frame_bytes;   /* WF_FRAME_HEADER_BYTES + max encoded message */
    uint32_t queue_depth;
    bool sender;                /* this end sends */
    bool owner;                 /* this end creates and destroys the underlying resource */
    const void *plugin_config;  /* transport-specific, may be NULL */
} wf_transport_config;

typedef struct {
    uint64_t sent, received, full, malformed, unavailable, resets;
    uint32_t high_water;
} wf_transport_stats;

typedef struct {
    uint32_t abi_version;
    const char *name;
    size_t state_bytes;         /* <= WF_TRANSPORT_STATE_MAX_BYTES */
    wf_status (*init)(void *state, const wf_transport_config *cfg);
    wf_status (*start)(void *state);                                   /* WF_UNAVAILABLE until the peer is ready */
    wf_status (*try_send)(void *state, const uint8_t *frame, size_t len);
    wf_status (*try_recv)(void *state, uint8_t *frame, size_t cap, size_t *len);
    wf_status (*stop)(void *state);
    wf_status (*release)(void *state);
    wf_status (*stats)(const void *state, wf_transport_stats *out);
    /* R20, optional (NULL: the transport has no heartbeat). Advances this end's heartbeat and
     * reads the peer's into *peer_beat. WF_OK: a peer is attached (its beat may be stale);
     * WF_UNAVAILABLE: no peer is attached, or it closed the link in an orderly way; WF_IO:
     * the connection ended without an orderly close (the peer hung up: lost at once);
     * WF_FULL: what the peer sent is not read yet on this end (no verdict, the timeout
     * restarts). Called from the thread in wf_app_wait, concurrently with the data path. (appended) */
    wf_status (*heartbeat)(void *state, uint64_t *peer_beat);
} wf_transport_v1;

typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_TRANSPORT_STATE_MAX_BYTES]; } wf_transport_state;

extern const wf_transport_v1 wf_transport_shm_ring;     /* shared-memory SPSC ring (POSIX shm on the host) */
extern const wf_transport_v1 wf_transport_unix_socket;  /* SOCK_SEQPACKET, Linux only */

/* ---- peer liveness on remote links (R20) -------------------------------- */
/* One watch per link to another process. Every pass of wf_app_wait (about every 10 ms) ticks
 * the registered watches: the transport's heartbeat advances this end's beat and reads the
 * peer's. A peer whose beat has not moved for timeout_us while it is still attached is
 * PEER_LOST (counted once per loss in peer_lost), and so at once is one whose connection
 * ended without an orderly close (unix_socket); when its beat moves again it is ALIVE again
 * (peer_back). A peer that closed the link in an orderly way is CLOSED, not lost. This is
 * detection of a dead or hung peer process, not security: a hostile local process can keep
 * a beat going (README, "Trust model"). No heap: the watch is caller storage. */
typedef enum {
    WF_PEER_UNSUPPORTED = 0,  /* the transport has no heartbeat (a plug-in transport; shm_ring and unix_socket have one) */
    WF_PEER_WAITING,          /* no peer seen yet */
    WF_PEER_ALIVE,
    WF_PEER_LOST,             /* attached, but no heartbeat for timeout_us */
    WF_PEER_CLOSED            /* the peer closed the link in an orderly way */
} wf_peer_state;

#define WF_PEER_TIMEOUT_MS_DEFAULT 2000u

typedef struct wf_link_watch {
    const char *name;
    const wf_transport_v1 *transport;
    void *transport_state;
    uint64_t timeout_us;
    struct wf_link_watch *next;      /* registration list, owned by the runtime */
    uint64_t last_beat, last_seen_us;
    uint32_t state;                  /* wf_peer_state; these fields are accessed with atomic builtins */
    uint64_t peer_lost, peer_back, beats_seen;
} wf_link_watch;

typedef struct {
    wf_peer_state state;
    uint64_t peer_lost;              /* ALIVE -> LOST transitions */
    uint64_t peer_back;              /* LOST -> ALIVE transitions */
    uint64_t beats_seen;             /* changes of the peer's beat observed */
    uint64_t last_seen_age_us;       /* time since the peer's beat last moved (0: never seen) */
    uint64_t timeout_us;
} wf_link_watch_stats;

wf_status wf_link_watch_init(wf_link_watch *w, const char *name, const wf_transport_v1 *transport,
                             void *transport_state, uint64_t timeout_us);
wf_status wf_link_watch_register(wf_link_watch *w);   /* ticked from wf_app_wait from now on */
void wf_link_watch_unregister(wf_link_watch *w);
wf_peer_state wf_link_watch_tick(wf_link_watch *w, uint64_t now_us);
void wf_link_watch_tick_all(uint64_t now_us);          /* every registered watch */
void wf_link_watch_get_stats(const wf_link_watch *w, uint64_t now_us, wf_link_watch_stats *out);
const char *wf_peer_state_str(wf_peer_state state);

/* ---- connections (the sending side of a model connection) ------------- */
typedef enum { WF_OVF_RETURN_FULL = 0, WF_OVF_DROP_NEW, WF_OVF_DROP_OLDEST, WF_OVF_KEEP_LATEST } wf_overflow;
/* DIRECT: wf_conn_commit calls the destination handler itself, in the thread of the caller,
 * nested inside commit, and returns when the handler has returned. No context is involved
 * (dst_ctx is ignored), so the handler is NOT serialised with the other handlers and timers
 * of the receiving component: use it only into a component that has no context of its own
 * and a single caller. A handler that sends back over a DIRECT connection to its caller
 * recurses; each nesting level holds one loan of each connection until it returns.
 * LOCAL_QUEUE: the handler runs later in dst_ctx. REMOTE: the frame goes to a transport. */
typedef enum { WF_CONN_DIRECT = 0, WF_CONN_LOCAL_QUEUE, WF_CONN_REMOTE } wf_conn_kind;

/* FIX-RT R15: 768 (was 640) leaves room to grow; in use: 640 bytes on 64-bit hosts (the
 * REMOTE sending mutex is 160 of them), 592 on Cortex-R5. A compile-time size only: the
 * runtime and the code that declares connections are built from the same wf.h; frames,
 * shared memory and WF_RUNTIME_ABI do not change. */
#define WF_CONN_OPAQUE_BYTES 768u
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_CONN_OPAQUE_BYTES]; } wf_conn;

typedef struct {
    const char *name;
    wf_conn_kind kind;
    wf_overflow overflow;
    uint32_t msg_bytes;          /* sizeof the C message struct */
    uint32_t queue_depth;        /* the number of blocks: on loan, waiting and in the handler together.
                                  * DROP_OLDEST / KEEP_LATEST need 2 or more to accept a message
                                  * while a handler runs (README, "Connections") */
    void *pool_storage;          /* WF_POOL_STORAGE_BYTES(msg_bytes, queue_depth) */
    size_t pool_storage_bytes;
    uint64_t deadline_us;        /* 0 = none; late deliveries are counted */
    /* DIRECT and LOCAL_QUEUE: */
    wf_context *dst_ctx;         /* NULL for DIRECT */
    wf_handler_fn dst_handler;
    void *dst_instance;
    /* REMOTE: */
    const wf_transport_v1 *transport;
    void *transport_state;
    wf_encode_fn encode;
    uint32_t max_wire_bytes;
    uint32_t type_hash32;
    uint8_t *frame_scratch;      /* WF_FRAME_HEADER_BYTES + max_wire_bytes */
} wf_conn_config;

/* One definition for every kind of connection:
 *   sent       messages the connection accepted: wf_conn_commit / wf_conn_send returned WF_OK
 *   delivered  accepted messages that left the connection: the destination handler has
 *              returned (DIRECT, LOCAL_QUEUE) or the transport took the frame (REMOTE; the
 *              receiving process counts its side in wf_ingress_stats)
 *   dropped    messages discarded by the overflow policy: a new one that was not accepted
 *              (drop_new: WF_DROPPED, not in `sent`) or an accepted one that was evicted
 *              before it left (drop_oldest, keep_latest: in `sent`, never in `delivered`)
 *   full       calls that returned WF_FULL (return_full back-pressure); nothing was lost
 *   errors     messages lost to an encode or transport error, and invalid commits
 *   refused    calls that returned WF_ERR_NOT_CONNECTED
 * At any time: sent == delivered + evicted + still waiting (wf_conn_pending) [+ errors after
 * acceptance, REMOTE only]. With return_full nothing is evicted, so sent == delivered once
 * the connection has drained.
 *
 * Depth. A local connection holds at most queue_depth messages (on loan, waiting or in the
 * handler). A remote link has three stages, each bounded by its own queue_depth: the
 * sending connection (frames the transport could not take yet), the transport (shm_ring:
 * queue_depth frames in the ring; unix_socket: the kernel socket buffer instead) and the
 * receiving wf_ingress (messages waiting for the destination context). With return_full a
 * sender therefore sees WF_FULL only after up to three times queue_depth messages are
 * under way, and where a dropping policy discards (connection or ingress) depends on which
 * stage fills first. */
typedef struct {
    uint64_t sent, delivered, full, dropped, deadline_miss, errors;
    uint32_t high_water;
    uint64_t refused;            /* loans, commits and sends refused while disconnected (appended) */
    uint64_t dropped_at_stop;    /* part of `dropped`: accepted messages given up because the destination
                                  * context stopped before it handled them (appended) */
    uint64_t stale_loan_refused; /* R14: commits and cancels through a stale wf_loan handle (appended) */
} wf_conn_stats;

wf_status wf_conn_init(wf_conn *conn, const wf_conn_config *cfg);
/* Loan API: zero-copy inside a process. loan -> fill in place -> commit (or cancel). */
wf_status wf_conn_loan(wf_conn *conn, void **msg);    /* WF_FULL when queue_depth blocks are outstanding */
/* Commit takes the block whatever it returns, as long as `msg` is an outstanding loan of
 * this connection (otherwise WF_INVALID): do not touch, commit or cancel `msg` again.
 * WF_OK: accepted. WF_FULL (return_full and the queue is full), WF_DROPPED,
 * WF_ERR_NOT_CONNECTED and transport errors: this message was discarded and counted in the
 * statistics; to retry, loan a new block. */
wf_status wf_conn_commit(wf_conn *conn, void *msg);
wf_status wf_conn_cancel(wf_conn *conn, void *msg);
wf_status wf_conn_send(wf_conn *conn, const void *msg);  /* copy convenience: loan + memcpy + commit */
/* R14: the same loan / commit / cancel with a tagged handle (see wf_loan). A stale handle is
 * refused with WF_INVALID, counted in stale_loan_refused, and the block is not touched. */
wf_status wf_conn_loan_tagged(wf_conn *conn, wf_loan *loan);
wf_status wf_conn_commit_loan(wf_conn *conn, wf_loan loan);
wf_status wf_conn_cancel_loan(wf_conn *conn, wf_loan loan);
void wf_conn_get_stats(const wf_conn *conn, wf_conn_stats *out);

/* ---- ingress (the receiving side of a REMOTE connection) -------------- */
#define WF_INGRESS_OPAQUE_BYTES 640u
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_INGRESS_OPAQUE_BYTES]; } wf_ingress;

typedef struct {
    const char *name;
    const wf_transport_v1 *transport;
    void *transport_state;
    wf_decode_fn decode;
    uint32_t msg_bytes;
    uint32_t max_wire_bytes;
    uint32_t type_hash32;
    uint32_t queue_depth;
    void *pool_storage;
    size_t pool_storage_bytes;
    wf_overflow overflow;
    uint64_t deadline_us;
    wf_context *dst_ctx;
    wf_handler_fn dst_handler;
    void *dst_instance;
    uint8_t *frame_scratch;      /* WF_FRAME_HEADER_BYTES + max_wire_bytes */
} wf_ingress_config;

typedef struct {
    uint64_t received, delivered, malformed, version_mismatch, dropped, deadline_miss, seq_gaps;
    /* Of seq_gaps, the frames whose sequence number was the same as or older than the last one
     * (modulo 2^32): replayed, reordered or from a restarted peer. Counted, still delivered. */
    uint64_t seq_backwards;
} wf_ingress_stats;

wf_status wf_ingress_init(wf_ingress *in, const wf_ingress_config *cfg);
/* Receive up to max_msgs frames, validate, decode and post them to dst_ctx. Nonblocking. */
wf_status wf_ingress_poll(wf_ingress *in, uint32_t max_msgs, uint32_t *done);
void wf_ingress_get_stats(const wf_ingress *in, wf_ingress_stats *out);

/* ---- components (SCA-shaped) ------------------------------------------ */
/* Allocation-kind properties per component whose capacity the manager can track. */
#define WF_CAPACITY_SLOTS 16u
/* SCA-FINAL (S-06): the built-in capacity of a device that has no integer allocation property of
 * its own. Its total is the number of distinct component instances that the connection table
 * (wf_app.connections) connects to the device; it takes the capacity slot after the device's
 * allocation properties. wf_app_allocate_capacity / wf_app_deallocate_capacity and
 * wf_app_usage_state treat it as an allocation property of that id. */
#define WF_USERS_CAPACITY_ID "wf.users"
typedef enum { WF_KIND_APPLICATION = 0, WF_KIND_DEVICE = 1, WF_KIND_SERVICE = 2 } wf_component_kind;
typedef enum {
    WF_STATE_NEW = 0, WF_STATE_INITIALIZED, WF_STATE_RUNNING, WF_STATE_STOPPED, WF_STATE_RELEASED, WF_STATE_FAILED
} wf_lifecycle_state;
typedef enum {
    WF_T_U8 = 0, WF_T_U16, WF_T_U32, WF_T_U64, WF_T_I8, WF_T_I16, WF_T_I32, WF_T_I64, WF_T_BOOL, WF_T_F32, WF_T_F64,
    /* appended. The value is what configure/query copy, always `bytes` long:
     *   string    char[max_length + 1], NUL terminated; bytes = max_length + 1
     *   struct    the generated C struct; bytes = sizeof
     *   sequence  struct { uint32_t count; <elem> items[max_count]; }; bytes = sizeof */
    WF_T_STRING, WF_T_STRUCT, WF_T_SEQUENCE
} wf_prop_type;

/* Property kinds (SCA 4.1 property kinds), a mask in wf_property_desc.kinds. */
#define WF_PK_CONFIGURE 1u
#define WF_PK_QUERY 2u
#define WF_PK_ALLOCATION 4u
#define WF_PK_EXECPARAM 8u
#define WF_PK_FACTORYPARAM 16u
#define WF_PK_TEST 32u
#define WF_PK_EVENT 64u

typedef struct {
    const char *id;
    wf_prop_type type;
    bool readonly;
    uint32_t bytes;
    /* appended; zero in tables written before these fields existed */
    uint32_t kinds;       /* WF_PK_* mask. 0 = derived from readonly: readonly -> QUERY,
                           * otherwise CONFIGURE | QUERY (the behaviour before this field) */
    uint32_t max_count;   /* WF_T_SEQUENCE: capacity of items[]; wf_app_configure refuses a larger
                           * count. 0 = not checked */
} wf_property_desc;

/* The operations follow the SCA 4.1 component interfaces (LifeCycle, PropertySet,
 * ControllableInterface, TestableInterface, PortAccessor). The set of ports and possible
 * connections is static (no allocation), so PortAccessor is not a component operation:
 * the application manager connects and disconnects the entries of a static connection
 * table (wf_connection, wf_app_connect, wf_app_disconnect below). */
typedef struct {
    wf_status (*initialize)(void *self);
    wf_status (*configure)(void *self, uint32_t prop_index, const void *value, size_t bytes);
    wf_status (*query)(void *self, uint32_t prop_index, void *value, size_t cap, size_t *bytes);
    wf_status (*start)(void *self);
    wf_status (*stop)(void *self);
    wf_status (*release_object)(void *self);
    wf_status (*run_test)(void *self, uint32_t test_id);
} wf_component_ops;

typedef struct {
    const char *identifier;        /* instance id */
    const char *component_type;    /* component definition id */
    wf_component_kind kind;
    const wf_component_ops *ops;
    void *self;
    const wf_property_desc *properties;
    uint32_t property_count;
    wf_lifecycle_state state;      /* owned by the application manager */
    /* appended; zero in code written before these fields existed. All owned by the
     * application manager: read them through the wf_app_* functions only. */
    uint32_t admin_state;          /* wf_admin_state */
    uint32_t oper_disabled;        /* set by wf_app_set_operational_state */
    uint32_t busy;                 /* a life-cycle operation is in progress */
    uint64_t capacity_used[WF_CAPACITY_SLOTS];  /* per allocation-kind property, in table order */
} wf_component;

/* ---- application manager (the in-house lightweight core) -------------- */
#define WF_RESULT_REASON_MAX 96u   /* bytes kept of a reported reason, including the NUL */

/* One model connection that has at least one end in this process. The table is static,
 * writable storage; the manager owns `connected`. */
typedef struct {
    const char *id;                 /* connection id from the model */
    const char *from_instance, *from_port, *to_instance, *to_port;
    wf_conn *conn;                  /* sending end in this process, NULL if only the receiving end is here */
    bool connected;                 /* owned by the manager */
} wf_connection;

/* FIX-SCA S-08: one port of a component in this process (wf_app.ports, static, generated).
 * A uses port with a local sending connection can be connected at run time to any provides
 * port of the same interface in this process (wf_app_connect_ports below). */
typedef struct {
    const char *instance;           /* instance id */
    const char *port;               /* runtime port id */
    bool provides;                  /* true: provides port (a destination); false: uses port */
    const char *interface_id;       /* interface in the model: same interface, same message type */
    uint32_t msg_bytes;             /* sizeof the message struct */
    /* uses ports: */
    wf_conn *conn;                  /* the sending connection in this process; NULL: none here */
    wf_conn_kind kind;              /* kind of `conn` */
    /* provides ports: */
    wf_context *ctx;                /* the context that runs the handler; NULL: none */
    wf_handler_fn handler;
    void *dst_instance;
} wf_port_entry;

typedef struct {
    const char *name;
    wf_component **components;     /* in start order: devices, services, applications */
    uint32_t count;
    volatile int stop_requested;
    /* appended; zero (no table) in code written before these fields existed */
    wf_connection *connections;
    uint32_t connection_count;
    /* owned by the manager: the verdict of the run, see wf_app_report_result */
    uint32_t result;
    char result_reason[WF_RESULT_REASON_MAX];
    /* FIX-SCA S-08 (appended; zero = no table): the ports of this process's components */
    const wf_port_entry *ports;
    uint32_t port_count;
    /* SCA-LAST (appended; zero = no table): the execution contexts of this process's components,
     * each named "<instance>.<context>" (wf_context_config.name); see wf_app_set_exec_options */
    wf_context *const *contexts;
    uint32_t context_count;
} wf_app;

wf_status wf_app_initialize(wf_app *app);  /* initialize all; on failure release what was initialized, in reverse */
wf_status wf_app_start(wf_app *app);       /* start all; on failure stop what was started, in reverse */
wf_status wf_app_stop(wf_app *app);        /* reverse order */
wf_status wf_app_release(wf_app *app);     /* reverse order */
wf_component *wf_app_find(wf_app *app, const char *identifier);
wf_status wf_app_configure(wf_app *app, const char *identifier, const char *prop, const void *value, size_t bytes);
wf_status wf_app_query(wf_app *app, const char *identifier, const char *prop, void *value, size_t cap, size_t *bytes);
void wf_app_request_stop(wf_app *app);     /* callable from any handler */
bool wf_app_stop_requested(const wf_app *app);
/* Block the calling (main) thread until stop is requested, a termination signal arrives
 * (Linux) or duration_ms elapses (0 = no limit).
 *
 * Termination signals (hosted targets): wf_runtime_init() catches SIGINT and SIGTERM, and
 * SIGQUIT the same way (the AEP stop signal, SCA167 / SCA314; added by WP-B). The
 * first one only records the request, which wf_app_wait and wf_transport_wait_ready
 * observe, so that the program stops in order. If the program is still alive when another
 * SIGINT or SIGTERM arrives one second or more after the first, that signal ends the
 * process at once with its default action (nothing is cleaned up; signals closer together
 * count as one request). A program that never calls wf_app_wait can thus still be stopped
 * without SIGKILL. */
wf_status wf_app_wait(wf_app *app, uint64_t duration_ms);

/* ---- process entry helpers -------------------------------------------- */
/* Generated code defines wf_main(); the platform library provides the real entry point
 * (main() on Linux; on an RTOS a start-up task that calls wf_main after the scheduler runs). */
int wf_main(int argc, char **argv);
wf_status wf_runtime_init(void);           /* once per process, before anything else */
void wf_runtime_shutdown(void);
/* Bounded, allocation-free line output for results and diagnostics (stdout on hosted targets). */
void wf_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

/* ---- additions by the runtime package (ABI 1; nothing above changed) --- */
/* Semantics of everything in this header are documented in runtime/README.md. */

/* wf_log() formats into one static line of this many bytes; longer output is
 * truncated. A trailing newline is added when the text does not end in one. */
#define WF_LOG_LINE_MAX 8192u

/* Writes `len` bytes of `text` followed by one newline to the console (stdout on hosted
 * targets) under the same lock as wf_log(). No length limit, no formatting, no allocation;
 * partial writes are retried. Use it for output that may exceed WF_LOG_LINE_MAX, such as
 * the WF_RESULT line. */
void wf_write_line(const char *text, size_t len);

const char *wf_lifecycle_state_str(wf_lifecycle_state state);   /* "new", "initialized", "running", ... */

/* REMOTE connections keep messages the transport could not take yet (ring full, peer
 * not ready) in their bounded FIFO. They are retried on every loan/commit/send, by the
 * execution context that committed them, and by wf_conn_flush(), which returns WF_OK
 * when nothing is left and WF_FULL otherwise. wf_conn_pending() is the number of
 * committed messages not yet delivered (LOCAL_QUEUE) or not yet sent (REMOTE). */
wf_status wf_conn_flush(wf_conn *conn);
uint32_t wf_conn_pending(const wf_conn *conn);

/* A wf_handler_fn that polls an ingress: use it as a timer function with
 * instance = the wf_ingress, or post it as an event. Receives at most queue_depth frames. */
void wf_ingress_poll_handler(void *instance, void *msg, uint64_t arg);

/* Calls transport->start() until it stops returning WF_UNAVAILABLE, a termination signal
 * arrives (WF_UNAVAILABLE) or timeout_us elapses (WF_TIMEOUT). Sleeps 1 ms between tries;
 * for start-up code, not for handlers. */
wf_status wf_transport_wait_ready(const wf_transport_v1 *transport, void *state, uint64_t timeout_us);

/* plugin_config of wf_transport_unix_socket. NULL config or NULL directory selects the
 * abstract namespace; a directory selects a filesystem socket inside it. */
typedef struct {
    const char *directory;
} wf_unix_socket_config;

/* Why the last wf_app_wait() returned (it returns WF_OK in all three cases). */
typedef enum {
    WF_WAIT_NONE = 0, WF_WAIT_STOP_REQUESTED, WF_WAIT_SIGNAL, WF_WAIT_DURATION
} wf_wait_reason;
wf_wait_reason wf_app_wait_reason(void);

/* True once SIGINT or SIGTERM has arrived (hosted targets; always false elsewhere). For
 * start-up loops that run before wf_app_wait, such as waiting for the links of a process:
 * wf_app_stop_requested() is true as well from that moment on. */
bool wf_termination_requested(void);

/* ---- SCA completion: connections that can be disconnected -------------- */
/* A connection is enabled after wf_conn_init. While it is disabled, wf_conn_loan,
 * wf_conn_commit and wf_conn_send return WF_ERR_NOT_CONNECTED and count one `refused`
 * per call; no block stays out of the pool (commit still takes ownership: it puts the
 * block back). Messages accepted before the switch are still delivered or sent.
 * Callable from any thread, also while another thread is sending. */
wf_status wf_conn_set_enabled(wf_conn *conn, bool enabled);
bool wf_conn_enabled(const wf_conn *conn);

/* Connection table of the application (wf_app.connections). wf_app_initialize connects
 * every entry, wf_app_release disconnects every entry; in between:
 *   wf_app_connect     WF_OK, also when already connected. WF_INVALID: unknown id.
 *                      WF_STATE: an end that lives in this process is not initialised, or
 *                      (FIX-SCA S-08) its sending connection is connected elsewhere at run
 *                      time (wf_app_connect_ports); disconnect that first.
 *   wf_app_disconnect  WF_OK, also when already disconnected. WF_INVALID: unknown id.
 * With conn == NULL (only the receiving end is here) only `connected` is recorded:
 * the traffic is cut at the sending end, in the process that owns it. */
wf_connection *wf_app_find_connection(wf_app *app, const char *connection_id);
wf_status wf_app_connect(wf_app *app, const char *connection_id);
wf_status wf_app_disconnect(wf_app *app, const char *connection_id);

/* ---- FIX-SCA S-08: connections made at run time ------------------------- */
/* A uses port that has a local sending connection (wf_port_entry.conn, kind LOCAL_QUEUE or
 * DIRECT) can be pointed at another provides port of the same interface in this process.
 * No storage is added: the uses port's own connection (its pool, its queue depth and
 * overflow policy) carries the messages to the new destination. A uses port carries one
 * connection at a time.
 *
 * wf_conn_retarget points a disabled connection at `dst` (NULL: back to the destination it
 * was configured with). WF_OK also when it already points there. WF_INVALID: REMOTE, a
 * message size that differs, a LOCAL_QUEUE connection and a destination without a context,
 * or a DIRECT connection and any other destination than its own (a direct call runs the
 * handler in the sender's thread; only the model chose that pairing). WF_STATE: the
 * connection is enabled. WF_UNAVAILABLE: messages accepted earlier are still queued for, or
 * being handled by, the previous destination: retry once they are delivered. Safe against
 * concurrent senders and the destination contexts; control calls are serialised by the
 * caller. A commit that passed the enabled check just before the disconnect may still be
 * delivered to the new destination (same message type).
 * wf_conn_retargeted: the connection points elsewhere than its configured destination.
 * wf_conn_targets: it points at `dst` (NULL: its configured destination).
 * wf_conn_external: it carries a connection made by wf_app_connect_ports that has not been
 * ended yet (by wf_app_disconnect_port, or by a release once its messages have drained). */
wf_status wf_conn_retarget(wf_conn *conn, const wf_port_entry *dst);
bool wf_conn_retargeted(const wf_conn *conn);
bool wf_conn_targets(const wf_conn *conn, const wf_port_entry *dst);
bool wf_conn_external(const wf_conn *conn);

/* The port `instance`.`port` of wf_app.ports; NULL when not there. */
const wf_port_entry *wf_app_find_port(const wf_app *app, const char *instance, const char *port);
/* Connect uses port from_instance.from_port to provides port to_instance.to_port.
 *   WF_OK          connected: the uses port's connection points at the provides port and is
 *                  enabled.
 *   WF_INVALID     unknown port, not a uses / provides port, no local sending connection,
 *                  another interface or message size, or the connection cannot point there
 *                  (see wf_conn_retarget).
 *   WF_STATE       an end is not initialised (or released), or the uses port already
 *                  carries a connection (its model connection or one made here).
 *   WF_TIMEOUT     messages for the previous destination were still waiting after
 *                  drain_timeout_us; nothing changed.
 * wf_app_disconnect_port ends the run-time connection of the uses port: its connection is
 * disabled and pointed back at its configured destination (WF_TIMEOUT: disabled, not
 * pointed back yet; call again). WF_OK also when the port carries no run-time connection;
 * its model connection is not touched (that is wf_app_disconnect). WF_INVALID: unknown port.
 * While a uses port carries a run-time connection, wf_app_connect and wf_app_disconnect of
 * its model connection leave the sending connection alone. Not from a handler of a context
 * the call may wait for. Releasing a component ends the run-time connections from and to it
 * (without waiting: one whose earlier messages are still queued stays disabled until
 * wf_app_disconnect_port succeeds). */
wf_status wf_app_connect_ports(wf_app *app, const char *from_instance, const char *from_port,
                               const char *to_instance, const char *to_port, uint64_t drain_timeout_us);
wf_status wf_app_disconnect_port(wf_app *app, const char *from_instance, const char *from_port,
                                 uint64_t drain_timeout_us);

/* ---- SCA completion: per-component life cycle ------------------------- */
/* The same operations and state rules as the whole-application functions, for one
 * component. WF_INVALID: unknown identifier. WF_STATE: not allowed in the component's
 * state, or another life-cycle operation on this component is in progress. A failing
 * initialize or start leaves the component FAILED and returns the operation's status.
 * A failing stop returns the operation's status and changes nothing: the component is
 * RUNNING as before and usable, the stop can be repeated, and (so that a shutdown is never
 * blocked) such a component may be released without a successful stop.
 *
 * RELEASED is final, and FAILED can only be released: a component is not initialised a
 * second time in the same process (also after a failed wf_app_initialize, which leaves the
 * failing component FAILED and releases the ones it had initialised).
 *
 * What stop does and does not do: it calls the component's stop operation and records
 * STOPPED. It does not stop delivery. Contexts belong to the process, not to a component,
 * so messages still reach the handlers of a stopped component and its timers still fire
 * until the contexts are stopped. A component that must be silent while stopped stops its
 * timers in its stop operation and checks wf_component_running() at the top of its
 * handlers; a sender is cut off with wf_app_disconnect.
 *   initialize   NEW -> INITIALIZED; then connects the table entries whose local ends are all initialised
 *   start        INITIALIZED or STOPPED -> RUNNING
 *   stop         RUNNING -> STOPPED; stays RUNNING when the stop operation fails
 *   release      INITIALIZED, STOPPED or FAILED (or RUNNING after a failed stop) -> RELEASED;
 *                disconnects its table entries first
 *   run_test     INITIALIZED, RUNNING or STOPPED; the state does not change.
 *                WF_UNAVAILABLE when the component has no run_test operation. */
wf_status wf_app_component_initialize(wf_app *app, const char *identifier);
/* The state as the manager last recorded it; callable from any thread and from handlers. */
wf_lifecycle_state wf_component_state(const wf_component *component);
bool wf_component_running(const wf_component *component);   /* state is WF_STATE_RUNNING */
/* STOP-BUG hook: the last stop of the component failed (it is RUNNING and may be released). */
bool wf_component_stop_failed(const wf_component *component);
wf_status wf_app_component_start(wf_app *app, const char *identifier);
wf_status wf_app_component_stop(wf_app *app, const char *identifier);
wf_status wf_app_component_release(wf_app *app, const char *identifier);
wf_status wf_app_component_run_test(wf_app *app, const char *identifier, uint32_t test_id);

/* ---- SCA completion: device state and capacity ------------------------ */
typedef enum { WF_USAGE_IDLE = 0, WF_USAGE_ACTIVE = 1, WF_USAGE_BUSY = 2 } wf_usage_state;
typedef enum { WF_ADMIN_UNLOCKED = 0, WF_ADMIN_LOCKED = 1, WF_ADMIN_SHUTTING_DOWN = 2 } wf_admin_state;
typedef enum { WF_OPER_ENABLED = 0, WF_OPER_DISABLED = 1 } wf_operational_state;

/* Capacity of an allocation-kind property (WF_PK_ALLOCATION, integer type). The value
 * of the property, read with the component's query operation, is the total; the manager
 * keeps the allocated amount in wf_component (no allocation, any thread may call).
 *   allocate    WF_OK. WF_ERR_CAPACITY: less than `amount` is left, nothing changed.
 *               WF_STATE: component not initialised, admin state not UNLOCKED, or
 *               operational state DISABLED. WF_INVALID: unknown component or property,
 *               or not an integer allocation property. WF_EXHAUSTED: the property is
 *               beyond the first WF_CAPACITY_SLOTS allocation properties.
 *               SCA-FINAL: WF_USERS_CAPACITY_ID is accepted for a device without an integer
 *               allocation property (see its definition), WF_INVALID for any other component.
 *   deallocate  WF_OK. WF_ERR_CAPACITY: more than is allocated, nothing changed.
 *               Allowed in every admin state.
 * Releasing the component clears its allocations. */
wf_status wf_app_allocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
wf_status wf_app_deallocate_capacity(wf_app *app, const char *identifier, const char *prop, uint64_t amount);
/* SCA-FINAL: the total of an allocation property (or of WF_USERS_CAPACITY_ID) as allocate counts it.
 * WF_INVALID: unknown component or property, or not an integer allocation property. */
wf_status wf_app_capacity_total(wf_app *app, const char *identifier, const char *prop, uint64_t *total);
/* SCA-LAST: the amount allocated now of the same capacity (what allocate has handed out and
 * deallocate not yet taken back). Same WF_INVALID cases as wf_app_capacity_total. */
wf_status wf_app_capacity_used(wf_app *app, const char *identifier, const char *prop, uint64_t *used);

/* ---- SCA-LAST: execute options of a component instance ---------------------- */
/* STACK_SIZE and PRIORITY for every context of `identifier` (wf_app.contexts whose name starts with
 * "<identifier>."), before the threads start. The SPD gives one stacksize (the largest stack of the
 * instance's contexts) and one priority (the highest), so the options move those and the other
 * contexts keep their relation: with PRIORITY p each context's priority moves by p - highest; with
 * STACK_SIZE s each context's stack is scaled by s / largest (the largest becomes s). All contexts or
 * none are changed.
 *   WF_OK          applied (what was asked, read back with wf_context_get_sched).
 *   WF_INVALID     unknown instance, a value outside the model limits (WF_CONTEXT_*), or a context
 *                  that would leave them (a priority below 0, a stack below WF_CONTEXT_STACK_MIN).
 *   WF_UNAVAILABLE the instance has no execution context in this process (nothing to apply to).
 *   WF_STATE       a context of the instance has been started: the image runs, nothing changed.
 *   WF_TOO_SMALL   a context's static stack storage is smaller than its new stack. */
typedef struct {
    bool set_stack;
    uint32_t stack_bytes;   /* STACK_SIZE */
    bool set_priority;
    uint32_t priority;      /* PRIORITY */
} wf_exec_options;
wf_status wf_app_set_exec_options(wf_app *app, const char *identifier, const wf_exec_options *options);
/* The largest stack and the highest priority of the instance's contexts as they stand (requested):
 * the values an SPD stacksize / priority describes. WF_INVALID / WF_UNAVAILABLE as above. */
wf_status wf_app_exec_options(wf_app *app, const char *identifier, wf_exec_options *out);
/* IDLE: nothing allocated. BUSY: something allocated and no allocation property has
 * capacity left. ACTIVE: otherwise. IDLE for an unknown component. */
wf_usage_state wf_app_usage_state(wf_app *app, const char *identifier);
/* UNLOCKED after start-up. Setting LOCKED while capacity is allocated gives SHUTTING_DOWN,
 * which becomes LOCKED when the last capacity is deallocated. SHUTTING_DOWN cannot be
 * set directly (WF_INVALID). LOCKED for an unknown component. */
wf_admin_state wf_app_admin_state(wf_app *app, const char *identifier);
wf_status wf_app_set_admin_state(wf_app *app, const char *identifier, wf_admin_state state);
/* DISABLED when the component is FAILED or was set DISABLED, and for an unknown component. */
wf_operational_state wf_app_operational_state(wf_app *app, const char *identifier);
wf_status wf_app_set_operational_state(wf_app *app, const char *identifier, wf_operational_state state);

/* ---- timers: the missed count of the running call ---------------------- */
/* Callable from inside a timer handler: how many missed periods the running call accounts
 * for. 0 for a call that is on time. skip: the one call returns the number of periods that
 * were dropped before it. coalesce: the catch-up call returns the number of missed periods
 * it stands for, the call for the current period that follows returns 0.
 * 0 outside a timer handler. */
uint64_t wf_timer_call_missed(void);

/* ---- contexts: requested and effective scheduling ---------------------- */
/* A priority or CPU affinity that cannot be applied does not stop a context from
 * starting. What was asked for and what is in effect can be read here, per context. */
typedef enum { WF_SCHED_OTHER = 0, WF_SCHED_FIFO = 1, WF_SCHED_RR = 2, WF_SCHED_RTOS = 3 } wf_sched_policy;
typedef enum {
    WF_SCHED_APPLIED = 0,      /* in effect as requested (also: nothing was requested) */
    WF_SCHED_NOT_ENABLED = 1,  /* Linux: real-time scheduling is opt-in, WF_RT_SCHED=1 was not set */
    WF_SCHED_DENIED = 2,       /* the operating system refused (no permission) */
    WF_SCHED_UNSUPPORTED = 3,  /* not possible here: no such CPU, or a single-core RTOS configuration */
    WF_SCHED_PARTIAL = 4,      /* affinity: only some of the requested CPUs exist */
    WF_SCHED_NOT_STARTED = 5   /* the context has never been started */
} wf_sched_result;
typedef struct {
    bool started;                     /* false: only the requested_* fields are meaningful */
    wf_sched_policy requested_policy; /* Linux: FIFO when priority > 0, else OTHER. RTOS: RTOS */
    wf_sched_policy effective_policy;
    uint32_t requested_priority;      /* wf_context_config.priority, 0..99 */
    uint32_t effective_priority;      /* priority in effect in the unit of the OS: SCHED_FIFO/RR
                                       * priority (0 with OTHER), or the RTOS task priority */
    wf_sched_result priority_result;
    uint32_t requested_cpus;          /* wf_context_config.affinity_count; 0 = no affinity asked */
    uint32_t effective_cpus;          /* CPUs the context may run on; 0 = unknown */
    wf_sched_result affinity_result;
    uint32_t requested_stack_bytes;   /* SCA-LAST (appended): wf_context_config.stack_bytes, or the
                                       * value wf_context_set_exec set */
} wf_context_sched;
wf_status wf_context_get_sched(const wf_context *ctx, wf_context_sched *out);
/* One line for a run report, without a newline, e.g.
 *   "rx: requested FIFO 99, got OTHER 0 (WF_RT_SCHED not set); affinity 1 cpu requested, not applied (no such CPU), runs on 4"
 * Returns the length written (truncated to cap - 1); 0 for an invalid argument. */
size_t wf_context_sched_str(const wf_context *ctx, char *buf, size_t cap);
const char *wf_sched_policy_str(wf_sched_policy policy);   /* "OTHER", "FIFO", "RR", "RTOS" */
const char *wf_sched_result_str(wf_sched_result result);   /* "applied", "not enabled", ... */

/* ---- contexts: stack size and priority as execute options (SCA-LAST) -------- */
/* SCA 4.1 STACK_SIZE and PRIORITY (3.1.3.4.1.6.3.6 / .7; SCA75, SCA224, SCA226) take effect on a
 * context before its thread starts. The limits are the model's (schemas/model.schema.json). */
#define WF_CONTEXT_STACK_MIN 1024u
#define WF_CONTEXT_STACK_MAX 16777216u
#define WF_CONTEXT_PRIORITY_MAX 99u
/* Sets the stack size and the priority the thread will be created with.
 *   WF_OK       set; wf_context_get_sched reports them as requested.
 *   WF_INVALID  bad context, priority above 99, or stack_bytes outside the model limits.
 *   WF_STATE    the context has been started: its thread exists, nothing changed.
 *   WF_TOO_SMALL the context runs on static stack storage (RTOS) smaller than stack_bytes.
 * Bare metal: contexts share the main stack, so stack_bytes is recorded only (as the model's). */
wf_status wf_context_set_exec(wf_context *ctx, uint32_t stack_bytes, uint32_t priority);
/* The context's name (wf_context_config.name); NULL for an invalid context. */
const char *wf_context_name(const wf_context *ctx);

/* ==== WINNF-TIME: time service (WInnForum TS-3004-aligned), ABI 1 ======== */
/* Begin of the WINNF-TIME section. Only declarations are appended here; nothing above
 * changed. Semantics in detail: runtime/README.md, "Time service". No allocation: the
 * timebase table is static memory of the process, read through a seqlock (any thread,
 * lock-free for readers).
 *
 * Every value is a signed count of nanoseconds in one timebase:
 *   WF_TB_MONOTONIC  the clock of this domain, the one wf_now_us() and the timers read.
 *   WF_TB_TERMINAL   terminal time (TS-3004 §1.5.3.1): monotonic, never stepped. On the
 *                    current platforms it is the same clock as WF_TB_MONOTONIC (POSIX:
 *                    CLOCK_MONOTONIC; FreeRTOS: the tick count, so its resolution is one
 *                    tick, see wf_time_resolution_ns). On a board it is meant to become a
 *                    counter that every domain reads (hdl/wf_time_counter.sv); not yet.
 *   WF_TB_TAI, WF_TB_UTC  system time, the time of day (§1.5.3.2): ns since
 *                    2000-01-01T00:00:00 on that scale. One joint estimate:
 *                    UTC = TAI - wf_time_tai_utc_offset() seconds. It may jump when a
 *                    better reference arrives.
 *   WF_TB_SPECIFIC0 + n  application-specific times (§1.5.3.3), n < WF_TB_SPECIFIC_COUNT.
 *   WF_TB_XCVR0 + n      transceiver times, n < WF_TB_XCVR_COUNT.
 * Every timebase other than MONOTONIC and TERMINAL is a linear map from terminal time set
 * by wf_time_provide:  value = ref.value.ns + (terminal - ref.stamp) * (1 + rate_ppb / 1e9).
 * Before its first reference such a timebase is unknown: wf_time_now and wf_time_convert
 * return WF_UNAVAILABLE and set uncertainty_ns to WF_TIME_UNCERTAINTY_UNKNOWN.
 *
 * Uncertainty (§1.6): uncertainty_ns bounds the error of `ns` (95 %), in ns. For a mapped
 * timebase it is the reference's uncertainty + the stamping uncertainty (the terminal
 * clock's resolution) + the terminal rate uncertainty (ppb) times the terminal time
 * elapsed since the reference. Saturating; the top codes are reserved (below). */
typedef uint16_t wf_timebase;
#define WF_TB_MONOTONIC 0u
#define WF_TB_TERMINAL 1u
#define WF_TB_TAI 2u
#define WF_TB_UTC 3u
#define WF_TB_SPECIFIC0 16u
#define WF_TB_SPECIFIC_COUNT 16u
#define WF_TB_XCVR0 32u
#define WF_TB_XCVR_COUNT 16u
#define WF_TB_COUNT 48u                       /* valid ids are < WF_TB_COUNT; 4..15 are reserved */

#define WF_TIME_UNCERTAINTY_MAX_NS 0xFFFFFFFCu  /* the largest stated uncertainty (about 4.29 s) */
#define WF_TIME_UNCERTAINTY_BEYOND 0xFFFFFFFDu  /* larger than WF_TIME_UNCERTAINTY_MAX_NS */
#define WF_TIME_UNCERTAINTY_UNKNOWN 0xFFFFFFFEu /* no reference yet: the value means nothing */
#define WF_TIME_UNCERTAINTY_UNDEFINED 0xFFFFFFFFu
#define WF_TIME_RATE_UNKNOWN 0xFFFFFFFFu        /* rate uncertainty not stated (ppb) */

/* wf_time.flags */
#define WF_TIME_F_MONOTONIC 0x0001u      /* read: this timebase never jumps (MONOTONIC, TERMINAL) */
#define WF_TIME_F_RATE_UNKNOWN 0x0002u   /* read: the terminal rate uncertainty is not stated, so the
                                          * uncertainty does not include growth since the reference */
#define WF_TIME_F_RATE_ESTIMATE 0x0004u  /* provide: also estimate the rate of the timebase from the
                                          * previous reference of the same timebase */

/* Who provided a reference (TS-3004 §1.5.2.4 numbers sources; these are WaveForge's own). */
#define WF_TIME_SOURCE_NONE 0u
#define WF_TIME_SOURCE_OPERATOR 1u
#define WF_TIME_SOURCE_GNSS 2u
#define WF_TIME_SOURCE_NETWORK 3u        /* PTP, NTP */
#define WF_TIME_SOURCE_APP0 129u         /* application-defined sources: 129 and above */
#define WF_TIME_SOURCE_SIMULATED 200u    /* host simulations, e.g. a simulated GNSS receiver */

typedef struct {
    int64_t ns;               /* nanoseconds in timebase `tb` */
    uint32_t uncertainty_ns;  /* see above; WF_TIME_UNCERTAINTY_* codes */
    wf_timebase tb;
    uint16_t flags;           /* WF_TIME_F_* */
} wf_time;

/* A time reference (§1.6.4): a value in some timebase, the terminal time at which it was
 * true (its time stamp) and, inside `value`, its uncertainty. */
typedef struct {
    wf_time value;
    int64_t stamp_terminal_ns;
} wf_time_ref;

/* The current time in `tb`. WF_INVALID: unknown id or out == NULL. WF_UNAVAILABLE: no
 * reference yet (out->ns is 0, out->uncertainty_ns WF_TIME_UNCERTAINTY_UNKNOWN). */
wf_status wf_time_now(wf_timebase tb, wf_time *out);
/* The same instant in another timebase, through terminal time. The uncertainty is the
 * input's plus that of both maps at that instant. WF_UNAVAILABLE: either side unknown, or
 * the input's uncertainty is UNKNOWN or UNDEFINED. `out` may alias `in`. */
wf_status wf_time_convert(const wf_time *in, wf_timebase to, wf_time *out);
/* Provide a reference for TAI, UTC (either one sets the joint system time), a specific or
 * a transceiver time (TS-3004 StandardTimeProvision and SpecificTimeHandling). The map's
 * rate is kept unless ref->value.flags has WF_TIME_F_RATE_ESTIMATE and an earlier
 * reference exists (clamped to +-1000000 ppb). ref->value.tb is ignored. WF_INVALID for
 * MONOTONIC and TERMINAL (terminal time is never set) and for unknown ids. Subscribers
 * (wf_time_subscribe) are called in the caller's thread after the update. */
wf_status wf_time_provide(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id);
/* The last reference provided for `tb` (as stored, TAI for both TAI and UTC with UTC's
 * value converted), and its source. WF_UNAVAILABLE before the first. source_id may be NULL. */
wf_status wf_time_last_reference(wf_timebase tb, wf_time_ref *ref, uint16_t *source_id);
/* Forget the references of `tb` (WF_TB_TAI or WF_TB_UTC: the system time); unknown again. */
wf_status wf_time_forget(wf_timebase tb);
/* Rate uncertainty of the terminal clock in ppb (§3.3), the same for every timebase.
 * WF_UNAVAILABLE (and *ppb = WF_TIME_RATE_UNKNOWN) until stated with the setter, which a
 * board support package or start-up code calls with the board pack's value. */
wf_status wf_time_rate_uncertainty_ppb(wf_timebase tb, uint32_t *ppb);
wf_status wf_time_set_rate_uncertainty_ppb(uint32_t ppb);   /* WF_TIME_RATE_UNKNOWN clears it */
/* The rate of a mapped timebase relative to terminal time, ppb (0 for MONOTONIC/TERMINAL). */
wf_status wf_time_rate_ppb(wf_timebase tb, int32_t *ppb);
/* Resolution of the terminal clock in ns: the stamping uncertainty of a terminal read. */
uint32_t wf_time_resolution_ns(void);
/* TAI - UTC in whole seconds (leap seconds). 37 until set. */
int32_t wf_time_tai_utc_offset(void);
wf_status wf_time_set_tai_utc_offset(int32_t seconds);
/* Reference notification (TS-3004 ReferencesNotification): up to WF_TIME_SUBSCRIBERS_MAX
 * callbacks, called in the providing thread after every successful wf_time_provide.
 * WF_EXHAUSTED when the table is full; unsubscribe matches fn and arg. */
#define WF_TIME_SUBSCRIBERS_MAX 8u
typedef void (*wf_time_ref_fn)(void *arg, wf_timebase tb, const wf_time_ref *ref, uint16_t source_id);
wf_status wf_time_subscribe(wf_time_ref_fn fn, void *arg);
wf_status wf_time_unsubscribe(wf_time_ref_fn fn, void *arg);
/* Name of a timebase id: "monotonic", "terminal", "tai", "utc", "specific", "xcvr", "invalid". */
const char *wf_time_timebase_str(wf_timebase tb);

/* Timers at an absolute time. wf_timer_config gains `oneshot` (appended; zero = periodic,
 * the earlier behaviour). A one-shot timer fires once and becomes inactive; its period_us
 * may be 0 and is the delay that wf_timer_start uses (0: fires at once).
 * wf_timer_start_at arms the first deadline at the absolute time `first_deadline`, in any
 * known timebase: it is converted ONCE, when armed, to this domain's clock, so a later
 * jump of TAI/UTC does not move it. A periodic timer then keeps its grid of period_us from
 * that instant. A deadline in the past fires at once with a missed count of 0 (a periodic
 * timer's grid is moved forward by whole periods). Valid before and after the context is
 * started (wf_context_start keeps an absolute deadline). WF_INVALID: bad timer or time;
 * WF_UNAVAILABLE: the timebase is unknown. */
wf_status wf_timer_start_at(wf_timer *timer, const wf_time *first_deadline);
/* ==== end of the WINNF-TIME section ===================================== */

/* ---- the functional verdict of a run ----------------------------------- */
/* A component declares whether the run did what it should, from any hook or handler,
 * without returning an error from a life-cycle operation. Rules: a failure is final (a
 * later ok does not clear it) and the first failure keeps its reason; without a failure
 * the result is OK once anybody reported ok, with the first reason given. `reason` may be
 * NULL; at most WF_RESULT_REASON_MAX - 1 bytes are kept. Any thread, no allocation.
 * wf_app_result copies the reason (always terminated when cap > 0; reason may be NULL).
 * The verdict also reaches the exit status: the platform entry point returns
 * wf_exit_code(wf_main(...)), which is 1 when wf_main returned 0 but a component of any
 * application in the process reported a failure. A report line that states the verdict
 * is the business of the generated wf_main (wf_app_result gives it the data). */
typedef enum { WF_RESULT_NONE = 0, WF_RESULT_OK = 1, WF_RESULT_FAILED = 2 } wf_run_result;
void wf_app_report_result(wf_app *app, bool ok, const char *reason);
wf_run_result wf_app_result(wf_app *app, char *reason, size_t cap);
int wf_exit_code(int wf_main_result);
/* STOP-BUG hook: forget that a failure was reported in this process, so that wf_exit_code no
 * longer turns it into exit status 1. For component test harnesses only, between tests: a
 * component test has no run to judge, and a verdict reported by the component under test
 * (checked with wf_app_result) must not fail the test executable. */
void wf_exit_code_forget_failures(void);

/* ---- WP-B: events (SCA 4.1 3.1.2.2) --------------------------------------- */
/* Static in-process event channels with the push model (src/wf_event.c). IDM_Channel and
 * ODM_Channel always exist (SCA3). A consumer is a callback; wf_event_push calls every
 * consumer of the channel synchronously in the caller's thread (outside the internal lock,
 * so a consumer may push or disconnect). An empty channel is not an error (SCA425). Each
 * channel keeps its last WF_EVENT_HISTORY events. Any thread, no allocation. */
#define WF_EVENT_ID_BYTES 64u
#define WF_EVENT_CHANNEL_MAX 8u
#define WF_EVENT_CONSUMER_MAX 16u
#define WF_EVENT_SUPPLIER_MAX 16u
#define WF_EVENT_HISTORY 16u
#define WF_EVENT_IDM_CHANNEL "IDM_Channel"
#define WF_EVENT_ODM_CHANNEL "ODM_Channel"

/* StandardEvent enumerations, in the order of SCA 4.1 Appendix C. */
typedef enum {
    WF_SC_ADMINISTRATIVE_STATE_EVENT = 0, WF_SC_OPERATIONAL_STATE_EVENT = 1, WF_SC_USAGE_STATE_EVENT = 2
} wf_state_category;
typedef enum {
    WF_SC_LOCKED = 0, WF_SC_UNLOCKED, WF_SC_SHUTTING_DOWN, WF_SC_ENABLED, WF_SC_DISABLED,
    WF_SC_IDLE, WF_SC_ACTIVE, WF_SC_BUSY
} wf_state_change;
typedef enum { WF_CC_ADDED = 0, WF_CC_REMOVED = 1 } wf_component_change;
typedef enum { WF_EVENT_STATE_CHANGE = 1, WF_EVENT_COMPONENT_CHANGE = 2, WF_EVENT_USER = 3 } wf_std_event_kind;

/* One event: StateChangeEventType or ComponentChangeEventType (or a user event). */
typedef struct {
    wf_std_event_kind kind;
    uint32_t seq;                          /* set by wf_event_push, process-wide */
    uint64_t time_us;                      /* set by wf_event_push when 0 */
    char producer_id[WF_EVENT_ID_BYTES];
    char source_id[WF_EVENT_ID_BYTES];
    /* WF_EVENT_STATE_CHANGE */
    wf_state_category state_category;
    wf_state_change state_from, state_to;
    /* WF_EVENT_COMPONENT_CHANGE: CF::ComponentType of the added or removed component */
    wf_component_change component_change;
    uint32_t component_type;               /* CF::ComponentEnumType value */
    char component_id[WF_EVENT_ID_BYTES];
    char component_profile[WF_EVENT_ID_BYTES];
    const void *component_object;
    /* WF_EVENT_USER */
    uint32_t user_code;
} wf_std_event;

typedef void (*wf_event_push_fn)(void *context, const char *channel, const wf_std_event *event);
typedef void (*wf_event_disconnect_fn)(void *context);

typedef struct {
    uint64_t pushed, delivered;
    uint32_t consumers, suppliers, history;
} wf_event_channel_stats;

/* WF_OK (also when it exists), WF_INVALID bad name, WF_EXHAUSTED no free slot. */
wf_status wf_event_channel_create(const char *name);
bool wf_event_channel_exists(const char *name);
/* PushConsumer registration. WF_OK; WF_INVALID unknown channel or bad id; WF_UNAVAILABLE
 * fn is NULL (nil reference); WF_STATE the id is already connected; WF_EXHAUSTED full. */
wf_status wf_event_connect_consumer(const char *channel, const char *consumer_id, wf_event_push_fn fn, void *context);
/* WF_OK; WF_INVALID unknown channel; WF_STATE not connected. */
wf_status wf_event_disconnect_consumer(const char *channel, const char *consumer_id);
bool wf_event_consumer_connected(const char *channel, const char *consumer_id);
/* PushSupplier registration; `disconnect` (may be NULL) is called by wf_event_disconnect_supplier. */
wf_status wf_event_connect_supplier(const char *channel, const char *supplier_id, wf_event_disconnect_fn disconnect,
                                    void *context);
wf_status wf_event_disconnect_supplier(const char *channel, const char *supplier_id);
/* WF_OK, WF_INVALID unknown channel or NULL event. */
wf_status wf_event_push(const char *channel, const wf_std_event *event);
/* The state-event hook: one StateChangeEventType on IDM_Channel. source_id NULL = producer_id.
 * wf_app_set_admin_state, wf_app_set_operational_state and capacity changes that change the
 * usage state call it for the component concerned. */
wf_status wf_event_publish_state(const char *producer_id, const char *source_id, wf_state_category category,
                                 wf_state_change from, wf_state_change to);
/* One ComponentChangeEventType on ODM_Channel. */
wf_status wf_event_publish_component_change(const char *producer_id, wf_component_change change,
                                            const char *component_id, const char *component_profile,
                                            uint32_t component_type, const void *component_object);
wf_status wf_event_channel_get_stats(const char *channel, wf_event_channel_stats *out);
/* The event `back` places before the newest one (0 = newest). WF_EMPTY when there is none. */
wf_status wf_event_channel_last(const char *channel, uint32_t back, wf_std_event *out);
void wf_event_reset(void);   /* tests: removes consumers, suppliers, history and extra channels */
const char *wf_state_category_str(wf_state_category category);
const char *wf_state_change_str(wf_state_change state);
wf_state_change wf_state_change_of_admin(wf_admin_state state);
wf_state_change wf_state_change_of_operational(wf_operational_state state);
wf_state_change wf_state_change_of_usage(wf_usage_state state);

/* ---- WP-B: lightweight log service (SCA 4.1 3.1.2.1) ----------------------- */
/* A static bounded ring of log records (src/wf_logsvc.c), shaped after the operations of
 * the OMG Lightweight Log Service. Levels are the OMG LogLevel values. Any thread, no
 * allocation. PRODUCER_LOG_LEVEL: a record whose level is not enabled for its producer id
 * is not stored and the write returns WF_DROPPED (SCA421). Default for a producer without
 * a setting: levels 1..9 (SECURITY_ALARM .. STATISTIC_REPORT), no debug levels. */
#define WF_LOG_SECURITY_ALARM 1u
#define WF_LOG_FAILURE_ALARM 2u
#define WF_LOG_DEGRADED_ALARM 3u
#define WF_LOG_EXCEPTION_ERROR 4u
#define WF_LOG_FLOW_CONTROL_ERROR 5u
#define WF_LOG_RANGE_ERROR 6u
#define WF_LOG_USAGE_ERROR 7u
#define WF_LOG_ADMINISTRATIVE_EVENT 8u
#define WF_LOG_STATISTIC_REPORT 9u
#define WF_LOG_PROGRAMMER_DEBUG1 10u
#define WF_LOG_PROGRAMMER_DEBUG16 25u

#define WF_LOGSVC_CAPACITY 128u
#define WF_LOGSVC_PRODUCER_BYTES 64u
#define WF_LOGSVC_DATA_BYTES 160u
#define WF_LOGSVC_PRODUCERS_MAX 32u

typedef struct {
    uint64_t id;               /* RecordId, from 1, increasing */
    uint64_t time_us;
    uint16_t level;
    char producer_id[WF_LOGSVC_PRODUCER_BYTES];
    char producer_name[WF_LOGSVC_PRODUCER_BYTES];
    char data[WF_LOGSVC_DATA_BYTES];
} wf_log_record;

typedef enum { WF_LOGSVC_WRAP = 0, WF_LOGSVC_HALT = 1 } wf_logsvc_full_action;
typedef struct {
    uint64_t written, filtered, refused, overwritten;
} wf_logsvc_stats;

/* LogProducer. WF_OK stored; WF_DROPPED level not enabled for the producer; WF_FULL full
 * with HALT; WF_STATE administratively locked; WF_INVALID level outside 1..25. */
wf_status wf_logsvc_write(const char *producer_id, const char *producer_name, uint16_t level, const char *data);
wf_status wf_logsvc_writef(const char *producer_id, uint16_t level, const char *fmt, ...)
    __attribute__((format(printf, 3, 4)));
/* PRODUCER_LOG_LEVEL of one producer: the enabled levels (an empty set disables all). */
wf_status wf_logsvc_set_producer_levels(const char *producer_id, const uint16_t *levels, uint32_t count);
wf_status wf_logsvc_set_producer_threshold(const char *producer_id, uint16_t max_level); /* levels 1..max_level */
uint32_t wf_logsvc_get_producer_levels(const char *producer_id, uint16_t *levels, uint32_t cap);
bool wf_logsvc_level_enabled(const char *producer_id, uint16_t level);
/* LogConsumer: records with id >= *current_id, oldest first, at most how_many; *current_id
 * is moved past the last record looked at. Return the number copied to out. */
uint32_t wf_logsvc_retrieve_by_id(uint64_t *current_id, uint32_t how_many, wf_log_record *out);
uint32_t wf_logsvc_retrieve_by_level(uint64_t *current_id, uint32_t how_many, const uint16_t *levels,
                                     uint32_t level_count, wf_log_record *out);
uint32_t wf_logsvc_retrieve_by_producer_id(uint64_t *current_id, uint32_t how_many, const char *producer_id,
                                           wf_log_record *out);
uint32_t wf_logsvc_count_level(uint16_t level);   /* records of that level now in the log */
/* LogStatus and LogAdministrator. */
uint32_t wf_logsvc_num_records(void);
uint32_t wf_logsvc_max_size(void);                 /* in records */
wf_status wf_logsvc_set_max_size(uint32_t records); /* 1..WF_LOGSVC_CAPACITY; drops the oldest beyond it */
void wf_logsvc_set_full_action(wf_logsvc_full_action action);
wf_logsvc_full_action wf_logsvc_get_full_action(void);
void wf_logsvc_set_administrative_state(wf_admin_state state);
wf_admin_state wf_logsvc_get_administrative_state(void);
bool wf_logsvc_full(void);
void wf_logsvc_clear(void);
void wf_logsvc_get_stats(wf_logsvc_stats *out);
void wf_logsvc_reset(void);   /* tests: empties the log and forgets every producer setting */
const char *wf_log_level_str(uint16_t level);
/* wf_log with a level (quick win: a level filter on wf_log). The record goes to the log
 * service under the producer's PRODUCER_LOG_LEVEL; when it is stored and its level is at or
 * below the console level (default STATISTIC_REPORT) it is also printed with wf_log. */
wf_status wf_logl(uint16_t level, const char *producer_id, const char *fmt, ...) __attribute__((format(printf, 3, 4)));
void wf_log_set_level(uint16_t max_level);
uint16_t wf_log_get_level(void);

#ifdef __cplusplus
}
#endif
#endif /* WF_H */
