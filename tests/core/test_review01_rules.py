"""Rules added after review 01 (docs/review/01-new-user-walkthrough.md).

F-01 `direct` transport (E-LINK-04/05), F-03/F-06/F-10 names (E-NAME-01..07), F-15 values
(E-VALUE-01/02, NaN refused at parse), F-14 all deployments reported, F-16/F-33 parse messages,
F-22 FPGA-only deployment (W-DEP-01), FPGA backend limits (E-FPGA-01..04), F-28 affinity
(W-EXEC-01), F-32 natural order of diagnostics.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wf import compiler, resolve as resolve_module, rules_deploy, rules_names
from wf.diagnostics import Diagnostics
from wf.model import load_json, load_model, load_pack
from wf.paths import packs_dir, repo_root

ROOT = repo_root()
REF = ROOT / "examples" / "ref_waveform" / "model.json"
REVIEW = ROOT / "docs" / "review" / "assets" / "01" / "models"

BASE = {
    "schema_version": "0.2.0", "id": "Mini", "description": "two components",
    "standard": {"name": "sca", "version": "4.1", "profile": "lightweight"},
    "messages": [{"id": "Msg", "version": "1.0.0",
                  "fields": [{"id": "seq", "type": "u32"}, {"id": "data", "type": "bytes", "max_bytes": 16}]}],
    "interfaces": [{"id": "MsgPush", "version": "1.0.0", "style": "push", "message": "Msg"}],
    "components": [
        {"id": "Src", "kind": "application",
         "ports": [{"id": "out", "direction": "uses", "interface": "MsgPush"}],
         "properties": [{"id": "count", "type": "u32", "default": 10, "access": "readwrite"}],
         "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
                              "contexts": [{"id": "main_ctx", "priority": 10, "stack_bytes": 65536}],
                              "timers": [{"id": "tick", "period_us": 1000, "overrun": "skip", "context": "main_ctx"}],
                              "handlers": []}]},
        {"id": "Dst", "kind": "application",
         "ports": [{"id": "inp", "direction": "provides", "interface": "MsgPush"}],
         "properties": [{"id": "seen", "type": "u32", "default": 0, "access": "readonly"}],
         "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
                              "contexts": [{"id": "rx", "priority": 20, "stack_bytes": 65536}],
                              "timers": [], "handlers": [{"port": "inp", "context": "rx"}]}]}],
    "assembly": {"instances": [{"id": "s", "component": "Src"}, {"id": "d", "component": "Dst"}],
                 "connections": [{"id": "c1", "from": "s.out", "to": "d.inp", "class": "data", "queue_depth": 8,
                                  "overflow": "return_full"}]},
    "deployments": [{"id": "host", "board": "host_sim",
                     "placements": [{"instance": "s", "domain": "apu", "implementation": "linux_c"},
                                    {"instance": "d", "domain": "apu", "implementation": "linux_c"}],
                     "bindings": [{"connection": "c1", "transport": "local_queue"}]}],
}


def base() -> dict:
    return copy.deepcopy(BASE)


def comp(model: dict, cid: str) -> dict:
    return next(c for c in model["components"] if c["id"] == cid)


def check(tmp_path: Path, model: dict, deployment: str | None = None, packs: list[Path] | None = None):
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    _, diags = compiler.validate_model_file(path, deployment, packs)
    return diags.items


def errors(items) -> list[tuple[str, str]]:
    return [(d.rule_id, d.path) for d in items if d.severity == "error"]


def rule_ids(items, severity: str = "error") -> list[str]:
    return sorted({d.rule_id for d in items if d.severity == severity})


def rename_port(model: dict, cid: str, old: str, new: str) -> None:
    c = comp(model, cid)
    for port in c["ports"]:
        if port["id"] == old:
            port["id"] = new
    for impl in c["implementations"]:
        for handler in impl.get("handlers", []):
            if handler["port"] == old:
                handler["port"] = new
    inst_ids = {i["id"] for i in model["assembly"]["instances"] if i["component"] == cid}
    for conn in model["assembly"]["connections"]:
        for side in ("from", "to"):
            inst, port = conn[side].split(".")
            if inst in inst_ids and port == old:
                conn[side] = f"{inst}.{new}"


def bind(model: dict, connection: str, transport: str, dep: int = 0) -> None:
    bindings = model["deployments"][dep]["bindings"]
    for binding in bindings:
        if binding["connection"] == connection:
            binding["transport"] = transport
            return
    bindings.append({"connection": connection, "transport": transport})


def add_reply_path(model: dict) -> None:
    """Dst answers Src: d.back -> s.resp (connection c2, local_queue)."""
    comp(model, "Dst")["ports"].append({"id": "back", "direction": "uses", "interface": "MsgPush"})
    src = comp(model, "Src")
    src["ports"].append({"id": "resp", "direction": "provides", "interface": "MsgPush"})
    src["implementations"][0]["handlers"].append({"port": "resp", "context": "main_ctx"})
    model["assembly"]["connections"].append({"id": "c2", "from": "d.back", "to": "s.resp", "class": "data",
                                             "queue_depth": 8, "overflow": "return_full"})
    bind(model, "c2", "local_queue")


def add_second_source(model: dict, inst: str = "s2", port: str = "inp2") -> None:
    """A second Src instance that sends into a second provides port of d (connection c3)."""
    dst = comp(model, "Dst")
    dst["ports"].append({"id": port, "direction": "provides", "interface": "MsgPush"})
    dst["implementations"][0]["handlers"].append({"port": port, "context": "rx"})
    model["assembly"]["instances"].append({"id": inst, "component": "Src"})
    model["assembly"]["connections"].append({"id": "c3", "from": f"{inst}.out", "to": f"d.{port}", "class": "data",
                                             "queue_depth": 8, "overflow": "return_full"})
    model["deployments"][0]["placements"].append({"instance": inst, "domain": "apu", "implementation": "linux_c"})
    bind(model, "c3", "local_queue")


def add_fpga(model: dict) -> None:
    """s -> f (FPGA) -> d over axi_stream."""
    model["components"].append({
        "id": "Fp", "kind": "device",
        "ports": [{"id": "tx", "direction": "provides", "interface": "MsgPush"},
                  {"id": "rx", "direction": "uses", "interface": "MsgPush"}],
        "properties": [{"id": "gain", "type": "u32", "default": 1, "access": "readwrite"}],
        "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]})
    model["assembly"]["instances"].append({"id": "f", "component": "Fp"})
    model["assembly"]["connections"] = [
        {"id": "c1", "from": "s.out", "to": "f.tx", "class": "data", "queue_depth": 8, "overflow": "return_full"},
        {"id": "c2", "from": "f.rx", "to": "d.inp", "class": "data", "queue_depth": 8, "overflow": "return_full"}]
    dep = model["deployments"][0]
    dep["placements"].append({"instance": "f", "domain": "pl", "implementation": "fpga_sv"})
    dep["bindings"] = [{"connection": "c1", "transport": "axi_stream"}, {"connection": "c2", "transport": "axi_stream"}]


def test_base_model_is_clean(tmp_path: Path) -> None:
    assert check(tmp_path, base()) == []


# --------------------------------------------------------------------------- F-01 direct

def test_direct_accepted_into_a_passive_receiver(tmp_path: Path) -> None:
    model = base()
    bind(model, "c1", "direct")         # Dst: no timers, one input, sender with one context
    assert check(tmp_path, model) == []


def test_direct_refused_when_receiver_has_a_timer(tmp_path: Path) -> None:
    model = base()
    bind(model, "c1", "direct")
    comp(model, "Dst")["implementations"][0]["timers"].append(
        {"id": "own", "period_us": 1000, "overrun": "skip", "context": "rx"})
    items = check(tmp_path, model)
    assert errors(items) == [("E-LINK-04", "/deployments/0/bindings/0")]
    assert "timer 'own'" in items[0].message and "thread of the sender 's'" in items[0].message
    assert "local_queue" in items[0].hint


def test_direct_refused_when_another_input_is_queued(tmp_path: Path) -> None:
    model = base()
    add_second_source(model)
    bind(model, "c1", "direct")
    items = check(tmp_path, model)
    assert errors(items) == [("E-LINK-04", "/deployments/0/bindings/0")]
    assert "'c3' (local_queue)" in items[0].message


def test_direct_refused_from_two_senders(tmp_path: Path) -> None:
    model = base()
    add_second_source(model)
    bind(model, "c1", "direct")
    bind(model, "c3", "direct")
    items = check(tmp_path, model)
    assert errors(items) == [("E-LINK-04", "/deployments/0/bindings/0"), ("E-LINK-04", "/deployments/0/bindings/1")]
    assert all("2 instances (s, s2)" in d.message for d in items)


def test_direct_refused_from_a_sender_with_two_contexts(tmp_path: Path) -> None:
    model = base()
    bind(model, "c1", "direct")
    comp(model, "Src")["implementations"][0]["contexts"].append({"id": "aux", "priority": 5, "stack_bytes": 65536})
    items = check(tmp_path, model)
    assert errors(items) == [("E-LINK-04", "/deployments/0/bindings/0")]
    assert "has 2 execution contexts" in items[0].message


def test_direct_cycle_is_refused(tmp_path: Path) -> None:
    model = base()
    add_reply_path(model)
    comp(model, "Src")["implementations"][0]["timers"] = []
    bind(model, "c1", "direct")
    bind(model, "c2", "direct")
    items = check(tmp_path, model)
    assert errors(items) == [("E-LINK-05", "/deployments/0/bindings/0"), ("E-LINK-05", "/deployments/0/bindings/1")]
    assert "(s -> d -> s)" in items[0].message and "local_queue" in items[0].hint


def test_direct_into_the_sending_instance_is_a_cycle(tmp_path: Path) -> None:
    model = base()
    src = comp(model, "Src")
    src["implementations"][0]["timers"] = []
    src["ports"].append({"id": "loop_in", "direction": "provides", "interface": "MsgPush"})
    src["ports"].append({"id": "loop_out", "direction": "uses", "interface": "MsgPush"})
    src["implementations"][0]["handlers"].append({"port": "loop_in", "context": "main_ctx"})
    model["assembly"]["connections"].append({"id": "c2", "from": "s.loop_out", "to": "s.loop_in", "class": "data",
                                             "queue_depth": 8, "overflow": "return_full"})
    bind(model, "c2", "direct")
    assert ("E-LINK-05", "/deployments/0/bindings/1") in errors(check(tmp_path, model))


def test_direct_chain_is_accepted(tmp_path: Path) -> None:
    model = base()                      # s -> d -> e, both direct: everything runs in the thread of s
    comp(model, "Dst")["ports"].append({"id": "back", "direction": "uses", "interface": "MsgPush"})
    model["components"].append({**copy.deepcopy(comp(model, "Dst")), "id": "End",
                                "ports": [{"id": "inp", "direction": "provides", "interface": "MsgPush"}]})
    model["assembly"]["instances"].append({"id": "e", "component": "End"})
    model["assembly"]["connections"].append({"id": "c2", "from": "d.back", "to": "e.inp", "class": "data",
                                             "queue_depth": 8, "overflow": "return_full"})
    model["deployments"][0]["placements"].append({"instance": "e", "domain": "apu", "implementation": "linux_c"})
    bind(model, "c1", "direct")
    bind(model, "c2", "direct")
    assert check(tmp_path, model) == []


def test_direct_diagnostics_without_a_pack(tmp_path: Path) -> None:
    """The helper for the Studio and the agent gives the resolver's verdict for a what-if binding."""
    model = base()
    add_reply_path(model)
    comp(model, "Dst")["implementations"][0]["timers"].append(
        {"id": "own", "period_us": 1000, "overrun": "skip", "context": "rx"})
    assert rules_deploy.direct_diagnostics(model, "host").items == []
    what_if = rules_deploy.direct_diagnostics(model, "host", {"c1": "direct"})
    assert [(d.rule_id, d.path) for d in what_if.items] == [("E-LINK-04", "/deployments/0/bindings/0")]
    bind(model, "c1", "direct")
    assert [d.to_dict() for d in what_if.items] == [d.to_dict() for d in check(tmp_path, model)]
    both = rules_deploy.direct_diagnostics(model, "host", {"c2": "direct"})
    assert sorted({d.rule_id for d in both.items}) == ["E-LINK-04", "E-LINK-05"]
    assert rules_deploy.direct_diagnostics(model, "nosuch").items == []


