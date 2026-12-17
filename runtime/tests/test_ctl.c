/* WP-F: control plane between CPU domains (wf/wf_ctl.h).
 *   - codec round trip for every operation and at the size bounds;
 *   - every malformed frame is refused: short, long, magic, op, flags, lengths beyond
 *     their bounds or not adding up, a NUL inside an id, every single-byte corruption;
 *   - an intact frame of another protocol version is told apart (WF_VERSION): the agent
 *     answers such a request with WF_VERSION, the client's call ends WF_VERSION at once;
 *   - the connection ops (version 2): model connections switched or only recorded, a port's
 *     details, connections made at run time inside the agent's process and every refusal;
 *   - the liveness times set at run time (wf_ctl_parse_ms, wf_ctl_link_set_loss_ms);
 *   - the agent's dispatch onto the wf_app (life cycle, configure / query, run_test, state,
 *     unknown component, a reply sent as a request, shutdown);
 *   - client and agent over an in-memory loopback transport: request/reply, timeouts, stale
 *     replies skipped, a malformed frame counted and not answered;
 *   - a query by index (every property of kind query, as for a zero-length CF query);
 *   - peer liveness over the loopback's heartbeat: a client call is refused once the agent's
 *     heartbeat is lost or it closed its end; the agent is abandoned once the framework's
 *     heartbeat has stopped long enough, never after a shutdown.
 * Portable: also runs as FreeRTOS tasks on the POSIX simulator. */
#include <stdatomic.h>
#include <stdio.h>

#include "wf/wf_ctl.h"
#include "wf_test.h"

/* ---- a small component ---------------------------------------------------------- */
typedef struct {
    uint32_t gain;
    uint32_t frames;   /* read-only */
    uint32_t starts, stops;
} comp;

static wf_status op_init(void *self) { (void)self; return WF_OK; }
static wf_status op_start(void *self) { ((comp *)self)->starts++; return WF_OK; }
static wf_status op_stop(void *self) { ((comp *)self)->stops++; return WF_OK; }
static wf_status op_release(void *self) { (void)self; return WF_OK; }
static wf_status op_test(void *self, uint32_t id) { (void)self; return id == 1u ? WF_OK : WF_INVALID; }

static wf_status op_configure(void *self, uint32_t index, const void *value, size_t bytes)
{
    comp *c = self;
    if (index == 0u && bytes == sizeof c->gain) {
        memcpy(&c->gain, value, bytes);
        return WF_OK;
    }
    return WF_INVALID;
}

static wf_status op_query(void *self, uint32_t index, void *value, size_t cap, size_t *bytes)
{
    comp *c = self;
    if (index > 1u || cap < 4u) {
        return WF_INVALID;
    }
    memcpy(value, index == 0u ? &c->gain : &c->frames, 4u);
    *bytes = 4u;
    return WF_OK;
}

static const wf_component_ops g_ops = {
    .initialize = op_init, .configure = op_configure, .query = op_query, .start = op_start, .stop = op_stop,
    .release_object = op_release, .run_test = op_test,
};
static const wf_property_desc g_props[] = {
    {.id = "gain", .type = WF_T_U32, .readonly = false, .bytes = 4},
    {.id = "frames", .type = WF_T_U32, .readonly = true, .bytes = 4},
    {.id = "secret", .type = WF_T_U32, .readonly = false, .bytes = 4, .kinds = WF_PK_CONFIGURE},   /* not queried */
    {.id = "a_property_id_longer_than_the_link_carries", .type = WF_T_U16, .readonly = true, .bytes = 2,
     .kinds = WF_PK_QUERY},
};
static comp g_state;
static wf_component g_comp;
static wf_component *g_table[1];
static wf_app g_app;

static void reset_app(void)
{
    memset(&g_state, 0, sizeof g_state);
    g_state.frames = 7u;
    g_comp = (wf_component){.identifier = "modem", .component_type = "Modem", .kind = WF_KIND_APPLICATION,
                            .ops = &g_ops, .self = &g_state, .properties = g_props, .property_count = 4u};
    g_table[0] = &g_comp;
    memset(&g_app, 0, sizeof g_app);
    g_app.name = "ctl_test";
    g_app.components = g_table;
    g_app.count = 1u;
}

/* ---- codec -------------------------------------------------------------------- */
static uint8_t g_buf[WF_CTL_WIRE_MAX + 8u];

static uint32_t fnv(const uint8_t *p, size_t n)
{
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; i++) {
        h ^= (i >= 24u && i < 28u) ? 0u : p[i];
        h *= 16777619u;
    }
    return h;
}

static void reseal(uint8_t *p, size_t n)
{
    const uint32_t h = fnv(p, n);
    for (int i = 0; i < 4; i++) {
        p[24 + i] = (uint8_t)(h >> (8 * i));
    }
}

static void test_round_trip(void)
{
    wf_ctl_msg in, out;
    size_t len = 0;
    for (int op = WF_CTL_HELLO; op < WF_CTL_OP_END; op++) {
        const uint32_t v = 0xA5A5A5A5u ^ (uint32_t)op;
        CHECK_ST(wf_ctl_request(&in, (wf_ctl_op)op, "modem", "gain", &v, sizeof v), WF_OK);
        in.seq = 100u + (uint32_t)op;
        in.status = -3;
        in.aux = 77u;
        in.state = 2u;
        in.flags = (op & 1) ? WF_CTL_FLAG_REPLY : 0u;
        CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_OK);
        CHECK_EQ(len, WF_CTL_HEADER_BYTES + 5u + 4u + 4u);
        CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_OK);
        CHECK_EQ(out.op, op);
        CHECK_EQ(out.seq, 100u + (uint32_t)op);
        CHECK_EQ(out.status, -3);
        CHECK_EQ(out.aux, 77u);
        CHECK_EQ(out.state, 2u);
        CHECK_EQ(out.flags, in.flags);
        CHECK(strcmp(out.target, "modem") == 0 && strcmp(out.prop, "gain") == 0);
        CHECK(out.value_len == 4u && memcmp(out.value, &v, 4u) == 0);
        CHECK_EQ(strcmp(wf_ctl_op_str((uint8_t)op), "?") != 0, 1);
    }
    CHECK(strcmp(wf_ctl_op_str(0u), "?") == 0 && strcmp(wf_ctl_op_str(WF_CTL_OP_END), "?") == 0);

    /* the largest message: both ids WF_CTL_NAME_MAX, value WF_CTL_VALUE_MAX */
    char name[WF_CTL_NAME_MAX + 2u];
    uint8_t value[WF_CTL_VALUE_MAX + 1u];
    memset(name, 'n', sizeof name);
    name[WF_CTL_NAME_MAX] = '\0';
    for (size_t i = 0; i < sizeof value; i++) {
        value[i] = (uint8_t)i;
    }
    CHECK_ST(wf_ctl_request(&in, WF_CTL_CONFIGURE, name, name, value, WF_CTL_VALUE_MAX), WF_OK);
    CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_OK);
    CHECK_EQ(len, WF_CTL_WIRE_MAX);
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_OK);
    CHECK(out.value_len == WF_CTL_VALUE_MAX && memcmp(out.value, value, WF_CTL_VALUE_MAX) == 0);
    CHECK_ST(wf_ctl_encode(&in, g_buf, WF_CTL_WIRE_MAX - 1u, &len), WF_TOO_SMALL);

    /* bounds of the request builder and of the encoder */
    name[WF_CTL_NAME_MAX] = 'n';
    name[WF_CTL_NAME_MAX + 1u] = '\0';
    CHECK_ST(wf_ctl_request(&in, WF_CTL_QUERY, name, "p", NULL, 0), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, WF_CTL_QUERY, "c", name, NULL, 0), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, WF_CTL_CONFIGURE, "c", "p", value, WF_CTL_VALUE_MAX + 1u), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, WF_CTL_CONFIGURE, "c", "p", NULL, 4u), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, (wf_ctl_op)0, "c", "p", NULL, 0), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, WF_CTL_OP_END, "c", "p", NULL, 0), WF_INVALID);
    CHECK_ST(wf_ctl_request(&in, WF_CTL_START, "c", NULL, NULL, 0), WF_OK);
    in.value_len = WF_CTL_VALUE_MAX + 1u;
    CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_INVALID);
    in.value_len = 0u;
    in.flags = 0x80u;
    CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_INVALID);
    in.flags = 0u;
    memset(in.target, 'x', sizeof in.target);   /* not terminated within its bound */
    CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_INVALID);
    CHECK_ST(wf_ctl_encode(NULL, g_buf, sizeof g_buf, &len), WF_INVALID);
    CHECK_ST(wf_ctl_decode(g_buf, 0, NULL), WF_INVALID);
}

