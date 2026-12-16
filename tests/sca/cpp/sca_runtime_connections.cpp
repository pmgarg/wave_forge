// Review 05, S-08 (FIX-SCA): CF::PortAccessor connections made at run time through
// wf_sca::Resource, over a hand-written wf_app with real contexts and connections of the runtime.
// Checked here (SCA 4.1 SCA7, SCA519, SCA8, SCA10, SCA11, SCA12, SCA13, SCA14; InvalidPort
// errorCode values of section 3.1.3.2.1.2.3.6):
//   - a new connectionId with the reference of a provides port of the same interface (from
//     getProvidesPorts of another adapter) connects the uses port to it; both ends report it,
//     getProvidesPorts knows the id on the provides end, and messages go to the new port only;
//   - the same request again does nothing; the id with another target is errorCode 2;
//   - one connection per uses port: a second one (model or run-time) is errorCode 4;
//   - errorCode 3 (no such uses port), 2 (empty id, no sending end here), 1 (no reference, a
//     reference of another interface or outside the process, a direct connection elsewhere);
//   - an invalid entry changes nothing; a failure while connecting undoes what the call made
//     (SCA519); the drain rule (messages still queued for the previous port) is errorCode 5;
//   - the static table has WF_SCA_RUNTIME_CONNECTIONS slots; when they are taken, errorCode 4;
//   - disconnectPorts from either end, by id or with a zero-length sequence (SCA10, SCA11);
//     an unknown id is errorCode 2 (SCA12); the model connection can be made again afterwards;
//   - releaseObject of the provides component ends the connection and frees its slot;
//   - two threads: one switches a uses port between run-time connections and its model
//     connection, one disconnects it from the provides end and asks for its state, while a
//     context sends all the time: every accepted message arrives once, at one of the two ports.
//     Built a second time with -fsanitize=thread, the program must report no data race.
// Built with WF_SCA_RUNTIME_CONNECTIONS=2 and a short WF_SCA_DRAIN_TIMEOUT_US by
// tests/sca/test_sca_runtime_connections.py.
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include <thread>

#include "wf_sca/Resource.hpp"