def test_relay_fixture_keeps_its_direct_connection() -> None:
    _, diags = compiler.validate_model_file(ROOT / "tests" / "native" / "fixtures" / "relay" / "model.json")
    assert diags.items == []


@pytest.mark.skipif(not (REVIEW / "direct_demo.json").is_file(), reason="review assets not present")
def test_reviewer_direct_demo() -> None:
    path = REVIEW / "direct_demo.json"
    assert compiler.validate_model_file(path, "queued")[1].items == []
    half = compiler.validate_model_file(path, "half")[1].items
    assert rule_ids(half) == ["E-LINK-04"]
    both = compiler.validate_model_file(path, "direct")[1].items
    assert rule_ids(both) == ["E-LINK-04", "E-LINK-05"]


# --------------------------------------------------------------------------- names: model level

def _msg_case(m):
    m["messages"].append({"id": "MSG", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})


def _inst_case(m):
    comp(m, "Src")["ports"].append({"id": "out2", "direction": "uses", "interface": "MsgPush", "optional": True})
    m["assembly"]["instances"].append({"id": "D", "component": "Dst"})
    m["assembly"]["connections"].append({"id": "C1", "from": "s.out2", "to": "D.inp", "class": "data",
                                         "queue_depth": 4, "overflow": "return_full"})
    m["deployments"][0]["placements"].append({"instance": "D", "domain": "apu", "implementation": "linux_c"})
    bind(m, "C1", "local_queue")