static size_t valid_frame(void)
{
    wf_ctl_msg in;
    size_t len = 0;
    const uint32_t v = 1234u;
    CHECK_ST(wf_ctl_request(&in, WF_CTL_CONFIGURE, "modem", "gain", &v, sizeof v), WF_OK);
    in.seq = 9u;
    CHECK_ST(wf_ctl_encode(&in, g_buf, sizeof g_buf, &len), WF_OK);
    return len;
}

static void test_malformed(void)
{
    wf_ctl_msg out;
    size_t len = valid_frame();
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_OK);

    /* short and long frames */
    for (size_t n = 0; n < len; n++) {
        CHECK_ST(wf_ctl_decode(g_buf, n, &out), WF_INVALID);
    }
    CHECK_ST(wf_ctl_decode(g_buf, len + 1u, &out), WF_INVALID);
    CHECK_ST(wf_ctl_decode(g_buf, WF_CTL_WIRE_MAX + 1u, &out), WF_INVALID);
    CHECK_ST(wf_ctl_decode(NULL, len, &out), WF_INVALID);
    CHECK_EQ(out.op, 0);   /* refused: the message is all zero */

    /* every single-byte corruption is refused, whatever field it hits */
    uint32_t refused = 0;
    for (size_t i = 0; i < len; i++) {
        for (unsigned bit = 0; bit < 8u; bit++) {
            len = valid_frame();
            g_buf[i] ^= (uint8_t)(1u << bit);
            refused += wf_ctl_decode(g_buf, len, &out) == WF_INVALID ? 1u : 0u;
        }
    }
    CHECK_EQ(refused, (uint32_t)(len * 8u));

    /* fields that break a rule although the check value is right */
    struct { size_t offset; uint8_t value; } cases[] = {
        {0, 0x00},                        /* magic */
        {5, 0},                           /* op 0 */
        {5, (uint8_t)WF_CTL_OP_END},      /* op past the end */
        {6, 0x02},                        /* unknown flag */
        {20, (uint8_t)(WF_CTL_NAME_MAX + 1u)},   /* target length beyond its bound */
        {21, (uint8_t)(WF_CTL_NAME_MAX + 1u)},   /* prop length beyond its bound */
        {20, 6},                          /* lengths no longer add up (one more) */
        {21, 3},                          /* lengths no longer add up (one less) */
        {23, 0x01},                       /* value length 256 + 4: beyond its bound */
        {28 + 2, 0},                      /* a NUL inside the target id */
    };
    for (size_t k = 0; k < sizeof cases / sizeof cases[0]; k++) {
        len = valid_frame();
        g_buf[cases[k].offset] = cases[k].value;
        reseal(g_buf, len);
        CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_INVALID);
    }
    /* a resealed frame with nothing broken is still fine (the helper itself is right) */
    len = valid_frame();
    reseal(g_buf, len);
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_OK);
}

/* ---- agent dispatch ----------------------------------------------------------- */
static wf_ctl_agent g_agent;

static wf_ctl_msg call_agent(wf_ctl_op op, const char *target, const char *prop, const void *value, size_t n,
                             uint32_t aux)
{
    wf_ctl_msg req, reply;
    CHECK_ST(wf_ctl_request(&req, op, target, prop, value, n), WF_OK);
    req.aux = aux;
    req.seq = 5u;
    wf_ctl_agent_dispatch(&g_agent, &req, &reply);
    CHECK_EQ(reply.seq, 5u);
    CHECK_EQ(reply.op, op);
    CHECK_EQ(reply.flags, WF_CTL_FLAG_REPLY);
    return reply;
}

