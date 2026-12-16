// Independent reviewer's driver: exercises every CF operation on the three reference
// components in a running assembly, including invalid sequences. Not part of WaveForge.
#include <cstdio>
#include <cstdarg>
#include <cstring>
#include <atomic>
#include <thread>
#include "AppSource_sca.hpp"
#include "MacScheduler_sca.hpp"
#include "PhyLoopback_sca.hpp"
extern "C" {
#include "assembly.h"
}

static int g_fail = 0, g_n = 0;
static void expect(const char *what, CF::Status got, CF::Status want) {
    ++g_n;
    const bool ok = (got == want);
    if (!ok) ++g_fail;
    std::printf("%s %-78s got=%-22s want=%s\n", ok ? "ok  " : "DIFF", what, CF::to_string(got), CF::to_string(want));
}
static void note(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void note(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); std::printf("note "); std::vprintf(fmt, ap); std::printf("\n"); va_end(ap);
}
static void expectb(const char *what, bool got, bool want) {
    ++g_n; if (got != want) ++g_fail;
    std::printf("%s %-78s got=%d want=%d\n", got == want ? "ok  " : "DIFF", what, got, want);
}

template <class R> static void invalid_before_init(const char *n, R &r) {
    char b[160];
    note("[%s] identifier()='%s'", n, r.identifier());
    std::snprintf(b, sizeof b, "[%s] start before initialize", n);        expect(b, r.start(), CF::Status::START_ERROR);
    std::snprintf(b, sizeof b, "[%s] stop before initialize", n);         expect(b, r.stop(), CF::Status::STOP_ERROR);
    std::snprintf(b, sizeof b, "[%s] releaseObject before initialize", n);expect(b, r.releaseObject(), CF::Status::RELEASE_ERROR);
    std::snprintf(b, sizeof b, "[%s] started() before initialize", n);    expectb(b, r.started(), false);
    CF::DataType all[8]; CF::Properties p{all, 0, 8};
    CF::Status s = r.query(p); note("[%s] query(all) before initialize -> %s, length=%zu", n, CF::to_string(s), p.length);
    CF::Properties none{nullptr, 0, 0};
    s = r.runTest(0, none); note("[%s] runTest(0) before initialize -> %s", n, CF::to_string(s));
}

template <class R> static void props(const char *n, R &r, const char *rw, CF::PropertyType rwt, const char *ro) {
    char b[200];
    CF::DataType d[8]; std::memset(d, 0, sizeof d);
    d[0].id = ro; d[0].type = CF::PropertyType::ULONG; d[0].value.ulong_value = 7;
    CF::Properties p{d, 1, 8};
    std::snprintf(b, sizeof b, "[%s] configure read-only '%s' alone", n, ro); expect(b, r.configure(p), CF::Status::INVALID_CONFIGURATION);
    expectb("      entry flagged invalid", d[0].invalid, true);
    d[0].id = "no_such_property"; p.length = 1;
    std::snprintf(b, sizeof b, "[%s] configure unknown id", n); expect(b, r.configure(p), CF::Status::INVALID_CONFIGURATION);
    d[0].id = rw; d[0].type = CF::PropertyType::DOUBLE; d[0].value.double_value = 1.0;
    std::snprintf(b, sizeof b, "[%s] configure '%s' with wrong type", n, rw); expect(b, r.configure(p), CF::Status::INVALID_CONFIGURATION);
    d[0].id = rw; d[0].type = rwt; std::memset(&d[0].value, 0, sizeof d[0].value);
    if (rwt == CF::PropertyType::ULONG) d[0].value.ulong_value = 5; else d[0].value.ushort_value = 5;
    d[1].id = ro; d[1].type = CF::PropertyType::ULONG; d[1].value.ulong_value = 9;
    d[2].id = "bogus"; d[2].type = CF::PropertyType::ULONG;
    p.length = 3;
    std::snprintf(b, sizeof b, "[%s] configure {good, read-only, unknown}", n); expect(b, r.configure(p), CF::Status::PARTIAL_CONFIGURATION);
    std::printf("      invalid flags: %d %d %d (want 0 1 1)\n", d[0].invalid, d[1].invalid, d[2].invalid);
    d[0].id = nullptr; p.length = 1;
    std::snprintf(b, sizeof b, "[%s] configure null id", n); expect(b, r.configure(p), CF::Status::INVALID_CONFIGURATION);
    p.length = 0;
    std::snprintf(b, sizeof b, "[%s] configure empty list", n); expect(b, r.configure(p), CF::Status::OK);
    CF::Properties bad{d, 9, 8};
    std::snprintf(b, sizeof b, "[%s] configure length>capacity", n); expect(b, r.configure(bad), CF::Status::INVALID_CONFIGURATION);
    CF::Properties q{d, 0, 8};
    std::snprintf(b, sizeof b, "[%s] query all", n); expect(b, r.query(q), CF::Status::OK);
    for (std::size_t i = 0; i < q.length; ++i)
        std::printf("      %s type=%d value(u64 view)=%llu invalid=%d\n", d[i].id, (int)d[i].type, (unsigned long long)d[i].value.ulonglong_value, d[i].invalid);
    d[0].id = "nope"; d[1].id = rw; q.length = 2;
    std::snprintf(b, sizeof b, "[%s] query {unknown, known}", n); expect(b, r.query(q), CF::Status::UNKNOWN_PROPERTIES);
    std::printf("      invalid flags: %d %d (want 1 0)\n", d[0].invalid, d[1].invalid);
    CF::Properties small{d, 0, 1};
    std::snprintf(b, sizeof b, "[%s] query all, capacity 1", n); expect(b, r.query(small), CF::Status::INSUFFICIENT_CAPACITY);
    CF::Properties none{nullptr, 0, 0};
    std::snprintf(b, sizeof b, "[%s] runTest(0)", n); expect(b, r.runTest(0, none), CF::Status::OK);
    std::snprintf(b, sizeof b, "[%s] runTest(12345) unknown id", n); expect(b, r.runTest(12345, none), CF::Status::UNKNOWN_TEST);
    std::snprintf(b, sizeof b, "[%s] runTest(0xFFFFFFFF) unknown id", n); expect(b, r.runTest(0xFFFFFFFFu, none), CF::Status::UNKNOWN_TEST);
}