def _comp_case(m):
    m["components"].append({**copy.deepcopy(comp(m, "Dst")), "id": "DST"})


def _comp_msg_case(m):
    m["messages"].append({"id": "SRC", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})


def _iface_msg_case(m):
    m["interfaces"].append({"id": "MSG", "version": "1.0.0", "style": "push", "message": "Msg"})


def _prop_case(m):
    comp(m, "Src")["properties"].append({"id": "Count", "type": "u32", "default": 1, "access": "readwrite"})


def _port_case(m):
    comp(m, "Src")["ports"].append({"id": "OUT", "direction": "uses", "interface": "MsgPush", "optional": True})


def _field_case(m):
    m["messages"][0]["fields"].append({"id": "Seq", "type": "u8"})


def _field_len(m):
    m["messages"][0]["fields"].append({"id": "data_len", "type": "u16"})


def _timer_port(m):
    comp(m, "Dst")["implementations"][0]["timers"].append(
        {"id": "tick", "period_us": 1000, "overrun": "skip", "context": "rx"})
    rename_port(m, "Dst", "inp", "timer_tick")


def _wf_component(m):
    comp(m, "Dst")["id"] = "wf_thing"
    m["assembly"]["instances"][1]["component"] = "wf_thing"


def _message_int(m):
    m["messages"][0]["id"] = "int"
    m["interfaces"][0]["message"] = "int"


def _message_uint8(m):
    m["messages"][0]["id"] = "uint8_t"
    m["interfaces"][0]["message"] = "uint8_t"


def _component_failed(m):
    comp(m, "Dst")["id"] = "failed"
    m["assembly"]["instances"][1]["component"] = "failed"


def _comp_eq_msg(m):
    comp(m, "Dst")["id"] = "Msg"
    m["assembly"]["instances"][1]["component"] = "Msg"


def _iface_eq_msg(m):
    m["interfaces"][0]["id"] = "Msg"
    for c in m["components"]:
        for port in c["ports"]:
            port["interface"] = "Msg"


def _state_suffix(m):
    m["components"].append({**copy.deepcopy(comp(m, "Dst")), "id": "Dst_state"})


def _msg_vs_component_function(m):
    m["messages"].append({"id": "Src_ops", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})


def _struct_field_class(m):
    comp(m, "Src")["properties"].append({"id": "cfg", "type": "struct", "access": "readwrite",
                                         "fields": [{"id": "class", "type": "u8", "default": 0}]})


def _port_property_clash(m):
    c = comp(m, "Src")              # uses port `get` and property `loan` both give Src_get_loan
    c["ports"].append({"id": "get", "direction": "uses", "interface": "MsgPush", "optional": True})
    c["properties"].append({"id": "loan", "type": "u32", "default": 0, "access": "readwrite"})


NAME_CASES = [
    # (mutation, rule id, path of the diagnostic, text the message must contain)
    (_msg_case, "E-NAME-01", "/messages/1", "message 'MSG' and message 'Msg' differ only in upper and lower case"),
    (_inst_case, "E-NAME-01", "/assembly/instances/2", "instance 'D' and instance 'd'"),
    (_inst_case, "E-NAME-01", "/assembly/connections/1", "connection 'C1' and connection 'c1'"),
    (_comp_case, "E-NAME-01", "/components/2", "component 'DST' and component 'Dst'"),
    (_iface_msg_case, "E-NAME-01", "/interfaces/1", "interface 'MSG' and message 'Msg'"),
    (_prop_case, "E-NAME-01", "/components/0/properties/1", "property 'Count' and property 'count' of component 'Src'"),
    (_field_case, "E-NAME-01", "/messages/0/fields/2", "field 'Seq' and field 'seq' of message 'Msg'"),
    (lambda m: rename_port(m, "Dst", "inp", "default"), "E-NAME-02", "/components/1/ports/0", "port 'default' of component 'Dst' is a reserved word in C or C++"),
    (_message_int, "E-NAME-02", "/messages/0", "message 'int' is a reserved word"),
    (lambda m: m["messages"][0]["fields"].append({"id": "class", "type": "u8"}), "E-NAME-02",
     "/messages/0/fields/2", "field 'class' of message 'Msg' is a reserved word"),
    (lambda m: comp(m, "Src")["properties"].append({"id": "new", "type": "u8", "default": 0, "access": "readwrite"}),
     "E-NAME-02", "/components/0/properties/1", "property 'new' of component 'Src' is a reserved word"),
    (_struct_field_class, "E-NAME-02", "/components/0/properties/1/fields/0", "field 'class' of property 'cfg' of component 'Src'"),
    (_message_uint8, "E-NAME-02", "/messages/0", "C standard headers"),
    (_component_failed, "E-NAME-02", "/components/1", "the generated code uses itself"),
    (_wf_component, "E-NAME-03", "/components/1", "starts with 'wf_'"),
    (lambda m: rename_port(m, "Dst", "inp", "WF_in"), "E-NAME-03", "/components/1/ports/0", "starts with 'wf_'"),
    (_field_len, "E-NAME-04", "/messages/0/fields/2", "the member 'data_len' of the generated C struct"),
    (lambda m: rename_port(m, "Dst", "inp", "initialize"), "E-NAME-04", "/components/1/ports/0",
     "provides port 'initialize' and life-cycle hook 'initialize' both generate the C name 'Dst_on_initialize'"),
    (lambda m: rename_port(m, "Dst", "inp", "stop"), "E-NAME-04", "/components/1/ports/0", "'Dst_on_stop'"),
    (_timer_port, "E-NAME-04", "/components/1/implementations/0/timers/0", "'Dst_on_timer_tick'"),
    (_port_property_clash, "E-NAME-04", "/components/0/properties/1", "'Src_get_loan'"),
    (_comp_eq_msg, "E-NAME-05", "/messages/0", "message 'Msg' and component 'Msg' both generate the C name 'Msg'"),
    (_iface_eq_msg, "E-NAME-05", "/interfaces/0", "interface 'Msg' and message 'Msg' have the same id"),
    (_state_suffix, "E-NAME-05", "/components/2", "the C name 'Dst_state'"),
    (_msg_vs_component_function, "E-NAME-05", "/messages/1", "the C name 'Src_ops'"),
]


