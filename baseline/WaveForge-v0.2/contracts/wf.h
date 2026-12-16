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
#define WF_ALIGN_UP(n, a) ((((size_t)(n)) + ((size_t)(a) - 1u)) / (size_t)(a) * (size_t)(a))
#ifdef __cplusplus
#define WF_ALIGNAS(n) alignas(n)
#else
#define WF_ALIGNAS(n) _Alignas(n)
#endif

/* ---- status ----------------------------------------------------------- */
typedef enum {
    WF_OK = 0,
    WF_FULL = 1,        /* bounded queue or pool is full; nothing was consumed */
    WF_EMPTY = 2,
    WF_INVALID = 3,     /* bad argument, malformed message, stale handle */
    WF_UNAVAILABLE = 4, /* peer not ready or lost */
    WF_TIMEOUT = 5,
    WF_STATE = 6,       /* operation not allowed in the current lifecycle state */
    WF_EXHAUSTED = 7,
    WF_IO = 8,
    WF_TOO_SMALL = 9,
    WF_VERSION = 10,    /* ABI or message type hash mismatch */
    WF_DROPPED = 11     /* accepted by policy but discarded (drop_new, drop_oldest, keep_latest) */
} wf_status;

const char *wf_status_str(wf_status status);

/* ---- time ------------------------------------------------------------- */
uint64_t wf_now_us(void);            /* monotonic microseconds */
void wf_sleep_us(uint64_t us);       /* never call from a handler on a strict path */

/* ---- heap guard ------------------------------------------------------- */
/* Counts allocator calls when the program is linked with the runtime's
 * allocation wrappers (see runtime/README.md). After wf_heap_freeze(), any
 * allocation made by a thread marked strict is a violation. */
void wf_heap_freeze(void);
void wf_heap_thaw(void);
bool wf_heap_frozen(void);
void wf_heap_thread_strict(bool strict);   /* marks the calling thread */
uint64_t wf_heap_alloc_count(void);        /* all allocator calls observed */
uint64_t wf_heap_violations(void);         /* strict-thread calls after freeze */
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
} wf_pool_stats;

wf_status wf_pool_init(wf_pool *pool, void *storage, size_t storage_bytes, uint32_t block_bytes, uint32_t count);
wf_status wf_pool_acquire(wf_pool *pool, void **block);   /* WF_EXHAUSTED when empty; safe from any thread */
wf_status wf_pool_release(wf_pool *pool, void *block);    /* WF_INVALID on foreign or double release */
void wf_pool_get_stats(const wf_pool *pool, wf_pool_stats *out);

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
    wf_overrun overrun;   /* skip: drop missed periods; coalesce: one call carrying the missed count */
    wf_handler_fn fn;     /* called as fn(instance, NULL, now_us) in the owning context */
    void *instance;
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
} wf_transport_v1;

typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_TRANSPORT_STATE_MAX_BYTES]; } wf_transport_state;

extern const wf_transport_v1 wf_transport_shm_ring;     /* shared-memory SPSC ring (POSIX shm on the host) */
extern const wf_transport_v1 wf_transport_unix_socket;  /* SOCK_SEQPACKET, Linux only */

/* ---- connections (the sending side of a model connection) ------------- */
typedef enum { WF_OVF_RETURN_FULL = 0, WF_OVF_DROP_NEW, WF_OVF_DROP_OLDEST, WF_OVF_KEEP_LATEST } wf_overflow;
typedef enum { WF_CONN_DIRECT = 0, WF_CONN_LOCAL_QUEUE, WF_CONN_REMOTE } wf_conn_kind;

#define WF_CONN_OPAQUE_BYTES 640u
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_CONN_OPAQUE_BYTES]; } wf_conn;

typedef struct {
    const char *name;
    wf_conn_kind kind;
    wf_overflow overflow;
    uint32_t msg_bytes;          /* sizeof the C message struct */
    uint32_t queue_depth;        /* also the number of loanable blocks */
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

typedef struct {
    uint64_t sent, delivered, full, dropped, deadline_miss, errors;
    uint32_t high_water;
} wf_conn_stats;

wf_status wf_conn_init(wf_conn *conn, const wf_conn_config *cfg);
/* Loan API: zero-copy inside a process. loan -> fill in place -> commit (or cancel). */
wf_status wf_conn_loan(wf_conn *conn, void **msg);    /* WF_FULL when queue_depth blocks are outstanding */
wf_status wf_conn_commit(wf_conn *conn, void *msg);   /* ownership passes to the runtime */
wf_status wf_conn_cancel(wf_conn *conn, void *msg);
wf_status wf_conn_send(wf_conn *conn, const void *msg);  /* copy convenience: loan + memcpy + commit */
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
} wf_ingress_stats;

wf_status wf_ingress_init(wf_ingress *in, const wf_ingress_config *cfg);
/* Receive up to max_msgs frames, validate, decode and post them to dst_ctx. Nonblocking. */
wf_status wf_ingress_poll(wf_ingress *in, uint32_t max_msgs, uint32_t *done);
void wf_ingress_get_stats(const wf_ingress *in, wf_ingress_stats *out);

/* ---- components (SCA-shaped) ------------------------------------------ */
typedef enum { WF_KIND_APPLICATION = 0, WF_KIND_DEVICE = 1, WF_KIND_SERVICE = 2 } wf_component_kind;
typedef enum {
    WF_STATE_NEW = 0, WF_STATE_INITIALIZED, WF_STATE_RUNNING, WF_STATE_STOPPED, WF_STATE_RELEASED, WF_STATE_FAILED
} wf_lifecycle_state;
typedef enum {
    WF_T_U8 = 0, WF_T_U16, WF_T_U32, WF_T_U64, WF_T_I8, WF_T_I16, WF_T_I32, WF_T_I64, WF_T_BOOL, WF_T_F32, WF_T_F64
} wf_prop_type;

typedef struct {
    const char *id;
    wf_prop_type type;
    bool readonly;
    uint32_t bytes;
} wf_property_desc;

/* The operations follow the SCA 4.1 component interfaces (LifeCycle, PropertySet,
 * ControllableInterface, TestableInterface, PortAccessor). Port wiring is static in
 * this runtime, so connect/disconnect are driven by the application manager from a table. */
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
} wf_component;

/* ---- application manager (the in-house lightweight core) -------------- */
typedef struct {
    const char *name;
    wf_component **components;     /* in start order: devices, services, applications */
    uint32_t count;
    volatile int stop_requested;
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
 * (Linux) or duration_ms elapses (0 = no limit). */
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

#ifdef __cplusplus
}
#endif
#endif /* WF_H */