static void test_dispatch(void)
{
    reset_app();
    CHECK_ST(wf_ctl_agent_init(&g_agent, &g_app, "rpu_main", "rpu"), WF_OK);
    wf_ctl_msg r = call_agent(WF_CTL_HELLO, NULL, NULL, NULL, 0, 0);
    CHECK_EQ(r.status, WF_OK);
    CHECK(strcmp(r.target, "rpu_main") == 0 && strcmp(r.prop, "rpu") == 0);
    CHECK(r.aux == 1u && r.value_len == 6u && memcmp(r.value, "modem", 6u) == 0);

    r = call_agent(WF_CTL_INITIALIZE, "modem", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.state == WF_STATE_INITIALIZED);
    r = call_agent(WF_CTL_INITIALIZE, "modem", NULL, NULL, 0, 0);   /* again: already initialized */
    CHECK(r.status == WF_OK && r.state == WF_STATE_INITIALIZED);

    const uint32_t gain = 31u;
    r = call_agent(WF_CTL_CONFIGURE, "modem", "gain", &gain, sizeof gain, 0);
    CHECK_EQ(r.status, WF_OK);
    CHECK_EQ(g_state.gain, 31u);
    r = call_agent(WF_CTL_QUERY, "modem", "gain", NULL, 0, 0);
    uint32_t got = 0;
    CHECK(r.status == WF_OK && r.value_len == 4u);
    memcpy(&got, r.value, 4u);
    CHECK_EQ(got, 31u);
    r = call_agent(WF_CTL_CONFIGURE, "modem", "frames", &gain, sizeof gain, 0);   /* read-only */
    CHECK(r.status != WF_OK);
    r = call_agent(WF_CTL_CONFIGURE, "modem", "nope", &gain, sizeof gain, 0);
    CHECK(r.status != WF_OK);
    r = call_agent(WF_CTL_QUERY, "modem", "nope", NULL, 0, 0);
    CHECK(r.status != WF_OK && r.value_len == 0u);

    /* query by index: the properties of kind query in table order ("secret" is configure only) */
    r = call_agent(WF_CTL_QUERY, "modem", NULL, NULL, 0, 0u);
    CHECK(r.status == WF_OK && strcmp(r.prop, "gain") == 0 && r.value_len == 4u);
    CHECK(WF_CTL_QUERY_COUNT(r.aux) == 3u && WF_CTL_QUERY_TYPE(r.aux) == (uint32_t)WF_T_U32);
    memcpy(&got, r.value, 4u);
    CHECK_EQ(got, 31u);
    r = call_agent(WF_CTL_QUERY, "modem", NULL, NULL, 0, 1u);
    CHECK(r.status == WF_OK && strcmp(r.prop, "frames") == 0 && r.value_len == 4u);
    memcpy(&got, r.value, 4u);
    CHECK_EQ(got, 7u);
    r = call_agent(WF_CTL_QUERY, "modem", NULL, NULL, 0, 2u);   /* an id the message cannot carry */
    CHECK(r.status == WF_TOO_SMALL && r.prop[0] == '\0' && r.value_len == 0u);
    CHECK(WF_CTL_QUERY_COUNT(r.aux) == 3u && WF_CTL_QUERY_TYPE(r.aux) == (uint32_t)WF_T_U16);
    r = call_agent(WF_CTL_QUERY, "modem", NULL, NULL, 0, 3u);   /* past the last one */
    CHECK(r.status == WF_UNAVAILABLE && WF_CTL_QUERY_COUNT(r.aux) == 3u && WF_CTL_QUERY_TYPE(r.aux) == 0u);
    r = call_agent(WF_CTL_QUERY, "modem", NULL, NULL, 0, 0xFFFFFFFFu);
    CHECK(r.status == WF_UNAVAILABLE && r.value_len == 0u);
    r = call_agent(WF_CTL_QUERY, "radio", NULL, NULL, 0, 0u);   /* not in this process */
    CHECK(r.status == WF_INVALID && r.aux == 0u && r.prop[0] == '\0');

    r = call_agent(WF_CTL_START, "modem", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.state == WF_STATE_RUNNING && g_state.starts == 1u);
    r = call_agent(WF_CTL_RUN_TEST, "modem", NULL, NULL, 0, 1u);
    CHECK_EQ(r.status, WF_OK);
    r = call_agent(WF_CTL_RUN_TEST, "modem", NULL, NULL, 0, 9u);
    CHECK(r.status != WF_OK);
    r = call_agent(WF_CTL_STOP, "modem", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.state == WF_STATE_STOPPED && g_state.stops == 1u);
    r = call_agent(WF_CTL_STATE, "modem", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.state == WF_STATE_STOPPED);
    r = call_agent(WF_CTL_START, "radio", NULL, NULL, 0, 0);   /* not in this process */
    CHECK(r.status == WF_INVALID && r.state == 0u);
    r = call_agent(WF_CTL_RELEASE, "modem", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.state == WF_STATE_RELEASED);

    /* a reply is never taken as a request */
    wf_ctl_msg req, reply;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_START, "modem", NULL, NULL, 0), WF_OK);
    req.flags = WF_CTL_FLAG_REPLY;
    wf_ctl_agent_dispatch(&g_agent, &req, &reply);
    CHECK_EQ(reply.status, WF_INVALID);

    CHECK(!wf_app_stop_requested(&g_app));
    r = call_agent(WF_CTL_STATE, NULL, NULL, NULL, 0, 0);   /* the process: no stop asked yet */
    CHECK(r.status == WF_OK && r.aux == 0u);
    r = call_agent(WF_CTL_SHUTDOWN, NULL, NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && g_agent.shutdown_requested && wf_app_stop_requested(&g_app));
    r = call_agent(WF_CTL_STATE, NULL, NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == 1u);
}

/* ---- in-memory loopback transport ------------------------------------------------ */
#define LOOP_SLOTS 4u
typedef struct {
    char name[WF_CTL_ENDPOINT_MAX];
    uint8_t frame[LOOP_SLOTS][WF_CTL_WIRE_MAX];
    size_t len[LOOP_SLOTS];
    uint32_t head, tail;
    uint64_t beat[2];     /* heartbeat of the sending [0] and the receiving [1] end */
    bool closed[2];
} loop_queue;
static loop_queue g_queues[2];
static uint32_t g_queue_count;

typedef struct {
    loop_queue *q;
    bool sender;
    uint64_t sent, received;
} loop_state;

static wf_status loop_init(void *state, const wf_transport_config *cfg)
{
    loop_state *s = state;
    memset(s, 0, sizeof *s);
    s->sender = cfg->sender;
    for (uint32_t i = 0; i < g_queue_count; i++) {
        if (strcmp(g_queues[i].name, cfg->endpoint) == 0) {
            s->q = &g_queues[i];
        }
    }
    if (s->q == NULL) {
        if (g_queue_count == 2u) {
            return WF_EXHAUSTED;
        }
        s->q = &g_queues[g_queue_count++];
        (void)snprintf(s->q->name, sizeof s->q->name, "%s", cfg->endpoint);
    }
    return WF_OK;
}
static wf_status loop_start(void *state)
{
    loop_state *s = state;
    s->q->closed[s->sender ? 0 : 1] = false;
    return WF_OK;
}
static wf_status loop_stop(void *state)
{
    loop_state *s = state;
    s->q->closed[s->sender ? 0 : 1] = true;
    return WF_OK;
}
static wf_status loop_release(void *state) { (void)state; return WF_OK; }
static wf_status loop_send(void *state, const uint8_t *frame, size_t len)
{
    loop_state *s = state;
    if (s->q->head - s->q->tail == LOOP_SLOTS) {
        return WF_FULL;
    }
    memcpy(s->q->frame[s->q->head % LOOP_SLOTS], frame, len);
    s->q->len[s->q->head % LOOP_SLOTS] = len;
    s->q->head++;
    s->sent++;
    return WF_OK;
}
static wf_status loop_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    loop_state *s = state;
    if (s->q->head == s->q->tail) {
        return WF_EMPTY;
    }
    const size_t n = s->q->len[s->q->tail % LOOP_SLOTS];
    if (n > cap) {
        return WF_TOO_SMALL;
    }
    memcpy(frame, s->q->frame[s->q->tail % LOOP_SLOTS], n);
    s->q->tail++;
    *len = n;
    s->received++;
    return WF_OK;
}
static wf_status loop_stats(const void *state, wf_transport_stats *out)
{
    const loop_state *s = state;
    memset(out, 0, sizeof *out);
    out->sent = s->sent;
    out->received = s->received;
    return WF_OK;
}
/* The heartbeat: off (no peer ever seen) unless g_hb_on; an end whose g_hb_frozen is set stops
 * beating (a dead or hung process). */