namespace {

std::atomic<int> g_failures{0};

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

struct Msg {
    std::uint32_t seq;
    std::uint32_t check;
};

struct Sink {
    std::atomic<std::uint32_t> seen{0};
    std::atomic<std::uint32_t> bad{0};
};

Sink g_a, g_b, g_c;
int g_src_self;

void on_msg(void *instance, void *msg, std::uint64_t) {
    Sink *s = static_cast<Sink *>(instance);
    const Msg *m = static_cast<const Msg *>(msg);
    if (m == nullptr || m->check != (m->seq ^ 0x5A5A5A5Au)) {
        ++s->bad;
    }
    ++s->seen;
}
void on_alt(void *instance, void *msg, std::uint64_t arg) { on_msg(instance, msg, arg); }

constexpr std::uint32_t k_depth = 8;
constexpr std::size_t k_block = WF_POOL_STORAGE_BYTES(sizeof(Msg), k_depth);
alignas(16) unsigned char g_pool[4][k_block];
wf_conn g_conn[4];   // src.out1..out3 (queues into sinkA.in), src.outd (direct to sinkA.din)

wf_context g_ctx_a, g_ctx_b, g_ctx_s;
wf_event g_queue_a[64], g_queue_b[64], g_queue_s[8];

wf_component g_comp[4];
wf_component *g_table[4];
wf_connection g_rows[4];
wf_port_entry g_ports[11];
wf_app g_app;

wf_status send(int conn, std::uint32_t seq) {
    const Msg m = {seq, seq ^ 0x5A5A5A5Au};
    return wf_conn_send(&g_conn[conn], &m);
}

void build() {
    static const char *const ids[4] = {"src", "sinkA", "sinkB", "sinkC"};
    void *selves[4] = {&g_src_self, &g_a, &g_b, &g_c};
    for (int i = 0; i < 4; ++i) {
        g_comp[i] = wf_component{};
        g_comp[i].identifier = ids[i];
        g_comp[i].component_type = ids[i];
        g_comp[i].kind = WF_KIND_APPLICATION;
        g_comp[i].self = selves[i];
        g_table[i] = &g_comp[i];
    }
    wf_context_config ca = {};
    ca.name = "ctx_a";
    ca.priority = 50;
    ca.stack_bytes = 65536;
    ca.queue_storage = g_queue_a;
    ca.queue_capacity = 64;
    wf_context_config cb = ca;
    cb.name = "ctx_b";
    cb.queue_storage = g_queue_b;
    wf_context_config cs = ca;
    cs.name = "ctx_s";
    cs.priority = 40;
    cs.queue_storage = g_queue_s;
    cs.queue_capacity = 8;
    CHECK(wf_context_init(&g_ctx_a, &ca) == WF_OK);
    CHECK(wf_context_init(&g_ctx_b, &cb) == WF_OK);
    CHECK(wf_context_init(&g_ctx_s, &cs) == WF_OK);
    static const char *const names[4] = {"c1", "c2", "c3", "cd"};
    for (int i = 0; i < 4; ++i) {
        wf_conn_config cfg = {};
        cfg.name = names[i];
        cfg.kind = i == 3 ? WF_CONN_DIRECT : WF_CONN_LOCAL_QUEUE;
        cfg.overflow = WF_OVF_RETURN_FULL;
        cfg.msg_bytes = sizeof(Msg);
        cfg.queue_depth = k_depth;
        cfg.pool_storage = g_pool[i];
        cfg.pool_storage_bytes = k_block;
        cfg.dst_ctx = i == 3 ? nullptr : &g_ctx_a;
        cfg.dst_handler = on_msg;
        cfg.dst_instance = &g_a;
        CHECK(wf_conn_init(&g_conn[i], &cfg) == WF_OK);
    }
    static const char *const uses[4] = {"out1", "out2", "out3", "outd"};
    static const char *const to[4] = {"in", "in", "in", "din"};
    for (int i = 0; i < 4; ++i) {
        g_rows[i] = wf_connection{};
        g_rows[i].id = names[i];
        g_rows[i].from_instance = "src";
        g_rows[i].from_port = uses[i];
        g_rows[i].to_instance = "sinkA";
        g_rows[i].to_port = to[i];
        g_rows[i].conn = &g_conn[i];
        wf_port_entry &e = g_ports[i];
        e = wf_port_entry{};
        e.instance = "src";
        e.port = uses[i];
        e.interface_id = "Push";
        e.msg_bytes = sizeof(Msg);
        e.conn = &g_conn[i];
        e.kind = i == 3 ? WF_CONN_DIRECT : WF_CONN_LOCAL_QUEUE;
    }
    auto provides = [](wf_port_entry &e, const char *instance, const char *port, const char *iface, wf_context *ctx,
                       wf_handler_fn fn, void *self) {
        e = wf_port_entry{};
        e.instance = instance;
        e.port = port;
        e.provides = true;
        e.interface_id = iface;
        e.msg_bytes = sizeof(Msg);
        e.ctx = ctx;
        e.handler = fn;
        e.dst_instance = self;
    };
    provides(g_ports[4], "sinkA", "in", "Push", &g_ctx_a, on_msg, &g_a);
    provides(g_ports[5], "sinkA", "din", "Push", nullptr, on_msg, &g_a);
    provides(g_ports[6], "sinkA", "ctl", "Control", &g_ctx_a, on_msg, &g_a);
    provides(g_ports[7], "sinkB", "in", "Push", &g_ctx_b, on_msg, &g_b);
    provides(g_ports[8], "sinkB", "alt", "Push", &g_ctx_b, on_alt, &g_b);
    provides(g_ports[9], "sinkC", "in", "Push", &g_ctx_b, on_msg, &g_c);
    // A uses port whose sending end is in another process (kind REMOTE): only model connections.
    g_ports[10] = wf_port_entry{};
    g_ports[10].instance = "src";
    g_ports[10].port = "far";
    g_ports[10].interface_id = "Push";
    g_ports[10].msg_bytes = sizeof(Msg);
    g_ports[10].conn = &g_conn[2];
    g_ports[10].kind = WF_CONN_REMOTE;
    g_app = wf_app{};
    g_app.name = "rtconn";
    g_app.components = g_table;
    g_app.count = 4;
    g_app.connections = g_rows;
    g_app.connection_count = 4;
    g_app.ports = g_ports;
    g_app.port_count = 11;
}

using CF::PortAccessor;

PortAccessor::ConnectionType entry(const char *port, const char *id, const PortAccessor::PortReference &ref) {
    PortAccessor::ConnectionType e = {};
    e.portConnectionId.portName = port;
    e.portConnectionId.connectionId = id;
    e.portReference = ref;
    return e;
}

CF::Status connect1(wf_sca::Resource &r, const char *port, const char *id, const PortAccessor::PortReference &ref) {
    PortAccessor::ConnectionType e = entry(port, id, ref);
    const PortAccessor::Connections list = {&e, 1, 1};
    return r.connectUsesPorts(list);
}

CF::Status disconnect1(wf_sca::Resource &r, const char *port, const char *id) {
    const PortAccessor::ConnectionIdType e = {id, port};
    const PortAccessor::Disconnections list = {&e, 1};
    return r.disconnectPorts(list);
}

PortAccessor::PortReference provides(wf_sca::Resource &r, const char *port) {
    PortAccessor::ConnectionType e = {};
    e.portConnectionId.portName = port;
    PortAccessor::Connections list = {&e, 1, 1};
    CHECK(r.getProvidesPorts(list) == CF::Status::OK);
    return e.portReference;
}

bool refused(CF::Status s, const wf_sca::Resource &r, std::uint16_t code) {
    const bool ok = s == CF::Status::INVALID_PORT && r.lastInvalidConnection().errorCode == code &&
                    r.lastInvalidReason()[0] != '\0';
    if (!ok) {
        std::printf("  got %s, errorCode %u (%s), expected errorCode %u\n", CF::to_string(s),
                    static_cast<unsigned>(r.lastInvalidConnection().errorCode), r.lastInvalidReason(),
                    static_cast<unsigned>(code));
    }
    return ok;
}

template <class F>
bool wait_for(F f, int ms = 3000) {
    for (int i = 0; i < ms * 2 && !f(); ++i) {
        wf_osal_sleep_us(500);
    }
    return f();
}

// ---- the single-threaded walk ----------------------------------------------------------
void walk(wf_sca::Resource &src, wf_sca::Resource &a, wf_sca::Resource &b, wf_sca::Resource &c) {
    CHECK(wf_sca::Resource::runtimeConnectionSlots() == 2);
    CHECK(PortAccessor::ERROR_INVALID_REFERENCE == 1 && PortAccessor::ERROR_INVALID_CONNECTION == 2 &&
          PortAccessor::ERROR_UNKNOWN_PORT == 3 && PortAccessor::ERROR_MAX_CONNECTIONS == 4);
    for (wf_sca::Resource *r : {&src, &a, &b, &c}) {
        CHECK(r->initialize() == CF::Status::OK);
    }
    CHECK(wf_context_start(&g_ctx_b) == WF_OK);   // ctx a starts later: its messages wait
    const PortAccessor::PortReference b_in = provides(b, "in");
    const PortAccessor::PortReference b_alt = provides(b, "alt");
    const PortAccessor::PortReference a_ctl = provides(a, "ctl");
    const PortAccessor::PortReference c_in = provides(c, "in");
    CHECK(b_in.handle == &g_comp[2] && std::strcmp(b_in.portName, "in") == 0);

    // One connection per uses port: c1 is connected (initialize made it).
    CHECK(src.connected("c1"));
    CHECK(refused(connect1(src, "out1", "rt1", b_in), src, PortAccessor::ERROR_MAX_CONNECTIONS));
    CHECK(disconnect1(src, "out1", "c1") == CF::Status::OK);
    CHECK(!src.connected("c1"));

    // Errors, checked before anything changes.
    const PortAccessor::PortReference none = {nullptr, nullptr, nullptr};
    CHECK(refused(connect1(src, "nope", "rt1", b_in), src, PortAccessor::ERROR_UNKNOWN_PORT));
    CHECK(refused(connect1(b, "in", "rt1", b_in), b, PortAccessor::ERROR_UNKNOWN_PORT));   // not a uses port
    CHECK(refused(connect1(src, "out1", "", b_in), src, PortAccessor::ERROR_INVALID_CONNECTION));
    CHECK(refused(connect1(src, "out1", "rt1", none), src, PortAccessor::ERROR_INVALID_REFERENCE));
    CHECK(refused(connect1(src, "out1", "rt1", a_ctl), src, PortAccessor::ERROR_INVALID_REFERENCE));   // Control
    PortAccessor::PortReference stranger = b_in;
    stranger.handle = &g_src_self;   // not a component of this wf_app
    CHECK(refused(connect1(src, "out1", "rt1", stranger), src, PortAccessor::ERROR_INVALID_REFERENCE));
    PortAccessor::PortReference wrong_port = b_in;
    wrong_port.portName = "nope";
    CHECK(refused(connect1(src, "out1", "rt1", wrong_port), src, PortAccessor::ERROR_INVALID_REFERENCE));
    CHECK(disconnect1(src, "outd", "cd") == CF::Status::OK);
    CHECK(refused(connect1(src, "outd", "rtd", b_in), src, PortAccessor::ERROR_INVALID_REFERENCE));   // direct
    CHECK(refused(connect1(src, "far", "rtf", b_in), src, PortAccessor::ERROR_INVALID_CONNECTION));   // remote
    char long_id[WF_SCA_IDENTIFIER_MAX + 1];
    std::memset(long_id, 'x', sizeof long_id - 1);
    long_id[sizeof long_id - 1] = '\0';
    CHECK(refused(connect1(src, "out1", long_id, b_in), src, PortAccessor::ERROR_INVALID_CONNECTION));
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 0);
    CHECK(!wf_conn_enabled(&g_conn[0]) && !wf_conn_retargeted(&g_conn[0]));

