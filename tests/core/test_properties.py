"""Property model: kinds, string / struct / sequence types, units, range.

Covers the schema shapes, every semantic rule with its diagnostic (E-PROP-01, -03, -04, -05, -06),
and the IR that the backends read (docs/contracts.md, "Properties").
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wf import compiler
from wf.paths import repo_root
from wf.resolve import property_ir, property_storage, property_value, safe_property_text

REF = repo_root() / "examples" / "ref_waveform" / "model.json"
SHOWCASE = repo_root() / "examples" / "sca_showcase" / "model.json"

STRING = {"id": "name", "type": "string", "max_length": 8, "access": "readwrite"}
STRUCT = {"id": "cfg", "type": "struct", "access": "readwrite",
          "fields": [{"id": "a", "type": "u16", "default": 1},
                     {"id": "t", "type": "string", "max_length": 4, "default": "ab"}]}
SEQUENCE = {"id": "hops", "type": "sequence", "elem": "u16", "max_count": 3, "access": "readwrite"}
POWER = {"id": "pw", "type": "i8", "default": 0, "range": {"min": -20, "max": 30}, "access": "readwrite"}


@pytest.fixture()
def ref() -> dict:
    return json.loads(REF.read_text())


def _with(ref: dict, prop: dict, component: str = "AppSource", override=None, has_override: bool = False) -> dict:
    """The reference model with one more property on a component, and optionally an instance value."""
    model = copy.deepcopy(ref)
    comp = next(c for c in model["components"] if c["id"] == component)
    comp["properties"].append(prop)
    if has_override:
        inst = next(i for i in model["assembly"]["instances"] if i["component"] == component)
        inst.setdefault("properties", {})[prop["id"]] = override
    return model


def _errors(tmp_path: Path, model: dict, deployment: str | None = None) -> list[tuple[str, str, str]]:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    _, diags = compiler.validate_model_file(path, deployment)
    return [(d.rule_id, d.path, d.message) for d in diags.items if d.severity == "error"]


def _ir(tmp_path: Path, model: dict, deployment: str = "host_linux") -> dict:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, deployment)
    assert ir is not None and not diags.has_errors, [d.message for d in diags.items]
    return ir


# --------------------------------------------------------------------------- accepted shapes

@pytest.mark.parametrize("prop", [
    {**STRING, "default": "abc"},
    {**STRING},                                                   # a string default is optional: ""
    {**STRING, "default": "a&b>c'd"},                             # allowed; XML writers escape them
    {**STRUCT},
    {**STRUCT, "default": {"a": 7}},                              # a struct default may name some fields
    {**SEQUENCE},                                                 # a sequence default is optional: []
    {**SEQUENCE, "default": [1, 2, 3], "units": "kHz", "range": {"min": 1, "max": 3}},
    {**POWER, "units": "dBm"},
    {"id": "cap", "type": "u8", "default": 2, "access": "readonly", "kinds": ["allocation", "query"]},
    {"id": "arg", "type": "u32", "default": 1, "access": "readwrite", "kinds": ["execparam", "configure"]},
    {"id": "ev", "type": "u32", "default": 0, "access": "readonly", "kinds": ["event", "query", "test"]},
], ids=lambda p: f"{p['type']}-{p['id']}-{'-'.join(sorted(set(p) - {'id', 'type', 'access'})) or 'plain'}")
def test_accepted_property_shapes(ref: dict, tmp_path: Path, prop: dict) -> None:
    assert _errors(tmp_path, _with(ref, prop)) == []


# --------------------------------------------------------------------------- declaration rules

@pytest.mark.parametrize("prop,rule,where,text", [
    # bad default shape
    ({**STRING, "default": 5}, "E-PROP-01", "/default", "is not a string"),
    ({**SEQUENCE, "default": 5}, "E-PROP-01", "/default", "takes a list"),
    ({**SEQUENCE, "default": [70000]}, "E-PROP-01", "/default/0", "outside the range of u16"),
    ({**STRUCT, "default": {"zz": 1}}, "E-PROP-01", "/default/zz", "has no field 'zz'"),
    ({**STRUCT, "default": [1, 2]}, "E-PROP-01", "/default", "takes an object"),
    ({**STRUCT, "default": {"t": "abcde"}}, "E-PROP-01", "/default/t", "max_length is 4"),
    # default longer than max_count, string too long
    ({**SEQUENCE, "default": [1, 2, 3, 4]}, "E-PROP-01", "/default", "max_count is 3"),
    ({**STRING, "default": "123456789"}, "E-PROP-01", "/default", "max_length is 8"),
    # range
    ({**POWER, "default": 40}, "E-PROP-04", "/default", "outside the declared range -20..30"),
    ({**SEQUENCE, "range": {"min": 10, "max": 20}, "default": [10, 21]}, "E-PROP-04", "/default/1",
     "outside the declared range 10..20"),
    ({**POWER, "range": {"min": 5, "max": 1}}, "E-PROP-03", "/range", "min 5 is above max 1"),
    ({**POWER, "range": {"min": -200}}, "E-PROP-03", "/range/min", "is not a value of i8"),
    ({"id": "b", "type": "bool", "default": True, "access": "readwrite", "range": {"min": 0}}, "E-PROP-03",
     "/range", "does not apply to a boolean"),
    ({**STRING, "range": {"min": 0}}, "E-PROP-03", "/range", "does not apply to a property of type string"),
    # keys that belong to another type, missing keys
    ({"id": "name", "type": "string", "access": "readwrite"}, "E-PROP-03", "", "needs 'max_length'"),
    ({"id": "hops", "type": "sequence", "elem": "u16", "access": "readwrite"}, "E-PROP-03", "", "needs 'max_count'"),
    ({"id": "hops", "type": "sequence", "max_count": 2, "access": "readwrite"}, "E-PROP-03", "", "needs 'elem'"),
    ({"id": "cfg", "type": "struct", "access": "readwrite"}, "E-PROP-03", "", "needs 'fields'"),
    ({"id": "x", "type": "u8", "access": "readwrite"}, "E-PROP-03", "", "needs 'default'"),
    ({"id": "x", "type": "u8", "default": 1, "max_length": 3, "access": "readwrite"}, "E-PROP-03", "/max_length",
     "does not apply to a property of type u8"),
    ({"id": "cfg", "type": "struct", "access": "readwrite", "fields": [{"id": "a", "type": "u16"}]}, "E-PROP-03",
     "/fields/0", "needs 'default'"),
    ({"id": "cfg", "type": "struct", "access": "readwrite", "fields": [{"id": "s", "type": "string"}]}, "E-PROP-03",
     "/fields/0", "needs 'max_length'"),
    # kinds
    ({"id": "cap", "type": "f32", "default": 1.0, "access": "readwrite", "kinds": ["allocation"]}, "E-PROP-05",
     "/kinds", "needs an integer scalar property"),
    ({**STRING, "kinds": ["allocation", "configure"]}, "E-PROP-05", "/kinds", "needs an integer scalar property"),
    ({**SEQUENCE, "kinds": ["allocation"]}, "E-PROP-05", "/kinds", "needs an integer scalar property"),
    ({"id": "cap", "type": "u8", "default": 2, "access": "readonly", "kinds": ["configure"]}, "E-PROP-05", "/kinds",
     "'configure' on read-only property"),
])
def test_declaration_rules(ref: dict, tmp_path: Path, prop: dict, rule: str, where: str, text: str) -> None:
    errors = _errors(tmp_path, _with(ref, prop))
    assert len(errors) == 1, errors
    got_rule, path, message = errors[0]
    assert got_rule == rule
    assert path == "/components/0/properties/3" + where      # the diagnostic points at the offending key
    assert text in message


def test_duplicate_struct_field_is_reported(ref: dict, tmp_path: Path) -> None:
    prop = {"id": "cfg", "type": "struct", "access": "readwrite",
            "fields": [{"id": "a", "type": "u16", "default": 1}, {"id": "a", "type": "u8", "default": 1}]}
    errors = _errors(tmp_path, _with(ref, prop))
    assert [e[0] for e in errors] == ["E-REF-01"] and "duplicate field id 'a'" in errors[0][2]


@pytest.mark.parametrize("text", ['a"b', "a\\b", "a$b", "a<b", "a*/b", "a/*b", "café", "tab\there", "x" * 256])
def test_schema_keeps_unsafe_text_out_of_string_values(ref: dict, tmp_path: Path, text: str) -> None:
    """String values end up in C string literals and XML: the schema refuses what could break out."""
    prop = {"id": "name", "type": "string", "max_length": 255, "access": "readwrite", "default": text}
    errors = _errors(tmp_path, _with(ref, prop))
    assert errors and all(e[0] == "E-SCHEMA-01" for e in errors), errors
    errors = _errors(tmp_path, _with(ref, {**STRING, "max_length": 255}, override=text, has_override=True))
    assert errors and all(e[0] == "E-SCHEMA-01" for e in errors), errors
    assert safe_property_text(text) != text or len(text) > 255      # the resolver's own guard agrees


def test_schema_refuses_unknown_kind_and_keys(ref: dict, tmp_path: Path) -> None:
    bad_kind = {"id": "cap", "type": "u8", "default": 2, "access": "readonly", "kinds": ["nope"]}
    assert [e[0] for e in _errors(tmp_path, _with(ref, bad_kind))] == ["E-SCHEMA-01"]
    twice = {"id": "cap", "type": "u8", "default": 2, "access": "readonly", "kinds": ["query", "query"]}
    assert "E-SCHEMA-01" in [e[0] for e in _errors(tmp_path, _with(ref, twice))]
    extra = {**STRING, "length": 4}
    assert "E-SCHEMA-01" in [e[0] for e in _errors(tmp_path, _with(ref, extra))]


# --------------------------------------------------------------------------- instance overrides

@pytest.mark.parametrize("prop,override,rule,where,text", [
    ({**STRING, "default": "abc"}, 5, "E-PROP-01", "", "is not a string"),
    ({**STRING, "default": "abc"}, "123456789", "E-PROP-01", "", "max_length is 8"),
    ({**SEQUENCE}, {"a": 1}, "E-PROP-01", "", "takes a list"),
    ({**SEQUENCE}, [1, 2, 3, 4], "E-PROP-01", "", "max_count is 3"),
    ({**SEQUENCE}, [1, -1], "E-PROP-01", "/1", "outside the range of u16"),
    ({**SEQUENCE, "range": {"max": 5}}, [1, 6], "E-PROP-04", "/1", "outside the declared range -inf..5"),
    ({**STRUCT}, [1], "E-PROP-01", "", "takes an object"),
    ({**STRUCT}, {"b": 1}, "E-PROP-01", "/b", "has no field 'b'"),
    ({**STRUCT}, {"a": "text"}, "E-PROP-01", "/a", "is not a u16 value"),
    ({**STRUCT}, {"t": 5}, "E-PROP-01", "/t", "is not a string"),
    ({"id": "x", "type": "u8", "default": 1, "access": "readwrite"}, [1], "E-PROP-01", "", "is not a u8 value"),
    ({"id": "x", "type": "u8", "default": 1, "access": "readwrite"}, "one", "E-PROP-01", "", "is not a u8 value"),
    ({**POWER}, 31, "E-PROP-04", "", "outside the declared range -20..30"),
])
def test_instance_override_rules(ref: dict, tmp_path: Path, prop: dict, override, rule: str, where: str,
                                 text: str) -> None:
    errors = _errors(tmp_path, _with(ref, prop, override=override, has_override=True))
    assert len(errors) == 1, errors
    got_rule, path, message = errors[0]
    assert got_rule == rule
    assert path == f"/assembly/instances/0/properties/{prop['id']}" + where
    assert text in message


def test_readonly_nonscalar_cannot_be_overridden(ref: dict, tmp_path: Path) -> None:
    prop = {**STRING, "access": "readonly", "default": "abc"}
    errors = _errors(tmp_path, _with(ref, prop, override="xyz", has_override=True))
    assert [e[0] for e in errors] == ["E-PROP-02"]


def test_broken_declaration_is_reported_once(ref: dict, tmp_path: Path) -> None:
    """An instance value of a property whose declaration is already wrong adds no second error."""
    prop = {"id": "hops", "type": "sequence", "elem": "u16", "access": "readwrite"}      # no max_count
    errors = _errors(tmp_path, _with(ref, prop, override=[1, 2], has_override=True))
    assert [e[0] for e in errors] == ["E-PROP-03"]


# --------------------------------------------------------------------------- FPGA

@pytest.mark.parametrize("prop", [{**STRING, "default": "abc"}, {**STRUCT}, {**SEQUENCE}],
                         ids=["string", "struct", "sequence"])
def test_non_scalar_property_on_fpga_implementation(ref: dict, tmp_path: Path, prop: dict) -> None:
    """PhyLoopback has an FPGA implementation: its properties become registers, so scalars only."""
    errors = _errors(tmp_path, _with(ref, prop, component="PhyLoopback"))
    assert [e[0] for e in errors] == ["E-PROP-06"]
    assert errors[0][1] == "/components/2/implementations/1"
    assert f"'{prop['id']}' is a {prop['type']}" in errors[0][2]
    # reported with the component, whatever deployment is asked for
    assert [e[0] for e in _errors(tmp_path, _with(ref, prop, component="PhyLoopback"), "host_linux")] == ["E-PROP-06"]


# --------------------------------------------------------------------------- IR

def test_scalar_properties_keep_their_ir_keys(tmp_path: Path, ref: dict) -> None:
    """The reference waveform has scalar properties only: every earlier key is there with the
    same value; `kinds` and `storage_bytes` are the two additions."""
    ir = _ir(tmp_path, ref)
    app = next(c for c in ir["components"] if c["id"] == "AppSource")
    total = next(p for p in app["properties"] if p["id"] == "total_pdus")
    assert total == {"id": "total_pdus", "type": "u32", "default": 1000, "access": "readwrite",
                     "description": "PDUs to send before stopping", "index": 0,
                     "kinds": ["configure", "query"], "storage_bytes": 4}
    ok = next(p for p in app["properties"] if p["id"] == "pdus_ok")
    assert ok["kinds"] == ["query"] and ok["storage_bytes"] == 4
    inst = next(i for i in ir["instances"] if i["id"] == "app")
    value = next(p for p in inst["properties"] if p["id"] == "total_pdus")
    assert value == {"id": "total_pdus", "index": 0, "type": "u32", "c_type": "uint32_t", "access": "readwrite",
                     "value": 2000, "description": "PDUs to send before stopping",
                     "kinds": ["configure", "query"], "storage_bytes": 4}


def test_ir_of_string_struct_sequence(tmp_path: Path, ref: dict) -> None:
    model = _with(ref, {**STRING, "default": "abc"})
    comp = next(c for c in model["components"] if c["id"] == "AppSource")
    comp["properties"] += [copy.deepcopy(STRUCT), {**SEQUENCE, "default": [5, 6], "units": "kHz", "range": {"max": 9}}]
    inst = next(i for i in model["assembly"]["instances"] if i["id"] == "app")
    inst["properties"].update({"name": "xyz", "cfg": {"t": "zz"}, "hops": [7]})
    ir = _ir(tmp_path, model)

    props = {p["id"]: p for p in next(c for c in ir["components"] if c["id"] == "AppSource")["properties"]}
    assert props["name"]["c_type"] == "char" and props["name"]["max_length"] == 8
    assert props["name"]["storage_bytes"] == 9 and props["name"]["default"] == "abc"
    assert props["name"]["kinds"] == ["configure", "query"]

    cfg = props["cfg"]
    assert cfg["c_type"] == "AppSource_cfg_t" and cfg["storage_bytes"] == 8
    assert cfg["default"] == {"a": 1, "t": "ab"}
    assert [(f["id"], f["type"], f["c_type"], f["offset"], f["storage_bytes"], f["default"]) for f in cfg["fields"]] == [
        ("a", "u16", "uint16_t", 0, 2, 1), ("t", "string", "char", 2, 5, "ab")]
    assert cfg["fields"][1]["max_length"] == 4

    hops = props["hops"]
    assert hops["c_type"] == "AppSource_hops_t" and hops["elem"] == "u16" and hops["elem_c_type"] == "uint16_t"
    assert hops["max_count"] == 3 and hops["items_offset"] == 4 and hops["storage_bytes"] == 12
    assert hops["default"] == [5, 6] and hops["units"] == "kHz" and hops["range"] == {"max": 9}

    values = {p["id"]: p for p in next(i for i in ir["instances"] if i["id"] == "app")["properties"]}
    assert values["name"]["value"] == "xyz"
    assert values["cfg"]["value"] == {"a": 1, "t": "zz"}          # a partial override keeps the other fields
    assert values["hops"]["value"] == [7]
    assert values["cfg"]["c_type"] == "AppSource_cfg_t" and values["cfg"]["fields"] == cfg["fields"]
    assert values["hops"]["max_count"] == 3 and values["name"]["max_length"] == 8


def test_absent_defaults_are_normalised(tmp_path: Path, ref: dict) -> None:
    model = _with(ref, dict(STRING))
    comp = next(c for c in model["components"] if c["id"] == "AppSource")
    comp["properties"] += [dict(SEQUENCE), {"id": "cfg", "type": "struct", "access": "readwrite",
                                            "fields": [{"id": "s", "type": "string", "max_length": 3},
                                                       {"id": "n", "type": "u8", "default": 4}]}]
    ir = _ir(tmp_path, model)
    values = {p["id"]: p["value"] for p in next(i for i in ir["instances"] if i["id"] == "app")["properties"]}
    assert values["name"] == "" and values["hops"] == [] and values["cfg"] == {"s": "", "n": 4}


@pytest.mark.parametrize("prop,size,offsets", [
    ({"type": "u8"}, 1, []),
    ({"type": "f64"}, 8, []),
    ({"type": "string", "max_length": 31}, 32, []),
    ({"type": "sequence", "elem": "u8", "max_count": 3}, 8, [0, 4]),          # count, 3 items, tail padding
    ({"type": "sequence", "elem": "u32", "max_count": 8}, 36, [0, 4]),
    ({"type": "sequence", "elem": "u64", "max_count": 2}, 24, [0, 8]),        # items aligned to 8
    ({"type": "sequence", "elem": "f64", "max_count": 1}, 16, [0, 8]),
    ({"type": "struct", "fields": [{"id": "a", "type": "u8"}, {"id": "b", "type": "u32"},
                                   {"id": "c", "type": "u16"}]}, 12, [0, 4, 8]),
    ({"type": "struct", "fields": [{"id": "a", "type": "u8"}, {"id": "b", "type": "u64"}]}, 16, [0, 8]),
    ({"type": "struct", "fields": [{"id": "s", "type": "string", "max_length": 4}, {"id": "b", "type": "u16"}]},
     8, [0, 6]),
    ({"type": "struct", "fields": [{"id": "s", "type": "string", "max_length": 2}]}, 3, [0]),
])
def test_storage_layout(prop: dict, size: int, offsets: list[int]) -> None:
    """Natural alignment, as gcc lays the generated C types out on every supported target.
    The generated <Component>_gen.c repeats these numbers in _Static_assert."""
    assert property_storage(prop) == (size, offsets)


def test_property_value_and_ir_helpers() -> None:
    assert property_value(STRUCT, {"a": 9}, True) == {"a": 9, "t": "ab"}
    assert property_value(STRUCT) == {"a": 1, "t": "ab"}
    assert property_value(SEQUENCE) == [] and property_value(STRING) == ""
    assert property_value(POWER, 5, True) == 5 and property_value(POWER) == 0
    # an IR built without the schema still gets safe text
    assert property_value({**STRING, "default": 'a"b<c'}) == "a_b_c"
    assert property_ir("C", {**POWER, "units": "dBm"}) == {
        "kinds": ["configure", "query"], "storage_bytes": 1, "units": "dBm", "range": {"min": -20, "max": 30}}
    assert property_ir("C", {"id": "n", "type": "u8", "default": 1, "access": "readonly",
                             "kinds": ["query", "allocation"]})["kinds"] == ["allocation", "query"]


# --------------------------------------------------------------------------- the showcase model

@pytest.mark.parametrize("deployment", ["host_linux", "host_split"])
def test_showcase_model_resolves(deployment: str) -> None:
    ir, diags = compiler.compile_file(SHOWCASE, deployment)
    assert ir is not None and not diags.has_errors, [d.message for d in diags.items]
    radio = next(i for i in ir["instances"] if i["id"] == "radio")
    assert radio["kind"] == "device"
    props = {p["id"]: p for p in radio["properties"]}
    assert props["tx_channels"]["kinds"] == ["allocation", "query"] and props["tx_channels"]["access"] == "readonly"
    assert props["channel"]["value"] == {"center_khz": 433920, "bandwidth_khz": 2000, "gain_db": -1.5, "label": "CH-A"}
    assert props["channel"]["storage_bytes"] == 28
    assert props["tx_power_dbm"]["range"] == {"min": -20, "max": 30} and props["tx_power_dbm"]["units"] == "dBm"
    modem = {p["id"]: p for p in next(i for i in ir["instances"] if i["id"] == "modem")["properties"]}
    assert modem["waveform_name"]["value"] == "SHOWCASE-1" and modem["waveform_name"]["storage_bytes"] == 32
    assert modem["hop_set"]["value"] == [433050, 433450, 434050, 434450] and modem["hop_set"]["storage_bytes"] == 36
    assert modem["framing"]["value"] == {"preamble_len": 4, "sync_word": 2596069104, "crc": True}
    assert modem["status_text"]["kinds"] == ["query"]
    # request/reply and operations interfaces arrive lowered: push interfaces and extra ports
    assert all(i["style"] == "push" for i in ir["interfaces"])
    assert {c["id"] for c in ir["connections"]} == {
        "c_tx", "c_rx", "c_radio__call", "c_radio__call_reply", "c_mgmt__set_mode", "c_mgmt__set_mode_reply",
        "c_mgmt__reset_stats"}
    assert [s["id"] for s in ir["source_interfaces"]] == ["RadioControl", "ModemMgmt"]