static bool g_hb_on;
static bool g_hb_frozen[2];
static wf_status loop_heartbeat(void *state, uint64_t *peer_beat)
{
    loop_state *s = state;
    const int me = s->sender ? 0 : 1;
    *peer_beat = 0u;
    if (!g_hb_on) {
        return WF_UNAVAILABLE;
    }
    if (!g_hb_frozen[me]) {
        s->q->beat[me]++;
    }
    if (s->q->closed[1 - me]) {
        return WF_UNAVAILABLE;
    }
    *peer_beat = s->q->beat[1 - me];
    return WF_OK;
}
static const wf_transport_v1 g_loop = {
    1u, "loop", sizeof(loop_state), loop_init, loop_start, loop_send, loop_recv, loop_stop, loop_release, loop_stats,
    loop_heartbeat,
};

static wf_ctl_client g_client;
static bool g_agent_live;

static void agent_idle(void *ctx)
{
    (void)ctx;
    if (g_agent_live) {
        uint32_t done = 0;
        (void)wf_ctl_agent_poll(&g_agent, 4u, &done);
    }
}

static void test_link(void)
{
    reset_app();
    memset(g_queues, 0, sizeof g_queues);
    g_queue_count = 0;
    CHECK_ST(wf_ctl_agent_init(&g_agent, &g_app, "rpu_main", "rpu"), WF_OK);
    CHECK_ST(wf_ctl_link_open(&g_agent.link, &g_loop, "T.ctl", true, NULL, 100u), WF_OK);
    CHECK_ST(wf_ctl_client_init(&g_client), WF_OK);
    CHECK_ST(wf_ctl_link_open(&g_client.link, &g_loop, "T.ctl", false, NULL, 100u), WF_OK);
    CHECK(strcmp(g_client.link.tx_endpoint, "T.ctl.req") == 0 && strcmp(g_agent.link.rx_endpoint, "T.ctl.req") == 0);
    g_client.idle = agent_idle;
    g_agent_live = true;

    wf_ctl_msg req, reply;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_HELLO, NULL, NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && strcmp(reply.prop, "rpu") == 0);
    CHECK_ST(wf_ctl_request(&req, WF_CTL_INITIALIZE, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && reply.state == WF_STATE_INITIALIZED);
    CHECK_ST(wf_ctl_request(&req, WF_CTL_START, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && reply.state == WF_STATE_RUNNING);
    const uint32_t gain = 12u;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_CONFIGURE, "modem", "gain", &gain, 4u), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && g_state.gain == 12u);

    /* the agent does not answer: the call times out; its late reply is skipped as stale */
    g_agent_live = false;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STATE, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 2000u), WF_TIMEOUT);
    CHECK_EQ(g_client.link.timeouts, 1u);
    uint32_t done = 0;
    CHECK_ST(wf_ctl_agent_poll(&g_agent, 4u, &done), WF_OK);   /* answers the old request now */
    CHECK_EQ(done, 1u);
    g_agent_live = true;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STOP, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.op == WF_CTL_STOP && reply.status == WF_OK && reply.state == WF_STATE_STOPPED);
    CHECK_EQ(g_client.link.stale, 1u);

    /* a malformed frame on the request link: counted, not answered, the next one is */
    static const uint8_t junk[40] = {0x57, 0x46, 0x43, 0x31, 1, 5};
    CHECK_ST(g_loop.try_send(&g_client.link.tx_state, junk, sizeof junk), WF_OK);
    CHECK_ST(wf_ctl_agent_poll(&g_agent, 4u, &done), WF_OK);
    CHECK_EQ(done, 0u);
    CHECK_EQ(g_agent.link.malformed, 1u);
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STATE, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && reply.state == WF_STATE_STOPPED);

    wf_ctl_link_close(&g_client.link);
    wf_ctl_link_close(&g_agent.link);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000u), WF_INVALID);   /* closed */
    CHECK_ST(wf_ctl_agent_poll(&g_agent, 1u, &done), WF_INVALID);
}

static void open_pair(void)
{
    reset_app();
    memset(g_queues, 0, sizeof g_queues);
    g_queue_count = 0;
    CHECK_ST(wf_ctl_agent_init(&g_agent, &g_app, "rpu_main", "rpu"), WF_OK);
    CHECK_ST(wf_ctl_link_open(&g_agent.link, &g_loop, "T.ctl", true, NULL, 100u), WF_OK);
    CHECK_ST(wf_ctl_client_init(&g_client), WF_OK);
    CHECK_ST(wf_ctl_link_open(&g_client.link, &g_loop, "T.ctl", false, NULL, 100u), WF_OK);
    g_client.idle = agent_idle;
    g_agent_live = true;
    CHECK_ST(wf_ctl_link_set_loss_ms(&g_client.link, 20u), WF_OK);   /* instead of WF_CTL_LOSS_MS_DEFAULT */
    CHECK_ST(wf_ctl_link_set_loss_ms(&g_agent.link, 20u), WF_OK);
}

static void test_liveness(void)
{
    g_hb_on = true;
    g_hb_frozen[0] = g_hb_frozen[1] = false;
    open_pair();
    wf_ctl_msg req, reply;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_HELLO, NULL, NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK_EQ(wf_ctl_link_peer(&g_client.link), WF_PEER_ALIVE);
    CHECK_EQ(wf_ctl_link_peer(&g_agent.link), WF_PEER_ALIVE);
    CHECK(!wf_ctl_agent_abandoned(&g_agent, 50u));

    /* the agent hangs (no poll, no beat): the call ends WF_UNAVAILABLE long before its timeout */
    g_agent_live = false;
    g_hb_frozen[1] = true;
    const uint64_t begin = wf_now_us();
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STATE, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 5000000u), WF_UNAVAILABLE);
    CHECK(wf_now_us() - begin < 2000000u);
    CHECK_EQ(g_client.link.timeouts, 0u);
    /* and the next call is refused without being sent */
    const uint64_t sent = g_client.link.sent;
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 5000000u), WF_UNAVAILABLE);
    CHECK(g_client.link.sent == sent && g_client.link.refused == 1u);
    /* the agent beats again: calls go through again */
    g_hb_frozen[1] = false;
    g_agent_live = true;
    (void)wf_ctl_agent_poll(&g_agent, 4u, NULL);   /* answers the request of the call that ended unavailable */
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK);

    /* the framework's process stops beating: abandoned once its beat is gone for 50 ms */
    g_hb_frozen[0] = true;
    bool abandoned = wf_ctl_agent_abandoned(&g_agent, 50u);
    CHECK(!abandoned);
    /* The frozen end's last beat, at a known time: the agent can only see it after lost_from, so
     * "abandoned at least 50 ms after lost_from" holds however slowly the test runs (TSan). Timing
     * from the freeze instead was flaky: the beat the agent last saw can be older than the freeze. */
    const uint64_t lost_from = wf_now_us();
    for (uint32_t i = 0; i < g_queue_count; i++) {
        g_queues[i].beat[0]++;
    }
    while (!abandoned && wf_now_us() - lost_from < 2000000u) {
        (void)wf_ctl_agent_poll(&g_agent, 4u, NULL);
        wf_sleep_us(1000u);
        abandoned = wf_ctl_agent_abandoned(&g_agent, 50u);
    }
    CHECK(abandoned);
    CHECK(wf_now_us() - lost_from >= 50000u);
    CHECK_EQ(wf_ctl_link_peer(&g_agent.link), WF_PEER_LOST);
    g_agent.shutdown_requested = true;   /* after a shutdown nobody is expected to call */
    CHECK(!wf_ctl_agent_abandoned(&g_agent, 50u));
    wf_ctl_link_close(&g_client.link);
    wf_ctl_link_close(&g_agent.link);

    /* an orderly close of the framework's end, without a shutdown: abandoned at once */
    g_hb_frozen[0] = g_hb_frozen[1] = false;
    open_pair();
    CHECK_ST(wf_ctl_request(&req, WF_CTL_HELLO, NULL, NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK_EQ(wf_ctl_link_peer(&g_agent.link), WF_PEER_ALIVE);
    wf_ctl_link_close(&g_client.link);
    CHECK(wf_ctl_agent_abandoned(&g_agent, 60000u));
    wf_ctl_link_close(&g_agent.link);

    /* the agent closes its end: the client's next call is refused */
    open_pair();
    CHECK_ST(wf_ctl_request(&req, WF_CTL_HELLO, NULL, NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK_EQ(wf_ctl_link_peer(&g_client.link), WF_PEER_ALIVE);
    g_agent_live = false;
    wf_ctl_link_close(&g_agent.link);
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STATE, "modem", NULL, NULL, 0), WF_OK);
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_UNAVAILABLE);
    CHECK_EQ(wf_ctl_link_peer(&g_client.link), WF_PEER_CLOSED);
    wf_ctl_link_close(&g_client.link);
    g_hb_on = false;
}