template <class R> static void ports(const char *n, R &r, const char *uses, const char *uses_conn, const char *prov) {
    char b[200];
    CF::PortAccessor::ConnectionType c[8]; std::memset(c, 0, sizeof c);
    CF::PortAccessor::Connections all{c, 0, 8};
    std::snprintf(b, sizeof b, "[%s] getProvidesPorts(all)", n); expect(b, r.getProvidesPorts(all), CF::Status::OK);
    for (std::size_t i = 0; i < all.length; ++i)
        std::printf("      provides %s repid=%s handle=%p\n", c[i].portConnectionId.portName, c[i].portReference.interfaceRepId, c[i].portReference.handle);
    c[0].portConnectionId = {"x", uses};
    CF::PortAccessor::Connections one{c, 1, 8};
    std::snprintf(b, sizeof b, "[%s] getProvidesPorts(uses port '%s')", n, uses); expect(b, r.getProvidesPorts(one), CF::Status::INVALID_PORT);
    std::memset(c, 0, sizeof c);
    c[0].portConnectionId = {uses_conn, uses};
    std::snprintf(b, sizeof b, "[%s] connectUsesPorts(%s on %s) while it is connected", n, uses_conn, uses);
    { const CF::Status cs = r.connectUsesPorts(one); note("%s -> %s, connected()=%d", b, CF::to_string(cs), r.connected(uses_conn)); }
    c[0].portConnectionId = {"brand_new_connection", uses};
    std::snprintf(b, sizeof b, "[%s] connectUsesPorts(new connection id on %s)", n, uses); expect(b, r.connectUsesPorts(one), CF::Status::INVALID_PORT);
    c[0].portConnectionId = {uses_conn, prov};
    std::snprintf(b, sizeof b, "[%s] connectUsesPorts on provides port", n); expect(b, r.connectUsesPorts(one), CF::Status::INVALID_PORT);
    c[0].portConnectionId = {uses_conn, "nope"};
    std::snprintf(b, sizeof b, "[%s] connectUsesPorts unknown port", n); expect(b, r.connectUsesPorts(one), CF::Status::INVALID_PORT);
    CF::PortAccessor::ConnectionIdType d[2] = {{uses_conn, uses}, {"zzz", uses}};
    CF::PortAccessor::Disconnections dd{d, 1};
    std::snprintf(b, sizeof b, "[%s] disconnectPorts(%s)", n, uses_conn); expect(b, r.disconnectPorts(dd), CF::Status::OK);
    std::snprintf(b, sizeof b, "[%s] connected(%s) after disconnect", n, uses_conn); expectb(b, r.connected(uses_conn), false);
    std::snprintf(b, sizeof b, "[%s] disconnectPorts(%s) again", n, uses_conn); note("%s -> %s", b, CF::to_string(r.disconnectPorts(dd)));
    c[0].portConnectionId = {uses_conn, uses};
    std::snprintf(b, sizeof b, "[%s] connectUsesPorts(%s) again", n, uses_conn); expect(b, r.connectUsesPorts(one), CF::Status::OK);
    std::snprintf(b, sizeof b, "[%s] connected(%s) after reconnect", n, uses_conn); expectb(b, r.connected(uses_conn), true);
    CF::PortAccessor::Disconnections d2{d + 1, 1};
    std::snprintf(b, sizeof b, "[%s] disconnectPorts(unknown connection)", n); expect(b, r.disconnectPorts(d2), CF::Status::INVALID_PORT);
    CF::PortAccessor::Disconnections d0{nullptr, 0};
    std::snprintf(b, sizeof b, "[%s] disconnectPorts(empty list = all)", n); expect(b, r.disconnectPorts(d0), CF::Status::OK);
    for (std::size_t i = 0; i < r.staticConnectionCount(); ++i) {
        const wf_sca::StaticConnection &sc = r.staticConnection(i);
        const bool was = r.connected(sc.connection_id);
        std::memset(c, 0, sizeof c); c[0].portConnectionId = {sc.connection_id, sc.port};
        CF::Status st = r.connectUsesPorts(one);
        std::printf("      table row %zu: %s.%s connection %s peer %s: connected after disconnect-all=%d, connectUsesPorts -> %s, connected now=%d\n", i, sc.instance, sc.port, sc.connection_id, sc.peer, was, CF::to_string(st), r.connected(sc.connection_id));
    }
}

