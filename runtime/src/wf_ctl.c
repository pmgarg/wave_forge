/* wf_ctl.c - control plane between CPU domains (WP-F). See wf/wf_ctl.h.
 *
 * Plain C11, no heap, only the wf API, the OSAL and a wf_transport_v1: the agent half runs
 * unchanged in a FreeRTOS process. */
#include "wf/wf_ctl.h"

#include <stdio.h>
#include <string.h>

#include "wf/wf_osal.h"

static const char *const k_op_names[WF_CTL_OP_END] = {
    "?", "hello", "initialize", "configure", "query", "start", "stop", "release", "run_test", "state", "shutdown",
    "connect", "disconnect", "connection", "connect_ports", "disconnect_port", "port",
};

const char *wf_ctl_op_str(uint8_t op)
{
    return (op > 0u && op < (uint8_t)WF_CTL_OP_END) ? k_op_names[op] : "?";
}

/* Bounded strlen: max + 1 when the text is longer than max. */
static size_t bounded_len(const char *text, size_t max)
{
    size_t n = 0;

    if (text == NULL) {
        return 0;
    }
    while (n <= max && text[n] != '\0') {
        n++;
    }
    return n;
}

wf_status wf_ctl_request(wf_ctl_msg *msg, wf_ctl_op op, const char *target, const char *prop, const void *value,
                         size_t value_len)
{
    if (msg == NULL) {
        return WF_INVALID;
    }
    memset(msg, 0, sizeof *msg);
    const size_t tl = bounded_len(target, WF_CTL_NAME_MAX);
    const size_t pl = bounded_len(prop, WF_CTL_NAME_MAX);
    if (tl > WF_CTL_NAME_MAX || pl > WF_CTL_NAME_MAX || value_len > WF_CTL_VALUE_MAX ||
        (value == NULL && value_len != 0u) || op <= 0 || op >= WF_CTL_OP_END) {
        return WF_INVALID;
    }
    msg->op = (uint8_t)op;
    if (tl != 0u) {
        memcpy(msg->target, target, tl);
    }
    if (pl != 0u) {
        memcpy(msg->prop, prop, pl);
    }
    if (value_len != 0u) {
        memcpy(msg->value, value, value_len);
    }
    msg->value_len = (uint16_t)value_len;
    return WF_OK;
}

static uint32_t fnv1a(const uint8_t *p, size_t n)
{
    uint32_t h = 2166136261u;

    for (size_t i = 0; i < n; i++) {
        h ^= p[i];
        h *= 16777619u;
    }
    return h;
}

static void wr_u32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

static void wr_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

#define CHECK_OFFSET 24u

wf_status wf_ctl_encode(const wf_ctl_msg *msg, uint8_t *buf, size_t cap, size_t *len)
{
    if (msg == NULL || buf == NULL || len == NULL) {
        return WF_INVALID;
    }
    const size_t tl = bounded_len(msg->target, WF_CTL_NAME_MAX);
    const size_t pl = bounded_len(msg->prop, WF_CTL_NAME_MAX);
    if (tl > WF_CTL_NAME_MAX || pl > WF_CTL_NAME_MAX || msg->value_len > WF_CTL_VALUE_MAX ||
        msg->op == 0u || msg->op >= (uint8_t)WF_CTL_OP_END || (msg->flags & ~WF_CTL_FLAG_REPLY) != 0u) {
        return WF_INVALID;
    }
    const size_t total = WF_CTL_HEADER_BYTES + tl + pl + msg->value_len;
    if (cap < total) {
        return WF_TOO_SMALL;
    }
    wr_u32(buf + 0, WF_CTL_MAGIC);
    buf[4] = (uint8_t)WF_CTL_VERSION;
    buf[5] = msg->op;
    buf[6] = msg->flags;
    buf[7] = msg->state;
    wr_u32(buf + 8, msg->seq);
    wr_u32(buf + 12, (uint32_t)msg->status);
    wr_u32(buf + 16, msg->aux);
    buf[20] = (uint8_t)tl;
    buf[21] = (uint8_t)pl;
    wr_u16(buf + 22, msg->value_len);
    wr_u32(buf + CHECK_OFFSET, 0u);
    memcpy(buf + WF_CTL_HEADER_BYTES, msg->target, tl);
    memcpy(buf + WF_CTL_HEADER_BYTES + tl, msg->prop, pl);
    if (msg->value_len != 0u) {
        memcpy(buf + WF_CTL_HEADER_BYTES + tl + pl, msg->value, msg->value_len);
    }
    wr_u32(buf + CHECK_OFFSET, fnv1a(buf, total));
    *len = total;
    return WF_OK;
}

