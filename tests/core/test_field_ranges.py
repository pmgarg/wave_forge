"""WINNF-XCVR2 (gap row T12): declared ranges of message fields. The schema and E-MSG-01 refuse a
range that cannot be honoured; the IR carries a valid one to the backends, and it is part of the
message type hash. Generation, build and run: tests/native/test_field_ranges.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from wf import compiler
from wf.agent import checks
from wf.paths import repo_root
from wf.rules_fields import numeric_type

MODEL = repo_root() / "tests" / "native" / "fixtures" / "field_ranges" / "model.json"


def _model() -> dict:
    return json.loads(MODEL.read_text())


def _field(model: dict, fid: str, msg: str = "Cmd") -> dict:
    message = next(m for m in model["messages"] if m["id"] == msg)
    return next(f for f in message["fields"] if f["id"] == fid)


def _compile(tmp: Path, model: dict) -> tuple[dict | None, list]:
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, "c")
    return ir, list(diags.items)


def _errors(items: list, rule: str | None = None) -> list:
    return [d for d in items if d.severity == "error" and (rule is None or d.rule_id == rule)]


def test_fixture_compiles_and_the_ir_carries_the_ranges(tmp_path):
    ir, items = _compile(tmp_path, _model())
    assert ir is not None and not _errors(items), [d.format() for d in items]
    cmd = next(m for m in ir["messages"] if m["id"] == "Cmd")
    ranges = {f["id"]: f.get("range") for f in cmd["fields"]}
    assert ranges == {"seq": None, "level": {"min": 1, "max": 9}, "trim": {"min": -100, "max": 100},
                      "gain": {"min": 0.0, "max": 2.0}, "stamp": {"min": 1000}, "taps": {"max": 500},
                      "wide": {"min": 0, "max": 255}, "flag": None, "note": None}
    tally = next(m for m in ir["messages"] if m["id"] == "Tally")
    assert all("range" not in f for f in tally["fields"])


def test_a_range_is_part_of_the_type_hash(tmp_path):
    base, _ = _compile(tmp_path, _model())
    model = _model()
    _field(model, "level")["range"]["max"] = 8
    narrower, _ = _compile(tmp_path, model)
    model = _model()
    del _field(model, "level")["range"]
    without, _ = _compile(tmp_path, model)
    hashes = {ir["messages"][0]["type_hash"] for ir in (base, narrower, without)}
    assert len(hashes) == 3, "two peers with different ranges must not take each other's messages"


@pytest.mark.parametrize("ftype, extra", [("bool", {}), ("bytes", {"max_bytes": 4})])
def test_the_schema_refuses_a_range_on_bool_and_bytes(tmp_path, ftype, extra):
    model = _model()
    _field(model, "flag").update({"type": ftype, "range": {"min": 0, "max": 1}, **extra})
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items)


def test_e_msg_01_refuses_a_range_on_an_array_of_bool(tmp_path):
    model = _model()
    _field(model, "taps").update({"elem": "bool", "range": {"max": 1}})
    ir, items = _compile(tmp_path, model)
    assert ir is None
    [diag] = _errors(items, "E-MSG-01")
    assert diag.path == "/messages/0/fields/5/range" and "bool" in diag.message


@pytest.mark.parametrize("fid, rng, key", [
    ("level", {"min": -1, "max": 9}, "min"),          # u8 has no -1
    ("level", {"min": 1, "max": 256}, "max"),         # nor 256
    ("trim", {"min": -40000}, "min"),                 # outside i16
    ("stamp", {"min": 2**64}, "min"),                 # outside u64
    ("taps", {"max": 0.5}, "max"),                    # not an integer
])
def test_e_msg_01_refuses_a_bound_that_is_not_a_value_of_the_type(tmp_path, fid, rng, key):
    model = _model()
    _field(model, fid)["range"] = rng
    ir, items = _compile(tmp_path, model)
    assert ir is None
    paths = {d.path for d in _errors(items, "E-MSG-01")}
    index = [f["id"] for f in model["messages"][0]["fields"]].index(fid)
    assert paths == {f"/messages/0/fields/{index}/range/{key}"}


def test_a_bool_bound_is_refused(tmp_path):
    model = _model()
    _field(model, "level")["range"] = {"min": True}
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items)


@pytest.mark.parametrize("fid, rng", [("level", {"min": 9, "max": 1}), ("gain", {"min": 2.5, "max": 2.0})])
def test_e_msg_01_refuses_min_above_max(tmp_path, fid, rng):
    model = _model()
    _field(model, fid)["range"] = rng
    ir, items = _compile(tmp_path, model)
    assert ir is None
    [diag] = _errors(items, "E-MSG-01")
    assert "above max" in diag.message


def test_float_bounds_need_not_be_integers_and_min_equal_max_is_allowed(tmp_path):
    model = _model()
    _field(model, "gain")["range"] = {"min": -0.25, "max": 1e30}
    _field(model, "level")["range"] = {"min": 5, "max": 5}
    ir, items = _compile(tmp_path, model)
    assert ir is not None and not _errors(items), [d.format() for d in items]


def test_every_error_is_reported_at_once(tmp_path):
    model = _model()
    _field(model, "level")["range"] = {"min": 300}
    _field(model, "trim")["range"] = {"min": 5, "max": -5}
    ir, items = _compile(tmp_path, model)
    assert ir is None and len(_errors(items, "E-MSG-01")) == 2


def test_numeric_type():
    assert numeric_type({"type": "u8"}) == "u8"
    assert numeric_type({"type": "f64"}) == "f64"
    assert numeric_type({"type": "array", "elem": "i16"}) == "i16"
    for field in ({"type": "bool"}, {"type": "bytes"}, {"type": "array", "elem": "bool"}, {"type": "time"}):
        assert numeric_type(field) is None, field


def test_rule_is_explained():
    text = checks.explain_rule("E-MSG-01")
    assert text and "range" in json.dumps(text)