    // A direct connection may be made at run time to the peer of its model connection.
    const PortAccessor::PortReference a_din = provides(a, "din");
    CHECK(connect1(src, "outd", "rtd", a_din) == CF::Status::OK);
    CHECK(src.connected("rtd") && a.connected("rtd"));
    CHECK(send(3, 1) == WF_OK && g_a.seen == 1);   // a direct call, in this thread
    CHECK(disconnect1(a, "din", "rtd") == CF::Status::OK);   // from the provides end
    CHECK(!src.connected("rtd") && wf_sca::Resource::runtimeConnectionsInUse() == 0);
    CHECK(connect1(src, "outd", "cd", none) == CF::Status::OK);   // the model connection again

    // SCA519: entry 2 is invalid, so entry 1 is not made either.
    CHECK(disconnect1(src, "out2", "c2") == CF::Status::OK);
    {
        PortAccessor::ConnectionType two[2] = {entry("out2", "rt2", b_alt), entry("out1", "rt1", a_ctl)};
        const PortAccessor::Connections list = {two, 2, 2};
        CHECK(refused(src.connectUsesPorts(list), src, PortAccessor::ERROR_INVALID_REFERENCE));
        CHECK(std::strcmp(src.lastInvalidConnection().portConnectionId.connectionId, "rt1") == 0);
        CHECK(!src.connected("rt2") && wf_sca::Resource::runtimeConnectionsInUse() == 0);
    }
    // SCA519 while connecting: out3 still has a message queued for sinkA (ctx a is not running),
    // so its switch times out (errorCode 5) and rt2, made just before, is undone.
    CHECK(send(2, 7) == WF_OK);
    CHECK(disconnect1(src, "out3", "c3") == CF::Status::OK);
    {
        PortAccessor::ConnectionType two[2] = {entry("out2", "rt2", b_alt), entry("out3", "rt3", b_in)};
        const PortAccessor::Connections list = {two, 2, 2};
        CHECK(refused(src.connectUsesPorts(list), src, PortAccessor::ERROR_REFUSED));
        CHECK(src.lastRuntimeStatus() == WF_TIMEOUT);
        CHECK(!src.connected("rt2") && !src.connected("rt3"));
        CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 0);
        CHECK(!wf_conn_enabled(&g_conn[1]) && !wf_conn_retargeted(&g_conn[1]) && !wf_conn_external(&g_conn[1]));
        CHECK(!wf_conn_retargeted(&g_conn[2]));
    }
    CHECK(wf_context_start(&g_ctx_a) == WF_OK);
    CHECK(wait_for([] { return g_a.seen == 2; }));

    // Connect out1 to sinkB.in at run time.
    CHECK(connect1(src, "out1", "rt1", b_in) == CF::Status::OK);
    CHECK(src.connected("rt1") && b.connected("rt1") && !a.connected("rt1"));
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 1);
    {
        PortAccessor::ConnectionType e = {};
        e.portConnectionId = {"rt1", "in"};
        PortAccessor::Connections list = {&e, 1, 1};
        CHECK(b.getProvidesPorts(list) == CF::Status::OK);   // SCA13: the id is known at the provides end
        e.portConnectionId = {"rt1", "alt"};
        CHECK(refused(b.getProvidesPorts(list), b, PortAccessor::ERROR_INVALID_CONNECTION));   // SCA14
        e = {};
        e.portConnectionId = {"", "alt"};   // "" names no connection (a CORBA string is never null)
        CHECK(b.getProvidesPorts(list) == CF::Status::OK && e.portReference.handle == &g_comp[2]);
    }
    for (std::uint32_t i = 0; i < 5; ++i) {
        CHECK(send(0, 100 + i) == WF_OK);
    }
    CHECK(wait_for([] { return g_b.seen == 5; }));
    CHECK(g_a.seen == 2);
    CHECK(connect1(src, "out1", "rt1", b_in) == CF::Status::OK);   // the same again: nothing to do
    CHECK(connect1(src, "out1", "rt1", none) == CF::Status::OK);
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 1);
    CHECK(refused(connect1(src, "out1", "rt1", b_alt), src, PortAccessor::ERROR_INVALID_CONNECTION));
    CHECK(refused(connect1(src, "out2", "rt1", b_alt), src, PortAccessor::ERROR_INVALID_CONNECTION));
    CHECK(refused(connect1(src, "out1", "c1", none), src, PortAccessor::ERROR_MAX_CONNECTIONS));
    CHECK(refused(connect1(src, "out1", "rt9", b_alt), src, PortAccessor::ERROR_MAX_CONNECTIONS));

    // The table has two slots.
    CHECK(connect1(src, "out2", "rt2", b_alt) == CF::Status::OK);
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 2);
    CHECK(refused(connect1(src, "out3", "rt3", c_in), src, PortAccessor::ERROR_MAX_CONNECTIONS));
    CHECK(std::strstr(src.lastInvalidReason(), "WF_SCA_RUNTIME_CONNECTIONS") != nullptr);
    CHECK(send(1, 200) == WF_OK);
    CHECK(wait_for([] { return g_b.seen == 6; }));

    // Disconnect: by id from the provides end, unknown ids, zero length from the provides end.
    CHECK(refused(disconnect1(b, "in", "nope"), b, PortAccessor::ERROR_INVALID_CONNECTION));   // SCA12
    CHECK(refused(disconnect1(b, "in", "rt2"), b, PortAccessor::ERROR_INVALID_CONNECTION));    // rt2 ends at alt
    CHECK(refused(disconnect1(a, "in", "rt1"), a, PortAccessor::ERROR_INVALID_CONNECTION));    // not an end of a
    CHECK(disconnect1(b, "in", "rt1") == CF::Status::OK);
    CHECK(!src.connected("rt1") && !b.connected("rt1"));
    CHECK(send(0, 300) == WF_ERR_NOT_CONNECTED);
    CHECK(!wf_conn_retargeted(&g_conn[0]) && !wf_conn_external(&g_conn[0]));
    const PortAccessor::Disconnections all = {nullptr, 0};
    CHECK(b.disconnectPorts(all) == CF::Status::OK);   // SCA11: rt2 too (b is its provides end)
    CHECK(!src.connected("rt2") && wf_sca::Resource::runtimeConnectionsInUse() == 0);

    // The model connections are made again; their messages go to sinkA.
    CHECK(connect1(src, "out1", "c1", none) == CF::Status::OK);
    CHECK(connect1(src, "out2", "c2", none) == CF::Status::OK);
    CHECK(connect1(src, "out3", "c3", none) == CF::Status::OK);
    CHECK(send(0, 400) == WF_OK && send(1, 401) == WF_OK && send(2, 402) == WF_OK);
    CHECK(wait_for([] { return g_a.seen == 5; }));
    CHECK(g_b.seen == 6);

    // releaseObject of the provides component ends the connection into it and frees its slot.
    CHECK(disconnect1(src, "out3", "c3") == CF::Status::OK);
    CHECK(connect1(src, "out3", "rt3", c_in) == CF::Status::OK);
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 1);
    CHECK(c.releaseObject() == CF::Status::OK);
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 0);
    CHECK(!src.connected("rt3") && !wf_conn_external(&g_conn[2]) && !wf_conn_enabled(&g_conn[2]));
    CHECK(refused(connect1(src, "out3", "rt3", c_in), src, PortAccessor::ERROR_REFUSED));   // c is released
    CHECK(connect1(src, "out3", "c3", none) == CF::Status::OK);
    CHECK(g_a.bad == 0 && g_b.bad == 0 && g_c.bad == 0 && g_c.seen == 0);
    std::printf("walk\n");
}