/* The check value covers the whole frame with its own field taken as zero. */
static uint32_t check_value(const uint8_t *buf, size_t len)
{
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < len; i++) {
        h ^= (i >= CHECK_OFFSET && i < CHECK_OFFSET + 4u) ? 0u : buf[i];
        h *= 16777619u;
    }
    return h;
}

wf_status wf_ctl_decode(const uint8_t *buf, size_t len, wf_ctl_msg *msg)
{
    if (msg == NULL) {
        return WF_INVALID;
    }
    memset(msg, 0, sizeof *msg);
    if (buf == NULL || len < WF_CTL_HEADER_BYTES || len > WF_CTL_WIRE_MAX) {
        return WF_INVALID;
    }
    const size_t tl = buf[20];
    const size_t pl = buf[21];
    const size_t vl = wf_rd_u16le(buf + 22);
    if (wf_rd_u32le(buf) == WF_CTL_MAGIC && buf[4] != WF_CTL_VERSION && tl <= WF_CTL_NAME_MAX &&
        pl <= WF_CTL_NAME_MAX && vl <= WF_CTL_VALUE_MAX && WF_CTL_HEADER_BYTES + tl + pl + vl == len &&
        check_value(buf, len) == wf_rd_u32le(buf + CHECK_OFFSET)) {
        /* An intact frame of another version: only the fields every version keeps in place. */
        msg->op = buf[5];
        msg->flags = buf[6];
        msg->seq = wf_rd_u32le(buf + 8);
        msg->aux = buf[4];
        return WF_VERSION;
    }
    if (wf_rd_u32le(buf) != WF_CTL_MAGIC || buf[4] != WF_CTL_VERSION || buf[5] == 0u ||
        buf[5] >= (uint8_t)WF_CTL_OP_END || (buf[6] & ~WF_CTL_FLAG_REPLY) != 0u || tl > WF_CTL_NAME_MAX ||
        pl > WF_CTL_NAME_MAX || vl > WF_CTL_VALUE_MAX || WF_CTL_HEADER_BYTES + tl + pl + vl != len) {
        return WF_INVALID;
    }
    if (check_value(buf, len) != wf_rd_u32le(buf + CHECK_OFFSET)) {
        return WF_INVALID;
    }
    const uint8_t *names = buf + WF_CTL_HEADER_BYTES;
    if (memchr(names, '\0', tl + pl) != NULL) {
        return WF_INVALID;   /* an id with a NUL inside would read differently on each side */
    }
    msg->op = buf[5];
    msg->flags = buf[6];
    msg->state = buf[7];
    msg->seq = wf_rd_u32le(buf + 8);
    msg->status = (int32_t)wf_rd_u32le(buf + 12);
    msg->aux = wf_rd_u32le(buf + 16);
    memcpy(msg->target, names, tl);
    memcpy(msg->prop, names + tl, pl);
    msg->value_len = (uint16_t)vl;
    memcpy(msg->value, names + tl + pl, vl);
    return WF_OK;
}

/* ---- link ------------------------------------------------------------------------- */

static wf_status endpoint(char *out, const char *prefix, const char *suffix)
{
    const int n = snprintf(out, WF_CTL_ENDPOINT_MAX, "%s.%s", prefix, suffix);
    return (n > 0 && (size_t)n < WF_CTL_ENDPOINT_MAX) ? WF_OK : WF_INVALID;
}