extern "C" int wf_main(int argc, char **argv) {
    const bool race = (argc > 1 && std::strcmp(argv[1], "--race") == 0);
    if (wf_runtime_init() != WF_OK) return 2;
    if (wf_assembly_wire() != WF_OK) return 2;
    if (wf_assembly_link_up(1000) != WF_OK) return 2;
    wf_component *oa = wf_app_find(&wf_assembly_app, "app");
    wf_component *om = wf_app_find(&wf_assembly_app, "mac");
    wf_component *op = wf_app_find(&wf_assembly_app, "phy");
    if (!oa || !om || !op) return 2;
    AppSource_Resource app(wf_assembly_app, "app"); MacScheduler_Resource mac(wf_assembly_app, "mac"); PhyLoopback_Device phy(wf_assembly_app, "phy");

    std::printf("==== 1. invalid sequences before initialize\n");
    invalid_before_init("app", app); invalid_before_init("mac", mac); invalid_before_init("phy", phy);
    expect("[app] configure_total_pdus(123) before initialize", app.configure_total_pdus(123), CF::Status::OK);
    std::printf("==== 2. initialize\n");
    expect("[phy] initialize", phy.initialize(), CF::Status::OK);
    expect("[app] initialize", app.initialize(), CF::Status::OK);
    expect("[mac] initialize", mac.initialize(), CF::Status::OK);
    expect("[app] initialize twice", app.initialize(), CF::Status::INITIALIZE_ERROR);
    std::uint32_t v = 0; app.query_total_pdus(v); note("[app] total_pdus after configure-before-initialize then initialize = %u", v);
    std::printf("==== 3. properties and tests\n");
    props("app", app, "payload_len", CF::PropertyType::USHORT, "pdus_ok");
    props("mac", mac, "slot_budget", CF::PropertyType::ULONG, "slots");
    props("phy", phy, "gain", CF::PropertyType::ULONG, "loop_count");
    expect("[app] configure_payload_len(60000) rejected by user hook", app.configure_payload_len(60000), CF::Status::INVALID_CONFIGURATION);
    std::uint16_t pl = 0; app.query_payload_len(pl); note("[app] payload_len after rejected configure = %u (rollback expected: 5)", pl);
    std::printf("==== 4. ports\n");
    ports("app", app, "tx", "c_app_mac", "rx");
    ports("mac", mac, "to_phy", "c_mac_phy", "from_app");
    ports("phy", phy, "rx", "c_phy_mac", "tx");
    {   // every component's "disconnect all" also dropped the connections it provides: reconnect all from the uses sides
        wf_sca::Resource *rs[3] = {&app, &mac, &phy};
        for (wf_sca::Resource *r : rs)
            for (std::size_t i = 0; i < r->staticConnectionCount(); ++i) {
                CF::PortAccessor::ConnectionType c1[1]; std::memset(c1, 0, sizeof c1);
                c1[0].portConnectionId = {r->staticConnection(i).connection_id, r->staticConnection(i).port};
                CF::PortAccessor::Connections one{c1, 1, 1};
                (void)r->connectUsesPorts(one);
            }
        for (std::uint32_t i = 0; i < wf_assembly_app.connection_count; ++i)
            std::printf("      runtime connection %s connected=%d\n", wf_assembly_app.connections[i].id, (int)wf_assembly_app.connections[i].connected);
    }
    std::printf("==== 5. run the assembly through the adapters\n");
    expect("[app] configure_payload_len(64)", app.configure_payload_len(64), CF::Status::OK);
    expect("[app] configure_total_pdus(2000)", app.configure_total_pdus(2000), CF::Status::OK);
    expect("[mac] configure_slot_budget(8)", mac.configure_slot_budget(8), CF::Status::OK);
    if (wf_assembly_start_contexts() != WF_OK) return 2;
    expect("[phy] start", phy.start(), CF::Status::OK);
    expect("[app] start", app.start(), CF::Status::OK);
    expect("[mac] start", mac.start(), CF::Status::OK);
    expect("[app] start twice (idempotent)", app.start(), CF::Status::OK);
    expectb("[app] started()", app.started(), true);
    if (wf_assembly_activate() != WF_OK) return 2;

    if (race) {
        std::atomic<bool> go{true};
        std::thread t([&] {
            unsigned n = 0;
            while (go.load()) {
                std::uint32_t x = 0; (void)app.query_pdus_ok(x); (void)mac.configure_slot_budget(4 + (n & 7));
                (void)app.started(); (void)phy.configure_gain(n); ++n;
            }
        });
        wf_sleep_us(100000);
        std::uint32_t before = 0, after = 0;
        CF::Status s = app.stop();
        (void)app.query_pdus_ok(before);
        note("[app] stop() while contexts run -> %s (runtime %s), started()=%d", CF::to_string(s), wf_status_str(app.lastRuntimeStatus()), app.started());
        s = mac.stop(); note("[mac] stop() while contexts run -> %s, started()=%d", CF::to_string(s), mac.started());
        wf_sleep_us(200000);
        (void)app.query_pdus_ok(after);
        std::uint32_t slots0 = 0, slots1 = 0; mac.query_slots(slots0); wf_sleep_us(100000); mac.query_slots(slots1);
        note("[app] pdus_ok at stop=%u, 200 ms after stop=%u  => traffic %s after CF stop", before, after, after != before ? "CONTINUES" : "halted");
        note("[mac] slots %u -> %u in 100 ms after mac.stop() => MAC timer %s", slots0, slots1, slots1 != slots0 ? "STILL RUNNING" : "halted");
        s = mac.start(); note("[mac] start() again -> %s", CF::to_string(s));
        s = app.start(); note("[app] start() again -> %s", CF::to_string(s));
        go.store(false); t.join();
    }
    (void)wf_app_wait(&wf_assembly_app, 8000);
    std::uint32_t ok = 0, loops = 0, slots = 0;
    app.query_pdus_ok(ok); phy.query_loop_count(loops); mac.query_slots(slots);
    note("after run: app.pdus_ok=%u phy.loop_count=%u mac.slots=%u", ok, loops, slots);
    if (!race) { expectb("all 2000 PDUs returned", ok == 2000u, true); expectb("phy.loop_count == 2000", loops == 2000u, true); }
    std::printf("==== 6. shutdown and invalid sequences after release\n");
    wf_assembly_deactivate();
    CF::Status s = mac.stop(); note("[mac] stop -> %s", CF::to_string(s));
    s = app.stop(); note("[app] stop -> %s (runtime %s)", CF::to_string(s), wf_status_str(app.lastRuntimeStatus()));
    if (!race) expect("[app] stop twice (idempotent)", app.stop(), CF::Status::OK);
    expect("[phy] releaseObject while started", phy.releaseObject(), CF::Status::OK);
    expectb("[phy] started() after release", phy.started(), false);
    expect("[phy] releaseObject twice", phy.releaseObject(), CF::Status::RELEASE_ERROR);
    expect("[mac] releaseObject", mac.releaseObject(), CF::Status::OK);
    s = app.releaseObject(); note("[app] releaseObject -> %s", CF::to_string(s));
    s = app.releaseObject(); note("[app] releaseObject twice -> %s", CF::to_string(s));
    expect("[mac] releaseObject twice", mac.releaseObject(), CF::Status::RELEASE_ERROR);
    expect("[mac] initialize after release", mac.initialize(), CF::Status::INITIALIZE_ERROR);
    expect("[mac] start after release", mac.start(), CF::Status::START_ERROR);
    expect("[mac] stop after release", mac.stop(), CF::Status::STOP_ERROR);
    s = mac.configure_slot_budget(3); note("[mac] configure after releaseObject -> %s", CF::to_string(s));
    std::uint32_t z = 0; s = mac.query_slots(z); note("[mac] query after releaseObject -> %s value=%u", CF::to_string(s), z);
    CF::Properties none{nullptr, 0, 0};
    s = mac.runTest(0, none); note("[mac] runTest(0) after releaseObject -> %s", CF::to_string(s));
    wf_assembly_unlink();
    wf_runtime_shutdown();
    std::printf("==== %d checks, %d differ from the reviewer's expectation\n", g_n, g_fail);
    return 0;
}
