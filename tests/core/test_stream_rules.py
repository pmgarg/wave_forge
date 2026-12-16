"""WINNF-XCVR2 (gap row T3): interface style ``stream`` (host/wf/streams.py). A stream interface
is lowered to a push interface of the same id and a generated ``<interface>Block`` sample block
message; E-STREAM-01 refuses one that cannot be lowered; E-XCVR-01 compares its rate_hz with the
board's RF front end. Generation, build and the generated tests: tests/native/test_streams.py."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from wf import compiler
from wf.agent import checks
from wf.diagnostics import Diagnostics
from wf.lower import lower_model
from wf.paths import repo_root
from wf.streams import block_message, lower_streams

LIBRARY_ENTRY = repo_root() / "library" / "components" / "transceiver.json"
XCVR_EXAMPLE = repo_root() / "examples" / "transceiver_loopback" / "model.json"

STREAM_FIXTURE = repo_root() / "tests" / "native" / "fixtures" / "stream" / "model.json"
STREAM = {"id": "RxIq", "version": "1.2.0", "style": "stream", "sample_type": "ci16", "block_samples": 64,
          "rate_hz": 1920000, "description": "Receive samples"}


def stream_model(**stream) -> dict:
    """A radio that sends sample blocks on stream interface RxIq to a sink, both in one Linux process
    (the native test fixture), with the stream's keys changed by `stream`."""
    model = json.loads(STREAM_FIXTURE.read_text())
    model["interfaces"][0].update(stream)
    return model


def stream_only_model() -> dict:
    """The fixture without its hand-written message: every message comes from the stream."""
    model = stream_model()
    model["messages"] = []
    model["interfaces"] = [i for i in model["interfaces"] if i["id"] == "RxIq"]
    for comp in model["components"]:
        comp["ports"] = [p for p in comp["ports"] if p["id"] != "ctl"]
        for impl in comp["implementations"]:
            impl["handlers"] = [h for h in impl["handlers"] if h["port"] != "ctl"]
    model["assembly"]["connections"] = [c for c in model["assembly"]["connections"] if c["id"] != "c_ctl"]
    for dep in model["deployments"]:
        dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != "c_ctl"]
    return model


def _compile(tmp: Path, model: dict, deployment: str = "one", pack_dirs=None) -> tuple[dict | None, list]:
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, deployment, pack_dirs)
    return ir, list(diags.items)


def _errors(items: list, rule: str | None = None) -> list:
    return [d for d in items if d.severity == "error" and (rule is None or d.rule_id == rule)]


# ------------------------------------------------------------------ lowering
def test_a_stream_is_lowered_to_push_and_a_block_message():
    model = stream_model()
    before = copy.deepcopy(model)
    diags = Diagnostics()
    out = lower_streams(model, diags)
    assert not diags.items and model == before, "the input is not changed"
    iface = next(i for i in out["interfaces"] if i["id"] == "RxIq")
    assert iface == {"id": "RxIq", "version": "1.2.0", "style": "push", "message": "RxIqBlock",
                     "sample_type": "ci16", "block_samples": 64, "rate_hz": 1920000,
                     "description": "Receive samples"}
    block = out["messages"][-1]
    assert block["id"] == "RxIqBlock" and block["version"] == "1.2.0"
    assert [(f["id"], f["type"]) for f in block["fields"]] == [
        ("channel", "u8"), ("flags", "u8"), ("burst_id", "u32"), ("block_seq", "u32"), ("first_sample", "u64"),
        ("time_ns", "u64"), ("count", "u16"), ("iq", "array")]
    assert block["fields"][6]["range"] == {"min": 1, "max": 64}
    assert (block["fields"][7]["elem"], block["fields"][7]["count"]) == ("i16", 128)
    # ports and connections are unchanged: a stream is one-way, like push
    assert out["components"] == model["components"] and out["assembly"] == model["assembly"]


@pytest.mark.parametrize("sample_type, elem", [("ci16", "i16"), ("ci32", "i32"), ("cf32", "f32")])
def test_sample_type_gives_the_element_type(sample_type, elem):
    iq = block_message({**STREAM, "sample_type": sample_type})["fields"][-1]
    assert iq["elem"] == elem and iq["count"] == 2 * STREAM["block_samples"]


def test_lowering_is_idempotent_and_leaves_other_models_alone():
    diags = Diagnostics()
    once = lower_model(stream_model(), diags)
    assert once is not None and not diags.has_errors
    assert lower_model(once, diags) is once and not diags.items
    plain = json.loads(XCVR_EXAMPLE.read_text())
    assert lower_streams(plain, diags) is plain


def test_the_block_is_the_library_sample_block_convention():
    """XcvrSamples written as a stream of 256 ci16 samples gives the fields of XcvrSampleBlock
    (the library adds a range on channel, for at most four channels)."""
    library = json.loads(LIBRARY_ENTRY.read_text())
    sample_block = next(m for m in library["messages"] if m["id"] == "XcvrSampleBlock")
    block = block_message({"id": "XcvrSamples", "version": "0.1.0", "style": "stream", "sample_type": "ci16",
                           "block_samples": 256, "rate_hz": 61440000})
    strip = [{k: v for k, v in f.items() if not (f["id"] == "channel" and k == "range")}
             for f in sample_block["fields"]]
    assert block["fields"] == strip