wf_status wf_ctl_link_open(wf_ctl_link *link, const wf_transport_v1 *transport, const char *prefix, bool agent,
                           const void *plugin_config, uint64_t timeout_ms)
{
    if (link == NULL || transport == NULL || prefix == NULL || transport->state_bytes > WF_TRANSPORT_STATE_MAX_BYTES) {
        return WF_INVALID;
    }
    memset(link, 0, sizeof *link);
    link->transport = transport;
    /* The agent sends replies and receives requests; the client the other way round. The
     * sending end owns its transport. */
    wf_status st = endpoint(link->tx_endpoint, prefix, agent ? "rep" : "req");
    if (st == WF_OK) {
        st = endpoint(link->rx_endpoint, prefix, agent ? "req" : "rep");
    }
    if (st != WF_OK) {
        return st;
    }
    wf_transport_config tx = {link->tx_endpoint, WF_CTL_WIRE_MAX, WF_CTL_DEPTH, true, true, plugin_config};
    wf_transport_config rx = {link->rx_endpoint, WF_CTL_WIRE_MAX, WF_CTL_DEPTH, false, false, plugin_config};
    st = transport->init(&link->tx_state, &tx);
    if (st != WF_OK) {
        return st;
    }
    st = transport->init(&link->rx_state, &rx);
    if (st != WF_OK) {
        (void)transport->release(&link->tx_state);
        return st;
    }
    /* Start both directions in turn: each end attaches to the other's transport while it waits
     * for its own, so neither side can wait for the other forever. */
    const uint64_t deadline = wf_osal_now_us() + timeout_ms * 1000u;
    bool tx_ready = false;
    bool rx_ready = false;
    for (;;) {
        if (!tx_ready) {
            st = transport->start(&link->tx_state);
            tx_ready = st == WF_OK;
            if (st != WF_OK && st != WF_UNAVAILABLE) {
                break;
            }
        }
        if (!rx_ready) {
            st = transport->start(&link->rx_state);
            rx_ready = st == WF_OK;
            if (st != WF_OK && st != WF_UNAVAILABLE) {
                break;
            }
        }
        if (tx_ready && rx_ready) {
            st = WF_OK;
            break;
        }
        if (wf_osal_termination_requested()) {
            st = WF_UNAVAILABLE;
            break;
        }
        if (wf_osal_now_us() >= deadline) {
            st = WF_TIMEOUT;
            break;
        }
        wf_osal_sleep_us(1000u);
    }
    if (st != WF_OK) {
        (void)transport->release(&link->rx_state);
        (void)transport->release(&link->tx_state);
        return st;
    }
    /* Both ends watch the request transport: each advances its own beat there and reads the other's. */
    (void)wf_link_watch_init(&link->watch, agent ? link->rx_endpoint : link->tx_endpoint, transport,
                             agent ? (void *)&link->rx_state : (void *)&link->tx_state,
                             (uint64_t)WF_PEER_TIMEOUT_MS_DEFAULT * 1000u);
    link->open = true;
    return WF_OK;
}

wf_status wf_ctl_link_set_loss_ms(wf_ctl_link *link, uint64_t ms)
{
    if (link == NULL || ms == 0u || ms > 86400000u) {
        return WF_INVALID;
    }
    link->watch.timeout_us = ms * 1000u;
    return WF_OK;
}

bool wf_ctl_parse_ms(const char *text, uint64_t *ms)
{
    uint64_t v = 0;
    size_t n = 0;

    if (text == NULL || ms == NULL) {
        return false;
    }
    for (; text[n] != '\0'; n++) {
        if (text[n] < '0' || text[n] > '9' || n >= 9u) {
            return false;
        }
        v = v * 10u + (uint64_t)(text[n] - '0');
    }
    if (n == 0u || v == 0u || v > 86400000u) {
        return false;
    }
    *ms = v;
    return true;
}

wf_peer_state wf_ctl_link_peer(wf_ctl_link *link)
{
    if (link == NULL || !link->open) {
        return WF_PEER_UNSUPPORTED;
    }
    return wf_link_watch_tick(&link->watch, wf_osal_now_us());
}