@pytest.mark.parametrize("mutate,rule,path,text", NAME_CASES, ids=[f"{c[1]}-{i}" for i, c in enumerate(NAME_CASES)])
def test_name_rules(tmp_path: Path, mutate, rule: str, path: str, text: str) -> None:
    model = base()
    mutate(model)
    items = check(tmp_path, model)
    hits = [d for d in items if d.rule_id == rule and d.path == path]
    assert hits, [d.format() for d in items]
    assert any(text in d.message for d in hits), [d.message for d in hits]
    assert all(d.severity == "error" and d.hint for d in hits)
    assert all(d.rule_id.startswith(("E-NAME-", "E-VALUE-")) for d in items if d.severity == "error"), \
        [d.format() for d in items]


def test_all_name_errors_are_reported_in_one_pass(tmp_path: Path) -> None:
    model = base()
    rename_port(model, "Dst", "inp", "default")
    model["messages"][0]["fields"].append({"id": "class", "type": "u8"})
    model["messages"][0]["fields"].append({"id": "data_len", "type": "u16"})
    comp(model, "Src")["properties"].append({"id": "wf_x", "type": "u8", "default": 0, "access": "readwrite"})
    model["components"].append({**copy.deepcopy(comp(model, "Dst")), "id": "Dst_state"})
    assert rule_ids(check(tmp_path, model)) == ["E-NAME-02", "E-NAME-03", "E-NAME-04", "E-NAME-05"]


def test_names_that_build_today_stay_legal(tmp_path: Path) -> None:
    model = base()
    rename_port(model, "Dst", "inp", "in")              # an IDL keyword; the SCA backend escapes it
    dst = comp(model, "Dst")
    for pid in ("state", "app", "id", "ops", "properties", "of"):
        dst["properties"].append({"id": pid, "type": "u32", "default": 0, "access": "readwrite"})
    model["messages"][0]["fields"] += [{"id": name, "type": "u8"} for name in ("out", "string", "module", "any")]
    model["id"] = "Src"                                 # model id equal to a component id
    model["assembly"]["instances"][0]["id"] = "wf"      # legal unless a context is named io and the process has ingress
    model["assembly"]["connections"][0]["from"] = "wf.out"
    model["deployments"][0]["placements"][0]["instance"] = "wf"
    assert check(tmp_path, model) == []


def test_reserved_words_match_the_native_generator() -> None:
    view = pytest.importorskip("wf.generators.native.view")
    assert rules_names.C_RESERVED == view.C_RESERVED
    assert rules_names.FLT_MAX == view.FLT_MAX


def _generator_refuses(model_path: Path, deployment: str) -> bool:
    view = pytest.importorskip("wf.generators.native.view")
    diags = Diagnostics()
    model = load_model(model_path, diags)
    dep = next(d for d in model["deployments"] if d["id"] == deployment)
    pack = load_pack(dep["board"], diags)
    # The IR as it was before these rules: the hooks switched off.
    saved = resolve_module.check_model_names, resolve_module.check_deployment
    resolve_module.check_model_names = lambda *a, **k: None
    resolve_module.check_deployment = lambda *a, **k: None
    try:
        ir = resolve_module.resolve(model, deployment, pack, Diagnostics())
    finally:
        resolve_module.check_model_names, resolve_module.check_deployment = saved
    assert ir is not None
    try:
        view.build(ir)
    except view.NativeGenerationError:
        return True
    return False


GENERATOR_CASES = [c for c in NAME_CASES if c[0] not in (
    # refused by the C compiler, by CMake or by an IDL compiler, not by the generator itself
    _msg_case, _inst_case, _comp_case, _iface_msg_case, _field_case,
    _message_uint8, _component_failed, _iface_eq_msg, _state_suffix, _msg_vs_component_function)]


@pytest.mark.parametrize("mutate", [c[0] for c in GENERATOR_CASES], ids=[c[3][:40] for c in GENERATOR_CASES])
def test_every_generator_refusal_is_a_validation_error(tmp_path: Path, mutate) -> None:
    """The cases the native generator refuses late (E-GEN-01) are refused by `wf validate`."""
    model = base()
    mutate(model)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    assert _generator_refuses(path, "host")
    assert compiler.validate_model_file(path)[1].has_errors


# --------------------------------------------------------------------------- names: per deployment

def test_process_id_equal_to_a_build_target(tmp_path: Path) -> None:
    model = base()
    model["deployments"][0]["placements"][0]["process"] = "gen_common"
    model["deployments"][0]["placements"][1]["process"] = "runtime"
    bind(model, "c1", "shm_ring")
    items = check(tmp_path, model)
    assert errors(items) == [("E-NAME-06", "/deployments/0/placements/0"), ("E-NAME-06", "/deployments/0/placements/1")]
    assert "'wf_gen_common'" in items[0].message and "'wf_runtime'" in items[1].message


@pytest.mark.parametrize("process", ["gen_test", "heap_guard", "platform_posix", "sca_adapters", "component_Dst_linux_c"])
def test_other_fixed_build_targets(tmp_path: Path, process: str) -> None:
    model = base()
    for placement in model["deployments"][0]["placements"]:
        placement["process"] = process
    assert rule_ids(check(tmp_path, model)) == ["E-NAME-06"]


def test_fixed_build_targets_cover_the_cmake_template() -> None:
    import re
    template = (ROOT / "host" / "wf" / "generators" / "native" / "templates" / "CMakeLists.txt.j2").read_text()
    runtime = (ROOT / "runtime" / "CMakeLists.txt").read_text()
    fixed = set(re.findall(r"add_(?:library|executable)\(wf_([A-Za-z0-9_]+)", template + runtime))
    fixed.discard("component_")         # wf_component_<Component>_<implementation>: added per model by the rule
    assert fixed and fixed <= set(rules_names.FIXED_BUILD_TARGETS), fixed - set(rules_names.FIXED_BUILD_TARGETS)


