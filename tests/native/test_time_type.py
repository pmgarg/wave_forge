"""WINNF-TIME2: the model type ``time`` (message fields and properties).

A time is the runtime's ``wf_time``: i64 ns, u32 uncertainty_ns, u16 timebase, u16 flags. A
message field of type time is a ``wf_time`` member and 16 bytes on the wire; a time property is
lowered to a struct property of those four members and has the C type ``wf_time``. Values in
the model are written ``{"ns": .., "timebase": "tai", "uncertainty_ns": ..}``; rule E-PROP-07
reports one that cannot be lowered.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from native_support import GEN_FLAGS, REPO, RUNTIME, generate, need_freertos, need_tools, tree_digest, wf
from wf import compiler
from wf.diagnostics import Diagnostics
from wf.time_types import (TIME_FIELDS, TIME_WIRE_BYTES, TIMEBASES, UNCERTAINTY_UNKNOWN, lower_time_properties,
                           time_value)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "time_type"
MODEL = FIXTURE / "model.json"
USER = FIXTURE / "user"
WF_H = REPO / "runtime" / "include" / "wf" / "wf.h"


def _model() -> dict:
    return json.loads(MODEL.read_text())


def _compile(tmp: Path, model: dict, deployment: str = "one") -> tuple[dict | None, list]:
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, deployment)
    return ir, list(diags.items)


def _errors(items: list, rule: str) -> list:
    return [d for d in items if d.rule_id == rule and d.severity == "error"]


def _comp(ir: dict, cid: str) -> dict:
    return next(c for c in ir["components"] if c["id"] == cid)


def _prop(props: list, pid: str) -> dict:
    return next(p for p in props if p["id"] == pid)


# ------------------------------------------------------------------ the names match the runtime
def test_timebase_ids_are_those_of_the_runtime():
    text = WF_H.read_text()
    ids = {m.group(1).lower(): int(m.group(2)) for m in re.finditer(r"#define WF_TB_([A-Z0-9]+) (\d+)u", text)}
    for name in ("monotonic", "terminal", "tai", "utc"):
        assert TIMEBASES[name] == ids[name], name
    assert TIMEBASES["specific0"] == ids["specific0"] and TIMEBASES["specific15"] == ids["specific0"] + 15
    assert TIMEBASES["xcvr0"] == ids["xcvr0"] and TIMEBASES["xcvr15"] == ids["xcvr0"] + 15
    assert max(TIMEBASES.values()) + 1 == ids["count"]
    assert not any(4 <= v < 16 for v in TIMEBASES.values())   # reserved ids have no name
    unknown = int(re.search(r"WF_TIME_UNCERTAINTY_UNKNOWN\s+0x([0-9A-Fa-f]+)u", text).group(1), 16)
    assert UNCERTAINTY_UNKNOWN == unknown
    assert [f for f, _ in TIME_FIELDS] == ["ns", "uncertainty_ns", "tb", "flags"]
    assert TIME_WIRE_BYTES == 16


# ------------------------------------------------------------------ message fields
def test_a_time_field_is_a_wf_time_of_16_wire_bytes():
    ir, items = compiler.compile_file(MODEL, "split")
    assert ir is not None, [d.format() for d in items.items]
    msg = ir["messages"][0]
    at = next(f for f in msg["fields"] if f["id"] == "at")
    assert at == {"id": "at", "type": "time", "c_type": "wf_time", "wire_max_bytes": 16}
    assert msg["max_wire_bytes"] == 4 + 16 + 1 and msg["fixed_size"]


def test_a_range_on_a_time_field_is_refused(tmp_path):
    model = _model()
    model["messages"][0]["fields"][1]["range"] = {"min": 0, "max": 10}
    ir, items = _compile(tmp_path, model)
    assert ir is None and _errors(items, "E-MSG-01")


def test_the_type_hash_changes_with_the_field_type(tmp_path):
    base, _ = _compile(tmp_path, _model())
    model = _model()
    model["messages"][0]["fields"][1] = {"id": "at", "type": "i64"}
    other, _ = _compile(tmp_path, model)
    assert base["messages"][0]["type_hash"] != other["messages"][0]["type_hash"]


# ------------------------------------------------------------------ properties
def test_a_time_property_is_lowered_to_the_members_of_wf_time():
    ir, items = compiler.compile_file(MODEL, "one")
    assert ir is not None, [d.format() for d in items.items]
    epoch = _prop(_comp(ir, "Stamper")["properties"], "epoch")
    assert epoch["type"] == "struct" and epoch["time"] is True and epoch["storage_bytes"] == 16
    assert [(f["id"], f["type"], f["offset"]) for f in epoch["fields"]] == \
        [("ns", "i64", 0), ("uncertainty_ns", "u32", 8), ("tb", "u16", 12), ("flags", "u16", 14)]
    assert epoch["default"] == {"ns": 123456789, "uncertainty_ns": 1000, "tb": TIMEBASES["tai"], "flags": 0}
    assert epoch["kinds"] == ["configure", "query"]
    # the instance value of the assembly is a time value too; uncertainty_ns defaults to 0
    st = next(i for i in ir["instances"] if i["id"] == "st")
    assert _prop(st["properties"], "epoch")["value"] == {"ns": -5, "uncertainty_ns": 0, "tb": 3, "flags": 0}


def test_a_time_property_without_default_is_unknown():
    ir, _ = compiler.compile_file(MODEL, "one")
    last = _prop(_comp(ir, "Checker")["properties"], "last")
    assert last["time"] is True and last["access"] == "readonly"
    assert last["default"] == {"ns": 0, "uncertainty_ns": UNCERTAINTY_UNKNOWN, "tb": TIMEBASES["terminal"], "flags": 0}


@pytest.mark.parametrize("timebase", sorted(TIMEBASES))
def test_every_timebase_name_is_accepted(timebase):
    diags = Diagnostics()
    assert time_value({"ns": 1, "timebase": timebase}, "/x", diags) == \
        {"ns": 1, "uncertainty_ns": 0, "tb": TIMEBASES[timebase], "flags": 0}
    assert not diags.has_errors


@pytest.mark.parametrize("value", [
    {"ns": 2**63 - 1, "timebase": "tai", "uncertainty_ns": 0xFFFFFFFF},
    {"ns": -2**63, "timebase": "utc", "uncertainty_ns": 0},
])
def test_the_limits_of_a_time_value_are_accepted(value):
    diags = Diagnostics()
    out = time_value(value, "/x", diags)
    assert out is not None and out["ns"] == value["ns"] and out["uncertainty_ns"] == value["uncertainty_ns"]


BAD_DEFAULTS = {
    "not an object": [123],
    "a number": 5,
    "unknown key": {"ns": 1, "timebase": "tai", "tb": 2},
    "flags are not written": {"ns": 1, "timebase": "tai", "flags": 1},
    "no ns": {"timebase": "tai"},
    "no timebase": {"ns": 1},
    "ns is a float": {"ns": 1.5, "timebase": "tai"},
    "ns is a bool": {"ns": True, "timebase": "tai"},
    "ns is a string": {"ns": "1", "timebase": "tai"},
    "ns above i64": {"ns": 2**63, "timebase": "tai"},
    "ns below i64": {"ns": -2**63 - 1, "timebase": "tai"},
    "unknown timebase": {"ns": 1, "timebase": "gps"},
    "upper case timebase": {"ns": 1, "timebase": "TAI"},
    "timebase id": {"ns": 1, "timebase": 2},
    "reserved name": {"ns": 1, "timebase": "specific16"},
    "negative uncertainty": {"ns": 1, "timebase": "tai", "uncertainty_ns": -1},
    "uncertainty above u32": {"ns": 1, "timebase": "tai", "uncertainty_ns": 2**32},
    "uncertainty is a float": {"ns": 1, "timebase": "tai", "uncertainty_ns": 1.0},
}


@pytest.mark.parametrize("case", sorted(BAD_DEFAULTS))
def test_a_bad_default_is_refused(tmp_path, case):
    model = _model()
    _prop(model["components"][0]["properties"], "epoch")["default"] = BAD_DEFAULTS[case]
    ir, items = _compile(tmp_path, model)
    assert ir is None
    errs = _errors(items, "E-PROP-07")
    assert errs and all(e.path.startswith("/components/0/properties/0/default") for e in errs), \
        [d.format() for d in items]


@pytest.mark.parametrize("case", ["unknown timebase", "ns is a float", "unknown key"])
def test_a_bad_instance_value_is_refused(tmp_path, case):
    model = _model()
    model["assembly"]["instances"][0]["properties"]["epoch"] = BAD_DEFAULTS[case]
    ir, items = _compile(tmp_path, model)
    assert ir is None
    errs = _errors(items, "E-PROP-07")
    assert errs and errs[0].path.startswith("/assembly/instances/0/properties/epoch"), [d.format() for d in items]


@pytest.mark.parametrize("key,value", [("range", {"min": 0, "max": 1}), ("units", "ns"), ("max_length", 4),
                                       ("fields", []), ("elem", "u8"), ("max_count", 2)])
def test_keys_that_do_not_apply_to_a_time_property_are_refused(tmp_path, key, value):
    model = _model()
    _prop(model["components"][0]["properties"], "epoch")[key] = value
    ir, items = _compile(tmp_path, model)
    assert ir is None
    assert _errors(items, "E-PROP-07") or _errors(items, "E-SCHEMA-01"), [d.format() for d in items]


def test_every_error_is_reported_at_once(tmp_path):
    model = _model()
    _prop(model["components"][0]["properties"], "epoch")["default"] = {"ns": 1.5, "timebase": "gps",
                                                                       "uncertainty_ns": -1}
    model["assembly"]["instances"][0]["properties"]["epoch"] = {"ns": 0, "timebase": "nope"}
    _, items = _compile(tmp_path, model)
    paths = sorted(e.path for e in _errors(items, "E-PROP-07"))
    assert paths == ["/assembly/instances/0/properties/epoch/timebase",
                     "/components/0/properties/0/default/ns",
                     "/components/0/properties/0/default/timebase",
                     "/components/0/properties/0/default/uncertainty_ns"]


def test_a_time_property_in_a_kind_it_cannot_have_is_refused(tmp_path):
    model = _model()
    _prop(model["components"][0]["properties"], "epoch")["kinds"] = ["allocation"]
    ir, items = _compile(tmp_path, model)
    assert ir is None and (_errors(items, "E-PROP-05") or _errors(items, "E-SCHEMA-01")), [d.format() for d in items]


def test_lowering_is_pure_and_a_model_without_time_is_the_same_object():
    model = _model()
    before = copy.deepcopy(model)
    diags = Diagnostics()
    out = lower_time_properties(model, diags)
    assert model == before and out is not model and not diags.has_errors
    assert _prop(out["components"][0]["properties"], "epoch")["type"] == "struct"
    plain = copy.deepcopy(model)
    for comp in plain["components"]:
        comp["properties"] = [p for p in comp["properties"] if p["type"] != "time"]
    assert lower_time_properties(plain, diags) is plain
    assert lower_time_properties(None, diags) is None
    no_assembly = copy.deepcopy(model)
    del no_assembly["assembly"]
    assert "assembly" not in lower_time_properties(no_assembly, diags)


def test_the_rule_is_explained():
    from wf.agent import checks
    row = checks.explain_rule("E-PROP-07")
    assert row is not None and "timebase" in row["rationale"]


# ------------------------------------------------------------------ generated code
def _gen(tmp: Path, deployment: str, *backends: str) -> Path:
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(USER, user)
    generate(MODEL, deployment, out, user, *(("--backends", ",".join(backends)) if backends else ()))
    return out


def test_generated_c_uses_wf_time(tmp_path):
    out = _gen(tmp_path, "one", "native")
    gen = out / "gen"
    headers = {p.name: p.read_text() for p in gen.rglob("*.h")}
    msg_h = next(t for n, t in headers.items() if re.search(r"\bstruct\b", t) and "Stamp" in n)
    assert re.search(r"\bwf_time at;", msg_h)
    stamper = next(t for n, t in headers.items() if "Stamper" in n and "typedef wf_time Stamper_epoch_t;" in t)
    assert re.search(r"sizeof\(Stamper_epoch_t\)\s*==\s*16", stamper)
    codec = "\n".join(p.read_text() for p in gen.rglob("*.c") if "Stamp" in p.name)
    assert "WF_TB_COUNT" in codec and "WF_INVALID" in codec   # the decoder refuses unknown timebases


def test_generated_docs_show_the_four_members(tmp_path):
    out = _gen(tmp_path, "one", "docs")
    text = "\n".join(p.read_text() for p in (out / "gen" / "docs").glob("*.md"))
    for row in ("`at.ns` | `i64`", "`at.uncertainty_ns` | `u32`", "`at.tb` | `u16`", "`at.flags` | `u16`"):
        assert row in text, row


def _wire(seq: int, ns: int, unc: int, tb: int, flags: int, mark: int) -> bytes:
    """Stamp on the wire, from docs/contracts.md section 4 (independent of the generator)."""
    return struct.pack("<IqIHHB", seq, ns, unc, tb, flags, mark)


def test_the_codec_matches_the_wire_rules(tmp_path):
    """The generated Stamp codec against bytes computed here; unknown timebase ids are malformed."""
    need_tools("cc")
    out = _gen(tmp_path, "one", "native")
    common = out / "gen" / "common"
    cases = [(1, 0, 0, 0, 0, 0), (0xFFFFFFFF, -1, 0xFFFFFFFE, 2, 1, 255), (7, 2**63 - 1, 1000, 47, 0xFFFF, 1),
             (8, -2**63, 5, 16, 0, 2), (9, 123456789, 0, 3, 0, 3), (10, 5, 6, 32, 0, 4)]
    bad_tb = [4, 15, 48, 0xFFFF]
    lines = ['#include <stdio.h>', '#include <string.h>', '#include "Stamp.h"', "int main(void) {", "    int bad = 0;",
             "    uint8_t buf[64]; size_t len = 0; Stamp m; Stamp back;"]
    for i, (seq, ns, unc, tb, flags, mark) in enumerate(cases):
        want = _wire(seq, ns, unc, tb, flags, mark)
        hexes = ", ".join(f"0x{b:02x}" for b in want)
        lines += [
            "    memset(&m, 0, sizeof m);",
            f"    m.seq = {seq}u; m.at.ns = INT64_C({ns}); m.at.uncertainty_ns = {unc}u;"
            if ns != -2**63 else f"    m.seq = {seq}u; m.at.ns = INT64_MIN; m.at.uncertainty_ns = {unc}u;",
            f"    m.at.tb = {tb}u; m.at.flags = {flags}u; m.mark = {mark}u;",
            f"    {{ static const uint8_t want[] = {{{hexes}}};",
            "      if (Stamp_encode(&m, buf, sizeof buf, &len) != WF_OK || len != sizeof want || memcmp(buf, want, len) != 0)"
            f" {{ printf(\"encode {i}\\n\"); bad++; }}",
            "      memset(&back, 0x5a, sizeof back);",
            "      if (Stamp_decode(want, sizeof want, &back) != WF_OK || back.at.ns != m.at.ns ||"
            " back.at.uncertainty_ns != m.at.uncertainty_ns || back.at.tb != m.at.tb || back.at.flags != m.at.flags ||"
            f" back.seq != m.seq || back.mark != m.mark) {{ printf(\"decode {i}\\n\"); bad++; }}",
            f"      if (Stamp_decode(want, sizeof want - 1u, &back) != WF_INVALID) {{ printf(\"short {i}\\n\"); bad++; }}",
            "    }",
        ]
    for tb in bad_tb:
        hexes = ", ".join(f"0x{b:02x}" for b in _wire(1, 2, 3, tb, 0, 4))
        lines += [f"    {{ static const uint8_t frame[] = {{{hexes}}};",
                  f"      if (Stamp_decode(frame, sizeof frame, &back) != WF_INVALID) {{ printf(\"tb {tb}\\n\"); bad++; }} }}"]
    lines += ["    printf(\"bad %d\\n\", bad);", "    return bad != 0;", "}"]
    driver = tmp_path / "driver.c"
    driver.write_text("\n".join(lines) + "\n")
    exe = tmp_path / "driver"
    proc = subprocess.run(["cc", *GEN_FLAGS, f"-I{common}", f"-I{RUNTIME / 'include'}", str(driver),
                           str(common / "Stamp_codec.c"), "-o", str(exe)], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-4000:]
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and "bad 0" in proc.stdout, proc.stdout


# ------------------------------------------------------------------ end to end
def _run(tmp: Path, deployment: str) -> dict:
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(USER, user)
    generate(MODEL, deployment, out, user)
    before = tree_digest(user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0 and report["component_tests"]["passed"] > 0
    assert tree_digest(user) == before
    run = report["system"]["run"]
    assert run["ok"] and run["acceptance"]["no_heap_violations"]
    for proc_report in run["processes"].values():
        assert proc_report["result"]["heap_violations"] == 0
    return run


def _check_run(run: dict) -> None:
    ck = run["summary"]["instances"]["ck"]["properties"]
    assert ck["checked"] == ck["rounds"] == 20 and ck["bad"] == 0, ck
    assert ck["last"]["tb"] == TIMEBASES["terminal"] and ck["last"]["uncertainty_ns"] != UNCERTAINTY_UNKNOWN, ck
    st = run["summary"]["instances"]["st"]["properties"]
    assert st["epoch"] == {"ns": -5, "uncertainty_ns": 0, "tb": TIMEBASES["utc"], "flags": 0}, st


def test_end_to_end_in_one_process(tmp_path):
    _check_run(_run(tmp_path, "one"))


def test_end_to_end_across_the_wire_to_the_rtos_simulator(tmp_path):
    need_freertos()
    run = _run(tmp_path, "split")
    assert run["summary"]["instances"]["ck"]["process"] == "rpu_main"
    _check_run(run)