void wf_ctl_link_close(wf_ctl_link *link)
{
    if (link == NULL || !link->open) {
        return;
    }
    (void)link->transport->stop(&link->rx_state);
    (void)link->transport->stop(&link->tx_state);
    (void)link->transport->release(&link->rx_state);
    (void)link->transport->release(&link->tx_state);
    link->open = false;
}

static wf_status link_send(wf_ctl_link *link, const wf_ctl_msg *msg)
{
    size_t len = 0;
    wf_status st = wf_ctl_encode(msg, link->tx_buf, sizeof link->tx_buf, &len);

    if (st == WF_OK) {
        st = link->transport->try_send(&link->tx_state, link->tx_buf, len);
    }
    if (st == WF_OK) {
        link->sent++;
    }
    return st;
}

/* WF_OK: *msg decoded. WF_EMPTY: nothing waiting. WF_INVALID: a malformed frame was dropped.
 * WF_VERSION: a frame of another version (*msg: op, flags, seq, aux = its version). */
static wf_status link_recv(wf_ctl_link *link, wf_ctl_msg *msg)
{
    size_t len = 0;
    wf_status st = link->transport->try_recv(&link->rx_state, link->rx_buf, sizeof link->rx_buf, &len);

    if (st != WF_OK) {
        return st;
    }
    st = wf_ctl_decode(link->rx_buf, len, msg);
    if (st == WF_VERSION) {
        link->version_mismatch++;
        return WF_VERSION;
    }
    if (st != WF_OK) {
        link->malformed++;
        return WF_INVALID;
    }
    link->received++;
    return WF_OK;
}

/* ---- agent -------------------------------------------------------------------------- */

/* QUERY with no property: entry `index` of the component's properties of kind query (the
 * adapters' rule: kinds 0 means configure and query). */
static wf_status query_entry(wf_app *app, const wf_component *component, uint32_t index, wf_ctl_msg *reply)
{
    const wf_property_desc *found = NULL;
    uint32_t count = 0;

    for (uint32_t i = 0; i < component->property_count; i++) {
        const wf_property_desc *desc = &component->properties[i];
        const uint32_t kinds = desc->kinds != 0u ? desc->kinds : (WF_PK_CONFIGURE | WF_PK_QUERY);
        if ((kinds & WF_PK_QUERY) == 0u) {
            continue;
        }
        if (count == index) {
            found = desc;
        }
        count++;
    }
    reply->aux = count > 0xFFFFu ? 0xFFFFu : count;
    if (found == NULL) {
        return WF_UNAVAILABLE;   /* past the last one */
    }
    reply->aux |= ((uint32_t)found->type & 0xFFu) << 16;
    const size_t n = bounded_len(found->id, WF_CTL_NAME_MAX);
    if (n > WF_CTL_NAME_MAX) {
        return WF_TOO_SMALL;     /* an id the message cannot carry */
    }
    memcpy(reply->prop, found->id, n);
    reply->prop[n] = '\0';
    size_t bytes = 0;
    const wf_status st = wf_app_query(app, component->identifier, found->id, reply->value, WF_CTL_VALUE_MAX, &bytes);
    reply->value_len = (st == WF_OK && bytes <= WF_CTL_VALUE_MAX) ? (uint16_t)bytes : 0u;
    return st;
}

wf_status wf_ctl_agent_init(wf_ctl_agent *agent, wf_app *app, const char *process, const char *domain)
{
    if (agent == NULL || app == NULL) {
        return WF_INVALID;
    }
    agent->app = app;
    agent->process = process != NULL ? process : "";
    agent->domain = domain != NULL ? domain : "";
    agent->handled = 0;
    agent->shutdown_requested = false;
    agent->abandon_ms = WF_CTL_ABANDON_MS;
    memset(agent->runtime, 0, sizeof agent->runtime);
    return WF_OK;
}

