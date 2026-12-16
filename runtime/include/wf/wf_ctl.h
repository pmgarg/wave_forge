/* wf/wf_ctl.h - control plane between CPU domains (WP-F): request/reply messages for the
 * life cycle, the properties and the tests of the components of another process, carried
 * over a wf_transport_v1 (an "RPMsg-style" link).
 *
 * SCA 4.1-aligned host simulation. On the host the link is two shm_ring transports (one per
 * direction) between the Linux process that runs the core framework facade and the process
 * that runs the RTOS simulator. On the ZCU102 the same messages are meant for an RPMsg
 * endpoint pair between the APU (Linux, OpenAMP) and the R5 (FreeRTOS); that transport needs
 * the hardware and is NOT part of this file or of the runtime.
 *
 * Plain C11, no heap: fixed-size messages, static buffers owned by the caller. The agent (the
 * remote side) uses only the wf API and the transport, so it runs on FreeRTOS as well.
 *
 * Wire format (little endian), WF_CTL_HEADER_BYTES then three variable fields:
 *   u32 magic "WFC1" | u8 version | u8 op | u8 flags | u8 state | u32 seq | i32 status
 *   | u32 aux | u8 target_len | u8 prop_len | u16 value_len | u32 check (FNV-1a of the frame
 *   with this field zero) | target bytes | prop bytes | value bytes
 * The lengths are bounded (WF_CTL_NAME_MAX, WF_CTL_VALUE_MAX) and must add up to the frame
 * length exactly; a frame that breaks any rule is refused by wf_ctl_decode (WF_INVALID) and
 * is never used to address memory. */
#ifndef WF_CTL_H
#define WF_CTL_H

#include "wf/wf.h"

#ifdef __cplusplus
extern "C" {
#endif

#define WF_CTL_MAGIC 0x31434657u          /* "WFC1" */
#define WF_CTL_VERSION 2u               /* 2: the connection ops; 1 had HELLO .. SHUTDOWN only */
#define WF_CTL_HEADER_BYTES 28u
#define WF_CTL_NAME_MAX 31u               /* bytes of a component or property id, without NUL */
#define WF_CTL_VALUE_MAX 192u             /* bytes of a property value (wf_app_configure / query) */
#define WF_CTL_WIRE_MAX (WF_CTL_HEADER_BYTES + 2u * WF_CTL_NAME_MAX + WF_CTL_VALUE_MAX)
#define WF_CTL_FLAG_REPLY 1u
#define WF_CTL_QUERY_COUNT(aux) ((aux) & 0xFFFFu)          /* reply aux of a query by index */
#define WF_CTL_QUERY_TYPE(aux) (((aux) >> 16) & 0xFFu)
/* Reply aux of the connection ops: the sending end of the connection is in the agent's
 * process (the traffic is switched there), and it is connected after the operation. */
#define WF_CTL_CONN_SENDS_HERE 1u
#define WF_CTL_CONN_CONNECTED 2u
/* Reply aux of WF_CTL_PORT: the port count in the low 16 bits, plus these flags. */
#define WF_CTL_PORT_COUNT(aux) ((aux) & 0xFFFFu)
#define WF_CTL_PORT_PROVIDES 0x10000u
#define WF_CTL_PORT_SENDS_HERE 0x20000u   /* a uses port with a sending connection in this process */
#define WF_CTL_PORT_RUNTIME 0x40000u      /* a uses port that carries a connection made by CONNECT_PORTS */
#define WF_CTL_PORT_LOCAL_PATH 0x80000u   /* its sending connection stays in this process (a local queue or
                                           * a direct call): CONNECT_PORTS can point it at another port */
/* Connections made at run time that one agent records (CONNECT_PORTS), static storage. */
#define WF_CTL_RUNTIME_CONNECTIONS 8u
/* The defaults of the two liveness times; a process can set others at run time
 * (wf_ctl_link_set_loss_ms, the agent's abandon_ms). */
#define WF_CTL_LOSS_MS_DEFAULT WF_PEER_TIMEOUT_MS_DEFAULT

/* The agent ends its run when the framework's heartbeat on the link has stopped this long
 * (the framework's process died or hangs); the framework's side refuses calls as soon as the
 * agent's heartbeat is lost (WF_PEER_TIMEOUT_MS_DEFAULT). */
#define WF_CTL_ABANDON_MS 10000u

