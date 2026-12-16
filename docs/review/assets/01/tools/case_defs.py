import copy, json
from __main__ import case, comp, rename_port, base

def stage(s):
    def deco(fn):
        fn.stage = s
        return fn
    return deco

# ----------------------------------------------------------------- naming (Part B)
@case
@stage("build")
def n00_base(m):
    "untouched base model builds"

@case
@stage("build")
def n01_port_default(m):
    "provides port named `default` (C keyword)"
    rename_port(m, "Dst", "inp", "default")

@case
@stage("build")
def n02_port_in(m):
    "provides port named `in`"
    rename_port(m, "Dst", "inp", "in")

@case
@stage("build")
def n03_msg_case(m):
    "messages `Msg` and `MSG` differ only by case"
    m["messages"].append({"id": "MSG", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})
    m["interfaces"].append({"id": "MSGPush", "version": "1.0.0", "style": "push", "message": "MSG"})
    comp(m, "Src")["ports"].append({"id": "out2", "direction": "uses", "interface": "MSGPush"})
    comp(m, "Dst")["ports"].append({"id": "inp2", "direction": "provides", "interface": "MSGPush"})
    comp(m, "Dst")["implementations"][0]["handlers"].append({"port": "inp2", "context": "rx"})
    m["assembly"]["connections"].append({"id": "c2", "from": "s.out2", "to": "d.inp2", "class": "data", "queue_depth": 4, "overflow": "return_full"})
    m["deployments"][0]["bindings"].append({"connection": "c2", "transport": "local_queue"})

@case
@stage("build")
def n04_inst_case(m):
    "instances `d` and `D` differ only by case (two instances of Dst, Src gets a second port)"
    comp(m, "Src")["ports"].append({"id": "out2", "direction": "uses", "interface": "MsgPush"})
    m["assembly"]["instances"].append({"id": "D", "component": "Dst"})
    m["assembly"]["connections"].append({"id": "C1", "from": "s.out2", "to": "D.inp", "class": "data", "queue_depth": 4, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "D", "domain": "apu", "implementation": "linux_c"})
    m["deployments"][0]["bindings"].append({"connection": "C1", "transport": "local_queue"})

@case
@stage("build")
def n05_field_len_clash(m):
    "bytes field `data` plus a field `data_len`"
    m["messages"][0]["fields"].append({"id": "data_len", "type": "u16"})

@case
@stage("build")
def n06_port_initialize(m):
    "provides port named `initialize` (collides with the lifecycle hook)"
    rename_port(m, "Dst", "inp", "initialize")

@case
@stage("build")
def n07_port_timer_clash(m):
    "provides port `timer_tick` on a component with timer `tick`"
    c = comp(m, "Dst")
    c["implementations"][0]["timers"].append({"id": "tick", "period_us": 1000, "overrun": "skip", "context": "rx"})
    rename_port(m, "Dst", "inp", "timer_tick")

@case
@stage("build")
def n08_component_wf_prefix(m):
    "component named `wf_thing` (runtime prefix)"
    comp(m, "Dst")["id"] = "wf_thing"
    m["assembly"]["instances"][1]["component"] = "wf_thing"

@case
@stage("build")
def n09_message_int(m):
    "message named `int`"
    m["messages"][0]["id"] = "int"; m["interfaces"][0]["message"] = "int"

@case
@stage("build")
def n10_field_class(m):
    "message field named `class` (C++ keyword) and `new`"
    m["messages"][0]["fields"] += [{"id": "class", "type": "u8"}, {"id": "new", "type": "u8"}]

@case
@stage("build")
def n11_comp_eq_msg(m):
    "component and message share the id `Msg`"
    comp(m, "Dst")["id"] = "Msg"; m["assembly"]["instances"][1]["component"] = "Msg"

@case
@stage("build")
def n12_proc_names(m):
    "process ids that match internal CMake targets: gen_common and runtime"
    m["deployments"][0]["placements"][0]["process"] = "gen_common"
    m["deployments"][0]["placements"][1]["process"] = "runtime"
    m["deployments"][0]["bindings"][0]["transport"] = "shm_ring"

@case
@stage("build")
def n13_proc_gen_test(m):
    "process id `gen_test` (exe wf_gen_test) and `heap_guard`"
    m["deployments"][0]["placements"][0]["process"] = "gen_test"
    m["deployments"][0]["placements"][1]["process"] = "heap_guard"
    m["deployments"][0]["bindings"][0]["transport"] = "shm_ring"