static void hello(wf_ctl_agent *agent, wf_ctl_msg *reply)
{
    size_t used = 0;
    uint32_t listed = 0;

    (void)snprintf(reply->target, sizeof reply->target, "%s", agent->process);
    (void)snprintf(reply->prop, sizeof reply->prop, "%s", agent->domain);
    for (uint32_t i = 0; i < agent->app->count; i++) {
        const char *id = agent->app->components[i]->identifier;
        const size_t n = bounded_len(id, WF_CTL_NAME_MAX);
        if (n > WF_CTL_NAME_MAX || used + n + 1u > WF_CTL_VALUE_MAX) {
            continue;   /* not listed; aux still counts every component */
        }
        memcpy(reply->value + used, id, n);
        reply->value[used + n] = '\0';
        used += n + 1u;
        listed++;
    }
    reply->value_len = (uint16_t)used;
    reply->aux = agent->app->count;
    reply->status = (listed == agent->app->count) ? WF_OK : WF_TOO_SMALL;
}

/* CONNECT / DISCONNECT / CONNECTION of a model connection (target = its id). */
static void connection_op(wf_ctl_agent *agent, const wf_ctl_msg *msg, wf_ctl_msg *reply)
{
    wf_connection *c = wf_app_find_connection(agent->app, msg->target);
    wf_status st = WF_INVALID;

    if (c != NULL) {
        st = msg->op == WF_CTL_CONNECT      ? wf_app_connect(agent->app, msg->target)
             : msg->op == WF_CTL_DISCONNECT ? wf_app_disconnect(agent->app, msg->target)
                                            : WF_OK;
        reply->aux = (c->conn != NULL ? WF_CTL_CONN_SENDS_HERE : 0u) | (c->connected ? WF_CTL_CONN_CONNECTED : 0u);
    }
    reply->status = (int32_t)st;
}

static int runtime_slot(wf_ctl_agent *agent, const char *id)
{
    for (int i = 0; i < (int)WF_CTL_RUNTIME_CONNECTIONS; i++) {
        if (agent->runtime[i].id[0] != '\0' && strcmp(agent->runtime[i].id, id) == 0) {
            return i;
        }
    }
    return -1;
}

/* The NUL-terminated strings of a value, in order; false when it is not exactly `n` of them. */
static bool split_value(const wf_ctl_msg *msg, const char **out, size_t n)
{
    size_t at = 0;
    for (size_t k = 0; k < n; k++) {
        const void *end = at < msg->value_len ? memchr(msg->value + at, '\0', msg->value_len - at) : NULL;
        if (end == NULL) {
            return false;
        }
        out[k] = (const char *)msg->value + at;
        at = (size_t)((const uint8_t *)end - msg->value) + 1u;
    }
    return at == msg->value_len;
}

static wf_status connect_ports(wf_ctl_agent *agent, const wf_ctl_msg *msg)
{
    const char *parts[3];
    if (!split_value(msg, parts, 3u) || parts[0][0] == '\0' || parts[1][0] == '\0' || parts[2][0] == '\0' ||
        bounded_len(parts[2], WF_CTL_NAME_MAX) > WF_CTL_NAME_MAX) {
        return WF_INVALID;
    }
    const wf_port_entry *from = wf_app_find_port(agent->app, msg->target, msg->prop);
    const wf_port_entry *to = wf_app_find_port(agent->app, parts[0], parts[1]);
    if (from == NULL || to == NULL) {
        return WF_INVALID;
    }
    const int known = runtime_slot(agent, parts[2]);
    if (known >= 0) {   /* the same request again does nothing; the id on another pair is refused */
        return (agent->runtime[known].from_port == from->port && agent->runtime[known].from_instance == from->instance &&
                agent->runtime[known].to_port == to->port && agent->runtime[known].to_instance == to->instance)
                   ? WF_OK : WF_STATE;
    }
    if (wf_app_find_connection(agent->app, parts[2]) != NULL) {
        return WF_STATE;   /* the id of a model connection */
    }
    int free_slot = -1;
    for (int i = 0; i < (int)WF_CTL_RUNTIME_CONNECTIONS && free_slot < 0; i++) {
        free_slot = agent->runtime[i].id[0] == '\0' ? i : -1;
    }
    if (free_slot < 0) {
        return WF_EXHAUSTED;
    }
    const wf_status st = wf_app_connect_ports(agent->app, from->instance, from->port, to->instance, to->port,
                                              (uint64_t)msg->aux * 1000u);
    if (st == WF_OK) {
        memcpy(agent->runtime[free_slot].id, parts[2], strlen(parts[2]) + 1u);
        agent->runtime[free_slot].from_instance = from->instance;
        agent->runtime[free_slot].from_port = from->port;
        agent->runtime[free_slot].to_instance = to->instance;
        agent->runtime[free_slot].to_port = to->port;
    }
    return st;
}