def test_the_ir_carries_the_stream_metadata(tmp_path):
    ir, items = _compile(tmp_path, stream_model())
    assert ir is not None and not _errors(items), [d.format() for d in items]
    iface = next(i for i in ir["interfaces"] if i["id"] == "RxIq")
    assert (iface["style"], iface["message"], iface["rate_hz"]) == ("push", "RxIqBlock", 1920000)
    block = next(m for m in ir["messages"] if m["id"] == "RxIqBlock")
    count = next(f for f in block["fields"] if f["id"] == "count")
    assert count["range"] == {"min": 1, "max": 64}
    assert block["max_wire_bytes"] >= 2 * 64 * 2


def test_a_model_whose_messages_all_come_from_streams(tmp_path):
    """No hand-written message at all: the schema accepts an empty list, the generated block is
    the only message of the IR."""
    ir, items = _compile(tmp_path, stream_only_model())
    assert ir is not None and not _errors(items), [d.format() for d in items]
    assert [m["id"] for m in ir["messages"]] == ["RxIqBlock"]
    assert [i["id"] for i in ir["interfaces"]] == ["RxIq"]


def test_an_empty_message_list_still_needs_messages_for_push_interfaces(tmp_path):
    model = stream_only_model()
    model["interfaces"].append({"id": "CtlPush", "version": "1.0.0", "style": "push", "message": "Ctl"})
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items, "E-REF-02")


def test_the_messages_key_is_still_required(tmp_path):
    model = stream_only_model()
    del model["messages"]
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items)


# ------------------------------------------------------------------ refusals
@pytest.mark.parametrize("change", [{"sample_type": "cs8"}, {"block_samples": 0}, {"block_samples": 32768},
                                    {"rate_hz": 0}, {"rate_hz": "fast"}])
def test_the_schema_refuses_bad_stream_keys(tmp_path, change):
    ir, items = _compile(tmp_path, stream_model(**change))
    assert ir is None and _errors(items)


@pytest.mark.parametrize("missing", ["sample_type", "block_samples", "rate_hz"])
def test_the_schema_needs_every_stream_key(tmp_path, missing):
    model = stream_model()
    del model["interfaces"][0][missing]
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items)


def test_a_stream_with_a_message_is_refused(tmp_path):
    ir, items = _compile(tmp_path, stream_model(message="Ctl"))
    assert ir is None
    [diag] = _errors(items, "E-STREAM-01")
    assert diag.path == "/interfaces/0/message" and "RxIqBlock" in diag.message


def test_a_taken_block_id_is_refused(tmp_path):
    model = stream_model()
    model["messages"].append({"id": "RxIqBlock", "version": "1.0.0", "fields": [{"id": "x", "type": "u8"}]})
    ir, items = _compile(tmp_path, model)
    assert ir is None
    [diag] = _errors(items, "E-STREAM-01")
    assert "already used" in diag.message


def test_a_too_long_block_id_is_refused():
    model = stream_model(id="S" * 60)
    model["components"][0]["ports"][0]["interface"] = model["components"][1]["ports"][0]["interface"] = "S" * 60
    diags = Diagnostics()
    assert lower_streams(model, diags) is None
    assert [d.rule_id for d in diags.items] == ["E-STREAM-01"] and "64" in diags.items[0].message


def test_stream_keys_on_an_operations_interface_are_refused():
    model = stream_model()
    model["interfaces"].append({"id": "Ops", "version": "1.0.0", "style": "operations",
                                "operations": [{"id": "go", "request": "Ctl"}], "rate_hz": 10})
    diags = Diagnostics()
    assert lower_streams(model, diags) is None
    assert [(d.rule_id, d.path) for d in diags.items] == [("E-STREAM-01", "/interfaces/2/rate_hz")]


def test_a_push_interface_with_stream_keys_must_be_the_lowered_form():
    diags = Diagnostics()
    lowered = lower_streams(stream_model(), diags)
    forged = copy.deepcopy(lowered)
    forged["interfaces"][0]["block_samples"] = 32          # no longer matches RxIqBlock
    assert lower_streams(forged, diags) is None and diags.items[-1].rule_id == "E-STREAM-01"
    partial = copy.deepcopy(lowered)
    del partial["interfaces"][0]["rate_hz"]
    diags = Diagnostics()
    assert lower_streams(partial, diags) is None and "lacks rate_hz" in diags.items[0].message


def test_rule_is_explained():
    row = checks.explain_rule("E-STREAM-01")
    assert row and row["source"] == "compiler" and "stream" in row["rationale"]


# ------------------------------------------------------------------ against the RF front end
def _transceiver_on_stream(rate_hz: float) -> dict:
    """The transceiver example with its Rx sample interface written as a stream."""
    model = json.loads(XCVR_EXAMPLE.read_text())
    model["interfaces"].append({"id": "XcvrRxStream", "version": "1.0.0", "style": "stream", "sample_type": "ci16",
                                "block_samples": 16, "rate_hz": rate_hz})
    xcvr = next(c for c in model["components"] if c["id"] == "Transceiver")
    xcvr["ports"].append({"id": "rx_stream", "direction": "uses", "interface": "XcvrRxStream", "optional": True})
    return model


def test_a_stream_within_the_front_end_rate_passes(tmp_path):
    ir, items = _compile(tmp_path, _transceiver_on_stream(61.44e6), "host_linux")
    assert ir is not None and not _errors(items), [d.format() for d in items]


def test_a_stream_faster_than_the_front_end_is_refused(tmp_path):
    ir, items = _compile(tmp_path, _transceiver_on_stream(122.88e6), "host_linux")
    assert ir is None
    [diag] = _errors(items, "E-XCVR-01")
    assert "rx_stream" in diag.message and "XcvrRxStream" in diag.message and "61440000" in diag.message