@case
@stage("run")
def n14_inst_wf_io(m):
    "instance `wf` with context `io` in a process that has an ingress (generated ctx_wf_io)"
    m["assembly"]["instances"][1]["id"] = "wf"
    m["assembly"]["connections"][0]["to"] = "wf.inp"
    comp(m, "Dst")["implementations"][0]["contexts"][0]["id"] = "io"
    comp(m, "Dst")["implementations"][0]["handlers"][0]["context"] = "io"
    m["deployments"][0]["placements"][1] = {"instance": "wf", "domain": "apu", "implementation": "linux_c", "process": "p2"}
    m["deployments"][0]["bindings"][0]["transport"] = "shm_ring"

@case
@stage("build")
def n15_ctx_var_clash(m):
    "instance `a_b` context `c` and instance `a` context `b_c` in one process (both ctx_a_b_c)"
    m["assembly"]["instances"][0]["id"] = "a_b"; m["assembly"]["instances"][1]["id"] = "a"
    m["assembly"]["connections"][0].update({"from": "a_b.out", "to": "a.inp"})
    comp(m, "Src")["implementations"][0]["contexts"][0]["id"] = "c"
    comp(m, "Src")["implementations"][0]["timers"][0]["context"] = "c"
    comp(m, "Dst")["implementations"][0]["contexts"][0]["id"] = "b_c"
    comp(m, "Dst")["implementations"][0]["handlers"][0]["context"] = "b_c"
    m["deployments"][0]["placements"][0]["instance"] = "a_b"; m["deployments"][0]["placements"][1]["instance"] = "a"

@case
@stage("build")
def n16_description_hostile(m):
    "descriptions with */, quotes, newline, XML and CMake metacharacters"
    evil = 'evil */ int wf_injected = 1; /* "quoted" \\ back\nslash <tag attr="x"> & --> ]]> ${CMAKE_COMMAND} %s %n | `tick` $(id) é ☃'
    m["description"] = evil
    m["messages"][0]["description"] = evil
    m["interfaces"][0]["description"] = evil
    for c in m["components"]:
        c["description"] = evil
        for p in c["properties"]: p["description"] = evil
    m["deployments"][0]["description"] = evil

@case
@stage("build")
def n17_idl_keywords(m):
    "IDL keywords as ids: fields `in`, `out`, `string`, `module`, `interface`, `sequence`, `any`, `octet`, `attribute`"
    m["messages"][0]["fields"] += [{"id": k, "type": "u8"} for k in ("in", "out", "string", "module", "interface", "sequence", "any", "octet", "attribute", "Object")]

@case
@stage("build")
def n18_iface_eq_msg(m):
    "interface id equals its message id (`Msg`)"
    m["interfaces"][0]["id"] = "Msg"
    for c in m["components"]:
        for p in c["ports"]: p["interface"] = "Msg"

@case
@stage("build")
def n19_model_eq_comp(m):
    "model id equals a component id (`Src`) and a message id is `Components`"
    m["id"] = "Src"
    m["messages"][0]["id"] = "Components"; m["interfaces"][0]["message"] = "Components"

@case
@stage("build")
def n20_prop_names(m):
    "properties named `state`, `app`, `id`, `ops`, `properties`, `PROPERTY_COUNT`-like (`perty_count` on comp `Pro`)"
    c = comp(m, "Dst")
    c["properties"] += [{"id": k, "type": "u8", "default": 1, "access": "readwrite"} for k in ("state", "app", "id", "ops", "properties", "of")]

@case
@stage("build")
def n21_comp_state_suffix(m):
    "components `Dst` and `Dst_state` (typedef Dst_state collides with the user state type)"
    c = copy.deepcopy(comp(m, "Dst")); c["id"] = "Dst_state"; m["components"].append(c)
    comp(m, "Src")["ports"].append({"id": "out2", "direction": "uses", "interface": "MsgPush"})
    m["assembly"]["instances"].append({"id": "d2", "component": "Dst_state"})
    m["assembly"]["connections"].append({"id": "c2", "from": "s.out2", "to": "d2.inp", "class": "data", "queue_depth": 4, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "d2", "domain": "apu", "implementation": "linux_c"})
    m["deployments"][0]["bindings"].append({"connection": "c2", "transport": "local_queue"})

@case
@stage("build")
def n22_macro_clash(m):
    "component `A` property `b_prop_c` and component `A_PROP_B`?? -> component `Ab` prop `x` vs message `Ab_PROP`: skip; here message `Dst` upper clash: message `DST` + property macro"
    m["messages"][0]["fields"].append({"id": "MAX_WIRE_BYTES", "type": "u8"})

@case
@stage("run")
def n23_long_unix_socket(m):
    "64-char model id and 64-char connection id over unix_socket (abstract socket name > 107 bytes)"
    m["id"] = "M" * 64
    m["assembly"]["connections"][0]["id"] = "c" * 64
    m["assembly"]["connections"][0]["class"] = "event"
    m["deployments"][0]["placements"][1]["process"] = "p2"
    m["deployments"][0]["bindings"][0] = {"connection": "c" * 64, "transport": "unix_socket"}