static wf_status disconnect_port(wf_ctl_agent *agent, const wf_ctl_msg *msg)
{
    const int slot = runtime_slot(agent, msg->prop);
    if (slot < 0 || strcmp(agent->runtime[slot].from_instance, msg->target) != 0) {
        return WF_INVALID;
    }
    const wf_status st = wf_app_disconnect_port(agent->app, agent->runtime[slot].from_instance,
                                                agent->runtime[slot].from_port, (uint64_t)msg->aux * 1000u);
    if (st == WF_OK) {
        memset(&agent->runtime[slot], 0, sizeof agent->runtime[slot]);
    }
    return st;
}

/* WF_CTL_PORT: a port of the component by id, or by index among its ports. */
static wf_status port_info(const wf_app *app, const wf_component *component, const wf_ctl_msg *msg,
                           wf_ctl_msg *reply)
{
    const wf_port_entry *found = NULL;
    uint32_t count = 0;

    for (uint32_t i = 0; i < app->port_count; i++) {
        const wf_port_entry *p = &app->ports[i];
        if (strcmp(p->instance, component->identifier) != 0) {
            continue;
        }
        if (msg->prop[0] != '\0' ? strcmp(p->port, msg->prop) == 0 : count == msg->aux) {
            found = p;
        }
        count++;
    }
    reply->aux = count > 0xFFFFu ? 0xFFFFu : count;
    if (found == NULL) {
        return msg->prop[0] != '\0' ? WF_INVALID : WF_UNAVAILABLE;
    }
    const size_t n = bounded_len(found->port, WF_CTL_NAME_MAX);
    if (n > WF_CTL_NAME_MAX) {
        return WF_TOO_SMALL;
    }
    memcpy(reply->prop, found->port, n);
    reply->prop[n] = '\0';
    reply->aux |= found->provides ? WF_CTL_PORT_PROVIDES : 0u;
    reply->aux |= (!found->provides && found->conn != NULL) ? WF_CTL_PORT_SENDS_HERE : 0u;
    if (!found->provides && found->conn != NULL && wf_conn_external(found->conn)) {
        reply->aux |= WF_CTL_PORT_RUNTIME;
    }
    if (!found->provides && found->conn != NULL && found->kind != WF_CONN_REMOTE) {
        reply->aux |= WF_CTL_PORT_LOCAL_PATH;
    }
    const char *iface = found->interface_id != NULL ? found->interface_id : "";
    size_t il = bounded_len(iface, WF_CTL_VALUE_MAX - 1u);
    il = il > WF_CTL_VALUE_MAX - 1u ? WF_CTL_VALUE_MAX - 1u : il;
    memcpy(reply->value, iface, il);
    reply->value[il] = '\0';
    reply->value_len = (uint16_t)(il + 1u);
    return WF_OK;
}