def test_process_ids_that_differ_only_in_case(tmp_path: Path) -> None:
    model = base()
    model["deployments"][0]["placements"][0]["process"] = "Main"
    model["deployments"][0]["placements"][1]["process"] = "main"
    bind(model, "c1", "shm_ring")
    items = check(tmp_path, model)
    assert [(d.rule_id, d.severity, d.path) for d in items] == [("W-NAME-01", "warning", "/deployments/0/placements/1")]


def _timer_case(m):
    comp(m, "Src")["implementations"][0]["timers"].append(
        {"id": "Tick", "period_us": 1000, "overrun": "skip", "context": "main_ctx"})


def _context_case(m):
    comp(m, "Src")["implementations"][0]["contexts"].append({"id": "Main_ctx", "priority": 5, "stack_bytes": 65536})


def _impl_case(m):
    c = comp(m, "Src")
    c["implementations"].append({**copy.deepcopy(c["implementations"][0]), "id": "Linux_C"})


@pytest.mark.parametrize("mutate,path", [
    (_comp_msg_case, "/components/0"), (_port_case, "/components/0/ports/1"),
    (_timer_case, "/components/0/implementations/0/timers/1"),
    (_context_case, "/components/0/implementations/0/contexts/1"), (_impl_case, "/components/0/implementations/1"),
], ids=["component-message", "port", "timer", "context", "implementation"])
def test_case_only_differences_that_still_build_are_warnings(tmp_path: Path, mutate, path: str) -> None:
    model = base()
    mutate(model)
    items = check(tmp_path, model)
    assert [(d.rule_id, d.severity, d.path) for d in items] == [("W-NAME-01", "warning", path)]
    assert "differ only in upper and lower case" in items[0].message


def test_fpga_only_component_is_not_held_to_c_names(tmp_path: Path) -> None:
    """No C is generated for an FPGA-only component; the FPGA backend prefixes its ids."""
    model = base()
    add_fpga(model)
    fp = comp(model, "Fp")
    fp["ports"][0]["id"] = "default"
    model["assembly"]["connections"][0]["to"] = "f.default"
    fp["properties"] += [{"id": name, "type": "u8", "default": 0, "access": "readwrite"} for name in ("new", "class")]
    assert [d for d in check(tmp_path, model) if d.severity != "info"] == []
    fp["id"] = "int"                                   # the component id itself is still checked
    model["assembly"]["instances"][2]["component"] = "int"
    assert errors(check(tmp_path, model)) == [("E-NAME-02", "/components/2")]


def test_port_case_is_an_error_on_an_fpga_component(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    comp(model, "Fp")["ports"].append({"id": "TX", "direction": "provides", "interface": "MsgPush", "optional": True})
    assert errors(check(tmp_path, model)) == [("E-NAME-01", "/components/2/ports/2")]


def test_context_variables_of_two_instances_collide(tmp_path: Path) -> None:
    model = base()                      # instance a_b with context c, instance a with context b_c: ctx_a_b_c twice
    comp(model, "Src")["implementations"][0]["contexts"][0]["id"] = "c"
    comp(model, "Src")["implementations"][0]["timers"][0]["context"] = "c"
    comp(model, "Dst")["implementations"][0]["contexts"][0]["id"] = "b_c"
    comp(model, "Dst")["implementations"][0]["handlers"][0]["context"] = "b_c"
    model["assembly"]["instances"] = [{"id": "a_b", "component": "Src"}, {"id": "a", "component": "Dst"}]
    model["assembly"]["connections"][0].update({"from": "a_b.out", "to": "a.inp"})
    model["deployments"][0]["placements"][0]["instance"] = "a_b"
    model["deployments"][0]["placements"][1]["instance"] = "a"
    items = check(tmp_path, model)
    assert errors(items) == [("E-NAME-07", "/deployments/0/placements/1")]
    assert "'ctx_a_b_c'" in items[0].message
    model["deployments"][0]["placements"][1]["process"] = "other"      # in two processes there is no clash
    bind(model, "c1", "shm_ring")
    assert check(tmp_path, model) == []


def test_instance_wf_with_context_io_and_an_inter_process_input(tmp_path: Path) -> None:
    model = base()
    comp(model, "Dst")["implementations"][0]["contexts"][0]["id"] = "io"
    comp(model, "Dst")["implementations"][0]["handlers"][0]["context"] = "io"
    model["assembly"]["instances"][1]["id"] = "wf"
    model["assembly"]["connections"][0]["to"] = "wf.inp"
    model["deployments"][0]["placements"][1].update({"instance": "wf", "process": "p2"})
    bind(model, "c1", "shm_ring")
    items = check(tmp_path, model)
    assert errors(items) == [("E-NAME-07", "/deployments/0/placements/1")]
    assert "'ctx_wf_io'" in items[0].message
    del model["deployments"][0]["placements"][1]["process"]            # one process: no I/O context, no clash
    bind(model, "c1", "local_queue")
    assert check(tmp_path, model) == []


def test_assembly_variable_equal_to_a_type_name(tmp_path: Path) -> None:
    model = base()
    model["messages"].append({"id": "inst_d", "version": "1.0.0", "fields": [{"id": "v", "type": "u8"}]})
    items = check(tmp_path, model)
    assert errors(items) == [("E-NAME-07", "/deployments/0/placements/1")]
    assert "'inst_d'" in items[0].message and "message 'inst_d'" in items[0].message


def test_two_implementations_of_one_component_in_one_process(tmp_path: Path) -> None:
    model = base()
    dst = comp(model, "Dst")
    dst["implementations"].append({**copy.deepcopy(dst["implementations"][0]), "id": "alt_c"})
    add_second_source(model)
    model["assembly"]["instances"].append({"id": "d2", "component": "Dst"})
    model["assembly"]["connections"][1]["to"] = "d2.inp"
    dst["ports"] = dst["ports"][:1]
    for impl in dst["implementations"]:
        impl["handlers"] = impl["handlers"][:1]
    model["deployments"][0]["placements"].append({"instance": "d2", "domain": "apu", "implementation": "alt_c"})
    items = check(tmp_path, model)
    assert errors(items) == [("E-DEP-07", "/deployments/0/placements/3")]
    assert "'linux_c' (instance 'd')" in items[0].message and "'alt_c' (instance 'd2')" in items[0].message
    model["deployments"][0]["placements"][3]["process"] = "second"
    bind(model, "c3", "shm_ring")
    assert check(tmp_path, model) == []


def test_poll_us_must_be_a_positive_integer(tmp_path: Path) -> None:
    model = base()
    model["deployments"][0]["placements"][1]["process"] = "p2"
    model["deployments"][0]["bindings"][0] = {"connection": "c1", "transport": "shm_ring", "config": {"poll_us": 0}}
    assert errors(check(tmp_path, model)) == [("E-LINK-06", "/deployments/0/bindings/0/config/poll_us")]
    model["deployments"][0]["bindings"][0]["config"]["poll_us"] = 250
    assert check(tmp_path, model) == []


# --------------------------------------------------------------------------- values

def test_f32_default_that_does_not_fit(tmp_path: Path) -> None:
    model = base()
    comp(model, "Src")["properties"].append({"id": "gain", "type": "f32", "default": 1e39, "access": "readwrite"})
    items = check(tmp_path, model)
    assert errors(items) == [("E-VALUE-02", "/components/0/properties/1/default")]
    assert "does not fit the type f32" in items[0].message


def test_f32_override_sequence_and_range(tmp_path: Path) -> None:
    model = base()
    props = comp(model, "Src")["properties"]
    props.append({"id": "gain", "type": "f32", "default": 1.0, "access": "readwrite", "range": {"min": 0, "max": 1e39}})
    props.append({"id": "taps", "type": "sequence", "elem": "f32", "max_count": 4, "default": [0.5, -4e38],
                  "access": "readwrite"})
    props.append({"id": "big", "type": "f64", "default": 10 ** 400, "access": "readwrite"})
    model["assembly"]["instances"][0]["properties"] = {"gain": -1e39}
    got = [e for e in errors(check(tmp_path, model)) if e[0] == "E-VALUE-02"]
    assert got == [("E-VALUE-02", "/assembly/instances/0/properties/gain"),
                   ("E-VALUE-02", "/components/0/properties/1/range/max"),
                   ("E-VALUE-02", "/components/0/properties/2/default/1"),
                   ("E-VALUE-02", "/components/0/properties/3/default")]


def test_nan_and_infinity_are_refused_at_parse(tmp_path: Path) -> None:
    for literal in ("NaN", "Infinity", "-Infinity"):
        text = json.dumps(base()).replace('"default": 10', f'"default": {literal}')
        path = tmp_path / "model.json"
        path.write_text(text)
        _, diags = compiler.validate_model_file(path)
        assert [(d.rule_id, d.path) for d in diags.items] == [("E-PARSE-01", "/")]
        assert "is not a JSON number" in diags.items[0].message
        with pytest.raises(ValueError):
            load_json(path)


def test_non_finite_value_in_a_model_built_in_memory() -> None:
    model = base()
    comp(model, "Src")["properties"].append({"id": "gain", "type": "f64", "default": float("nan"), "access": "readwrite"})
    diags = Diagnostics()
    resolve_module.validate(model, diags)
    assert ("E-VALUE-01", "/components/0/properties/1/default") in errors(diags.items)


# --------------------------------------------------------------------------- parse (F-16, F-33)

def test_deep_nesting_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "deep.json"
    path.write_text("[" * 100000 + "]" * 100000)
    _, diags = compiler.validate_model_file(path)
    assert [d.rule_id for d in diags.items] == ["E-PARSE-01"]
    assert "nested too deeply" in diags.items[0].message


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(base()).encode("utf-8"))
    model, diags = compiler.validate_model_file(path)
    assert model is not None and diags.items == []