typedef enum {
    WF_CTL_HELLO = 1,      /* registration: reply target = process, prop = CPU domain,
                            * aux = component count, value = component ids, NUL separated */
    WF_CTL_INITIALIZE,     /* LifeCycle::initialize (OK when already INITIALIZED at boot) */
    WF_CTL_CONFIGURE,      /* PropertySet::configure: target, prop, value = raw bytes */
    WF_CTL_QUERY,          /* PropertySet::query: reply value = raw bytes. With no prop: entry `aux`
                            * (0, 1, ...) of the component's properties of kind query, in table
                            * order: reply prop = its id, value = raw bytes, aux = the number of
                            * such properties | its wf_prop_type << 16; WF_UNAVAILABLE past the
                            * last one (reply aux = the number, type 0) */
    WF_CTL_START,          /* ControllableInterface::start */
    WF_CTL_STOP,           /* ControllableInterface::stop */
    WF_CTL_RELEASE,        /* LifeCycle::releaseObject */
    WF_CTL_RUN_TEST,       /* TestableInterface::runTest, aux = test id */
    WF_CTL_STATE,          /* the component's life-cycle state (reply `state`); with no target:
                            * reply aux = 1 when a component of the process asked to stop */
    WF_CTL_SHUTDOWN,       /* orderly end of the remote process (wf_app_request_stop) */
    /* version 2: connections (see "Connections" below) */
    WF_CTL_CONNECT,        /* target = model connection id: wf_app_connect */
    WF_CTL_DISCONNECT,     /* target = model connection id: wf_app_disconnect */
    WF_CTL_CONNECTION,     /* target = model connection id: its state only */
    WF_CTL_CONNECT_PORTS,  /* target, prop = uses component and port; value = "<provides component>\0
                            * <provides port>\0<connection id>\0"; aux = drain timeout in ms:
                            * wf_app_connect_ports, recorded under the connection id */
    WF_CTL_DISCONNECT_PORT,/* target = uses component, prop = connection id made by CONNECT_PORTS;
                            * aux = drain timeout in ms: wf_app_disconnect_port */
    WF_CTL_PORT,           /* target = component, prop = port id, or no prop and aux = index:
                            * reply prop = port id, aux = port count | WF_CTL_PORT_* flags,
                            * value = interface id with its NUL (cut at WF_CTL_VALUE_MAX - 1);
                            * WF_UNAVAILABLE past the last port */
    WF_CTL_OP_END
} wf_ctl_op;

/* One decoded message. `state` of a reply is the component's wf_lifecycle_state after the
 * operation (0 when there is no component). `status` of a reply is the wf_status of the
 * remote operation. */
typedef struct {
    uint8_t op;
    uint8_t flags;
    uint8_t state;
    uint32_t seq;
    int32_t status;
    uint32_t aux;
    char target[WF_CTL_NAME_MAX + 1u];
    char prop[WF_CTL_NAME_MAX + 1u];
    uint16_t value_len;
    uint8_t value[WF_CTL_VALUE_MAX];
} wf_ctl_msg;

const char *wf_ctl_op_str(uint8_t op);   /* "hello", "initialize", ...; "?" otherwise */

/* A request with the ids copied (WF_INVALID when an id is longer than WF_CTL_NAME_MAX or a
 * value longer than WF_CTL_VALUE_MAX; target, prop and value may be NULL). */
wf_status wf_ctl_request(wf_ctl_msg *msg, wf_ctl_op op, const char *target, const char *prop, const void *value,
                         size_t value_len);

/* Encode: WF_OK and *len, WF_INVALID for a message that breaks a bound, WF_TOO_SMALL when
 * cap is too small. Decode: WF_OK, or WF_INVALID for any malformed frame (short, long,
 * wrong magic / op / flags, a length beyond its bound or not adding up, a NUL inside an id,
 * a wrong check value); *msg is then all zero. WF_VERSION: an intact frame (magic, lengths
 * and check value right) of another protocol version; *msg then holds only the fields every
 * version keeps in place: op (raw), flags, seq, and aux = the frame's version. A link counts
 * such frames (version_mismatch); an agent answers a request of another version with a
 * reply of its own version, status WF_VERSION and aux = WF_CTL_VERSION, and a client call
 * that gets such a reply returns WF_VERSION at once. */
wf_status wf_ctl_encode(const wf_ctl_msg *msg, uint8_t *buf, size_t cap, size_t *len);
wf_status wf_ctl_decode(const uint8_t *buf, size_t len, wf_ctl_msg *msg);

/* ---- the two ends of a link -------------------------------------------------------- */
/* A link is two transports: requests go one way, replies the other. The endpoint names are
 * "<prefix>.req" and "<prefix>.rep" (the transport appends WF_RUN_ID). The client (the
 * framework side) owns the request transport, the agent (the remote side) the reply one. */
#define WF_CTL_DEPTH 4u
#define WF_CTL_ENDPOINT_MAX 96u

typedef struct {
    const wf_transport_v1 *transport;
    wf_transport_state tx_state, rx_state;
    char tx_endpoint[WF_CTL_ENDPOINT_MAX], rx_endpoint[WF_CTL_ENDPOINT_MAX];
    uint8_t tx_buf[WF_CTL_WIRE_MAX], rx_buf[WF_CTL_WIRE_MAX];
    bool open;
    uint64_t sent, received, malformed, stale, timeouts;
    uint64_t refused;   /* calls refused without sending: the peer was lost or had closed the link */
    uint64_t version_mismatch;   /* frames of another protocol version (answered WF_VERSION by an agent) */
    /* Peer liveness (R20 heartbeat) on the request transport, ticked by the link's own calls
     * and polls (not registered with wf_app_wait). */
    wf_link_watch watch;
} wf_ctl_link;