// ---- two control threads and a sender --------------------------------------------------
std::atomic<bool> g_stop{false};
std::atomic<std::uint64_t> g_ok{0}, g_refused{0}, g_other{0};

void sender(void *, void *, std::uint64_t arg) {
    for (std::uint32_t i = 0; i < 8; ++i) {
        const wf_status st = send(0, static_cast<std::uint32_t>(arg) + i);
        if (st == WF_OK) {
            ++g_ok;
        } else if (st == WF_ERR_NOT_CONNECTED) {
            ++g_refused;
        } else if (st != WF_FULL) {
            ++g_other;
        }
    }
    if (g_stop) {
        return;
    }
    wf_osal_sleep_us(100);
    wf_event again = {};
    again.fn = sender;
    again.arg = arg + 8;
    (void)wf_context_post(&g_ctx_s, &again);
}

void threads(wf_sca::Resource &src, wf_sca::Resource &b) {
    const PortAccessor::PortReference b_in = provides(b, "in");
    const PortAccessor::PortReference none = {nullptr, nullptr, nullptr};
    const std::uint32_t a0 = g_a.seen, b0 = g_b.seen;
    CHECK(wf_context_start(&g_ctx_s) == WF_OK);
    wf_event go = {};
    go.fn = sender;
    CHECK(wf_context_post(&g_ctx_s, &go) == WF_OK);
    std::atomic<int> made{0}, cut{0};
    std::atomic<bool> switching{true};
    std::thread switcher([&] {
        for (int round = 0; round < 300; ++round) {
            if (disconnect1(src, "out1", "c1") != CF::Status::OK) {
                ++g_failures;
            }
            if (connect1(src, "out1", "rt1", b_in) == CF::Status::OK) {
                ++made;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(300));   // traffic to sinkB, or a cut
            // rt1 may be gone already (cut by the other thread): both answers are right.
            const CF::Status off = disconnect1(src, "out1", "rt1");
            if (off != CF::Status::OK && !(off == CF::Status::INVALID_PORT &&
                                           src.lastInvalidConnection().errorCode == PortAccessor::ERROR_INVALID_CONNECTION)) {
                ++g_failures;
            }
            if (connect1(src, "out1", "c1", none) != CF::Status::OK) {
                ++g_failures;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(300));   // traffic to sinkA
        }
        switching = false;
    });
    std::thread cutter([&] {
        while (switching) {
            (void)b.connected("rt1");
            if (disconnect1(b, "in", "rt1") == CF::Status::OK) {
                ++cut;
            }
            PortAccessor::ConnectionType e = {};
            e.portConnectionId.portName = "in";
            PortAccessor::Connections list = {&e, 1, 1};
            if (b.getProvidesPorts(list) != CF::Status::OK) {
                ++g_failures;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
    });
    switcher.join();
    cutter.join();
    g_stop = true;
    CHECK(wf_context_stop(&g_ctx_s, 2000000u) == WF_OK);
    CHECK(made > 0);
    CHECK(wait_for([&] { return (g_a.seen - a0) + (g_b.seen - b0) == g_ok; }));
    CHECK((g_a.seen - a0) + (g_b.seen - b0) == g_ok);   // every accepted message arrived, once
    CHECK(g_other == 0 && g_a.bad == 0 && g_b.bad == 0);
    CHECK(wf_sca::Resource::runtimeConnectionsInUse() == 0);
    CHECK(src.connected("c1"));
    std::printf("threads %d %d %llu\n", made.load(), cut.load(), static_cast<unsigned long long>(g_ok.load()));
}

}  // namespace

int main() {
    if (wf_runtime_init() != WF_OK) {
        std::printf("RESULT wf_runtime_init failed\n");
        return 1;
    }
    build();
    {
        wf_sca::GenericResource src(g_app, "src");
        wf_sca::GenericResource a(g_app, "sinkA");
        wf_sca::GenericResource b(g_app, "sinkB");
        wf_sca::GenericResource c(g_app, "sinkC");
        walk(src, a, b, c);
        threads(src, b);
        CHECK(wf_context_stop(&g_ctx_a, 2000000u) == WF_OK);
        CHECK(wf_context_stop(&g_ctx_b, 2000000u) == WF_OK);
    }
    wf_runtime_shutdown();
    std::printf("RESULT %s\n", g_failures == 0 ? "ok" : "failed");
    return g_failures == 0 ? 0 : 1;
}