@pytest.mark.parametrize("content,text", [
    (b"", "the file is empty"),
    (b"hello", "not valid JSON at line 1, column 1"),
    ("{}".encode("utf-16"), "encoded as UTF-16; save it as UTF-8"),
    (b'{"a": "\x80"}', "not UTF-8 text"),
])
def test_plain_parse_messages(tmp_path: Path, content: bytes, text: str) -> None:
    path = tmp_path / "model.json"
    path.write_bytes(content)
    _, diags = compiler.validate_model_file(path)
    assert [d.rule_id for d in diags.items] == ["E-PARSE-01"]
    assert text in diags.items[0].message
    assert "Errno" not in diags.items[0].message and "codec" not in diags.items[0].message


def test_missing_file_and_directory(tmp_path: Path) -> None:
    _, diags = compiler.validate_model_file(tmp_path / "nosuch.json")
    assert "file not found" in diags.items[0].message and "Errno" not in diags.items[0].message
    _, diags = compiler.validate_model_file(tmp_path)
    assert "is a directory, not a file" in diags.items[0].message and "Errno" not in diags.items[0].message


# --------------------------------------------------------------------------- F-14, F-32

def test_validate_reports_every_deployment(tmp_path: Path) -> None:
    model = base()
    for dep_id, transport in (("h2", "shm_ring"), ("h3", "local_queue"), ("h4", "unix_socket")):
        dep = copy.deepcopy(model["deployments"][0])
        dep["id"] = dep_id
        dep["bindings"][0]["transport"] = transport
        model["deployments"].append(dep)
    model["deployments"][0]["bindings"] = []
    assert errors(check(tmp_path, model)) == [("E-DEP-05", "/deployments/0"),
                                              ("E-LINK-01", "/deployments/3/bindings/0"),
                                              ("E-LINK-02", "/deployments/1/bindings/0")]
    irs = {d["id"]: compiler.compile_file(tmp_path / "model.json", d["id"])[0] for d in model["deployments"]}
    assert [k for k, ir in irs.items() if ir is not None] == ["h3"]


def test_plan_ir_judges_a_deployment_on_its_own(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(base()))
    diags = Diagnostics()
    model = load_model(path, diags)
    diags.error("E-DEP-05", "/deployments/9", "an error of another deployment")
    assert compiler.plan_ir(model, "host", diags) is not None


def test_diagnostics_sort_numeric_path_segments_as_numbers() -> None:
    diags = Diagnostics()
    for index in (10, 2, 1, 11):
        diags.error("E-LINK-01", f"/deployments/0/bindings/{index}", "x")
    diags.error("E-LINK-01", "/deployments/0", "x")
    diags.error("E-LINK-01", "/deployments/0/bindings/2/config", "x")
    assert [d.path for d in diags.items] == [
        "/deployments/0", "/deployments/0/bindings/1", "/deployments/0/bindings/2",
        "/deployments/0/bindings/2/config", "/deployments/0/bindings/10", "/deployments/0/bindings/11"]


# --------------------------------------------------------------------------- FPGA and software-less deployments