void wf_ctl_agent_dispatch(wf_ctl_agent *agent, const wf_ctl_msg *msg, wf_ctl_msg *reply)
{
    memset(reply, 0, sizeof *reply);
    reply->op = msg->op;
    reply->flags = WF_CTL_FLAG_REPLY;
    reply->seq = msg->seq;
    memcpy(reply->target, msg->target, sizeof reply->target);
    memcpy(reply->prop, msg->prop, sizeof reply->prop);
    agent->handled++;
    if (msg->flags & WF_CTL_FLAG_REPLY) {
        reply->status = WF_INVALID;   /* a reply is never a request */
        return;
    }
    if (msg->op == WF_CTL_HELLO) {
        hello(agent, reply);
        return;
    }
    if (msg->op == WF_CTL_SHUTDOWN) {
        agent->shutdown_requested = true;
        wf_app_request_stop(agent->app);
        reply->status = WF_OK;
        return;
    }
    if (msg->op == WF_CTL_STATE && msg->target[0] == '\0') {
        /* The process itself: aux = 1 when a component of it asked to stop (the framework
         * decides what follows; under --control the run goes on until SHUTDOWN). */
        reply->aux = wf_app_stop_requested(agent->app) ? 1u : 0u;
        reply->status = WF_OK;
        return;
    }
    if (msg->op == WF_CTL_CONNECT || msg->op == WF_CTL_DISCONNECT || msg->op == WF_CTL_CONNECTION) {
        connection_op(agent, msg, reply);
        return;
    }
    wf_component *component = wf_app_find(agent->app, msg->target);
    wf_status st;
    if (component == NULL) {
        reply->status = WF_INVALID;
        return;
    }
    switch ((wf_ctl_op)msg->op) {
    case WF_CTL_INITIALIZE:
        /* A static image initialises its components at boot, before its heap is frozen; a
         * second initialize is then answered OK with the state INITIALIZED. */
        st = (wf_component_state(component) == WF_STATE_NEW)
                 ? wf_app_component_initialize(agent->app, msg->target)
                 : (wf_component_state(component) == WF_STATE_INITIALIZED ? WF_OK : WF_STATE);
        break;
    case WF_CTL_CONFIGURE:
        st = wf_app_configure(agent->app, msg->target, msg->prop, msg->value, msg->value_len);
        break;
    case WF_CTL_QUERY: {
        if (msg->prop[0] == '\0') {
            st = query_entry(agent->app, component, msg->aux, reply);
            break;
        }
        size_t bytes = 0;
        st = wf_app_query(agent->app, msg->target, msg->prop, reply->value, WF_CTL_VALUE_MAX, &bytes);
        reply->value_len = (st == WF_OK && bytes <= WF_CTL_VALUE_MAX) ? (uint16_t)bytes : 0u;
        break;
    }
    case WF_CTL_START:
        st = wf_app_component_start(agent->app, msg->target);
        break;
    case WF_CTL_STOP:
        st = wf_app_component_stop(agent->app, msg->target);
        break;
    case WF_CTL_RELEASE:
        st = wf_app_component_release(agent->app, msg->target);
        break;
    case WF_CTL_RUN_TEST:
        st = wf_app_component_run_test(agent->app, msg->target, msg->aux);
        break;
    case WF_CTL_STATE:
        st = WF_OK;
        break;
    case WF_CTL_CONNECT_PORTS:
        st = connect_ports(agent, msg);
        break;
    case WF_CTL_DISCONNECT_PORT:
        st = disconnect_port(agent, msg);
        break;
    case WF_CTL_PORT:
        st = port_info(agent->app, component, msg, reply);
        break;
    default:
        st = WF_INVALID;
        break;
    }
    reply->status = (int32_t)st;
    reply->state = (uint8_t)wf_component_state(component);
}

wf_status wf_ctl_agent_poll(wf_ctl_agent *agent, uint32_t max, uint32_t *done)
{
    uint32_t count = 0;
    wf_status result = WF_OK;

    if (done != NULL) {
        *done = 0;
    }
    if (agent == NULL || !agent->link.open) {
        return WF_INVALID;
    }
    (void)wf_ctl_link_peer(&agent->link);   /* advance this end's beat, follow the framework's */
    while (count < max) {
        wf_status st = link_recv(&agent->link, &agent->request);
        if (st == WF_INVALID) {
            continue;   /* counted, never answered: its seq cannot be trusted */
        }
        if (st == WF_VERSION) {
            if ((agent->request.flags & WF_CTL_FLAG_REPLY) != 0u) {
                continue;   /* a reply is never answered */
            }
            /* Intact, of another version: say so in this version, under the request's seq. */
            memset(&agent->reply, 0, sizeof agent->reply);
            agent->reply.op = (agent->request.op > 0u && agent->request.op < (uint8_t)WF_CTL_OP_END)
                                  ? agent->request.op : (uint8_t)WF_CTL_HELLO;
            agent->reply.flags = WF_CTL_FLAG_REPLY;
            agent->reply.seq = agent->request.seq;
            agent->reply.status = (int32_t)WF_VERSION;
            agent->reply.aux = WF_CTL_VERSION;
            st = link_send(&agent->link, &agent->reply);
            result = st != WF_OK ? st : result;
            count++;
            continue;
        }
        if (st != WF_OK) {
            if (st != WF_EMPTY) {
                result = st;
            }
            break;
        }
        wf_ctl_agent_dispatch(agent, &agent->request, &agent->reply);
        /* The client waits for one reply at a time, so the reply transport has room. */
        st = link_send(&agent->link, &agent->reply);
        if (st != WF_OK) {
            result = st;
        }
        count++;
    }
    if (done != NULL) {
        *done = count;
    }
    return result;
}