/* Init both transports and wait (at most timeout_ms) until both are ready. Call before the
 * heap is frozen. `agent` selects the side. */
wf_status wf_ctl_link_open(wf_ctl_link *link, const wf_transport_v1 *transport, const char *prefix, bool agent,
                           const void *plugin_config, uint64_t timeout_ms);
void wf_ctl_link_close(wf_ctl_link *link);
/* Ticks the link's heartbeat and returns the peer's state: WF_PEER_UNSUPPORTED for a
 * transport without heartbeat, WF_PEER_LOST for a peer that died or hangs, WF_PEER_CLOSED for
 * one that closed its end. */
wf_peer_state wf_ctl_link_peer(wf_ctl_link *link);
/* The time without the peer's heartbeat after which it counts as lost (default
 * WF_CTL_LOSS_MS_DEFAULT). WF_INVALID for 0. */
wf_status wf_ctl_link_set_loss_ms(wf_ctl_link *link, uint64_t ms);
/* A number of milliseconds from text (decimal digits only, 1 .. 86400000); false otherwise.
 * For the run-time settings WF_CTL_LOSS_MS and WF_CTL_ABANDON_MS of the processes. */
bool wf_ctl_parse_ms(const char *text, uint64_t *ms);

/* Connections (version 2). A model connection between two processes is switched in the
 * process that owns its sending end; the other process only records `connected`
 * (wf_app_connect / wf_app_disconnect). CONNECT / DISCONNECT apply that in the agent's
 * process. A connection made at run time (CONNECT_PORTS) joins a uses port and a provides
 * port of the agent's own process: the runtime cannot point a sending connection at a port
 * of another process (wf_conn_retarget refuses REMOTE); the data path between processes is
 * the model's transports. */

/* The remote side: answers requests by calling the wf_app of its process. */
typedef struct {
    wf_ctl_link link;
    wf_app *app;
    const char *process;
    const char *domain;
    uint64_t handled;
    bool shutdown_requested;
    uint64_t abandon_ms;         /* wf_ctl_agent_init: WF_CTL_ABANDON_MS; see wf_ctl_agent_abandoned */
    wf_ctl_msg request, reply;   /* working storage of wf_ctl_agent_poll */
    struct {                     /* connections made by CONNECT_PORTS, by connection id */
        char id[WF_CTL_NAME_MAX + 1u];
        const char *from_instance, *from_port, *to_instance, *to_port;   /* the wf_app.ports strings */
    } runtime[WF_CTL_RUNTIME_CONNECTIONS];
} wf_ctl_agent;

wf_status wf_ctl_agent_init(wf_ctl_agent *agent, wf_app *app, const char *process, const char *domain);
/* Answer one request; `msg` is the decoded request, `reply` is filled in. Exposed so that a
 * test can drive the dispatch without a transport. */
void wf_ctl_agent_dispatch(wf_ctl_agent *agent, const wf_ctl_msg *msg, wf_ctl_msg *reply);
/* Receive, answer and send up to max requests; nonblocking. *done (may be NULL) counts the
 * requests answered. A malformed frame is counted (link.malformed) and not answered. */
wf_status wf_ctl_agent_poll(wf_ctl_agent *agent, uint32_t max, uint32_t *done);
/* True when the framework's side was seen and its heartbeat has then stopped for at least
 * after_ms (or it closed the link without SHUTDOWN): nobody controls this process any more. */
bool wf_ctl_agent_abandoned(wf_ctl_agent *agent, uint64_t after_ms);

/* The framework side: one request at a time, from one control thread. */
typedef void (*wf_ctl_idle_fn)(void *ctx);   /* called between polls while waiting (may be NULL) */
typedef struct {
    wf_ctl_link link;
    uint32_t next_seq;
    wf_ctl_idle_fn idle;
    void *idle_ctx;
} wf_ctl_client;

wf_status wf_ctl_client_init(wf_ctl_client *client);
/* Send `req` (its seq is set here) and wait for the reply with the same seq. WF_OK: *reply
 * holds the reply (its status is the remote operation's). WF_TIMEOUT: no reply in time.
 * WF_UNAVAILABLE: the agent's heartbeat is lost or it closed the link (refused at once, or
 * while waiting). Replies of earlier requests are counted (link.stale) and skipped. */
wf_status wf_ctl_client_call(wf_ctl_client *client, wf_ctl_msg *req, wf_ctl_msg *reply, uint64_t timeout_us);

#ifdef __cplusplus
}
#endif

#endif /* WF_CTL_H */