/* ---- protocol version ----------------------------------------------------------- */
/* g_buf holds valid_frame() with its version byte set to `version` and the check value
 * made right again: an intact frame of another version. */
static size_t frame_of_version(uint8_t version)
{
    const size_t len = valid_frame();
    g_buf[4] = version;
    reseal(g_buf, len);
    return len;
}

static wf_ctl_msg g_inject_reply;   /* sent by inject_idle in place of the agent's answer */
static uint8_t g_inject_version;
static bool g_inject_once;

static void inject_idle(void *ctx)
{
    (void)ctx;
    if (g_inject_once) {
        g_inject_once = false;
        size_t len = 0;
        CHECK_ST(wf_ctl_encode(&g_inject_reply, g_buf, sizeof g_buf, &len), WF_OK);
        g_buf[4] = g_inject_version;
        reseal(g_buf, len);
        CHECK_ST(g_loop.try_send(&g_agent.link.tx_state, g_buf, len), WF_OK);
        return;
    }
    agent_idle(NULL);
}

static void test_version(void)
{
    wf_ctl_msg out;

    /* an older and a newer version: the fields every version keeps, aux = its version */
    for (uint8_t v = 1u; v <= (uint8_t)(WF_CTL_VERSION + 1u); v++) {
        if (v == WF_CTL_VERSION) {
            continue;
        }
        const size_t len = frame_of_version(v);
        CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_VERSION);
        CHECK(out.op == WF_CTL_CONFIGURE && out.seq == 9u && out.flags == 0u && out.aux == v);
        CHECK(out.target[0] == '\0' && out.prop[0] == '\0' && out.value_len == 0u && out.status == 0);
    }
    /* a newer version may have ops and flags this one does not know: still told apart */
    size_t len = frame_of_version(9u);
    g_buf[5] = 200u;
    g_buf[6] = 0x81u;
    reseal(g_buf, len);
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_VERSION);
    CHECK(out.op == 200u && out.flags == 0x81u && out.aux == 9u);
    /* but only an intact frame: a wrong check value, magic or length is malformed */
    len = frame_of_version(1u);
    g_buf[len - 1u] ^= 0x10u;
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_INVALID);
    len = frame_of_version(1u);
    g_buf[0] = 0u;
    reseal(g_buf, len);
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_INVALID);
    len = frame_of_version(1u);
    g_buf[20] = 6u;   /* the lengths no longer add up */
    reseal(g_buf, len);
    CHECK_ST(wf_ctl_decode(g_buf, len, &out), WF_INVALID);
    len = frame_of_version(1u);
    CHECK_ST(wf_ctl_decode(g_buf, len - 1u, &out), WF_INVALID);

    /* the agent answers a request of version 1 with WF_VERSION in its own version */
    g_hb_on = false;
    open_pair();
    uint32_t done = 0;
    len = frame_of_version(1u);
    CHECK_ST(g_loop.try_send(&g_client.link.tx_state, g_buf, len), WF_OK);
    CHECK_ST(wf_ctl_agent_poll(&g_agent, 4u, &done), WF_OK);
    CHECK_EQ(done, 1u);
    CHECK(g_agent.link.version_mismatch == 1u && g_agent.link.malformed == 0u && g_agent.handled == 0u);
    CHECK_EQ(g_state.gain, 0u);   /* the configure was not applied */
    size_t got = 0;
    CHECK_ST(g_loop.try_recv(&g_client.link.rx_state, g_buf, sizeof g_buf, &got), WF_OK);
    CHECK_ST(wf_ctl_decode(g_buf, got, &out), WF_OK);
    CHECK(g_buf[4] == WF_CTL_VERSION && out.op == WF_CTL_CONFIGURE && out.seq == 9u);
    CHECK(out.flags == WF_CTL_FLAG_REPLY && out.status == WF_VERSION && out.aux == WF_CTL_VERSION);
    /* an op this version does not know is answered under HELLO; a reply is not answered */
    len = frame_of_version(3u);
    g_buf[5] = 200u;
    reseal(g_buf, len);
    CHECK_ST(g_loop.try_send(&g_client.link.tx_state, g_buf, len), WF_OK);
    len = frame_of_version(1u);
    g_buf[6] = WF_CTL_FLAG_REPLY;
    reseal(g_buf, len);
    CHECK_ST(g_loop.try_send(&g_client.link.tx_state, g_buf, len), WF_OK);
    CHECK_ST(wf_ctl_agent_poll(&g_agent, 4u, &done), WF_OK);
    CHECK_EQ(done, 1u);
    CHECK_EQ(g_agent.link.version_mismatch, 3u);
    CHECK_ST(g_loop.try_recv(&g_client.link.rx_state, g_buf, sizeof g_buf, &got), WF_OK);
    CHECK_ST(wf_ctl_decode(g_buf, got, &out), WF_OK);
    CHECK(out.op == WF_CTL_HELLO && out.status == WF_VERSION && out.seq == 9u);
    CHECK_ST(g_loop.try_recv(&g_client.link.rx_state, g_buf, sizeof g_buf, &got), WF_EMPTY);

    /* the client: a reply of another version under the call's seq ends the call at once */
    g_client.idle = inject_idle;
    wf_ctl_msg req, reply;
    CHECK_ST(wf_ctl_request(&req, WF_CTL_STATE, "modem", NULL, NULL, 0), WF_OK);
    memset(&g_inject_reply, 0, sizeof g_inject_reply);
    g_inject_reply.op = WF_CTL_STATE;
    g_inject_reply.flags = WF_CTL_FLAG_REPLY;
    g_inject_reply.seq = g_client.next_seq;   /* the seq the call is about to use */
    g_inject_version = 1u;
    g_inject_once = true;
    g_agent_live = false;
    const uint64_t begin = wf_now_us();
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 5000000u), WF_VERSION);
    CHECK(wf_now_us() - begin < 2000000u);
    CHECK(reply.seq == req.seq && reply.aux == 1u);
    CHECK(g_client.link.version_mismatch == 1u && g_client.link.timeouts == 0u && g_client.link.stale == 0u);
    /* ... under another seq it is skipped as stale and the right reply still counts */
    (void)wf_ctl_agent_poll(&g_agent, 4u, NULL);   /* drop the request of the call above */
    CHECK_ST(g_loop.try_recv(&g_client.link.rx_state, g_buf, sizeof g_buf, &got), WF_OK);
    g_inject_reply.seq = g_client.next_seq + 100u;
    g_inject_version = 3u;
    g_inject_once = true;
    g_agent_live = true;
    CHECK_ST(wf_ctl_client_call(&g_client, &req, &reply, 1000000u), WF_OK);
    CHECK(reply.status == WF_OK && reply.op == WF_CTL_STATE);
    CHECK(g_client.link.version_mismatch == 2u && g_client.link.stale == 1u);
    wf_ctl_link_close(&g_client.link);
    wf_ctl_link_close(&g_agent.link);
}