bool wf_ctl_agent_abandoned(wf_ctl_agent *agent, uint64_t after_ms)
{
    if (agent == NULL || !agent->link.open || agent->shutdown_requested) {
        return false;
    }
    const uint64_t now = wf_osal_now_us();
    const wf_peer_state st = wf_link_watch_tick(&agent->link.watch, now);
    if (st == WF_PEER_CLOSED) {
        return true;
    }
    if (st != WF_PEER_LOST) {
        return false;
    }
    wf_link_watch_stats stats;
    wf_link_watch_get_stats(&agent->link.watch, now, &stats);
    return stats.last_seen_age_us >= after_ms * 1000u;
}

/* ---- client ------------------------------------------------------------------------- */

/* The agent died, hangs or closed its end: no request can be answered. */
static bool peer_gone(wf_ctl_link *link)
{
    const wf_peer_state st = wf_ctl_link_peer(link);
    return st == WF_PEER_LOST || st == WF_PEER_CLOSED;
}

wf_status wf_ctl_client_init(wf_ctl_client *client)
{
    if (client == NULL) {
        return WF_INVALID;
    }
    client->next_seq = 1u;
    client->idle = NULL;
    client->idle_ctx = NULL;
    return WF_OK;
}

wf_status wf_ctl_client_call(wf_ctl_client *client, wf_ctl_msg *req, wf_ctl_msg *reply, uint64_t timeout_us)
{
    if (client == NULL || req == NULL || reply == NULL || !client->link.open) {
        return WF_INVALID;
    }
    req->seq = client->next_seq++;
    req->flags = 0u;
    if (peer_gone(&client->link)) {
        client->link.refused++;
        memset(reply, 0, sizeof *reply);
        return WF_UNAVAILABLE;
    }
    const uint64_t deadline = wf_osal_now_us() + timeout_us;
    wf_status st;
    for (;;) {
        st = link_send(&client->link, req);
        if (st != WF_FULL && st != WF_UNAVAILABLE) {
            break;
        }
        if (wf_osal_now_us() >= deadline) {
            client->link.timeouts++;
            return WF_TIMEOUT;
        }
        if (client->idle != NULL) {
            client->idle(client->idle_ctx);
        } else {
            wf_osal_sleep_us(100u);
        }
    }
    if (st != WF_OK) {
        return st;
    }
    for (;;) {
        st = link_recv(&client->link, reply);
        if (st == WF_OK) {
            if ((reply->flags & WF_CTL_FLAG_REPLY) != 0u && reply->seq == req->seq && reply->op == req->op) {
                return WF_OK;
            }
            client->link.stale++;   /* the reply of a request that timed out earlier */
            continue;
        }
        if (st == WF_INVALID) {
            continue;
        }
        if (st == WF_VERSION) {
            if (reply->seq == req->seq) {
                return WF_VERSION;   /* the agent speaks another version: no point in waiting */
            }
            client->link.stale++;
            continue;
        }
        if (peer_gone(&client->link)) {
            memset(reply, 0, sizeof *reply);
            return WF_UNAVAILABLE;
        }
        if (wf_osal_now_us() >= deadline) {
            client->link.timeouts++;
            memset(reply, 0, sizeof *reply);
            return WF_TIMEOUT;
        }
        if (client->idle != NULL) {
            client->idle(client->idle_ctx);
        } else {
            wf_osal_sleep_us(100u);
        }
    }
}