def test_fpga_base_is_clean(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    assert [d for d in check(tmp_path, model) if d.severity != "info"] == []


def test_deployment_without_software_is_a_warning(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    model["components"] = [c for c in model["components"] if c["id"] == "Fp"]
    model["components"][0]["ports"] = []
    model["assembly"] = {"instances": [{"id": "f", "component": "Fp"}], "connections": []}
    model["deployments"][0].update(placements=[{"instance": "f", "domain": "pl", "implementation": "fpga_sv"}],
                                   bindings=[])
    items = check(tmp_path, model)
    assert [(d.rule_id, d.severity, d.path) for d in items if d.severity != "info"] == [
        ("W-DEP-01", "warning", "/deployments/0")]
    assert "'wf build', 'wf run' and 'wf test' have nothing to build or start" in items[0].message
    assert compiler.compile_file(tmp_path / "model.json", "host")[0] is not None     # generation still works


def test_fpga_instances_in_two_processes(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    model["assembly"]["instances"].append({"id": "g", "component": "Fp"})
    for port in comp(model, "Fp")["ports"]:
        port["optional"] = True
    model["deployments"][0]["placements"].append(
        {"instance": "g", "domain": "pl", "implementation": "fpga_sv", "process": "pl_two"})
    items = check(tmp_path, model)
    assert errors(items) == [("E-FPGA-02", "/deployments/0/placements/3")]
    assert "one programmable-logic top level" in items[0].message


def test_fan_in_to_an_fpga_port(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    model["assembly"]["instances"].append({"id": "s2", "component": "Src"})
    model["assembly"]["connections"].append({"id": "c3", "from": "s2.out", "to": "f.tx", "class": "data",
                                             "queue_depth": 8, "overflow": "return_full"})
    model["deployments"][0]["placements"].append({"instance": "s2", "domain": "apu", "implementation": "linux_c"})
    bind(model, "c3", "axi_stream")
    items = check(tmp_path, model)
    assert errors(items) == [("E-FPGA-04", "/deployments/0/bindings/2")]
    assert "'f.tx'" in items[0].message and "c1, c3" in items[0].message


def _pack_copy(tmp_path: Path, change) -> list[Path]:
    pack = json.loads((packs_dir() / "boards" / "host_sim.json").read_text())
    change(pack)
    folder = tmp_path / "packs"
    folder.mkdir()
    (folder / "host_sim.json").write_text(json.dumps(pack))
    return [folder]


def test_register_map_larger_than_the_axi_lite_window(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    comp(model, "Fp")["properties"] += [{"id": f"p{i}", "type": "u64", "default": 0, "access": "readwrite"}
                                        for i in range(8)]
    packs = _pack_copy(tmp_path, lambda p: p["fpga"].update(axi_lite_addr_bits=6))
    items = check(tmp_path, model, packs=packs)
    assert errors(items) == [("E-FPGA-03", "/deployments/0/placements/2")]
    assert "needs 84 bytes" in items[0].message and "64 bytes" in items[0].message
    fpga_model = pytest.importorskip("wf.generators.fpga.model")       # the limit the backend enforces
    assert fpga_model.PROP_BASE == rules_deploy._FPGA_PROP_BASE and fpga_model.REG_BYTES == rules_deploy._FPGA_REG_BYTES


def test_pack_without_fpga_bus_widths(tmp_path: Path) -> None:
    model = base()
    add_fpga(model)
    packs = _pack_copy(tmp_path, lambda p: p["fpga"].pop("axi_lite_addr_bits"))
    items = check(tmp_path, model, packs=packs)
    if any(d.rule_id == "E-SCHEMA-02" for d in items):
        pytest.skip("the pack schema requires the key")
    assert errors(items) == [("E-FPGA-01", "/deployments/0")]


@pytest.mark.parametrize("build_case", ["two_processes", "fan_in", "window"])
def test_fpga_rules_mirror_the_backend(tmp_path: Path, build_case: str) -> None:
    """Each E-FPGA rule stands for a refusal of wf.generators.fpga.model.build."""
    fpga_model = pytest.importorskip("wf.generators.fpga.model")
    model = base()
    add_fpga(model)
    packs = None
    if build_case == "two_processes":
        model["assembly"]["instances"].append({"id": "g", "component": "Fp"})
        for port in comp(model, "Fp")["ports"]:
            port["optional"] = True
        model["deployments"][0]["placements"].append(
            {"instance": "g", "domain": "pl", "implementation": "fpga_sv", "process": "pl_two"})
    elif build_case == "fan_in":
        model["assembly"]["instances"].append({"id": "s2", "component": "Src"})
        model["assembly"]["connections"].append({"id": "c3", "from": "s2.out", "to": "f.tx", "class": "data",
                                                 "queue_depth": 8, "overflow": "return_full"})
        model["deployments"][0]["placements"].append({"instance": "s2", "domain": "apu", "implementation": "linux_c"})
        bind(model, "c3", "axi_stream")
    else:
        comp(model, "Fp")["properties"] += [{"id": f"p{i}", "type": "u64", "default": 0, "access": "readwrite"}
                                            for i in range(8)]
        packs = _pack_copy(tmp_path, lambda p: p["fpga"].update(axi_lite_addr_bits=6))
    diags = Diagnostics()
    pack = load_pack("host_sim", diags, packs)
    saved = resolve_module.check_deployment
    resolve_module.check_deployment = lambda *a, **k: None
    try:
        ir = resolve_module.resolve(model, "host", pack, diags)
    finally:
        resolve_module.check_deployment = saved
    assert ir is not None
    with pytest.raises(fpga_model.FpgaBackendError):
        fpga_model.build(ir)
    assert any(rule.startswith("E-FPGA-") for rule in rule_ids(check(tmp_path, model, packs=packs)))


# --------------------------------------------------------------------------- affinity (F-28)

def test_affinity_outside_the_cpus_of_the_domain(tmp_path: Path) -> None:
    model = base()
    comp(model, "Dst")["implementations"][0]["contexts"][0]["affinity"] = [1, 255, 7]
    comp(model, "Src")["implementations"][0]["contexts"][0]["affinity"] = [0, 3]
    items = check(tmp_path, model)
    assert [(d.rule_id, d.severity, d.path) for d in items] == [("W-EXEC-01", "warning", "/deployments/0/placements/1")]
    assert "CPU 7, 255" in items[0].message and "CPUs 0 to 3" in items[0].message


def test_affinity_is_not_judged_without_a_cpu_count(tmp_path: Path) -> None:
    model = base()
    comp(model, "Dst")["implementations"][0]["contexts"][0]["affinity"] = [200]

    def drop_cores(pack: dict) -> None:
        for domain in pack["domains"]:
            domain.pop("cores", None)
    items = check(tmp_path, model, packs=_pack_copy(tmp_path, drop_cores))
    if any(d.rule_id == "E-SCHEMA-02" for d in items):
        pytest.skip("the pack schema requires 'cores'")
    assert [d for d in items if d.rule_id == "W-EXEC-01"] == []


# --------------------------------------------------------------------------- nothing changes for valid models

def _all_models() -> list[Path]:
    found = [REF, ROOT / "tests" / "native" / "fixtures" / "relay" / "model.json",
             ROOT / "tests" / "sca" / "fixtures" / "native_model.json",
             ROOT / "tests" / "core" / "fixtures" / "lowering_waveform" / "model.json"]
    found += sorted((ROOT / "examples").glob("*/model.json"))
    return [p for p in dict.fromkeys(found) if p.is_file()]


@pytest.mark.parametrize("path", _all_models(), ids=lambda p: str(p.relative_to(ROOT)))
def test_existing_models_get_no_new_diagnostic(path: Path) -> None:
    _, diags = compiler.validate_model_file(path)
    new = [d.format() for d in diags.items
           if d.rule_id.startswith(("E-NAME-", "E-VALUE-", "E-FPGA-", "W-DEP-", "W-EXEC-"))
           or d.rule_id in ("E-LINK-04", "E-LINK-05", "E-LINK-06", "E-DEP-07")]
    assert new == []
    assert not diags.has_errors


def test_library_templates_get_no_new_diagnostic(tmp_path: Path) -> None:
    templates = sorted((ROOT / "library" / "templates").glob("*.json"))
    if not templates:
        pytest.skip("no library templates")
    for template in templates:
        doc = json.loads(template.read_text())
        if "model" not in doc:
            continue                    # a template that points to examples/<name>; covered by _all_models()
        model = doc["model"]
        items = check(tmp_path, model)
        assert [d.format() for d in items if d.severity == "error"] == [], template.name
        assert [d.format() for d in items if d.rule_id.startswith(("W-DEP-", "W-EXEC-"))] == [], template.name


@pytest.mark.parametrize("deployment", ["host_linux", "host_split", "host_full", "zcu102"])
def test_rules_do_not_change_the_ir_of_the_reference_waveform(deployment: str) -> None:
    with_rules, diags = compiler.compile_file(REF, deployment)
    assert with_rules is not None and not diags.has_errors
    saved = resolve_module.check_model_names, resolve_module.check_deployment
    resolve_module.check_model_names = lambda *a, **k: None
    resolve_module.check_deployment = lambda *a, **k: None
    try:
        without_rules, _ = compiler.compile_file(REF, deployment)
    finally:
        resolve_module.check_model_names, resolve_module.check_deployment = saved
    assert with_rules == without_rules
    assert with_rules["ir_digest"] == without_rules["ir_digest"]


# --------------------------------------------------------------------------- the reviewer's case models

REVIEW_EXPECTED = {
    # case model: rule ids `wf validate` must report as errors (all deployments)
    "n01_port_default": ["E-NAME-02"], "n03_msg_case": ["E-NAME-01"], "n04_inst_case": ["E-NAME-01"],
    "n05_field_len_clash": ["E-NAME-04"], "n06_port_initialize": ["E-NAME-04"],
    "n07_port_timer_clash": ["E-NAME-04"], "n08_component_wf_prefix": ["E-NAME-03"],
    "n09_message_int": ["E-NAME-02"], "n10_field_class": ["E-NAME-02"], "n11_comp_eq_msg": ["E-NAME-05"],
    "n12_proc_names": ["E-NAME-06"], "n13_proc_gen_test": ["E-NAME-06"], "n14_inst_wf_io": ["E-NAME-07"],
    "n15_ctx_var_clash": ["E-NAME-07"], "n18_iface_eq_msg": ["E-NAME-05"], "n21_comp_state_suffix": ["E-NAME-05"],
    "c13_nan_default": ["E-PARSE-01"], "c13b_nan_f64": ["E-PARSE-01"], "c14_f32_overflow": ["E-VALUE-02"],
    "r15_two_impls_one_process": ["E-DEP-07"], "tacnet_case_collision": ["E-NAME-01"],
    "c33_binding_errors": ["E-DEP-05", "E-LINK-01", "E-LINK-02"],
}
REVIEW_STILL_VALID = [
    "n00_base", "n02_port_in", "n17_idl_keywords", "n19_model_eq_comp", "n20_prop_names", "n22_macro_clash",
    "n23_long_unix_socket", "n24_long_shm", "policy_demo", "c06_utf8_bom",
    "f01_fpga_base", "f02_fpga_sv_keywords", "f03_fpga_prop_types", "f04_fpga_control_axi_lite",
    "f05_fpga_two_instances", "f06_fpga_no_ports", "f07_fpga_only",
    "r03_stack_1024_linux", "r04_queue_65535_big", "r05_timer_1us", "r06_prio_affinity", "r07_huge_message",
    "r07b_64k_message_shm", "r08_wide", "r10_empty_component", "r12_optional_unconnected", "r14_all_rtos",
    "r16_two_impls_two_processes", "r17_no_application", "r18_cpp_language",
]
needs_review_assets = pytest.mark.skipif(not REVIEW.is_dir(), reason="review assets not present")


@needs_review_assets
@pytest.mark.parametrize("case", sorted(REVIEW_EXPECTED))
def test_reviewer_cases_are_refused_by_validate(case: str) -> None:
    _, diags = compiler.validate_model_file(REVIEW / f"{case}.json")
    assert rule_ids(diags.items) == REVIEW_EXPECTED[case], [d.format() for d in diags.items]


@needs_review_assets
@pytest.mark.parametrize("case", REVIEW_STILL_VALID)
def test_reviewer_cases_that_build_still_validate(case: str) -> None:
    _, diags = compiler.validate_model_file(REVIEW / f"{case}.json")
    assert not diags.has_errors, [d.format() for d in diags.items if d.severity == "error"]


@needs_review_assets
def test_validate_cli_reports_errors_of_all_deployments_f14() -> None:
    """F-14: `wf validate` without --deployment reports every deployment's errors, exit 2."""
    import os
    import subprocess
    import sys
    env = dict(os.environ, PYTHONPATH=str(ROOT / "host"), PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run([sys.executable, "-m", "wf", "validate", str(REVIEW / "c33_binding_errors.json")],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 2, out
    for index in range(4):
        assert f"/deployments/{index}" in out, out
    assert "/deployments/2: connection 'c1' has no transport binding" in out


@needs_review_assets
def test_reviewer_warning_cases() -> None:
    assert rule_ids(compiler.validate_model_file(REVIEW / "f07_fpga_only.json")[1].items, "warning") == ["W-DEP-01"]
    assert rule_ids(compiler.validate_model_file(REVIEW / "r06_prio_affinity.json")[1].items, "warning") == ["W-EXEC-01"]