/* ---- liveness times set at run time ------------------------------------------------- */
static void test_times(void)
{
    uint64_t ms = 77u;
    CHECK(wf_ctl_parse_ms("1", &ms) && ms == 1u);
    CHECK(wf_ctl_parse_ms("2000", &ms) && ms == 2000u);
    CHECK(wf_ctl_parse_ms("0250", &ms) && ms == 250u);
    CHECK(wf_ctl_parse_ms("86400000", &ms) && ms == 86400000u);   /* one day */
    static const char *const bad[] = {
        "", "0", "000", "86400001", "99999999", "100000000", "1000000000000000000000", "-5", "+5", " 5", "5 ",
        "5ms", "1.5", "0x10", "1e3",
    };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        ms = 77u;
        CHECK(!wf_ctl_parse_ms(bad[i], &ms));
        CHECK_EQ(ms, 77u);   /* left alone */
    }
    CHECK(!wf_ctl_parse_ms(NULL, &ms));
    CHECK(!wf_ctl_parse_ms("5", NULL));

    wf_ctl_link link;
    memset(&link, 0, sizeof link);
    link.watch.timeout_us = 123u;
    CHECK_ST(wf_ctl_link_set_loss_ms(NULL, 5u), WF_INVALID);
    CHECK_ST(wf_ctl_link_set_loss_ms(&link, 0u), WF_INVALID);
    CHECK_ST(wf_ctl_link_set_loss_ms(&link, 86400001u), WF_INVALID);
    CHECK_EQ(link.watch.timeout_us, 123u);
    CHECK_ST(wf_ctl_link_set_loss_ms(&link, 86400000u), WF_OK);
    CHECK_EQ(link.watch.timeout_us, 86400000000u);
    CHECK_ST(wf_ctl_link_set_loss_ms(&link, 5u), WF_OK);
    CHECK_EQ(link.watch.timeout_us, 5000u);

    /* the defaults: a link opens with WF_CTL_LOSS_MS_DEFAULT, an agent with WF_CTL_ABANDON_MS */
    g_hb_on = false;
    reset_app();
    memset(g_queues, 0, sizeof g_queues);
    g_queue_count = 0;
    CHECK_ST(wf_ctl_agent_init(&g_agent, &g_app, "rpu_main", "rpu"), WF_OK);
    CHECK_EQ(g_agent.abandon_ms, (uint64_t)WF_CTL_ABANDON_MS);
    CHECK_ST(wf_ctl_link_open(&g_agent.link, &g_loop, "T.ctl", true, NULL, 100u), WF_OK);
    CHECK_EQ(g_agent.link.watch.timeout_us, (uint64_t)WF_CTL_LOSS_MS_DEFAULT * 1000u);
    wf_ctl_link_close(&g_agent.link);
}

/* ---- connections (version 2) --------------------------------------------------------- */
/* An application with ports: u.out (uses, a local queue to a.in: model connection c_model),
 * a.in, b.in (provides, same interface), b.ctl (another interface), b.back (uses, its
 * sending end is in another process), and c_in: a model connection from a component of
 * another process to a.in (only the receiving end is here). */
typedef struct {
    uint32_t words[4];
} pmsg;

#define PDEPTH 4u
TEST_STACK(g_pstacks, 2);
static WF_ALIGNAS(16) unsigned char g_pstorage[WF_POOL_STORAGE_BYTES(sizeof(pmsg), PDEPTH)];
static wf_conn g_pconn;
static wf_context g_pctx[2];
static wf_event g_pqueue[2][8];
static _Atomic uint32_t g_pseen[2];
static wf_component g_pcomp[3];
static wf_component *g_ptable[3];
static wf_connection g_prows[2];
static wf_port_entry g_pports[5];
static wf_app g_papp;

static void psink(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)arg;
    atomic_fetch_add((_Atomic uint32_t *)instance, 1u);
}