@case
@stage("run")
def n24_long_shm(m):
    "64-char model id and connection id over shm_ring, 64-char process ids and context ids"
    m["id"] = "M" * 64
    m["assembly"]["connections"][0]["id"] = "c" * 64
    m["deployments"][0]["placements"][0]["process"] = "p" * 64
    m["deployments"][0]["placements"][1]["process"] = "q" * 64
    comp(m, "Dst")["implementations"][0]["contexts"][0]["id"] = "x" * 64
    comp(m, "Dst")["implementations"][0]["handlers"][0]["context"] = "x" * 64
    m["deployments"][0]["bindings"][0] = {"connection": "c" * 64, "transport": "shm_ring"}

@case
@stage("run")
def n25_description_injection(m):
    "message description that closes the C comment and defines a constructor (harmless marker file)"
    m["messages"][0]["description"] = ('payload */ extern int creat(const char *, unsigned); '
        '__attribute__((constructor)) static void wf_review_poc(void) { (void)creat("REVIEW_POC_MARKER", 0600u); } /* end')

# ----------------------------------------------------------------- FPGA variants
def add_fpga(m, port_in="tx", port_out="rx", props=None, inst="f", comp_id="Fp"):
    m["components"].append({"id": comp_id, "kind": "device",
        "ports": [{"id": port_in, "direction": "provides", "interface": "MsgPush"},
                  {"id": port_out, "direction": "uses", "interface": "MsgPush"}],
        "properties": props if props is not None else [{"id": "gain", "type": "u32", "default": 1, "access": "readwrite"},
                                                        {"id": "n", "type": "u32", "default": 0, "access": "readonly"}],
        "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]})
    m["assembly"]["instances"].append({"id": inst, "component": comp_id})
    m["assembly"]["connections"] = [
        {"id": "c1", "from": "s.out", "to": f"{inst}.{port_in}", "class": "data", "queue_depth": 8, "overflow": "return_full"},
        {"id": "c2", "from": f"{inst}.{port_out}", "to": "d.inp", "class": "data", "queue_depth": 8, "overflow": "return_full"}]
    m["deployments"][0]["placements"].append({"instance": inst, "domain": "pl", "implementation": "fpga_sv"})
    m["deployments"][0]["bindings"] = [{"connection": "c1", "transport": "axi_stream"}, {"connection": "c2", "transport": "axi_stream"}]

@case
@stage("build")
def f01_fpga_base(m):
    "Src -> FPGA component -> Dst over axi_stream (template core)"
    add_fpga(m)

@case
@stage("build")
def f02_fpga_sv_keywords(m):
    "FPGA component with ports `input`/`output`, properties `reg`, `logic`, `wire`, instance `begin`, component `module`"
    add_fpga(m, "input", "output", [{"id": "reg", "type": "u32", "default": 1, "access": "readwrite"},
                                    {"id": "logic", "type": "u16", "default": 2, "access": "readwrite"},
                                    {"id": "wire", "type": "u8", "default": 0, "access": "readonly"}], inst="begin", comp_id="module")

@case
@stage("build")
def f03_fpga_prop_types(m):
    "FPGA component with properties of every type incl. u64, i64, f32, f64, bool and negative defaults"
    add_fpga(m, props=[{"id": "p_u64", "type": "u64", "default": 18446744073709551615, "access": "readwrite"},
                       {"id": "p_i64", "type": "i64", "default": -5, "access": "readwrite"},
                       {"id": "p_i8", "type": "i8", "default": -128, "access": "readwrite"},
                       {"id": "p_i16", "type": "i16", "default": -3, "access": "readonly"},
                       {"id": "p_bool", "type": "bool", "default": True, "access": "readwrite"},
                       {"id": "p_f32", "type": "f32", "default": -1.5, "access": "readwrite"},
                       {"id": "p_f64", "type": "f64", "default": 2.5, "access": "readonly"}])

@case
@stage("build")
def f04_fpga_control_axi_lite(m):
    "control-class connection into an FPGA component bound to axi_lite"
    add_fpga(m)
    m["assembly"]["connections"][0]["class"] = "control"
    m["deployments"][0]["bindings"][0]["transport"] = "axi_lite"

@case
@stage("build")
def f05_fpga_two_instances(m):
    "two instances of the same FPGA component chained (pl-pl axi_stream)"
    add_fpga(m)
    m["assembly"]["instances"].append({"id": "f2", "component": "Fp"})
    m["assembly"]["connections"][1]["to"] = "f2.tx"
    m["assembly"]["connections"].append({"id": "c3", "from": "f2.rx", "to": "d.inp", "class": "data", "queue_depth": 8, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "f2", "domain": "pl", "implementation": "fpga_sv"})
    m["deployments"][0]["bindings"].append({"connection": "c3", "transport": "axi_stream"})

@case
@stage("build")
def f06_fpga_no_ports(m):
    "FPGA component with properties only (no stream ports), software unconnected"
    m["components"].append({"id": "Fp", "kind": "device", "ports": [],
        "properties": [{"id": "gain", "type": "u32", "default": 1, "access": "readwrite"}],
        "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]})
    m["assembly"]["instances"].append({"id": "f", "component": "Fp"})
    m["deployments"][0]["placements"].append({"instance": "f", "domain": "pl", "implementation": "fpga_sv"})

@case
@stage("build")
def f07_fpga_only(m):
    "deployment whose only instance is on the FPGA"
    m["components"] = [{"id": "Fp", "kind": "device", "ports": [],
        "properties": [{"id": "gain", "type": "u32", "default": 1, "access": "readwrite"}],
        "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]}]
    m["assembly"] = {"instances": [{"id": "f", "component": "Fp"}], "connections": []}
    m["deployments"][0]["placements"] = [{"instance": "f", "domain": "pl", "implementation": "fpga_sv"}]
    m["deployments"][0]["bindings"] = []

# ----------------------------------------------------------------- Part C: malformed / hostile front-end input
def raw(text, **kw):
    d = {"__raw__": text}; d.update(kw); return d

@case
def c01_empty_file(m):
    "empty file"
    return raw("")
@case
def c02_not_json(m):
    "not JSON"
    return raw("this is not json {")
@case
def c03_top_array(m):
    "top-level array"
    return raw("[1,2,3]")
@case
def c04_top_null(m):
    "top-level null"
    return raw("null")
@case
def c05_binary(m):
    "binary garbage (invalid UTF-8)"
    return raw(bytes(range(256)) * 4)
@case
def c06_utf8_bom(m):
    "valid model with a UTF-8 byte order mark"
    return raw(b"\xef\xbb\xbf" + json.dumps(m).encode())
@case
def c07_utf16(m):
    "valid model encoded as UTF-16"
    return raw(json.dumps(m).encode("utf-16"))
@case
def c08_dup_keys(m):
    "duplicate JSON key"
    return raw('{"schema_version": "0.2.0", "id": "A", "id": "B"}')
@case
def c09_deep_nesting(m):
    "100000 nested arrays"
    return raw("[" * 100000 + "]" * 100000, save=False)
@case
def c10_deep_nesting_in_config(m):
    "valid model whose binding config holds 5000 nested objects"
    s = json.dumps(m)
    s = s.replace('"transport": "local_queue"', '"transport": "local_queue", "config": ' + '{"a":' * 5000 + '1' + '}' * 5000)
    return raw(s, save=False)
@case
def c11_20mb(m):
    "20 MB file"
    m["description"] = "x"
    s = json.dumps(m)
    return raw(s[:-1] + ', "pad": "' + "A" * (20 * 1024 * 1024) + '"}', save=False)
@case
def c12_huge_number(m):
    "integer with 10000 digits as a queue depth"
    s = json.dumps(m).replace('"queue_depth": 8', '"queue_depth": ' + "9" * 10000)
    return raw(s, save=False)
@case
def c13_nan_default(m):
    "NaN and Infinity literals as f64/f32 property defaults"
    comp(m, "Src")["properties"] += [{"id": "a", "type": "f64", "default": 0, "access": "readwrite"}, {"id": "b", "type": "f32", "default": 1, "access": "readwrite"}]
    s = json.dumps(m).replace('"id": "a", "type": "f64", "default": 0', '"id": "a", "type": "f64", "default": NaN').replace('"id": "b", "type": "f32", "default": 1', '"id": "b", "type": "f32", "default": Infinity')
    return raw(s, stage="build")
@case
def c14_f32_overflow(m):
    "f32 property default 1e39 and f64 default 1e400"
    comp(m, "Src")["properties"] += [{"id": "b", "type": "f32", "default": 1e39, "access": "readwrite"}]
    s = json.dumps(m)
    return raw(s, stage="generate")
@case
def c15_wrong_types(m):
    "wrong JSON types everywhere"
    m["id"] = 5; m["messages"][0]["fields"] = "seq"; m["components"][0]["ports"] = {}; m["assembly"]["instances"][0]["properties"] = {"count": "ten"}
    m["assembly"]["connections"][0]["queue_depth"] = "8"; m["deployments"][0]["placements"] = None
@case
def c16_missing_fields(m):
    "missing required fields"
    del m["standard"]; del m["messages"][0]["version"]; del m["components"][0]["kind"]; del m["assembly"]["connections"][0]["overflow"]; del m["deployments"][0]["board"]
@case
def c17_extra_fields(m):
    "unknown extra fields"
    m["extra"] = 1; m["components"][0]["colour"] = "red"
@case
def c18_schema_version(m):
    "schema_version 9.9.9"
    m["schema_version"] = "9.9.9"
@case
def c19_dup_ids(m):
    "duplicate ids: message, field, interface, component, port, property, implementation, context, timer, instance, connection, deployment"
    m["messages"].append(copy.deepcopy(m["messages"][0])); m["messages"][0]["fields"].append({"id": "seq", "type": "u8"})
    m["interfaces"].append(copy.deepcopy(m["interfaces"][0])); m["components"].append(copy.deepcopy(m["components"][0]))
    c = comp(m, "Dst"); c["ports"].append(copy.deepcopy(c["ports"][0])); c["properties"].append(copy.deepcopy(c["properties"][0]))
    i = c["implementations"][0]; c["implementations"].append(copy.deepcopy(i)); i["contexts"].append(copy.deepcopy(i["contexts"][0]))
    s = comp(m, "Src")["implementations"][0]; s["timers"].append(copy.deepcopy(s["timers"][0]))
    m["assembly"]["instances"].append(copy.deepcopy(m["assembly"]["instances"][0])); m["assembly"]["connections"].append(copy.deepcopy(m["assembly"]["connections"][0]))
    m["deployments"].append(copy.deepcopy(m["deployments"][0]))
@case
def c20_uses_twice(m):
    "one uses port connected twice"
    m["assembly"]["instances"].append({"id": "d2", "component": "Dst"})
    m["assembly"]["connections"].append({"id": "c2", "from": "s.out", "to": "d2.inp", "class": "data", "queue_depth": 8, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "d2", "domain": "apu", "implementation": "linux_c"})
    m["deployments"][0]["bindings"].append({"connection": "c2", "transport": "local_queue"})
@case
def c21_unconnected(m):
    "no connections at all (unconnected uses and provides ports)"
    m["assembly"]["connections"] = []; m["deployments"][0]["bindings"] = []
@case
def c22_bad_endpoints(m):
    "connection endpoints: unknown instance, unknown port, provides->uses, interface mismatch, self loop"
    m["messages"].append({"id": "Other", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})
    m["interfaces"].append({"id": "OtherPush", "version": "1.0.0", "style": "push", "message": "Other"})
    comp(m, "Dst")["ports"].append({"id": "o", "direction": "provides", "interface": "OtherPush", "optional": True})
    comp(m, "Dst")["implementations"][0]["handlers"].append({"port": "o", "context": "rx"})
    k = m["assembly"]["connections"]
    for i, (a, b) in enumerate([("x.out", "d.inp"), ("s.nope", "d.inp"), ("d.inp", "s.out"), ("s.out", "d.o"), ("s.out", "s.out")]):
        k.append({"id": f"k{i}", "from": a, "to": b, "class": "data", "queue_depth": 1, "overflow": "return_full"})
@case
def c23_queue_depth_zero(m):
    "queue_depth 0"
    m["assembly"]["connections"][0]["queue_depth"] = 0
@case
def c24_queue_depth_big(m):
    "queue_depth 65536"
    m["assembly"]["connections"][0]["queue_depth"] = 65536
@case
def c25_zero_stack(m):
    "stack_bytes 0"
    comp(m, "Src")["implementations"][0]["contexts"][0]["stack_bytes"] = 0
@case
def c26_zero_period(m):
    "timer period 0"
    comp(m, "Src")["implementations"][0]["timers"][0]["period_us"] = 0
@case
def c27_unknown_board(m):
    "unknown board"
    m["deployments"][0]["board"] = "nosuchboard"
@case
def c28_board_traversal(m):
    "board id with path characters"
    m["deployments"][0]["board"] = "../../../../etc/passwd"
@case
def c29_wrong_domain_kind(m):
    "linux implementation placed on the rtos domain and on the fpga domain; unknown domain; unknown implementation"
    p = m["deployments"][0]["placements"]; p[0]["domain"] = "rpu"; p[1]["domain"] = "pl"
    m["deployments"].append({"id": "h2", "board": "host_sim", "placements": [{"instance": "s", "domain": "nowhere", "implementation": "linux_c"}, {"instance": "d", "domain": "apu", "implementation": "nope"}], "bindings": [{"connection": "c1", "transport": "local_queue"}]})
@case
def c30_id_path_chars(m):
    "instance id `../x`, connection id with shell metacharacters, model id with a slash, process id `../../p`"
    m["assembly"]["instances"][0]["id"] = "../x"; m["assembly"]["connections"][0]["id"] = "c;rm -rf $(HOME)`x`"
    m["id"] = "a/b"; m["deployments"][0]["placements"][0]["process"] = "../../p"; m["deployments"][0]["id"] = "h h"
@case
def c31_long_ids(m):
    "65-character ids"
    m["id"] = "M" * 65; m["components"][0]["id"] = "C" * 65; m["assembly"]["instances"][0]["component"] = "C" * 65
@case
def c32_msg_exceeds_transport(m):
    "message of 5000 bytes over shm_ring apu-rpu (limit 4096) and over axi_stream"
    m["messages"][0]["fields"][1]["max_bytes"] = 5000
    d = comp(m, "Dst")["implementations"]; d.append(dict(copy.deepcopy(d[0]), id="rtos_c", target_kind="rtos"))
    m["deployments"][0]["placements"][1] = {"instance": "d", "domain": "rpu", "implementation": "rtos_c"}
    m["deployments"][0]["bindings"][0]["transport"] = "shm_ring"
@case
def c33_binding_errors(m):
    "bindings: unknown connection, bound twice, transport not offered (rpmsg on host_sim), wrong class (unix_socket for data), missing binding"
    m["deployments"][0]["bindings"] = [{"connection": "zz", "transport": "local_queue"}, {"connection": "c1", "transport": "rpmsg"}, {"connection": "c1", "transport": "local_queue"}]
    m["deployments"].append({"id": "h2", "board": "host_sim", "placements": [dict(p, process=f"p{i}") for i, p in enumerate(m["deployments"][0]["placements"])], "bindings": [{"connection": "c1", "transport": "unix_socket"}]})
    m["deployments"].append({"id": "h3", "board": "host_sim", "placements": m["deployments"][0]["placements"], "bindings": []})
    m["deployments"].append({"id": "h4", "board": "host_sim", "placements": m["deployments"][0]["placements"], "bindings": [{"connection": "c1", "transport": "shm_ring"}]})
@case
def c34_placement_errors(m):
    "placements: unknown instance, placed twice, instance not placed, process spanning two domains"
    m["deployments"][0]["placements"] = [{"instance": "ghost", "domain": "apu", "implementation": "linux_c"}, {"instance": "s", "domain": "apu", "implementation": "linux_c"}, {"instance": "s", "domain": "apu", "implementation": "linux_c"}]
    d = comp(m, "Dst")["implementations"]; d.append(dict(copy.deepcopy(d[0]), id="rtos_c", target_kind="rtos"))
    m["deployments"].append({"id": "h2", "board": "host_sim", "placements": [{"instance": "s", "domain": "apu", "implementation": "linux_c", "process": "p"}, {"instance": "d", "domain": "rpu", "implementation": "rtos_c", "process": "p"}], "bindings": [{"connection": "c1", "transport": "shm_ring"}]})
@case
def c35_prop_errors(m):
    "property values: out of range default, float for int, bool for int, int for bool, override of readonly, override of unknown property, string"
    c = comp(m, "Src")
    c["properties"] += [{"id": "a", "type": "u8", "default": 256, "access": "readwrite"}, {"id": "b", "type": "i8", "default": 1.5, "access": "readwrite"},
                        {"id": "c", "type": "u16", "default": True, "access": "readwrite"}, {"id": "e", "type": "bool", "default": 1, "access": "readwrite"},
                        {"id": "f", "type": "u32", "default": 1.0, "access": "readwrite"}]
    m["assembly"]["instances"][1]["properties"] = {"seen": 4, "nope": 1}
@case
def c36_exec_errors(m):
    "execution: handler for unknown port, handler on a uses port, unknown context, two handlers for one port, no handler, timer on unknown context, software impl without contexts, fpga impl with contexts, sv on linux"
    d = comp(m, "Dst"); i = d["implementations"][0]
    i["handlers"] = [{"port": "zz", "context": "rx"}, {"port": "inp", "context": "nope"}, {"port": "inp", "context": "rx"}]
    s = comp(m, "Src"); s["implementations"][0]["timers"][0]["context"] = "nope"; s["implementations"][0]["handlers"] = [{"port": "out", "context": "main_ctx"}]
    s["implementations"].append({"id": "nocx", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP"})
    s["implementations"].append({"id": "fp", "target_kind": "fpga", "language": "sv", "memory_profile": "NO_HEAP", "contexts": [{"id": "x", "priority": 1, "stack_bytes": 4096}]})
    s["implementations"].append({"id": "svl", "target_kind": "linux", "language": "sv", "memory_profile": "NO_HEAP", "contexts": [{"id": "x", "priority": 1, "stack_bytes": 4096}]})
@case
def c37_refs(m):
    "dangling references: interface->message, port->interface, instance->component"
    m["interfaces"][0]["message"] = "Nope"; comp(m, "Src")["ports"][0]["interface"] = "Nope"; m["assembly"]["instances"][0]["component"] = "Nope"
@case
def c38_field_shapes(m):
    "field shapes: bytes without max_bytes, array without elem/count, scalar with max_bytes, array of bytes, count 0, max_bytes 65536"
    m["messages"][0]["fields"] = [{"id": "a", "type": "bytes"}, {"id": "b", "type": "array"}, {"id": "c", "type": "u8", "max_bytes": 4},
                                  {"id": "d", "type": "array", "elem": "bytes", "count": 2}, {"id": "e", "type": "array", "elem": "u8", "count": 0},
                                  {"id": "f", "type": "bytes", "max_bytes": 65536}, {"id": "g", "type": "u8", "elem": "u8", "count": 3}]
@case
def c39_no_deployments(m):
    "empty deployments, instances and messages arrays"
    m["deployments"] = []; m["assembly"]["instances"] = []; m["messages"] = []

@case
def c13b_nan_f64(m):
    "NaN literal as f64 property default and -Infinity as instance override"
    comp(m, "Src")["properties"] += [{"id": "a", "type": "f64", "default": 0, "access": "readwrite"}, {"id": "b", "type": "f64", "default": 1, "access": "readwrite"}]
    m["assembly"]["instances"][0]["properties"] = {"b": 7}
    s = json.dumps(m).replace('"id": "a", "type": "f64", "default": 0', '"id": "a", "type": "f64", "default": NaN').replace('{"b": 7}', '{"b": -Infinity}')
    return raw(s, stage="build")

# ----------------------------------------------------------------- resource / runtime stress
@case
@stage("run")
def r03_stack_1024_linux(m):
    "Linux context with stack_bytes 1024 (schema minimum, below PTHREAD_STACK_MIN)"
    comp(m, "Dst")["implementations"][0]["contexts"][0]["stack_bytes"] = 1024

@case
@stage("run")
def r04_queue_65535_big(m):
    "queue_depth 65535 with a 4 kB message (about 270 MB of pool)"
    m["messages"][0]["fields"][1]["max_bytes"] = 4000
    m["assembly"]["connections"][0]["queue_depth"] = 65535

@case
@stage("run")
def r05_timer_1us(m):
    "timer period 1 us (skip) and a second one (coalesce)"
    t = comp(m, "Src")["implementations"][0]["timers"]; t[0]["period_us"] = 1
    t.append({"id": "t2", "period_us": 1, "overrun": "coalesce", "context": "main_ctx"})

@case
@stage("run")
def r06_prio_affinity(m):
    "priority 99 and affinity to CPU 255 (host has 4)"
    c = comp(m, "Dst")["implementations"][0]["contexts"][0]; c["priority"] = 99; c["affinity"] = [255]

@case
@stage("test")
def r07_huge_message(m):
    "590 kB message (bytes 65535 + f64[65535]) on a local queue with 4 kB context stacks"
    m["messages"][0]["fields"] = [{"id": "seq", "type": "u32"}, {"id": "data", "type": "bytes", "max_bytes": 65535}, {"id": "w", "type": "array", "elem": "f64", "count": 65535}]
    for c in m["components"]:
        c["implementations"][0]["contexts"][0]["stack_bytes"] = 4096

@case
@stage("test")
def r07b_64k_message_shm(m):
    "65 kB message over shm_ring between two Linux processes, 16 kB stacks"
    m["messages"][0]["fields"] = [{"id": "seq", "type": "u32"}, {"id": "data", "type": "bytes", "max_bytes": 65000}]
    for c in m["components"]:
        c["implementations"][0]["contexts"][0]["stack_bytes"] = 16384
    m["deployments"][0]["placements"][1]["process"] = "p2"
    m["deployments"][0]["bindings"][0]["transport"] = "shm_ring"

@case
@stage("test")
def r08_wide(m):
    "message with 256 fields, component with 100 properties, 60 contexts and 60 timers"
    m["messages"][0]["fields"] = [{"id": f"f{i}", "type": ["u8", "i16", "f32", "u64", "bool"][i % 5]} for i in range(256)]
    c = comp(m, "Src")
    c["properties"] = [{"id": f"p{i}", "type": ["u8", "i16", "f32", "u64", "bool", "f64", "i64"][i % 7], "default": (True if i % 7 == 4 else i), "access": "readwrite" if i % 2 else "readonly"} for i in range(100)]
    c["implementations"][0]["contexts"] = [{"id": f"x{i}", "priority": i, "stack_bytes": 16384} for i in range(60)]
    c["implementations"][0]["timers"] = [{"id": f"t{i}", "period_us": 1000 + i, "overrun": "skip", "context": f"x{i}"} for i in range(60)]

@case
@stage("generate")
def r09_many_instances(m):
    "1000 instances and 1000 connections (schema allows 4096 / 16384)"
    c = comp(m, "Src"); c["ports"] = [{"id": f"o{i}", "direction": "uses", "interface": "MsgPush"} for i in range(250)]
    insts, conns, places, binds = [], [], [], []
    for s in range(4):
        insts.append({"id": f"s{s}", "component": "Src"}); places.append({"instance": f"s{s}", "domain": "apu", "implementation": "linux_c"})
        for i in range(250):
            d = f"d{s}_{i}"; insts.append({"id": d, "component": "Dst"}); places.append({"instance": d, "domain": "apu", "implementation": "linux_c"})
            conns.append({"id": f"c{s}_{i}", "from": f"s{s}.o{i}", "to": f"{d}.inp", "class": "data", "queue_depth": 2, "overflow": "return_full"})
            binds.append({"connection": f"c{s}_{i}", "transport": "local_queue"})
    m["assembly"] = {"instances": insts, "connections": conns}
    m["deployments"][0]["placements"] = places; m["deployments"][0]["bindings"] = binds
    return {"__spec__": {"save": False}}

@case
@stage("test")
def r10_empty_component(m):
    "component with no ports and no properties, and one with ports but no properties"
    m["components"].append({"id": "Idle", "kind": "service", "ports": [], "properties": [],
        "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "STATIC_ONLY", "contexts": [{"id": "x", "priority": 1, "stack_bytes": 16384}]}]})
    m["assembly"]["instances"].append({"id": "idle", "component": "Idle"})
    m["deployments"][0]["placements"].append({"instance": "idle", "domain": "apu", "implementation": "linux_c"})
    comp(m, "Src")["properties"] = []

@case
@stage("test")
def r12_optional_unconnected(m):
    "optional uses port left unconnected and a provides port with no connection"
    comp(m, "Src")["ports"].append({"id": "opt", "direction": "uses", "interface": "MsgPush", "optional": True})
    comp(m, "Dst")["ports"].append({"id": "spare", "direction": "provides", "interface": "MsgPush"})
    comp(m, "Dst")["implementations"][0]["handlers"].append({"port": "spare", "context": "rx"})

@case
@stage("run")
def r13_two_rtos_processes(m):
    "two processes in the RTOS domain (two FreeRTOS simulators) linked... host_sim offers no rpu-rpu inter-process transport"
    for c in m["components"]:
        c["implementations"].append(dict(copy.deepcopy(c["implementations"][0]), id="rtos_c", target_kind="rtos"))
        c["implementations"][-1]["contexts"][0]["stack_bytes"] = 8192
    m["deployments"][0]["placements"] = [{"instance": "s", "domain": "rpu", "implementation": "rtos_c", "process": "r1"}, {"instance": "d", "domain": "rpu", "implementation": "rtos_c", "process": "r2"}]
    m["deployments"][0]["bindings"][0]["transport"] = "local_queue"

@case
@stage("test")
def r14_all_rtos(m):
    "everything on the RTOS domain in one process, stacks of 1024 bytes"
    for c in m["components"]:
        c["implementations"].append(dict(copy.deepcopy(c["implementations"][0]), id="rtos_c", target_kind="rtos"))
        c["implementations"][-1]["contexts"][0]["stack_bytes"] = 1024
    m["deployments"][0]["placements"] = [{"instance": "s", "domain": "rpu", "implementation": "rtos_c"}, {"instance": "d", "domain": "rpu", "implementation": "rtos_c"}]

@case
@stage("build")
def r15_two_impls_one_process(m):
    "two instances of one component with different implementations in the same process"
    d = comp(m, "Dst"); d["implementations"].append(dict(copy.deepcopy(d["implementations"][0]), id="alt_c"))
    comp(m, "Src")["ports"].append({"id": "out2", "direction": "uses", "interface": "MsgPush"})
    m["assembly"]["instances"].append({"id": "d2", "component": "Dst"})
    m["assembly"]["connections"].append({"id": "c2", "from": "s.out2", "to": "d2.inp", "class": "data", "queue_depth": 4, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "d2", "domain": "apu", "implementation": "alt_c"})
    m["deployments"][0]["bindings"].append({"connection": "c2", "transport": "local_queue"})

@case
@stage("test")
def r16_two_impls_two_processes(m):
    "two instances of one component with different implementations in two processes"
    r15_two_impls_one_process(m)
    m["deployments"][0]["placements"][2]["process"] = "p2"
    m["deployments"][0]["bindings"][1]["transport"] = "shm_ring"

@case
@stage("run")
def r17_no_application(m):
    "deployment with only device and service instances (no application kind)"
    for c in m["components"]: c["kind"] = "device"

@case
@stage("build")
def r18_cpp_language(m):
    "implementation language cpp (the guide's status page says C++ components are deferred)"
    comp(m, "Dst")["implementations"][0]["language"] = "cpp"
