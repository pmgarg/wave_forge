"""Tests for interface lowering: request/reply and operations interfaces become push connections.

Covers the pure transform (wf.lower), the loader and resolver integration, the source-level
rules E-IFACE-01 .. E-IFACE-10, the unchanged output for push-only models, and an end-to-end
build and run of the fixture waveform under tests/core/fixtures/lowering_waveform.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import compiler, lower, resolve as resolver
from wf.diagnostics import Diagnostics
from wf.model import digest, load_json, load_model, load_model_source, load_pack, validate_model_schema
from wf.paths import repo_root

REPO = repo_root()
REF = REPO / "examples" / "ref_waveform" / "model.json"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "lowering_waveform"
FIX = FIXTURE / "model.json"
ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
REF_DEPLOYMENTS = ["host_linux", "host_split", "host_full", "zcu102"]


@pytest.fixture()
def src() -> dict:
    return json.loads(FIX.read_text())


def _lower(model: dict) -> tuple[dict | None, Diagnostics]:
    diags = Diagnostics()
    return lower.lower_model(model, diags), diags


def _diags(tmp_path: Path, model: dict, deployment: str | None = None) -> Diagnostics:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    return compiler.validate_model_file(path, deployment)[1]


def _errors(tmp_path: Path, model: dict, deployment: str | None = None) -> list[str]:
    return [d.rule_id for d in _diags(tmp_path, model, deployment).items if d.severity == "error"]


def _component(model: dict, comp_id: str) -> dict:
    return next(c for c in model["components"] if c["id"] == comp_id)


def _interface(model: dict, iface_id: str) -> dict:
    return next(i for i in model["interfaces"] if i["id"] == iface_id)


def _connection(model: dict, conn_id: str) -> dict:
    return next(c for c in model["assembly"]["connections"] if c["id"] == conn_id)


# --------------------------------------------------------------------------- push-only models are untouched

def test_push_only_model_is_returned_as_the_same_object() -> None:
    model = load_json(REF)
    before = copy.deepcopy(model)
    lowered, diags = _lower(model)
    assert lowered is model and model == before
    assert not diags.items
    assert not lower.needs_lowering(model) and not lower.is_lowered(model)


def test_loader_returns_a_push_only_model_as_written() -> None:
    diags = Diagnostics()
    assert load_model(REF, diags) == load_json(REF) == load_model_source(REF, Diagnostics())
    assert not diags.items


@pytest.mark.parametrize("deployment", REF_DEPLOYMENTS)
def test_reference_ir_is_the_same_with_and_without_lowering(deployment: str) -> None:
    """The IR of a push-only model is exactly what the resolver produces without the lowering step."""
    model = load_json(REF)
    pack = load_pack(next(d for d in model["deployments"] if d["id"] == deployment)["board"], Diagnostics())
    plain = resolver._resolve_lowered(model, deployment, pack, Diagnostics())
    ir, diags = compiler.compile_file(REF, deployment)
    assert ir is not None and not diags.has_errors
    assert json.dumps(ir) == json.dumps(plain)
    assert ir["ir_digest"] == plain["ir_digest"] and ir["model_digest"] == digest(model)
    assert "source_interfaces" not in ir
    assert "lowered_from" not in json.dumps(ir)


# --------------------------------------------------------------------------- the transform

def test_fixture_validates_cleanly() -> None:
    _, diags = compiler.validate_model_file(FIX)
    assert not diags.has_errors, [d.format() for d in diags.items]
    assert not [d for d in diags.items if d.severity == "warning"]


def test_lowering_is_pure_and_deterministic(src: dict) -> None:
    before = copy.deepcopy(src)
    a, da = _lower(src)
    b, _ = _lower(copy.deepcopy(src))
    assert src == before, "the input model must not change"
    assert not da.items
    assert a is not src and json.dumps(a) == json.dumps(b)
    assert digest(a) == digest(b)
    again, diags = _lower(a)
    assert again is a and not diags.items, "a lowered model is returned as it is"


def test_lowered_interfaces_ports_and_order(src: dict) -> None:
    low, _ = _lower(src)
    assert [i["id"] for i in low["interfaces"]] == [
        "PduPush", "BurstPush", "RadioControl__call_req", "RadioControl__call_rep",
        "MacMgmt__set_slot_req", "MacMgmt__set_slot_rep", "MacMgmt__flush_req"]
    assert {i["style"] for i in low["interfaces"]} == {"push"}
    by_id = {i["id"]: i for i in low["interfaces"]}
    assert by_id["RadioControl__call_req"]["message"] == "TuneReq"
    assert by_id["RadioControl__call_rep"]["message"] == "TuneAck"
    assert by_id["MacMgmt__flush_req"] == {
        "id": "MacMgmt__flush_req", "version": "1.0.0", "style": "push", "message": "FlushCmd",
        "lowered_from": {"interface": "MacMgmt", "operation": "flush", "role": "request"}}
    assert "MacMgmt__flush_rep" not in by_id
    assert low["source_interfaces"] == [_interface(src, "RadioControl"), _interface(src, "MacMgmt")]

    app = [(p["id"], p["direction"], p["interface"]) for p in _component(low, "AppSource")["ports"]]
    assert app == [
        ("tx", "uses", "PduPush"), ("rx", "provides", "PduPush"),
        ("radio_call", "uses", "RadioControl__call_req"), ("radio_call_reply", "provides", "RadioControl__call_rep"),
        ("mgmt_set_slot", "uses", "MacMgmt__set_slot_req"), ("mgmt_set_slot_reply", "provides", "MacMgmt__set_slot_rep"),
        ("mgmt_flush", "uses", "MacMgmt__flush_req")]
    mac = [(p["id"], p["direction"], p["interface"]) for p in _component(low, "MacScheduler")["ports"][4:]]
    assert mac == [
        ("mgmt_set_slot", "provides", "MacMgmt__set_slot_req"), ("mgmt_set_slot_reply", "uses", "MacMgmt__set_slot_rep"),
        ("mgmt_flush", "provides", "MacMgmt__flush_req")]
    phy = {p["id"]: p for p in _component(low, "PhyLoopback")["ports"]}
    assert phy["ctl_call"]["direction"] == "provides" and phy["ctl_call_reply"]["direction"] == "uses"
    assert phy["ctl_call_reply"]["lowered_from"] == {
        "interface": "RadioControl", "operation": "call", "role": "reply", "port": "ctl"}
    assert "lowered_from" not in phy["tx"]


def test_lowered_connections_and_bindings(src: dict) -> None:
    low, _ = _lower(src)
    conns = low["assembly"]["connections"]
    assert [c["id"] for c in conns] == [
        "c_app_mac", "c_mac_phy", "c_phy_mac", "c_mac_app", "c_radio__call", "c_radio__call_reply",
        "c_mgmt__set_slot", "c_mgmt__set_slot_reply", "c_mgmt__flush"]
    assert _connection(low, "c_radio__call") == {
        "id": "c_radio__call", "from": "app.radio_call", "to": "phy.ctl_call", "class": "control",
        "queue_depth": 4, "overflow": "return_full",
        "lowered_from": {"interface": "RadioControl", "operation": "call", "role": "request", "connection": "c_radio"}}
    reply = _connection(low, "c_mgmt__set_slot_reply")
    assert (reply["from"], reply["to"]) == ("mac.mgmt_set_slot_reply", "app.mgmt_set_slot_reply")
    assert reply["deadline_us"] == 50000 and reply["class"] == "control" and reply["queue_depth"] == 4
    assert reply["lowered_from"]["role"] == "reply" and reply["lowered_from"]["connection"] == "c_mgmt"
    split = next(d for d in low["deployments"] if d["id"] == "host_split")
    assert split["bindings"][4:] == [
        {"connection": "c_radio__call", "transport": "local_queue"},
        {"connection": "c_radio__call_reply", "transport": "local_queue"},
        {"connection": "c_mgmt__set_slot", "transport": "shm_ring", "config": {"poll_us": 100}},
        {"connection": "c_mgmt__set_slot_reply", "transport": "shm_ring", "config": {"poll_us": 100}},
        {"connection": "c_mgmt__flush", "transport": "shm_ring", "config": {"poll_us": 100}}]
    # everything that is not lowered is carried over unchanged, in the same key order
    assert list(low)[:-1] == list(src) and list(low)[-1] == "source_interfaces"
    assert low["messages"] == src["messages"] and low["assembly"]["instances"] == src["assembly"]["instances"]
    assert conns[:4] == src["assembly"]["connections"][:4]


def test_lowered_model_fits_the_schema_and_every_id_fits_the_id_pattern(src: dict) -> None:
    low, _ = _lower(src)
    diags = Diagnostics()
    validate_model_schema(low, diags)
    assert not diags.items, [d.format() for d in diags.items]
    ids = [i["id"] for i in low["interfaces"]] + [c["id"] for c in low["assembly"]["connections"]]
    ids += [p["id"] for c in low["components"] for p in c["ports"]]
    ids += [b["connection"] for d in low["deployments"] for b in d["bindings"]]
    assert all(ID_PATTERN.match(i) for i in ids)


def test_request_reply_is_operations_with_the_operation_call(src: dict) -> None:
    as_ops = copy.deepcopy(src)
    radio = _interface(as_ops, "RadioControl")
    del radio["request"], radio["reply"]
    radio.update(style="operations", operations=[{"id": "call", "request": "TuneReq", "reply": "TuneAck"}])
    a, _ = _lower(src)
    b, _ = _lower(as_ops)
    for key in ("interfaces", "components", "assembly", "deployments"):
        assert a[key] == b[key]


def test_optional_port_stays_optional(src: dict) -> None:
    _component(src, "AppSource")["ports"][2]["optional"] = True
    low, _ = _lower(src)
    ports = {p["id"]: p for p in _component(low, "AppSource")["ports"]}
    assert ports["radio_call"]["optional"] is True and ports["radio_call_reply"]["optional"] is True
    assert "optional" not in ports["mgmt_flush"]


# --------------------------------------------------------------------------- loader and resolver

def test_loader_lowers_and_keeps_the_source_available() -> None:
    diags = Diagnostics()
    source = load_model_source(FIX, diags)
    loaded = load_model(FIX, diags)
    assert not diags.items
    assert source == json.loads(FIX.read_text()), "the source loader returns the model as written"
    assert lower.is_lowered(loaded) and loaded == _lower(source)[0]


@pytest.mark.parametrize("deployment", ["host_linux", "host_split"])
def test_ir_of_the_fixture(deployment: str) -> None:
    ir, diags = compiler.compile_file(FIX, deployment)
    assert ir is not None and not diags.has_errors, [d.format() for d in diags.items]
    assert ir["model_digest"] == digest(load_model(FIX, Diagnostics()))

    assert [s["id"] for s in ir["source_interfaces"]] == ["RadioControl", "MacMgmt"]
    radio, mgmt = ir["source_interfaces"]
    assert radio["style"] == "request_reply" and (radio["request"], radio["reply"]) == ("TuneReq", "TuneAck")
    assert radio["operations"] == [{"id": "call", "request": "TuneReq", "reply": "TuneAck",
                                    "request_interface": "RadioControl__call_req",
                                    "reply_interface": "RadioControl__call_rep"}]
    assert [(o["id"], o["reply"], o["reply_interface"]) for o in mgmt["operations"]] == [
        ("set_slot", "SlotAck", "MacMgmt__set_slot_rep"), ("flush", None, None)]
    hidden = {i["id"]: i for i in ir["interfaces"] if "lowered_from" in i}
    assert set(hidden) == {o[k] for s in ir["source_interfaces"] for o in s["operations"]
                           for k in ("request_interface", "reply_interface") if o[k]}
    assert {m["id"] for m in ir["messages"]} >= {"TuneReq", "TuneAck", "SlotReq", "SlotAck", "FlushCmd"}

    conns = {c["id"]: c for c in ir["connections"]}
    assert conns["c_radio__call"]["lowered_from"] == {
        "interface": "RadioControl", "operation": "call", "role": "request", "connection": "c_radio"}
    assert conns["c_radio__call"]["message"] == "TuneReq" and conns["c_radio__call_reply"]["message"] == "TuneAck"
    assert conns["c_radio__call"]["to"]["context"] == "phy"
    assert conns["c_radio__call_reply"]["to"] == {
        "instance": "app", "port": "radio_call_reply", "domain": "apu", "process": "apu_main", "context": "rxc"}
    assert "lowered_from" not in conns["c_app_mac"]
    expected_transport = "local_queue" if deployment == "host_linux" else "shm_ring"
    assert {conns[c]["transport"]["id"] for c in ("c_mgmt__set_slot", "c_mgmt__set_slot_reply", "c_mgmt__flush")} \
        == {expected_transport}

    app = next(i for i in ir["instances"] if i["id"] == "app")
    ports = {p["id"]: p for p in app["ports"]}
    assert ports["mgmt_set_slot_reply"]["lowered_from"] == {
        "interface": "MacMgmt", "operation": "set_slot", "role": "reply", "port": "mgmt"}
    assert ports["mgmt_set_slot_reply"]["connections"] == ["c_mgmt__set_slot_reply"]
    assert ports["mgmt_set_slot_reply"]["message"] == "SlotAck" and "lowered_from" not in ports["tx"]
    assert app["handlers"]["radio_call_reply"] == "rxc"
    comp_ports = {p["id"]: p for p in next(c for c in ir["components"] if c["id"] == "PhyLoopback")["ports"]}
    assert comp_ports["ctl_call"]["lowered_from"]["port"] == "ctl"


def test_resolver_lowers_a_model_that_did_not_come_through_the_loader(src: dict) -> None:
    """The studio service and the agent layer parse the model themselves and call the resolver."""
    before = copy.deepcopy(src)
    pack = load_pack("host_sim", Diagnostics())
    diags = Diagnostics()
    ir = resolver.resolve(src, "host_split", pack, diags)
    assert src == before
    assert ir is not None and not diags.has_errors
    assert ir["ir_digest"] == compiler.compile_file(FIX, "host_split")[0]["ir_digest"]
    diags = Diagnostics()
    resolver.validate(src, diags)
    assert not diags.has_errors
    _interface(src, "RadioControl")["reply"] = "Nope"
    diags = Diagnostics()
    assert resolver.resolve(src, "host_split", pack, diags) is None
    resolver.validate(src, diags)
    assert {d.rule_id for d in diags.items if d.severity == "error"} == {"E-IFACE-02"}


def test_lowered_connection_to_an_fpga_instance_resolves_like_a_push_connection(src: dict) -> None:
    _component(src, "PhyLoopback")["implementations"].append(
        {"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"})
    _connection(src, "c_radio")["class"] = "event"
    src["deployments"].append({
        "id": "host_full", "board": "host_sim",
        "placements": [{"instance": "app", "domain": "apu", "implementation": "linux_c"},
                       {"instance": "mac", "domain": "rpu", "implementation": "rtos_c"},
                       {"instance": "phy", "domain": "pl", "implementation": "fpga_sv"}],
        "bindings": [{"connection": "c_app_mac", "transport": "shm_ring"},
                     {"connection": "c_mac_phy", "transport": "axi_stream"},
                     {"connection": "c_phy_mac", "transport": "axi_stream"},
                     {"connection": "c_mac_app", "transport": "shm_ring"},
                     {"connection": "c_radio", "transport": "axi_stream"},
                     {"connection": "c_mgmt", "transport": "shm_ring"}]})
    diags = Diagnostics()
    ir = resolver.resolve(src, "host_full", load_pack("host_sim", diags), diags)
    assert ir is not None and not diags.has_errors, [d.format() for d in diags.items]
    conns = {c["id"]: c for c in ir["connections"]}
    for cid in ("c_radio__call", "c_radio__call_reply"):
        assert conns[cid]["transport"]["id"] == "axi_stream" and conns[cid]["scope"] == "inter_domain"
    assert conns["c_radio__call"]["to"]["domain"] == "pl" and conns["c_radio__call_reply"]["from"]["domain"] == "pl"


# --------------------------------------------------------------------------- source-level rules

def test_key_that_does_not_fit_the_style(tmp_path: Path, src: dict) -> None:
    _interface(src, "PduPush")["request"] = "Pdu"
    _interface(src, "RadioControl")["message"] = "Pdu"
    _interface(src, "MacMgmt")["reply"] = "SlotAck"
    diags = _diags(tmp_path, src)
    found = [(d.rule_id, d.path) for d in diags.items if d.severity == "error"]
    assert found == [("E-IFACE-01", "/interfaces/0/request"), ("E-IFACE-01", "/interfaces/2/message"),
                     ("E-IFACE-01", "/interfaces/3/reply")]


def test_style_specific_required_keys_are_schema_errors(tmp_path: Path, src: dict) -> None:
    for iface_id, key in (("PduPush", "message"), ("RadioControl", "reply"), ("MacMgmt", "operations")):
        model = copy.deepcopy(src)
        del _interface(model, iface_id)[key]
        diags = _diags(tmp_path, model)
        assert [d.rule_id for d in diags.items] == ["E-SCHEMA-01"], iface_id
        assert f"'{key}' is a required property" in diags.items[0].message


def test_push_only_model_with_a_stray_request_key(tmp_path: Path) -> None:
    ref = load_json(REF)
    ref["interfaces"][0]["operations"] = [{"id": "x", "request": "Pdu"}]
    assert set(_errors(tmp_path, ref)) == {"E-IFACE-01"}


def test_unknown_request_or_reply_message(tmp_path: Path, src: dict) -> None:
    _interface(src, "RadioControl")["reply"] = "Nope"
    _interface(src, "MacMgmt")["operations"][1]["request"] = "Missing"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [
        ("E-IFACE-02", "/interfaces/2/reply"), ("E-IFACE-02", "/interfaces/3/operations/1/request")]
    assert "unknown reply message 'Nope'" in diags.items[0].message


def test_duplicate_operation_id(tmp_path: Path, src: dict) -> None:
    _interface(src, "MacMgmt")["operations"][1]["id"] = "set_slot"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-03", "/interfaces/3/operations/1")]


def test_generated_interface_id_collides(tmp_path: Path, src: dict) -> None:
    src["interfaces"].insert(0, {"id": "RadioControl__call_req", "version": "1.0.0", "style": "push", "message": "Pdu"})
    diags = _diags(tmp_path, src)
    assert [d.rule_id for d in diags.items] == ["E-IFACE-04"]
    assert "already used by interface 'RadioControl__call_req'" in diags.items[0].message


def test_generated_port_id_collides_with_an_existing_port(tmp_path: Path, src: dict) -> None:
    _component(src, "AppSource")["ports"].append(
        {"id": "radio_call_reply", "direction": "uses", "interface": "PduPush", "optional": True})
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-04", "/components/0/ports/2")]
    assert "port id 'radio_call_reply'" in diags.items[0].message


def test_generated_ids_of_two_operations_collide(tmp_path: Path, src: dict) -> None:
    # reply of operation 'set_slot' and request of operation 'set_slot_reply' would share port and connection ids
    _interface(src, "MacMgmt")["operations"][1]["id"] = "set_slot_reply"
    assert set(_errors(tmp_path, src)) == {"E-IFACE-04"}


def test_generated_connection_id_collides(tmp_path: Path, src: dict) -> None:
    _connection(src, "c_app_mac")["id"] = "c_radio__call"
    for dep in src["deployments"]:
        dep["bindings"][0]["connection"] = "c_radio__call"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-04", "/assembly/connections/4")]


def test_generated_id_too_long(tmp_path: Path, src: dict) -> None:
    long_id = "R" * 58                                    # 58 + len("__call_req") = 68 > 64
    _interface(src, "RadioControl")["id"] = long_id
    for comp_id, index in (("AppSource", 2), ("PhyLoopback", 2)):
        _component(src, comp_id)["ports"][index]["interface"] = long_id
    diags = _diags(tmp_path, src)
    assert {d.rule_id for d in diags.items} == {"E-IFACE-05"}
    assert all(d.path == "/interfaces/2" for d in diags.items)


def test_connection_between_request_reply_port_and_push_port(tmp_path: Path, src: dict) -> None:
    _connection(src, "c_radio")["to"] = "mac.from_app"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-06", "/assembly/connections/4")]
    assert "request_reply interface 'RadioControl'" in diags.items[0].message
    assert "push port 'mac.from_app'" in diags.items[0].message


def test_both_ends_have_the_same_direction(tmp_path: Path, src: dict) -> None:
    _component(src, "PhyLoopback")["ports"][2]["direction"] = "uses"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-07", "/assembly/connections/4")]
    assert "both ends" in diags.items[0].message


def test_connection_from_server_to_client_is_refused(tmp_path: Path, src: dict) -> None:
    conn = _connection(src, "c_mgmt")
    conn["from"], conn["to"] = conn["to"], conn["from"]
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-IFACE-07", "/assembly/connections/5")]


def test_operations_port_connected_to_a_different_interface(tmp_path: Path, src: dict) -> None:
    _connection(src, "c_mgmt")["to"] = "phy.ctl"
    diags = _diags(tmp_path, src)
    assert ("E-IFACE-08", "/assembly/connections/5") in [(d.rule_id, d.path) for d in diags.items]
    assert "'MacMgmt' -> 'RadioControl'" in next(d for d in diags.items if d.rule_id == "E-IFACE-08").message


def test_port_connected_twice(tmp_path: Path, src: dict) -> None:
    src["assembly"]["connections"].append(dict(_connection(src, "c_radio"), id="c_radio2"))
    diags = _diags(tmp_path, src)
    assert {(d.rule_id, d.path) for d in diags.items} == {("E-IFACE-09", "/assembly/connections/6")}
    assert len(diags.items) == 2            # the client port and the server port


def test_unknown_endpoint_of_a_request_reply_connection(tmp_path: Path, src: dict) -> None:
    _connection(src, "c_radio")["to"] = "phy.nope"
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-REF-05", "/assembly/connections/4/to")]


def test_lowered_from_is_refused_in_a_hand_written_model(tmp_path: Path, src: dict) -> None:
    origin = {"interface": "RadioControl", "operation": "call", "role": "request", "port": "radio"}
    _component(src, "AppSource")["ports"][0]["lowered_from"] = origin
    assert set(_errors(tmp_path, src)) == {"E-IFACE-10"}
    ref = load_json(REF)
    ref["assembly"]["connections"][0]["lowered_from"] = dict(origin, connection="c")
    diags = _diags(tmp_path, ref)
    assert [(d.rule_id, d.path) for d in diags.items if d.severity == "error"] == [
        ("E-IFACE-10", "/assembly/connections/0/lowered_from")]


def test_lowered_model_file_loads_and_a_tampered_one_is_refused(tmp_path: Path, src: dict) -> None:
    low, _ = _lower(src)
    assert _errors(tmp_path, low) == []
    path = tmp_path / "model.json"
    assert compiler.compile_file(path, "host_split")[0]["ir_digest"] == compiler.compile_file(FIX, "host_split")[0]["ir_digest"]

    tampered = copy.deepcopy(low)
    _interface(tampered, "RadioControl__call_req")["message"] = "Pdu"
    assert set(_errors(tmp_path, tampered)) == {"E-IFACE-10"}
    tampered = copy.deepcopy(low)
    _component(tampered, "AppSource")["ports"][2]["lowered_from"]["operation"] = "nope"
    assert set(_errors(tmp_path, tampered)) == {"E-IFACE-10"}
    tampered = copy.deepcopy(low)
    tampered["interfaces"].append(_interface(src, "MacMgmt"))
    assert "E-IFACE-10" in _errors(tmp_path, tampered)
    ref = load_json(REF)
    ref["source_interfaces"] = [_interface(src, "RadioControl")]
    assert set(_errors(tmp_path, ref)) == {"E-IFACE-10"}


# --------------------------------------------------------------------------- the normal rules, with source paths

def test_missing_handler_of_a_lowered_port_is_reported_by_the_normal_rule(tmp_path: Path, src: dict) -> None:
    impl = _component(src, "AppSource")["implementations"][0]
    impl["handlers"] = [h for h in impl["handlers"] if h["port"] != "radio_call_reply"]
    diags = _diags(tmp_path, src)
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-EXEC-03", "/components/0/implementations/0")]
    assert "provides port 'radio_call_reply' has no handler context" in diags.items[0].message


def test_handler_for_the_source_port_id_is_an_unknown_port(tmp_path: Path, src: dict) -> None:
    _component(src, "PhyLoopback")["implementations"][0]["handlers"][1]["port"] = "ctl"
    assert {"E-EXEC-02", "E-EXEC-03"} <= set(_errors(tmp_path, src))


def test_unconnected_request_reply_port(tmp_path: Path, src: dict) -> None:
    src["assembly"]["connections"] = [c for c in src["assembly"]["connections"] if c["id"] != "c_radio"]
    for dep in src["deployments"]:
        dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != "c_radio"]
    diags = _diags(tmp_path, src)
    errors = [d for d in diags.items if d.severity == "error"]
    assert {d.rule_id for d in errors} == {"E-PORT-04"}
    assert {"app.radio_call", "phy.ctl_call_reply"} == {re.search(r"'([^']+)'", d.message).group(1) for d in errors}


def test_diagnostic_paths_point_into_the_model_as_written(tmp_path: Path, src: dict) -> None:
    split = next(d for d in src["deployments"] if d["id"] == "host_split")
    assert split["bindings"][5]["connection"] == "c_mgmt"
    split["bindings"][5]["transport"] = "local_queue"          # app and mac are in different domains
    diags = _diags(tmp_path, src, "host_split")
    errors = [d for d in diags.items if d.severity == "error"]
    assert {d.rule_id for d in errors} == {"E-LINK-01"}
    assert {d.path for d in errors} == {"/deployments/1/bindings/5"}, "three lowered bindings, one binding as written"

    low, _ = _lower(src)
    assert lower.source_path(low, "/interfaces/6") == "/interfaces/3"
    assert lower.source_path(low, "/components/0/ports/6/interface") == "/components/0/ports/3/interface"
    assert lower.source_path(low, "/components/1/ports/3") == "/components/1/ports/3"
    assert lower.source_path(low, "/assembly/connections/8/from") == "/assembly/connections/5/from"
    assert lower.source_path(low, "/deployments/0/bindings/4") == "/deployments/0/bindings/4"
    assert lower.source_path(low, "/deployments/0/bindings/5") == "/deployments/0/bindings/4"
    assert lower.source_path(low, "/deployments/0/bindings/8") == "/deployments/0/bindings/5"
    assert lower.source_path(low, "/assembly/instances/2") == "/assembly/instances/2"
    assert lower.source_path(src, "/interfaces/3") == "/interfaces/3"


# --------------------------------------------------------------------------- end to end

def _wf(*args, timeout: float = 600) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "wf", *map(str, args)], capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=REPO)


def _need_build(deployment: str) -> None:
    runtime = REPO / "runtime"
    if not (runtime / "BUILD_READY").is_file():
        pytest.skip("runtime/BUILD_READY is absent: the runtime library is not ready")
    if deployment == "host_split" and not (runtime / "FREERTOS_READY").is_file():
        pytest.skip("runtime/FREERTOS_READY is absent: the FreeRTOS simulator platform is not ready")
    missing = [t for t in ("gcc", "cmake", "ninja") if shutil.which(t) is None]
    if missing:
        pytest.skip(f"tool(s) not installed: {', '.join(missing)}")


@pytest.mark.parametrize("deployment", ["host_linux", "host_split"])
def test_every_backend_accepts_the_lowered_fixture(deployment: str, tmp_path: Path) -> None:
    """`wf generate` with the default backends (native, sca, fpga, docs) on the lowered IR."""
    project = tmp_path / "project"
    shutil.copytree(FIXTURE, project)
    proc = _wf("generate", project / "model.json", "--deployment", deployment, "--out", tmp_path / "out",
               "--user-dir", project / "user")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    ir = json.loads((tmp_path / "out" / "gen" / "wf-ir.json").read_text())
    assert [s["id"] for s in ir["source_interfaces"]] == ["RadioControl", "MacMgmt"]
    assert ir["ir_digest"] == compiler.compile_file(FIX, deployment)[0]["ir_digest"]


@pytest.mark.parametrize("backends", ["native", None], ids=["native", "all_backends"])
@pytest.mark.parametrize("deployment,processes", [("host_linux", {"apu_main"}), ("host_split", {"apu_main", "rpu_main"})])
def test_fixture_generates_builds_strict_and_runs(deployment: str, processes: set[str], backends: str | None,
                                                  tmp_path: Path) -> None:
    """validate, generate, build --strict and run: every request is answered, on one process and on two.

    Once with the native backend alone (lowering, IR and native code) and once with every backend,
    where `wf build` also builds what the SCA backend generates.
    """
    _need_build(deployment)
    project = tmp_path / "project"
    shutil.copytree(FIXTURE, project)                 # generation adds test templates to the user directory
    model, out = project / "model.json", tmp_path / "out"
    fixture_user = {p.relative_to(FIXTURE): p.read_bytes() for p in sorted((FIXTURE / "user").rglob("*")) if p.is_file()}

    proc = _wf("validate", model)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _wf("generate", model, "--deployment", deployment, "--out", out, "--user-dir", project / "user",
               *(["--backends", backends] if backends else []))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for rel, content in fixture_user.items():
        assert (project / rel).read_bytes() == content, f"generation changed the user file {rel}"
    ir = json.loads((out / "gen" / "wf-ir.json").read_text())
    assert [s["id"] for s in ir["source_interfaces"]] == ["RadioControl", "MacMgmt"]

    proc = _wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build --strict failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    proc = _wf("run", out, "--json", timeout=180)
    assert proc.returncode == 0, f"wf run failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}"
    report = json.loads(proc.stdout)
    assert report["ok"] and not report["timed_out"]
    assert set(report["processes"]) == processes
    summary = report["summary"]
    assert summary["heap_violations"] == 0 and summary["dropped"] == 0

    def props(instance: str) -> dict:
        return summary["instances"][instance]["properties"]

    assert props("app")["pdus_ok"] == props("app")["total_pdus"] == 2000
    assert props("app")["tune_acks"] == 1 and props("app")["slot_acks"] == 1
    assert props("phy")["tunes"] == 1 and props("phy")["tuned_hz"] == 2412000000
    assert props("mac")["slot_requests"] == 1 and props("mac")["flushes"] == 1
    conns = summary["connections"]
    lowered = {"c_radio__call", "c_radio__call_reply", "c_mgmt__set_slot", "c_mgmt__set_slot_reply", "c_mgmt__flush"}
    assert lowered <= set(conns)
    for cid in lowered:
        assert conns[cid]["sent"] == conns[cid]["delivered"] == 1, f"{cid}: {conns[cid]}"
        assert conns[cid]["dropped"] == 0 and conns[cid]["full"] == 0