static void build_port_app(void)
{
    static const char *const ids[3] = { "u", "a", "b" };
    for (unsigned i = 0; i < 2u; i++) {
        wf_context_config cfg = { .name = i == 0u ? "pctx_a" : "pctx_b", .priority = 50, .stack = g_pstacks[i],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_pqueue[i], .queue_capacity = 8 };
        CHECK_ST(wf_context_init(&g_pctx[i], &cfg), WF_OK);
        atomic_store(&g_pseen[i], 0u);
    }
    wf_conn_config cc = { .name = "u.out", .kind = WF_CONN_LOCAL_QUEUE, .overflow = WF_OVF_RETURN_FULL,
                          .msg_bytes = sizeof(pmsg), .queue_depth = PDEPTH, .pool_storage = g_pstorage,
                          .pool_storage_bytes = sizeof g_pstorage, .dst_ctx = &g_pctx[0], .dst_handler = psink,
                          .dst_instance = &g_pseen[0] };
    CHECK_ST(wf_conn_init(&g_pconn, &cc), WF_OK);
    memset(&g_papp, 0, sizeof g_papp);
    for (unsigned i = 0; i < 3u; i++) {
        g_pcomp[i] = (wf_component){ .identifier = ids[i], .component_type = ids[i], .kind = WF_KIND_APPLICATION };
        g_ptable[i] = &g_pcomp[i];
    }
    g_prows[0] = (wf_connection){ .id = "c_model", .from_instance = "u", .from_port = "out", .to_instance = "a",
                                  .to_port = "in", .conn = &g_pconn };
    g_prows[1] = (wf_connection){ .id = "c_in", .from_instance = "r", .from_port = "out", .to_instance = "a",
                                  .to_port = "in", .conn = NULL };
    g_pports[0] = (wf_port_entry){ .instance = "u", .port = "out", .provides = false, .interface_id = "Push",
                                   .msg_bytes = sizeof(pmsg), .conn = &g_pconn, .kind = WF_CONN_LOCAL_QUEUE };
    g_pports[1] = (wf_port_entry){ .instance = "a", .port = "in", .provides = true, .interface_id = "Push",
                                   .msg_bytes = sizeof(pmsg), .ctx = &g_pctx[0], .handler = psink,
                                   .dst_instance = &g_pseen[0] };
    g_pports[2] = (wf_port_entry){ .instance = "b", .port = "in", .provides = true, .interface_id = "Push",
                                   .msg_bytes = sizeof(pmsg), .ctx = &g_pctx[1], .handler = psink,
                                   .dst_instance = &g_pseen[1] };
    g_pports[3] = (wf_port_entry){ .instance = "b", .port = "ctl", .provides = true, .interface_id = "Control",
                                   .msg_bytes = sizeof(pmsg), .ctx = &g_pctx[1], .handler = psink,
                                   .dst_instance = &g_pseen[1] };
    g_pports[4] = (wf_port_entry){ .instance = "b", .port = "back", .provides = false, .interface_id = "Push",
                                   .msg_bytes = sizeof(pmsg), .conn = NULL };
    g_papp.name = "ctl_ports";
    g_papp.components = g_ptable;
    g_papp.count = 3u;
    g_papp.connections = g_prows;
    g_papp.connection_count = 2u;
    g_papp.ports = g_pports;
    g_papp.port_count = 5u;
}

/* The value of CONNECT_PORTS: "<component>\0<port>\0<id>\0". */
static size_t ports_value(char *out, const char *component, const char *port, const char *id)
{
    const size_t a = strlen(component) + 1u, b = strlen(port) + 1u, c = strlen(id) + 1u;
    memcpy(out, component, a);
    memcpy(out + a, port, b);
    memcpy(out + a + b, id, c);
    return a + b + c;
}

static wf_ctl_msg connect_ports_call(const char *target, const char *port, const char *to, const char *to_port,
                                     const char *id)
{
    char v[WF_CTL_VALUE_MAX];
    const size_t n = ports_value(v, to, to_port, id);
    return call_agent(WF_CTL_CONNECT_PORTS, target, port, v, n, 1000u);
}

