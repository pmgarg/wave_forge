#!/usr/bin/env python3
"""Reviewer's stress model 'TacNet'. Usage: mk_tacnet.py OUT.json [variant]"""
import json, sys
LONGC = "TinyRelayWithAVeryLongComponentIdentifierThatIsExactly64CharsLng"
LONGI = "relay_instance_with_a_very_long_identifier_of_exactly_64_chars_x"
LONGK = "c_tiny_hop1_connection_with_a_long_identifier_of_exactly_64_char"
assert len(LONGC) == 64 and len(LONGI) == 64 and len(LONGK) == 64, (len(LONGC), len(LONGI), len(LONGK))

def model(variant="base"):
    MON = "MAC" if variant == "case_collision" else "EvtMonitor"
    mac_in = "in"
    messages = [
        {"id": "Tiny", "version": "1.0.0", "description": "one byte", "fields": [{"id": "v", "type": "u8"}]},
        {"id": "AllScalars", "version": "1.2.3", "description": "every scalar type, bytes and an array",
         "fields": [{"id": "a_u8", "type": "u8"}, {"id": "a_u16", "type": "u16"}, {"id": "a_u32", "type": "u32"},
                    {"id": "a_u64", "type": "u64"}, {"id": "a_i8", "type": "i8"}, {"id": "a_i16", "type": "i16"},
                    {"id": "a_i32", "type": "i32"}, {"id": "a_i64", "type": "i64"}, {"id": "a_bool", "type": "bool"},
                    {"id": "a_f32", "type": "f32"}, {"id": "a_f64", "type": "f64"},
                    {"id": "blob", "type": "bytes", "max_bytes": 100},
                    {"id": "arr", "type": "array", "elem": "i16", "count": 8},
                    {"id": "flags", "type": "array", "elem": "bool", "count": 3},
                    {"id": "wide", "type": "array", "elem": "f64", "count": 2}]},
        {"id": "Frame", "version": "1.0.0", "fields": [{"id": "seq", "type": "u32"}, {"id": "src", "type": "u8"},
                    {"id": "payload", "type": "bytes", "max_bytes": 200},
                    {"id": "tags", "type": "array", "elem": "u32", "count": 4}]},
        {"id": "Big", "version": "2.0.0", "description": "about 4 kB",
         "fields": [{"id": "seq", "type": "u32"}, {"id": "data", "type": "bytes", "max_bytes": 3000},
                    {"id": "samples", "type": "array", "elem": "f32", "count": 256}]},
        {"id": "Evt", "version": "0.1.0", "fields": [{"id": "code", "type": "u16"}, {"id": "flag", "type": "bool"},
                    {"id": "t", "type": "f64"}]},
        {"id": "Ctl", "version": "1.0.0", "fields": [{"id": "cmd", "type": "u8"}, {"id": "arg", "type": "i64"}]},
    ]
    interfaces = [{"id": f"{m}Push", "version": "1.0.0", "style": "push", "message": m}
                  for m in ("Tiny", "AllScalars", "Frame", "Big", "Evt", "Ctl")]
    components = [
        {"id": "Source", "kind": "application", "description": "Numbers frames and sends test patterns.",
         "ports": [{"id": "out_a", "direction": "uses", "interface": "FramePush"},
                   {"id": "out_b", "direction": "uses", "interface": "FramePush"},
                   {"id": "big_out", "direction": "uses", "interface": "BigPush"},
                   {"id": "scalars_out", "direction": "uses", "interface": "AllScalarsPush"},
                   {"id": "tiny_out", "direction": "uses", "interface": "TinyPush"}],
         "properties": [
             {"id": "count", "type": "u32", "default": 400, "access": "readwrite", "description": "frames to send"},
             {"id": "p_u8", "type": "u8", "default": 255, "access": "readwrite"},
             {"id": "p_u16", "type": "u16", "default": 65535, "access": "readwrite"},
             {"id": "p_u64", "type": "u64", "default": 18446744073709551615, "access": "readwrite"},
             {"id": "p_i8", "type": "i8", "default": -128, "access": "readwrite"},
             {"id": "p_i16", "type": "i16", "default": -32768, "access": "readwrite"},
             {"id": "p_i32", "type": "i32", "default": -2147483648, "access": "readwrite"},
             {"id": "p_i64", "type": "i64", "default": -9223372036854775808, "access": "readwrite"},
             {"id": "p_bool", "type": "bool", "default": True, "access": "readwrite"},
             {"id": "p_f32", "type": "f32", "default": -1.5, "access": "readwrite"},
             {"id": "p_f64", "type": "f64", "default": -0.001, "access": "readwrite"},
             {"id": "sent", "type": "u64", "default": 0, "access": "readonly"},
             {"id": "big_sent", "type": "u32", "default": 0, "access": "readonly"},
             {"id": "full_seen", "type": "u32", "default": 0, "access": "readonly"},
             {"id": "avg", "type": "f64", "default": -2.5, "access": "readonly"},
             {"id": "done", "type": "bool", "default": False, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "MANAGED",
              "contexts": [{"id": "gen", "priority": 20, "stack_bytes": 65536},
                           {"id": "aux", "priority": 10, "stack_bytes": 65536}],
              "timers": [{"id": "tick", "period_us": 500, "overrun": "skip", "context": "gen"},
                         {"id": "slow", "period_us": 5000, "overrun": "coalesce", "context": "aux"}],
              "handlers": []}]},
        {"id": "Mac", "kind": "application", "description": "Forwards frames, obeys control, emits events.",
         "ports": [{"id": mac_in, "direction": "provides", "interface": "FramePush"},
                   {"id": "ctl", "direction": "provides", "interface": "CtlPush"},
                   {"id": "out", "direction": "uses", "interface": "FramePush"},
                   {"id": "evt", "direction": "uses", "interface": "EvtPush"}],
         "properties": [{"id": "id", "type": "u8", "default": 0, "access": "readwrite", "description": "station id"},
                        {"id": "enabled", "type": "bool", "default": True, "access": "readwrite"},
                        {"id": "forwarded", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "last_cmd", "type": "i64", "default": -1, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
              "contexts": [{"id": "fwd", "priority": 50, "stack_bytes": 65536},
                           {"id": "mgmt", "priority": 40, "stack_bytes": 32768}],
              "timers": [{"id": "beacon", "period_us": 2000, "overrun": "coalesce", "context": "mgmt"},
                         {"id": "drain", "period_us": 1000, "overrun": "skip", "context": "fwd"}],
              "handlers": [{"port": mac_in, "context": "fwd"}, {"port": "ctl", "context": "mgmt"}]},
             {"id": "rtos_c", "target_kind": "rtos", "language": "c", "memory_profile": "NO_HEAP",
              "contexts": [{"id": "fwd", "priority": 5, "stack_bytes": 8192},
                           {"id": "mgmt", "priority": 4, "stack_bytes": 8192}],
              "timers": [{"id": "beacon", "period_us": 2000, "overrun": "coalesce", "context": "mgmt"},
                         {"id": "drain", "period_us": 1000, "overrun": "skip", "context": "fwd"}],
              "handlers": [{"port": mac_in, "context": "fwd"}, {"port": "ctl", "context": "mgmt"}]}]},
        {"id": MON, "kind": "service", "description": "Event monitor (name differs from Mac only by case).",
         "ports": [{"id": "events", "direction": "provides", "interface": "EvtPush"}],
         "properties": [{"id": "id", "type": "u16", "default": 7, "access": "readwrite"},
                        {"id": "seen", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "acks", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "last_t", "type": "f64", "default": 0, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "INIT_ONLY",
              "contexts": [{"id": "mon", "priority": 5, "stack_bytes": 32768}],
              "timers": [], "handlers": [{"port": "events", "context": "mon"}]}]},
        {"id": "Phy", "kind": "device", "description": "Loops Big messages back.",
         "ports": [{"id": "tx", "direction": "provides", "interface": "BigPush"},
                   {"id": "rx", "direction": "uses", "interface": "BigPush"}],
         "properties": [{"id": "gain", "type": "u32", "default": 1, "access": "readwrite"},
                        {"id": "loop_count", "type": "u32", "default": 0, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "STATIC_ONLY",
              "contexts": [{"id": "phy", "priority": 60, "stack_bytes": 65536}],
              "timers": [], "handlers": [{"port": "tx", "context": "phy"}]},
             {"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]},
        {"id": "Sink", "kind": "application", "description": "Checks everything and requests stop.",
         "ports": [{"id": "rx", "direction": "provides", "interface": "FramePush"},
                   {"id": "big_in", "direction": "provides", "interface": "BigPush"},
                   {"id": "scalars_in", "direction": "provides", "interface": "AllScalarsPush"},
                   {"id": "tiny_in", "direction": "provides", "interface": "TinyPush"},
                   {"id": "ctl_a", "direction": "uses", "interface": "CtlPush"},
                   {"id": "ctl_b", "direction": "uses", "interface": "CtlPush"}],
         "properties": [{"id": "expect", "type": "u32", "default": 400, "access": "readwrite"},
                        {"id": "expect_big", "type": "u32", "default": 10, "access": "readwrite"},
                        {"id": "frames_ok", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "big_ok", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "scalars_ok", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "tiny_seen", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "errors", "type": "u32", "default": 0, "access": "readonly"},
                        {"id": "passed", "type": "bool", "default": False, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "INIT_ONLY",
              "contexts": [{"id": "rxc", "priority": 30, "stack_bytes": 65536},
                           {"id": "aux", "priority": 25, "stack_bytes": 65536}],
              "timers": [],
              "handlers": [{"port": "rx", "context": "rxc"}, {"port": "big_in", "context": "aux"},
                           {"port": "scalars_in", "context": "aux"}, {"port": "tiny_in", "context": "aux"}]}]},
        {"id": LONGC, "kind": "service", "description": "Relays Tiny messages; every id is 64 characters long.",
         "ports": [{"id": "tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_", "direction": "provides", "interface": "TinyPush"},
                   {"id": "tiny_output_port_with_a_long_identifier_that_is_exactly_64_chars", "direction": "uses", "interface": "TinyPush"}],
         "properties": [{"id": "relayed_count_property_with_a_long_identifier_exactly_64_chars__", "type": "u32", "default": 0, "access": "readonly"}],
         "implementations": [
             {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "STATIC_ONLY",
              "contexts": [{"id": "relay_context_with_a_long_identifier_that_is_exactly_64_chars_xx", "priority": 15, "stack_bytes": 32768}],
              "timers": [],
              "handlers": [{"port": "tiny_input_port_with_a_long_identifier_that_is_exactly_64_chars_",
                            "context": "relay_context_with_a_long_identifier_that_is_exactly_64_chars_xx"}]}]},
    ]
    for c in components:
        for p in c["ports"] + c["properties"]:
            assert len(p["id"]) <= 64, p["id"]
        for i in c["implementations"]:
            for x in i.get("contexts", []):
                assert len(x["id"]) <= 64, (x["id"], len(x["id"]))
    rin = components[-1]["ports"][0]["id"]; rout = components[-1]["ports"][1]["id"]
    instances = [
        {"id": "src", "component": "Source", "properties": {"count": 400, "p_f32": -3.25, "p_i64": -1099511627776}},
        {"id": "mac_a", "component": "Mac", "properties": {"id": 1}},
        {"id": "mac_b", "component": "Mac", "properties": {"id": 2}},
        {"id": "mon", "component": MON},
        {"id": "phy", "component": "Phy"},
        {"id": "sink", "component": "Sink", "properties": {"expect": 400}},
        {"id": LONGI, "component": LONGC},
    ]
    connections = [
        {"id": "c_src_a", "from": "src.out_a", "to": f"mac_a.{mac_in}", "class": "data", "queue_depth": 32, "overflow": "return_full", "deadline_us": 5000},
        {"id": "c_src_b", "from": "src.out_b", "to": f"mac_b.{mac_in}", "class": "data", "queue_depth": 32, "overflow": "return_full"},
        {"id": "c_a_sink", "from": "mac_a.out", "to": "sink.rx", "class": "data", "queue_depth": 64, "overflow": "return_full"},
        {"id": "c_b_sink", "from": "mac_b.out", "to": "sink.rx", "class": "data", "queue_depth": 64, "overflow": "return_full"},
        {"id": "c_big_tx", "from": "src.big_out", "to": "phy.tx", "class": "data", "queue_depth": 4, "overflow": "return_full"},
        {"id": "c_big_rx", "from": "phy.rx", "to": "sink.big_in", "class": "data", "queue_depth": 4, "overflow": "return_full"},
        {"id": "c_scal", "from": "src.scalars_out", "to": "sink.scalars_in", "class": "data", "queue_depth": 8, "overflow": "drop_new"},
        {"id": LONGK, "from": "src.tiny_out", "to": f"{LONGI}.{rin}", "class": "event", "queue_depth": 1, "overflow": "keep_latest"},
        {"id": "c_tiny_2", "from": f"{LONGI}.{rout}", "to": "sink.tiny_in", "class": "event", "queue_depth": 2, "overflow": "drop_oldest"},
        {"id": "c_ctl_a", "from": "sink.ctl_a", "to": "mac_a.ctl", "class": "control", "queue_depth": 4, "overflow": "return_full"},
        {"id": "c_ctl_b", "from": "sink.ctl_b", "to": "mac_b.ctl", "class": "control", "queue_depth": 4, "overflow": "return_full"},
        {"id": "c_evt_a", "from": "mac_a.evt", "to": "mon.events", "class": "event", "queue_depth": 8, "overflow": "drop_oldest"},
        {"id": "c_evt_b", "from": "mac_b.evt", "to": "mon.events", "class": "event", "queue_depth": 8, "overflow": "drop_new"},
    ]
    cids = [c["id"] for c in connections]
    def dep(id_, board, desc, place, bind):
        return {"id": id_, "board": board, "description": desc,
                "placements": [dict(instance=i, **p) for i, p in place.items()],
                "bindings": [{"connection": c, "transport": bind.get(c, bind["*"])} for c in cids]}
    L = {"domain": "apu", "implementation": "linux_c"}
    front = dict(L, process="front"); back = dict(L, process="back")
    R = {"domain": "rpu", "implementation": "rtos_c"}
    F = {"domain": "pl", "implementation": "fpga_sv"}
    deployments = [
        dep("one_proc", "host_sim", "Everything in one Linux process.",
            {"src": L, "mac_a": L, "mac_b": L, "mon": L, "phy": L, "sink": L, LONGI: L},
            {"*": "local_queue", "c_scal": "direct"}),
        dep("two_proc", "host_sim", "Two Linux processes: front (source, MACs, relay) and back (sink, monitor, PHY).",
            {"src": front, "mac_a": front, "mac_b": front, LONGI: front, "mon": back, "phy": back, "sink": back},
            {"*": "local_queue", "c_a_sink": "shm_ring", "c_b_sink": "shm_ring", "c_big_tx": "shm_ring",
             "c_scal": "shm_ring", "c_tiny_2": "unix_socket", "c_ctl_a": "unix_socket", "c_ctl_b": "unix_socket",
             "c_evt_a": "unix_socket", "c_evt_b": "unix_socket"}),
        dep("linux_rtos", "host_sim", "MACs on the RTOS simulator, the rest on Linux.",
            {"src": L, "mac_a": R, "mac_b": R, "mon": L, "phy": L, "sink": L, LONGI: L},
            {"*": "local_queue", "c_src_a": "shm_ring", "c_src_b": "shm_ring", "c_a_sink": "shm_ring",
             "c_b_sink": "shm_ring", "c_ctl_a": "shm_ring", "c_ctl_b": "shm_ring", "c_evt_a": "shm_ring",
             "c_evt_b": "shm_ring"}),
        dep("three_dom", "host_sim", "Linux + RTOS + FPGA (PHY in Verilator).",
            {"src": L, "mac_a": R, "mac_b": R, "mon": L, "phy": F, "sink": L, LONGI: L},
            {"*": "local_queue", "c_src_a": "shm_ring", "c_src_b": "shm_ring", "c_a_sink": "shm_ring",
             "c_b_sink": "shm_ring", "c_ctl_a": "shm_ring", "c_ctl_b": "shm_ring", "c_evt_a": "shm_ring",
             "c_evt_b": "shm_ring", "c_big_tx": "axi_stream", "c_big_rx": "axi_stream"}),
        dep("zcu", "zcu102", "Same split on the ZCU102 (cross-build only).",
            {"src": L, "mac_a": R, "mac_b": R, "mon": L, "phy": F, "sink": L, LONGI: L},
            {"*": "local_queue", "c_src_a": "shm_ring", "c_src_b": "shm_ring", "c_a_sink": "shm_ring",
             "c_b_sink": "shm_ring", "c_ctl_a": "rpmsg", "c_ctl_b": "rpmsg", "c_evt_a": "rpmsg",
             "c_evt_b": "rpmsg", "c_big_tx": "axi_stream", "c_big_rx": "axi_stream"}),
    ]
    return {"schema_version": "0.2.0", "id": "TacNet",
            "description": "Reviewer stress model: fan-out, fan-in, every type, every policy, five deployments.",
            "standard": {"name": "sca", "version": "4.1", "profile": "lightweight"},
            "messages": messages, "interfaces": interfaces, "components": components,
            "assembly": {"instances": instances, "connections": connections}, "deployments": deployments}

if __name__ == "__main__":
    out = sys.argv[1]
    json.dump(model(sys.argv[2] if len(sys.argv) > 2 else "base"), open(out, "w"), indent=1)
