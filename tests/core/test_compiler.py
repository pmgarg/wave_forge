"""Tests for the compiler core: loading, semantic rules, resolution, artifact writing."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wf import compiler
from wf.artifacts import Artifact, GenerationConflict, write_artifacts
from wf.diagnostics import Diagnostics
from wf.model import load_json, load_model, load_pack
from wf.paths import repo_root
from wf.resolve import message_layout

REF = repo_root() / "examples" / "ref_waveform" / "model.json"


@pytest.fixture()
def ref() -> dict:
    return json.loads(REF.read_text())


def _check(tmp_path: Path, model: dict, deployment: str | None = None) -> list[str]:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    _, diags = compiler.validate_model_file(path, deployment)
    return [d.rule_id for d in diags.items if d.severity == "error"]


def _dep(model: dict, dep_id: str) -> dict:
    return next(d for d in model["deployments"] if d["id"] == dep_id)


def test_reference_model_is_clean() -> None:
    _, diags = compiler.validate_model_file(REF)
    assert not diags.has_errors
    assert not [d for d in diags.items if d.severity == "warning"]


@pytest.mark.parametrize("deployment,processes", [
    ("host_linux", ["apu_main"]),
    ("host_split", ["apu_main", "rpu_main"]),
    ("host_full", ["apu_main", "pl_sim", "rpu_main"]),
    ("zcu102", ["apu_main", "pl_top", "rpu_main"]),
])
def test_plan_processes(deployment: str, processes: list[str]) -> None:
    ir, diags = compiler.compile_file(REF, deployment)
    assert ir is not None and not diags.has_errors
    assert sorted(p["id"] for p in ir["processes"]) == processes
    assert ir["start_order"][0] == "phy"          # devices start first
    assert set(ir["start_order"][1:]) == {"app", "mac"}   # then applications


def test_plan_is_deterministic() -> None:
    a, _ = compiler.compile_file(REF, "host_split")
    b, _ = compiler.compile_file(REF, "host_split")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert a["ir_digest"] == b["ir_digest"]


def test_scopes_and_transports() -> None:
    ir, _ = compiler.compile_file(REF, "host_split")
    by_id = {c["id"]: c for c in ir["connections"]}
    assert by_id["c_app_mac"]["scope"] == "inter_domain"
    assert by_id["c_app_mac"]["transport"]["id"] == "shm_ring"
    assert by_id["c_app_mac"]["to"]["context"] == "sched"
    ir, _ = compiler.compile_file(REF, "host_linux")
    assert {c["scope"] for c in ir["connections"]} == {"intra_process"}


def test_wire_layout_of_reference_messages(ref: dict) -> None:
    sizes = {m["id"]: message_layout(m)["max_wire_bytes"] for m in ref["messages"]}
    assert sizes == {"Pdu": 264, "Burst": 266}
    ir, _ = compiler.compile_file(REF, "host_linux")
    hashes = {m["id"]: m["type_hash32"] for m in ir["messages"]}
    assert len(set(hashes.values())) == 2


def test_type_hash_changes_with_layout(ref: dict) -> None:
    pdu = next(m for m in ref["messages"] if m["id"] == "Pdu")
    before = message_layout(pdu)["type_hash"]
    changed = copy.deepcopy(pdu)
    changed["fields"][0]["type"] = "u64"
    assert message_layout(changed)["type_hash"] != before


def test_duplicate_keys_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "dup.json"
    path.write_text('{"a": 1, "a": 2}')
    with pytest.raises(Exception):
        load_json(path)


def test_schema_error_is_reported(tmp_path: Path, ref: dict) -> None:
    del ref["assembly"]
    assert "E-SCHEMA-01" in _check(tmp_path, ref) or "E-SCHEMA-02" in _check(tmp_path, ref)


def test_unknown_interface(tmp_path: Path, ref: dict) -> None:
    ref["components"][0]["ports"][0]["interface"] = "Nope"
    assert "E-REF-03" in _check(tmp_path, ref)


def test_unknown_component(tmp_path: Path, ref: dict) -> None:
    ref["assembly"]["instances"][0]["component"] = "Nope"
    assert "E-REF-04" in _check(tmp_path, ref)


def test_duplicate_instance_id(tmp_path: Path, ref: dict) -> None:
    ref["assembly"]["instances"][1]["id"] = ref["assembly"]["instances"][0]["id"]
    assert "E-REF-01" in _check(tmp_path, ref)


def test_property_out_of_range(tmp_path: Path, ref: dict) -> None:
    app = next(i for i in ref["assembly"]["instances"] if i["id"] == "app")
    app["properties"]["total_pdus"] = -1
    assert "E-PROP-01" in _check(tmp_path, ref)


def test_readonly_property_cannot_be_overridden(tmp_path: Path, ref: dict) -> None:
    app = next(i for i in ref["assembly"]["instances"] if i["id"] == "app")
    app["properties"]["pdus_ok"] = 1
    assert "E-PROP-02" in _check(tmp_path, ref)


def test_unconnected_uses_port(tmp_path: Path, ref: dict) -> None:
    ref["assembly"]["connections"] = [c for c in ref["assembly"]["connections"] if c["id"] != "c_mac_phy"]
    for dep in ref["deployments"]:
        dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != "c_mac_phy"]
    assert "E-PORT-04" in _check(tmp_path, ref)


def test_connection_direction(tmp_path: Path, ref: dict) -> None:
    conn = ref["assembly"]["connections"][0]
    conn["from"], conn["to"] = conn["to"], conn["from"]
    assert "E-PORT-01" in _check(tmp_path, ref)


def test_interface_mismatch(tmp_path: Path, ref: dict) -> None:
    by_id = {c["id"]: c for c in ref["assembly"]["connections"]}
    by_id["c_app_mac"]["to"] = by_id["c_phy_mac"]["to"]
    errors = _check(tmp_path, ref)
    assert "E-PORT-02" in errors or "E-PORT-03" in errors


def test_timer_with_unknown_context(tmp_path: Path, ref: dict) -> None:
    impl = ref["components"][0]["implementations"][0]
    impl["timers"][0]["context"] = "nope"
    assert "E-EXEC-01" in _check(tmp_path, ref)


def test_implementation_must_match_domain(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "host_split")
    next(p for p in dep["placements"] if p["instance"] == "mac")["implementation"] = "linux_c"
    assert "E-DEP-04" in _check(tmp_path, ref, "host_split")


def test_unknown_domain(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "host_linux")
    dep["placements"][0]["domain"] = "dsp"
    assert "E-DEP-03" in _check(tmp_path, ref, "host_linux")


def test_missing_placement(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "host_linux")
    dep["placements"] = dep["placements"][1:]
    assert "E-DEP-02" in _check(tmp_path, ref, "host_linux")


def test_transport_not_offered(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "host_split")
    dep["bindings"][0]["transport"] = "rpmsg"
    assert "E-LINK-01" in _check(tmp_path, ref, "host_split")


def test_in_process_transport_across_domains(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "host_split")
    binding = next(b for b in dep["bindings"] if b["connection"] == "c_app_mac")
    binding["transport"] = "local_queue"
    errors = _check(tmp_path, ref, "host_split")
    assert "E-LINK-01" in errors or "E-LINK-02" in errors


def test_rpmsg_payload_limit_and_data_warning(tmp_path: Path, ref: dict) -> None:
    dep = _dep(ref, "zcu102")
    binding = next(b for b in dep["bindings"] if b["connection"] == "c_app_mac")
    binding["transport"] = "rpmsg"
    path = tmp_path / "model.json"
    path.write_text(json.dumps(ref))
    _, diags = compiler.validate_model_file(path, "zcu102")
    ids = {d.rule_id for d in diags.items}
    # A data link on RPMsg is refused by class or warned about, never silently accepted.
    assert ids & {"E-LINK-01", "W-LINK-01"}


def test_illustrative_pack_is_flagged() -> None:
    _, diags = compiler.compile_file(REF, "zcu102")
    assert "I-QUAL-02" in {d.rule_id for d in diags.items}
    _, diags = compiler.compile_file(REF, "host_linux")
    assert "I-QUAL-02" not in {d.rule_id for d in diags.items}


def test_packs_load() -> None:
    for pack_id in ("host_sim", "zcu102"):
        diags = Diagnostics()
        assert load_pack(pack_id, diags) is not None and not diags.has_errors


def test_zcu102_has_no_invented_addresses() -> None:
    diags = Diagnostics()
    pack = load_pack("zcu102", diags)
    assert pack["qualification"] == "illustrative"
    assert all(region["base"] is None for region in pack["memory_regions"])


# --- artifact writer -------------------------------------------------------------------------

def _ir() -> dict:
    ir, _ = compiler.compile_file(REF, "host_linux")
    return ir


def test_writer_generation_gap(tmp_path: Path) -> None:
    out, user = tmp_path / "out", tmp_path / "user"
    arts = [
        Artifact(path="gen/a.txt", content="one\n", ownership="generated", backend="t", origin="x"),
        Artifact(path="user/C/C.c", content="template\n", ownership="user", backend="t", origin="x"),
    ]
    write_artifacts(out, arts, _ir(), user_dir=user)
    assert (out / "gen/a.txt").read_text() == "one\n"
    assert (user / "C/C.c").read_text() == "template\n"

    # User file is never overwritten; generated file is replaced.
    (user / "C/C.c").write_text("mine\n")
    arts[0] = Artifact(path="gen/a.txt", content="two\n", ownership="generated", backend="t", origin="x")
    write_artifacts(out, arts, _ir(), user_dir=user)
    assert (user / "C/C.c").read_text() == "mine\n"
    assert (out / "gen/a.txt").read_text() == "two\n"


def test_writer_refuses_to_overwrite_hand_edit(tmp_path: Path) -> None:
    out = tmp_path / "out"
    arts = [Artifact(path="gen/a.txt", content="one\n", ownership="generated", backend="t", origin="x")]
    write_artifacts(out, arts, _ir(), user_dir=tmp_path / "user")
    (out / "gen/a.txt").write_text("edited by hand\n")
    with pytest.raises(GenerationConflict):
        write_artifacts(out, arts, _ir(), user_dir=tmp_path / "user")
    write_artifacts(out, arts, _ir(), user_dir=tmp_path / "user", force=True)
    assert (out / "gen/a.txt").read_text() == "one\n"


def test_writer_removes_stale_generated_files(tmp_path: Path) -> None:
    out = tmp_path / "out"
    a = Artifact(path="gen/a.txt", content="a\n", ownership="generated", backend="t", origin="x")
    b = Artifact(path="gen/b.txt", content="b\n", ownership="generated", backend="t", origin="x")
    write_artifacts(out, [a, b], _ir(), user_dir=tmp_path / "user")
    write_artifacts(out, [a], _ir(), user_dir=tmp_path / "user")
    assert not (out / "gen/b.txt").exists()


def test_writer_rejects_path_escape(tmp_path: Path) -> None:
    bad = Artifact(path="../evil.txt", content="x\n", ownership="generated", backend="t", origin="x")
    with pytest.raises(Exception):
        write_artifacts(tmp_path / "out", [bad], _ir(), user_dir=tmp_path / "user")
    assert not (tmp_path / "evil.txt").exists()


def test_payload_limit_counts_the_frame_header(tmp_path: Path, ref: dict) -> None:
    # A 480-byte event fits RPMsg's 496-byte payload alone but not with the 24-byte frame header.
    ref["messages"].append({"id": "Note", "version": "1.0.0", "fields": [{"id": "body", "type": "bytes", "max_bytes": 478}]})
    ref["interfaces"].append({"id": "NotePush", "version": "1.0.0", "style": "push", "message": "Note"})
    comp = {c["id"]: c for c in ref["components"]}
    comp["AppSource"]["ports"].append({"id": "note_out", "direction": "uses", "interface": "NotePush"})
    comp["MacScheduler"]["ports"].append({"id": "note_in", "direction": "provides", "interface": "NotePush"})
    for impl in comp["MacScheduler"]["implementations"]:
        impl["handlers"].append({"port": "note_in", "context": impl["contexts"][0]["id"]})
    ref["assembly"]["connections"].append({"id": "c_note", "from": "app.note_out", "to": "mac.note_in",
                                           "class": "event", "queue_depth": 4, "overflow": "drop_new"})
    for dep in ref["deployments"]:
        if dep["id"] == "zcu102":
            dep["bindings"].append({"connection": "c_note", "transport": "rpmsg"})
        elif dep["id"] == "host_linux":
            dep["bindings"].append({"connection": "c_note", "transport": "local_queue"})
        else:
            dep["bindings"].append({"connection": "c_note", "transport": "shm_ring"})
    assert "E-LINK-03" in _check(tmp_path, ref, "zcu102")
    assert _check(tmp_path, ref, "host_linux") == []


def test_axi_lite_message_binding_is_flagged(tmp_path: Path, ref: dict) -> None:
    # A control connection to the FPGA may be bound to axi_lite; the compiler says how it is carried.
    conn = next(c for c in ref["assembly"]["connections"] if c["id"] == "c_mac_phy")
    conn["class"] = "control"
    dep = _dep(ref, "host_full")
    next(b for b in dep["bindings"] if b["connection"] == "c_mac_phy")["transport"] = "axi_lite"
    path = tmp_path / "model.json"
    path.write_text(json.dumps(ref))
    _, diags = compiler.validate_model_file(path, "host_full")
    assert "W-LINK-02" in {d.rule_id for d in diags.items}
    # FPGA-XCVR: the Burst message is larger than the AXI4-Lite command mailbox (256 bytes).
    warning = next(d for d in diags.items if d.rule_id == "W-LINK-02")
    assert "256" in warning.message and "AXI4-Stream" in warning.message


def test_small_axi_lite_message_uses_the_mailbox_without_warning() -> None:
    # FPGA-XCVR: a message of at most 256 bytes on axi_lite is carried by the command mailbox.
    path = Path(__file__).resolve().parents[1] / "fpga" / "mbox" / "model.json"
    _, diags = compiler.validate_model_file(path, "host_full")
    assert [d.rule_id for d in diags.items if d.severity in ("error", "warning")] == []


# --- untrusted text ----------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "ok */ int evil(void); /*",
    "line one\nline two",
    "<script>alert(1)</script>",
    "${CMAKE_COMMAND}",
    "$(touch x)",
    "</b> closing tag",
])
def test_hostile_description_is_rejected(tmp_path: Path, ref: dict, text: str) -> None:
    ref["messages"][0]["description"] = text
    assert "E-SCHEMA-01" in _check(tmp_path, ref)


@pytest.mark.parametrize("text", [
    "frame size < 64 bytes",
    'the "fast" path',
    "costs $5 per unit",
    "path C:\\temp",
    "a -> b, 3 > 2, `code`",
])
def test_ordinary_prose_is_accepted_and_neutralised_in_the_ir(tmp_path: Path, ref: dict, text: str) -> None:
    from wf.resolve import safe_text
    ref["messages"][0]["description"] = text
    assert _check(tmp_path, ref) == []
    out = safe_text(text)
    assert '"' not in out and "\\" not in out and "<" not in out and "$" not in out


def test_ir_text_is_neutralised_even_without_the_schema(ref: dict) -> None:
    from wf.resolve import resolve, safe_text
    assert "*/" not in safe_text("a */ b") and "<" not in safe_text("<b>") and "\n" not in safe_text("a\nb")
    ref["components"][0]["description"] = 'x */ __attribute__((constructor)) void f(void){} /* <b> $ENV "q"'
    diags = Diagnostics()
    ir = resolve(ref, "host_linux", load_pack("host_sim", diags), diags)
    text = json.dumps(ir)
    assert "*/" not in text and "<b>" not in text


@pytest.mark.parametrize("field,value", [
    (("domains", 0, "toolchain", "cc"), "gcc; touch /tmp/x"),
    (("domains", 0, "toolchain", "cflags"), ["-O2", "$(touch x)"]),
    (("links", 0, "transports", 0, "implementation"), "x; system(\"id\")"),
    (("fpga", "part"), 'xc7"; exec id; #'),
])
def test_hostile_pack_fields_are_rejected(tmp_path: Path, field: tuple, value: object) -> None:
    from wf.model import validate_pack_schema
    pack = json.loads((repo_root() / "packs" / "boards" / "zcu102.json").read_text())
    node = pack
    for key in field[:-1]:
        node = node[key]
    node[field[-1]] = value
    diags = Diagnostics()
    validate_pack_schema(pack, diags)
    assert diags.has_errors