static void test_connections(void)
{
    build_port_app();
    CHECK_ST(wf_ctl_agent_init(&g_agent, &g_papp, "rpu_main", "rpu"), WF_OK);

    /* model connections: before initialize an end that lives here is not live */
    wf_ctl_msg r = call_agent(WF_CTL_CONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK_EQ(r.status, WF_STATE);
    CHECK_EQ(r.aux, WF_CTL_CONN_SENDS_HERE);
    CHECK_ST(wf_app_initialize(&g_papp), WF_OK);
    CHECK_ST(wf_context_start(&g_pctx[0]), WF_OK);
    CHECK_ST(wf_context_start(&g_pctx[1]), WF_OK);
    r = call_agent(WF_CTL_CONNECTION, "c_model", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == (WF_CTL_CONN_SENDS_HERE | WF_CTL_CONN_CONNECTED) && r.state == 0u);
    CHECK(strcmp(r.target, "c_model") == 0);
    r = call_agent(WF_CTL_DISCONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == WF_CTL_CONN_SENDS_HERE && !wf_conn_enabled(&g_pconn));
    r = call_agent(WF_CTL_DISCONNECT, "c_model", NULL, NULL, 0, 0);   /* again: still fine */
    CHECK(r.status == WF_OK && r.aux == WF_CTL_CONN_SENDS_HERE);
    r = call_agent(WF_CTL_CONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == (WF_CTL_CONN_SENDS_HERE | WF_CTL_CONN_CONNECTED) && wf_conn_enabled(&g_pconn));
    /* the receiving end only: `connected` is recorded, nothing is switched here */
    r = call_agent(WF_CTL_CONNECTION, "c_in", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == WF_CTL_CONN_CONNECTED);
    r = call_agent(WF_CTL_DISCONNECT, "c_in", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == 0u && !g_prows[1].connected && wf_conn_enabled(&g_pconn));
    r = call_agent(WF_CTL_CONNECT, "c_in", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && r.aux == WF_CTL_CONN_CONNECTED && g_prows[1].connected);
    /* an id this process does not know, and none at all */
    r = call_agent(WF_CTL_CONNECT, "c_nope", NULL, NULL, 0, 0);
    CHECK(r.status == WF_INVALID && r.aux == 0u);
    r = call_agent(WF_CTL_CONNECTION, NULL, NULL, NULL, 0, 0);
    CHECK(r.status == WF_INVALID && r.aux == 0u);

    /* ports: by id and by index */
    r = call_agent(WF_CTL_PORT, "u", "out", NULL, 0, 0);
    CHECK(r.status == WF_OK && strcmp(r.prop, "out") == 0 && r.value_len == 5u && memcmp(r.value, "Push", 5u) == 0);
    CHECK(WF_CTL_PORT_COUNT(r.aux) == 1u && (r.aux & WF_CTL_PORT_SENDS_HERE) != 0u);
    CHECK((r.aux & WF_CTL_PORT_LOCAL_PATH) != 0u);
    CHECK((r.aux & (WF_CTL_PORT_PROVIDES | WF_CTL_PORT_RUNTIME)) == 0u);
    g_pports[0].kind = WF_CONN_REMOTE;   /* a sending end on a transport: no local path to point elsewhere */
    r = call_agent(WF_CTL_PORT, "u", "out", NULL, 0, 0);
    CHECK(r.status == WF_OK && (r.aux & ~0xFFFFu) == WF_CTL_PORT_SENDS_HERE);
    g_pports[0].kind = WF_CONN_LOCAL_QUEUE;
    r = call_agent(WF_CTL_PORT, "b", NULL, NULL, 0, 1u);
    CHECK(r.status == WF_OK && strcmp(r.prop, "ctl") == 0 && memcmp(r.value, "Control", 8u) == 0);
    CHECK(WF_CTL_PORT_COUNT(r.aux) == 3u && (r.aux & ~0xFFFFu) == WF_CTL_PORT_PROVIDES);
    r = call_agent(WF_CTL_PORT, "b", NULL, NULL, 0, 2u);   /* a uses port that sends from elsewhere */
    CHECK(r.status == WF_OK && strcmp(r.prop, "back") == 0 && (r.aux & ~0xFFFFu) == 0u);
    r = call_agent(WF_CTL_PORT, "b", NULL, NULL, 0, 3u);   /* past the last one */
    CHECK(r.status == WF_UNAVAILABLE && WF_CTL_PORT_COUNT(r.aux) == 3u && r.value_len == 0u);
    r = call_agent(WF_CTL_PORT, "b", "nope", NULL, 0, 0);
    CHECK(r.status == WF_INVALID && WF_CTL_PORT_COUNT(r.aux) == 3u);
    r = call_agent(WF_CTL_PORT, "z", "out", NULL, 0, 0);   /* a component of another process */
    CHECK(r.status == WF_INVALID && r.aux == 0u);

    /* connections made at run time: refused while the model connection holds the uses port */
    r = connect_ports_call("u", "out", "b", "in", "rt1");
    CHECK_EQ(r.status, WF_STATE);
    r = call_agent(WF_CTL_DISCONNECT_PORT, "u", "rt1", NULL, 0, 1000u);   /* nothing was recorded */
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_DISCONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK_EQ(r.status, WF_OK);
    /* malformed values and unknown ends */
    char v[WF_CTL_VALUE_MAX];
    r = call_agent(WF_CTL_CONNECT_PORTS, "u", "out", "b\0in", 5u, 0);   /* two strings */
    CHECK_EQ(r.status, WF_INVALID);
    size_t n = ports_value(v, "b", "in", "rt1");
    v[n] = 'x';   /* a byte after the third string */
    r = call_agent(WF_CTL_CONNECT_PORTS, "u", "out", v, n + 1u, 0);
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_CONNECT_PORTS, "u", "out", v, n - 1u, 0);     /* the id not terminated */
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_CONNECT_PORTS, "u", "out", NULL, 0, 0);
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "b", "in", "");
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "", "in", "rt1");
    CHECK_EQ(r.status, WF_INVALID);
    char long_id[WF_CTL_NAME_MAX + 2u];
    memset(long_id, 'i', sizeof long_id);
    long_id[WF_CTL_NAME_MAX + 1u] = '\0';
    r = connect_ports_call("u", "out", "b", "in", long_id);
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "nope", "b", "in", "rt1");
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "b", "nope", "rt1");
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "r", "in", "rt1");   /* a port of another process */
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("z", "out", "b", "in", "rt1");
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "b", "ctl", "rt1");  /* another interface */
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("b", "back", "a", "in", "rt1");  /* no sending connection here */
    CHECK_EQ(r.status, WF_INVALID);
    r = connect_ports_call("u", "out", "b", "in", "c_model");   /* the id of a model connection */
    CHECK_EQ(r.status, WF_STATE);
    for (unsigned i = 0; i < WF_CTL_RUNTIME_CONNECTIONS; i++) {
        CHECK(g_agent.runtime[i].id[0] == '\0');   /* nothing was recorded */
    }

    /* made: the uses port's connection now carries the messages to b.in */
    r = connect_ports_call("u", "out", "b", "in", "rt1");
    CHECK(r.status == WF_OK && r.state == WF_STATE_INITIALIZED);
    CHECK(wf_conn_external(&g_pconn) && wf_conn_enabled(&g_pconn) && wf_conn_targets(&g_pconn, &g_pports[2]));
    pmsg m = { { 1u, 2u, 3u, 4u } };
    CHECK_ST(wf_conn_send(&g_pconn, &m), WF_OK);
    WAIT_FOR(atomic_load(&g_pseen[1]) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_pseen[0]), 0u);
    r = call_agent(WF_CTL_PORT, "u", "out", NULL, 0, 0);
    CHECK(r.status == WF_OK && (r.aux & ~0xFFFFu) == (WF_CTL_PORT_RUNTIME | WF_CTL_PORT_SENDS_HERE | WF_CTL_PORT_LOCAL_PATH));
    r = connect_ports_call("u", "out", "b", "in", "rt1");   /* the same again: nothing changes */
    CHECK_EQ(r.status, WF_OK);
    r = connect_ports_call("u", "out", "a", "in", "rt1");   /* the same id on another pair */
    CHECK_EQ(r.status, WF_STATE);
    r = connect_ports_call("u", "out", "a", "in", "rt2");   /* the uses port carries one already */
    CHECK_EQ(r.status, WF_STATE);
    r = call_agent(WF_CTL_CONNECT, "c_model", NULL, NULL, 0, 0);   /* nor can the model take it back */
    CHECK_EQ(r.status, WF_STATE);
    /* every slot taken: refused before anything is switched */
    for (unsigned i = 1; i < WF_CTL_RUNTIME_CONNECTIONS; i++) {
        (void)snprintf(g_agent.runtime[i].id, sizeof g_agent.runtime[i].id, "held%u", i);
        g_agent.runtime[i].from_instance = "b";
        g_agent.runtime[i].from_port = "back";
        g_agent.runtime[i].to_instance = "a";
        g_agent.runtime[i].to_port = "in";
    }
    r = connect_ports_call("u", "out", "a", "in", "rt9");
    CHECK_EQ(r.status, WF_EXHAUSTED);
    for (unsigned i = 1; i < WF_CTL_RUNTIME_CONNECTIONS; i++) {
        memset(&g_agent.runtime[i], 0, sizeof g_agent.runtime[i]);
    }

    /* ended: only by the component that made it, then the model connection can come back */
    r = call_agent(WF_CTL_DISCONNECT_PORT, "a", "rt1", NULL, 0, 1000u);
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_DISCONNECT_PORT, "u", "nope", NULL, 0, 1000u);
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_DISCONNECT_PORT, "u", "rt1", NULL, 0, 1000u);
    CHECK_EQ(r.status, WF_OK);
    CHECK(!wf_conn_external(&g_pconn) && !wf_conn_enabled(&g_pconn) && wf_conn_targets(&g_pconn, NULL));
    CHECK(g_agent.runtime[0].id[0] == '\0');
    r = call_agent(WF_CTL_DISCONNECT_PORT, "u", "rt1", NULL, 0, 1000u);   /* gone */
    CHECK_EQ(r.status, WF_INVALID);
    r = call_agent(WF_CTL_CONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK(r.status == WF_OK && wf_conn_enabled(&g_pconn));
    CHECK_ST(wf_conn_send(&g_pconn, &m), WF_OK);
    WAIT_FOR(atomic_load(&g_pseen[0]) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_pseen[1]), 1u);
    /* the id can be used again once it was ended */
    r = call_agent(WF_CTL_DISCONNECT, "c_model", NULL, NULL, 0, 0);
    CHECK_EQ(r.status, WF_OK);
    r = connect_ports_call("u", "out", "b", "in", "rt1");
    CHECK_EQ(r.status, WF_OK);
    r = call_agent(WF_CTL_DISCONNECT_PORT, "u", "rt1", NULL, 0, 1000u);
    CHECK_EQ(r.status, WF_OK);

    CHECK_ST(wf_app_release(&g_papp), WF_OK);
    CHECK_ST(wf_context_stop(&g_pctx[0], 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_pctx[1], 1000000u), WF_OK);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_round_trip);
    RUN(test_malformed);
    RUN(test_dispatch);
    RUN(test_link);
    RUN(test_liveness);
    RUN(test_version);
    RUN(test_times);
    RUN(test_connections);
    wf_runtime_shutdown();
    return wf_test_finish("test_ctl");
}
