"""The Studio service: the JSON API around one model file and its safety guards."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from wf import service as studio_service
from wf.diagnostics import Diagnostics
from wf.model import load_pack
from wf.resolve import resolve

from studio_support import REFERENCE_MODEL, REPO, rule_ids

# ---------------------------------------------------------------- session


def test_session_describes_model_packs_and_library(studio):
    status, session = studio.get("/api/session")
    assert status == 200
    assert session["model_path"] == str(studio.model_path)
    assert session["model"] == json.loads(REFERENCE_MODEL.read_text())
    assert session["layout"] == {"version": 1, "nodes": {}}
    assert session["tool_version"]
    assert isinstance(session["backends"], list)
    assert set(session["capabilities"]) >= {"build", "run", "test"}
    assert len(session["token"]) >= 24
    assert session["warnings"] == [] and session["library_errors"] == []

    packs = {p["id"]: p for p in session["packs"]}
    assert {"host_sim", "zcu102"} <= set(packs)
    assert packs["zcu102"]["qualification"] == "illustrative"
    assert packs["host_sim"]["qualification"] == "experimental"
    assert [(d["id"], d["kind"]) for d in packs["host_sim"]["domains"]] == [("apu", "linux"), ("rpu", "rtos"), ("pl", "fpga")]
    link = next(l for l in packs["zcu102"]["links"] if {l["a"], l["b"]} == {"apu", "rpu"})
    assert {t["id"] for t in link["transports"]} == {"rpmsg", "shm_ring"}
    assert all("toolchain" not in d for d in packs["host_sim"]["domains"])

    components = {entry["component"]["id"] for entry in session["library"]}
    assert {"TrafficGenerator", "PduRouter", "TdmaMac", "LoopbackPhy", "StatsSink"} <= components


def test_session_reports_a_model_that_does_not_parse(studio):
    studio.model_path.write_text("{ not json", encoding="utf-8")
    status, session = studio.get("/api/session")
    assert status == 200
    assert session["model"] is None
    assert rule_ids(session["diagnostics"]) == {"E-PARSE-01"}

    studio.model_path.write_text(json.dumps({"schema_version": "0.2.0"}), encoding="utf-8")
    _, session = studio.get("/api/session")
    assert session["model"] is None, "a model without the schema's shape is not handed to the editor"
    assert rule_ids(session["diagnostics"]) == {"E-SCHEMA-01"}


def test_session_warns_about_integers_a_browser_cannot_hold(studio):
    model = studio.model()
    model["components"].append({
        "id": "Wide", "kind": "service", "ports": [],
        "properties": [{"id": "big", "type": "u64", "default": 2**60, "access": "readwrite"}],
        "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
                             "contexts": [{"id": "main", "priority": 1, "stack_bytes": 4096}]}]})
    studio.model_path.write_text(json.dumps(model), encoding="utf-8")
    _, session = studio.get("/api/session")
    assert [w["code"] for w in session["warnings"]] == ["unsafe_integer"]
    assert session["warnings"][0]["paths"] == ["/components/3/properties/0/default"]


# ---------------------------------------------------------------- validate


def test_validate_reference_model_has_no_errors(studio):
    status, result = studio.post("/api/validate", {"model": studio.model()})
    assert status == 200
    assert result["ok"] is True and result["schema_valid"] is True
    assert result["counts"]["error"] == 0 and result["counts"]["warning"] == 0
    assert rule_ids(result["diagnostics"]) == {"I-QUAL-01", "I-QUAL-02"}

    _, one = studio.post("/api/validate", {"model": studio.model(), "deployment": "host_linux"})
    assert one["diagnostics"] == [], "validating one host deployment yields no notes about zcu102"


def test_validate_reports_the_compilers_rule_ids(studio):
    # A deleted connection leaves a required uses port open.
    model = studio.model()
    model["assembly"]["connections"] = [c for c in model["assembly"]["connections"] if c["id"] != "c_app_mac"]
    for dep in model["deployments"]:
        dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != "c_app_mac"]
    _, result = studio.post("/api/validate", {"model": model})
    assert result["ok"] is False and result["schema_valid"] is True
    assert rule_ids(result["diagnostics"], "error") == {"E-PORT-04"}
    assert rule_ids(result["diagnostics"], "warning") == {"W-PORT-01"}
    error = next(d for d in result["diagnostics"] if d["rule_id"] == "E-PORT-04")
    assert error["path"] == "/assembly/instances/0" and "app.tx" in error["message"]
    assert set(error) == {"rule_id", "severity", "path", "message", "hint"}

    # An in-process transport across two domains.
    model = studio.model()
    split = next(d for d in model["deployments"] if d["id"] == "host_split")
    split["bindings"][0]["transport"] = "local_queue"
    _, result = studio.post("/api/validate", {"model": model})
    assert rule_ids(result["diagnostics"], "error") == {"E-LINK-01"}, "host_sim offers no local_queue between apu and rpu"

    # A property override outside the range of its type.
    model = studio.model()
    model["assembly"]["instances"][0]["properties"]["payload_len"] = 70000
    _, result = studio.post("/api/validate", {"model": model})
    assert rule_ids(result["diagnostics"], "error") == {"E-PROP-01"}

    # A structurally broken model stops at the schema.
    model = studio.model()
    model["assembly"]["instances"][0]["id"] = "9 lives"
    del model["components"][0]["kind"]
    _, result = studio.post("/api/validate", {"model": model})
    assert result["schema_valid"] is False
    assert rule_ids(result["diagnostics"]) == {"E-SCHEMA-01"}

    _, result = studio.post("/api/validate", {"model": "nonsense"})
    assert result["schema_valid"] is False and rule_ids(result["diagnostics"]) == {"E-PARSE-01"}


# ---------------------------------------------------------------- save


def test_save_round_trip_preserves_semantics_and_writes_the_sidecar(studio):
    original_bytes = studio.model_path.read_bytes()
    model = studio.model()
    layout = {"version": 1, "nodes": {"app": {"x": 10, "y": 20.26}, "mac": {"x": 350, "y": 20}, "bad id": {"x": 1, "y": 2},
                                      "phy": {"x": "left", "y": 0}}}

    status, result = studio.put("/api/model", {"model": model, "layout": layout})
    assert status == 200
    assert result["saved"] is True and result["layout_saved"] is True and result["conflict"] is False
    assert result["counts"]["error"] == 0

    text = studio.model_path.read_text(encoding="utf-8")
    assert json.loads(text) == json.loads(original_bytes), "saving must not change the meaning of the model"
    assert text == json.dumps(model, indent=2, ensure_ascii=False) + "\n", "stable formatting: 2-space indent, trailing newline"
    assert list(json.loads(text)) == list(model), "key order is kept"
    backup = studio.model_path.with_name("model.json.bak")
    assert backup.read_bytes() == original_bytes, "one backup of the previous content"

    sidecar = studio.model_path.with_name("model.layout.json")
    assert json.loads(sidecar.read_text()) == {"version": 1, "nodes": {"app": {"x": 10.0, "y": 20.3}, "mac": {"x": 350.0, "y": 20.0}}}
    assert '"nodes"' not in text and '"x"' not in text, "positions never enter the model"
    assert not list(studio.model_path.parent.glob("*.wf-tmp")), "no temporary files are left behind"

    # A second, edited save: the backup now holds the first saved version.
    edited = copy.deepcopy(model)
    edited["assembly"]["instances"][1]["properties"]["slot_budget"] = 16
    _, result = studio.put("/api/model", {"model": edited})
    assert result["saved"] is True and result["layout_saved"] is False
    assert studio.model() == edited
    assert backup.read_text(encoding="utf-8") == text

    # Saving identical content again touches nothing.
    before = (studio.model_path.stat().st_mtime_ns, backup.read_bytes())
    _, result = studio.put("/api/model", {"model": edited})
    assert result["saved"] is True
    assert (studio.model_path.stat().st_mtime_ns, backup.read_bytes()) == before

    _, session = studio.get("/api/session")
    assert session["model"] == edited
    assert session["layout"]["nodes"]["app"] == {"x": 10.0, "y": 20.3}
    assert session["model_sha256"] == result["model_sha256"]


def test_save_refuses_a_model_that_fails_the_schema(studio):
    original = studio.model_path.read_bytes()
    model = studio.model()
    model["assembly"]["connections"][0]["class"] = "telepathy"
    status, result = studio.put("/api/model", {"model": model})
    assert status == 200
    assert result["saved"] is False
    assert rule_ids(result["diagnostics"]) == {"E-SCHEMA-01"}
    assert studio.model_path.read_bytes() == original
    assert not studio.model_path.with_name("model.json.bak").exists()


def test_save_keeps_work_in_progress_with_semantic_errors(studio):
    model = studio.model()
    model["assembly"]["connections"].pop(0)
    for dep in model["deployments"]:
        dep["bindings"].pop(0)
    _, result = studio.put("/api/model", {"model": model})
    assert result["saved"] is True, "a model that parses is saved even while it has semantic errors"
    assert "E-PORT-04" in rule_ids(result["diagnostics"], "error")
    assert studio.model() == model


def test_save_detects_a_change_on_disk(studio):
    _, session = studio.get("/api/session")
    model = session["model"]
    other = copy.deepcopy(model)
    other["description"] = "edited by another tool"
    studio.model_path.write_text(json.dumps(other), encoding="utf-8")

    _, status_now = studio.get("/api/status")
    assert status_now["model_sha256"] != session["model_sha256"]

    model["description"] = "edited in the studio"
    _, result = studio.put("/api/model", {"model": model, "base_sha256": session["model_sha256"]})
    assert result["saved"] is False and result["conflict"] is True
    assert studio.model()["description"] == "edited by another tool"

    _, result = studio.put("/api/model", {"model": model, "base_sha256": session["model_sha256"], "force": True})
    assert result["saved"] is True
    assert studio.model()["description"] == "edited in the studio"
    assert json.loads(studio.model_path.with_name("model.json.bak").read_text())["description"] == "edited by another tool"


def test_layout_can_be_saved_on_its_own(studio):
    before = studio.model_path.read_bytes()
    status, result = studio.put("/api/layout", {"layout": {"nodes": {"phy": {"x": -5, "y": 7}}}})
    assert status == 200 and result == {"layout_saved": True}
    assert json.loads(studio.model_path.with_name("model.layout.json").read_text())["nodes"] == {"phy": {"x": -5.0, "y": 7.0}}
    assert studio.model_path.read_bytes() == before
    status, _ = studio.put("/api/layout", {"layout": [1, 2, 3]})
    assert status == 400


# ---------------------------------------------------------------- plan


def test_plan_returns_the_resolved_ir(studio):
    status, result = studio.post("/api/plan", {"model": studio.model(), "deployment": "host_split"})
    assert status == 200
    ir = result["ir"]
    assert ir["deployment"] == "host_split" and ir["board"]["id"] == "host_sim"
    assert {p["id"] for p in ir["processes"]} == {"apu_main", "rpu_main"}
    assert {c["transport"]["id"] for c in ir["connections"]} == {"shm_ring"}
    assert rule_ids(result["diagnostics"], "error") == set()

    _, result = studio.post("/api/plan", {"model": studio.model(), "deployment": "nowhere"})
    assert result["ir"] is None and rule_ids(result["diagnostics"]) == {"E-DEP-01"}
    status, _ = studio.post("/api/plan", {"model": studio.model(), "deployment": "../x"})
    assert status == 400


# ---------------------------------------------------------------- transports


def _options(result: dict, connection: str) -> dict:
    return {t["id"]: t for t in result["connections"][connection]["transports"]}


def test_transports_legality_on_the_illustrative_board(studio):
    status, result = studio.post("/api/transports", {"model": studio.model(), "deployment": "zcu102", "connection": "c_app_mac"})
    assert status == 200
    assert result["source"] == "compiler" and result["board"] == "zcu102"
    assert result["link"] == {"from_domain": "apu", "to_domain": "rpu", "scope": "inter_domain"}
    assert result["message"] == {"id": "Pdu", "max_wire_bytes": 264}
    assert list(result["connections"]) == ["c_app_mac"]
    options = {t["id"]: t for t in result["transports"]}
    assert set(options) == {"rpmsg", "shm_ring"}

    rpmsg = options["rpmsg"]
    assert rpmsg["legal"] is False and "does not carry data links" in rpmsg["reason"]
    assert rpmsg["rule_ids"] == ["E-LINK-01"]
    assert rpmsg["classes"] == ["control", "event"] and rpmsg["max_payload_bytes"] == 496
    assert rpmsg["qualification"] == "illustrative" and rpmsg["selected"] is False

    shm = options["shm_ring"]
    assert shm["legal"] is True and shm["reason"] == "" and shm["selected"] is True
    assert shm["max_payload_bytes"] == 4096 and shm["implementation"] == "reserved_ddr_ipi"
    assert [n["rule_id"] for n in shm["notes"]] == ["I-QUAL-01"]


def test_transports_scope_class_and_fpga_rules(studio):
    model = studio.model()
    _, linux = studio.post("/api/transports", {"model": model, "deployment": "host_linux"})
    assert set(linux["connections"]) == {"c_app_mac", "c_mac_phy", "c_phy_mac", "c_mac_app"}
    options = _options(linux, "c_app_mac")
    assert linux["connections"]["c_app_mac"]["link"]["scope"] == "intra_process"
    assert options["local_queue"]["legal"] and options["local_queue"]["selected"]
    # `direct` runs the handler in the sender's thread; MacScheduler has a timer in its own context, so the
    # compiler refuses it for this link (E-LINK-04) and the option says why.
    assert options["direct"]["max_payload_bytes"] is None
    assert not options["direct"]["legal"] and options["direct"]["rule_ids"] == ["E-LINK-04"]
    assert "timer" in options["direct"]["reason"]
    assert not options["shm_ring"]["legal"] and "between processes or domains" in options["shm_ring"]["reason"]
    assert options["shm_ring"]["rule_ids"] == ["E-LINK-02"]
    assert not options["unix_socket"]["legal"] and "does not carry data links" in options["unix_socket"]["reason"]

    _, full = studio.post("/api/transports", {"model": model, "deployment": "host_full"})
    options = _options(full, "c_mac_phy")
    assert options["axi_stream"]["legal"] and options["axi_stream"]["selected"]
    assert not options["axi_lite"]["legal"]

    # A control link flips which AXI transport is legal; two processes in one domain allow the ring.
    control = copy.deepcopy(model)
    next(c for c in control["assembly"]["connections"] if c["id"] == "c_mac_phy")["class"] = "control"
    _, full = studio.post("/api/transports", {"model": control, "deployment": "host_full"})
    options = _options(full, "c_mac_phy")
    assert options["axi_lite"]["legal"] and not options["axi_stream"]["legal"]
    assert full["connections"]["c_mac_phy"]["selected"] == "axi_stream", "the current (now illegal) choice is still reported"

    two_processes = copy.deepcopy(model)
    host_linux = next(d for d in two_processes["deployments"] if d["id"] == "host_linux")
    next(p for p in host_linux["placements"] if p["instance"] == "phy")["process"] = "phy_proc"
    _, split = studio.post("/api/transports", {"model": two_processes, "deployment": "host_linux"})
    options = _options(split, "c_mac_phy")
    assert split["connections"]["c_mac_phy"]["link"]["scope"] == "inter_process"
    assert options["shm_ring"]["legal"] and not options["local_queue"]["legal"]
    assert "only works inside one process" in options["local_queue"]["reason"]


def test_transports_payload_limit(studio):
    model = studio.model()
    model["messages"][0]["fields"][2]["max_bytes"] = 8000       # Pdu now needs 8008 bytes on the wire
    _, result = studio.post("/api/transports", {"model": model, "deployment": "host_split", "connection": "c_app_mac"})
    ring = {t["id"]: t for t in result["transports"]}["shm_ring"]
    assert result["message"]["max_wire_bytes"] == 8008
    assert ring["legal"] is False and ring["rule_ids"] == ["E-LINK-03"]
    assert "'Pdu'" in ring["reason"] and "4096" in ring["reason"]   # the compiler's own wording, limit included


def test_transports_fallback_agrees_with_the_compiler(studio):
    """While the model does not resolve, the pack-rule fallback must give the compiler's verdicts."""
    model = studio.model()
    variants = [("as is", model)]
    control = copy.deepcopy(model)
    for conn in control["assembly"]["connections"]:
        conn["class"] = "control"
    variants.append(("control links", control))
    big = copy.deepcopy(model)
    big["messages"][0]["fields"][2]["max_bytes"] = 8000
    variants.append(("large message", big))
    edge = copy.deepcopy(model)
    edge["messages"][0]["fields"][2]["max_bytes"] = 4080   # fits a 4096-byte link alone, not with a frame header
    variants.append(("message at the payload limit", edge))

    compared = 0
    for label, variant in variants:
        # An extra instance without connections makes the model fail before bindings are judged.
        broken = copy.deepcopy(variant)
        broken["assembly"]["instances"].append({"id": "spare", "component": "PhyLoopback"})
        for dep in variant["deployments"]:
            _, by_compiler = studio.post("/api/transports", {"model": variant, "deployment": dep["id"]})
            _, by_rules = studio.post("/api/transports", {"model": broken, "deployment": dep["id"]})
            assert by_compiler["source"] == "compiler" and by_rules["source"] == "pack_rules"
            for conn_id, info in by_compiler["connections"].items():
                expected = {t["id"]: t["legal"] for t in info["transports"]}
                actual = {t["id"]: t["legal"] for t in by_rules["connections"][conn_id]["transports"]}
                assert actual == expected, f"{label}: {dep['id']} {conn_id}"
                assert all(t["reason"] for t in by_rules["connections"][conn_id]["transports"] if not t["legal"])
                compared += len(expected)
    assert compared >= 60


def test_transports_verdicts_match_a_real_resolve(studio):
    """Each verdict is what resolve() says when that transport is actually bound."""
    model = studio.model()
    for dep_index, dep in enumerate(model["deployments"]):
        diags = Diagnostics()
        pack = load_pack(dep["board"], diags)
        _, result = studio.post("/api/transports", {"model": model, "deployment": dep["id"]})
        for conn_id, info in result["connections"].items():
            for option in info["transports"]:
                trial = copy.deepcopy(model)
                binding = next(b for b in trial["deployments"][dep_index]["bindings"] if b["connection"] == conn_id)
                binding["transport"] = option["id"]
                trial_diags = Diagnostics()
                ir = resolve(trial, dep["id"], pack, trial_diags)
                assert option["legal"] == (ir is not None), f"{dep['id']} {conn_id} {option['id']}"


def test_transports_for_unplaced_instances_and_unknown_ids(studio):
    model = studio.model()
    split = next(d for d in model["deployments"] if d["id"] == "host_split")
    split["placements"] = [p for p in split["placements"] if p["instance"] != "phy"]
    _, result = studio.post("/api/transports", {"model": model, "deployment": "host_split"})
    assert result["source"] == "pack_rules"
    unplaced = result["connections"]["c_mac_phy"]
    assert unplaced["available"] is False and unplaced["transports"] == []
    assert "phy" in unplaced["reason"] and "not placed" in unplaced["reason"]
    assert _options(result, "c_app_mac")["shm_ring"]["legal"] is True

    status, _ = studio.post("/api/transports", {"model": studio.model(), "deployment": "host_split", "connection": "c_nope"})
    assert status == 404
    status, _ = studio.post("/api/transports", {"model": studio.model(), "deployment": "nowhere"})
    assert status == 404
    status, result = studio.post("/api/transports", {"model": {"id": "x"}, "deployment": "host_split"})
    assert status == 200 and result["connections"] == {} and rule_ids(result["diagnostics"]) == {"E-SCHEMA-01"}


# ---------------------------------------------------------------- generate and files


def test_generate_writes_into_the_model_directory(studio, workdir):
    status, result = studio.post("/api/generate", {"deployment": "host_linux"})
    assert status == 200
    assert result["ok"] is True, result
    assert result["out"] == "out/host_linux" and result["user_dir"] == "user"
    summary = result["summary"]
    assert set(summary) >= {"written", "kept_user_files", "removed", "orphan_user_files", "backends"}
    manifest = json.loads((workdir / "out" / "host_linux" / "wf-manifest.json").read_text())
    assert manifest["deployment"] == "host_linux" and manifest["model_id"] == "RefWaveform"
    assert manifest["user_dir"] == str(workdir / "user")
    for rel in summary["written"]:
        target = workdir / "user" / rel[len("user/"):] if rel.startswith("user/") else workdir / "out" / "host_linux" / rel
        assert target.is_file(), rel
    if summary["backends"]:
        assert summary["written"], "installed backends produce files"
    else:
        assert "no generator backend" in result["message"]

    # A named output directory stays inside <model dir>/out.
    _, custom = studio.post("/api/generate", {"deployment": "host_split", "out": "custom/split"})
    assert custom["ok"] is True and custom["out"] == "out/custom/split"
    assert (workdir / "out" / "custom" / "split" / "wf-manifest.json").is_file()
    _, absolute = studio.post("/api/generate", {"deployment": "host_split", "out": str(workdir / "out" / "abs")})
    assert absolute["ok"] is True and absolute["out"] == "out/abs"


def test_generate_refuses_paths_outside_out_and_reports_errors(studio, workdir, tmp_path):
    for bad in ("../escape", "a/../../escape", str(tmp_path / "elsewhere"), "/etc/wf", "."):
        status, result = studio.post("/api/generate", {"deployment": "host_linux", "out": bad})
        assert status == 403, bad
        assert result["error"]["code"] == "forbidden_path"
    assert not (workdir / "escape").exists() and not (tmp_path / "elsewhere").exists()

    (workdir / "out").mkdir()
    os.symlink(tmp_path, workdir / "out" / "link")
    status, _ = studio.post("/api/generate", {"deployment": "host_linux", "out": "link/x"})
    assert status == 403, "an output path through a symlink is refused"

    status, result = studio.post("/api/generate", {"deployment": "nowhere"})
    assert status == 200 and result["ok"] is False
    assert rule_ids(result["diagnostics"]) == {"E-DEP-01"}

    # The saved model is what gets generated; when it has errors nothing is written.
    model = studio.model()
    model["assembly"]["connections"].pop(0)
    for dep in model["deployments"]:
        dep["bindings"].pop(0)
    assert studio.put("/api/model", {"model": model})[1]["saved"] is True
    _, result = studio.post("/api/generate", {"deployment": "host_linux"})
    assert result["ok"] is False and "E-PORT-04" in rule_ids(result["diagnostics"])
    assert not (workdir / "out" / "host_linux").exists()


def test_generate_reports_a_hand_edited_generated_file(studio, workdir):
    _, first = studio.post("/api/generate", {"deployment": "host_linux"})
    generated = [rel for rel in first["summary"]["written"] if not rel.startswith("user/")]
    if not generated:
        pytest.skip("no generator backend is installed, so there is no generated file to edit")
    victim = workdir / "out" / "host_linux" / generated[0]
    victim.write_text(victim.read_text() + "\n/* hand edit */\n")
    _, second = studio.post("/api/generate", {"deployment": "host_linux"})
    assert second["ok"] is False and "edited by hand" in second["conflict"]
    _, forced = studio.post("/api/generate", {"deployment": "host_linux", "force": True})
    assert forced["ok"] is True
    assert "hand edit" not in victim.read_text()


def test_file_endpoint_is_confined_to_out_and_user(studio, workdir, tmp_path):
    studio.post("/api/generate", {"deployment": "host_linux"})
    (workdir / "user").mkdir(exist_ok=True)
    (workdir / "user" / "notes.c").write_text("/* mine */\n")

    status, result = studio.get("/api/file?path=out/host_linux/wf-manifest.json")
    assert status == 200
    assert result["path"] == "out/host_linux/wf-manifest.json" and result["binary"] is False and result["truncated"] is False
    assert json.loads(result["content"])["deployment"] == "host_linux"
    status, result = studio.get("/api/file?path=user/notes.c")
    assert status == 200 and result["content"] == "/* mine */\n"
    status, result = studio.get(f"/api/file?path={workdir}/user/notes.c")
    assert status == 200, "an absolute path inside the allowed directories is accepted"

    secret = tmp_path / "secret.txt"
    secret.write_text("do not serve")
    os.symlink(secret, workdir / "out" / "host_linux" / "leak.txt")
    os.symlink(tmp_path, workdir / "out" / "linkdir")
    refused = [
        "model.json",                                   # outside out/ and user/
        "out/../model.json",                            # traversal
        "out/host_linux/../../model.json",
        "user/../../secret.txt",
        "..%2Fsecret.txt",
        str(secret),                                    # absolute, elsewhere
        "/etc/passwd",
        "out/host_linux/leak.txt",                      # symlink to a file outside
        "out/linkdir/secret.txt",                       # symlink directory on the way
        "out",                                          # the bare root is not a file
    ]
    for path in refused:
        status, result = studio.get("/api/file?path=" + path.replace(" ", "%20"))
        assert status in (403, 404), f"{path}: {status}"
        assert "do not serve" not in json.dumps(result)
    assert studio.get("/api/file?path=out/../model.json")[0] == 403
    assert studio.get("/api/file?path=out/host_linux/leak.txt")[0] == 403
    assert studio.get("/api/file?path=out/host_linux/missing.c")[0] == 404
    assert studio.get("/api/file")[0] == 400

    (workdir / "out" / "host_linux" / "blob.bin").write_bytes(b"\x00\x01\x02")
    _, blob = studio.get("/api/file?path=out/host_linux/blob.bin")
    assert blob["binary"] is True and blob["content"] == ""

    _, tree = studio.get("/api/tree")
    paths = {f["path"] for f in tree["files"]}
    assert "out/host_linux/wf-manifest.json" in paths and "user/notes.c" in paths
    assert "out/host_linux/leak.txt" not in paths and not any(p.startswith("out/linkdir") for p in paths)
    _, sub = studio.get("/api/tree?root=user")
    assert {f["path"] for f in sub["files"]} >= {"user/notes.c"} and all(f["path"].startswith("user/") for f in sub["files"])
    assert studio.get("/api/tree?root=..")[0] == 403


# ---------------------------------------------------------------- build and run


def test_build_and_run_say_so_when_the_commands_are_missing(studio, monkeypatch):
    monkeypatch.setattr(studio.service, "_command_available", lambda command: False)
    for endpoint in ("/api/build", "/api/run"):
        status, result = studio.post(endpoint, {"deployment": "host_linux"})
        assert status == 200
        assert result["available"] is False and "not available" in result["message"]


def test_availability_probe_matches_the_installed_cli(studio):
    probe = subprocess.run([sys.executable, "-m", "wf", "build", "--help"], capture_output=True, check=False)
    assert studio.service._command_available("build") is (probe.returncode == 0)
    assert studio.service._command_available("definitely_not_a_command") is False


def _fake_tool(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake_wf.py"
    script.write_text("import sys, time\nargs = sys.argv[1:]\n" + body)
    return script


def test_build_and_run_shell_out_with_bounded_output(studio, workdir, tmp_path, monkeypatch):
    report = {"status": "ok", "processes": [{"process": "apu_main", "status": "ok", "heap_guard": True, "heap_violations": 0,
                                             "instances": {"app": {"state": "released", "properties": {"pdus_ok": 2000}}},
                                             "connections": {"c_app_mac": {"sent": 2000, "delivered": 2000, "full": 0, "dropped": 0, "deadline_miss": 0}},
                                             "contexts": {"app.gen": {"dispatched": 2100, "queue_high_water": 3, "timer_overruns": 0}}}]}
    script = _fake_tool(tmp_path, f"""
if args[0] == "build":
    sys.stderr.write("warning: fake compiler\\n")
    print("x" * 200000)
    print("built", " ".join(args[1:]))
    sys.exit(0 if "--strict" not in args else 7)
print("log line before the report")
print({json.dumps(json.dumps(report))})
""")
    calls = []

    def fake_argv(*args):
        calls.append(list(args))
        return [sys.executable, str(script), *args]

    monkeypatch.setattr(studio.service, "_command_available", lambda command: True)
    monkeypatch.setattr(studio.service, "_wf_argv", fake_argv)

    _, early = studio.post("/api/build", {"deployment": "host_linux"})
    assert early["available"] is True and early["exit_code"] is None and "Generate first" in early["message"]
    assert calls == [], "nothing is started before something was generated"

    assert studio.post("/api/generate", {"deployment": "host_linux"})[1]["ok"] is True
    out_dir = str(workdir / "out" / "host_linux")

    _, build = studio.post("/api/build", {"deployment": "host_linux"})
    assert build["exit_code"] == 0 and build["timed_out"] is False
    assert build["command"] == "wf build out/host_linux"
    assert build["stdout_tail"].rstrip().endswith(f"built {out_dir}")
    assert len(build["stdout_tail"]) <= studio_service.TAIL_BYTES and build["stdout_truncated"] is True
    assert build["stderr_tail"] == "warning: fake compiler\n"
    assert calls[-1] == ["build", out_dir]

    _, strict = studio.post("/api/build", {"deployment": "host_linux", "strict": True})
    assert strict["exit_code"] == 7 and calls[-1] == ["build", out_dir, "--strict"]

    _, run = studio.post("/api/run", {"deployment": "host_linux", "duration_ms": 1500})
    assert run["exit_code"] == 0 and calls[-1] == ["run", out_dir, "--duration-ms", "1500", "--json"]
    assert run["report"] == report
    _, run = studio.post("/api/run", {"deployment": "host_linux"})
    assert calls[-1] == ["run", out_dir, "--json"]

    for bad in (-1, 10**9, "soon", True, 1.5):
        status, _ = studio.post("/api/run", {"deployment": "host_linux", "duration_ms": bad})
        assert status == 400, bad
    assert studio.post("/api/build", {"deployment": "host_linux", "out": "../../x"})[0] == 403


def test_run_tool_times_out_and_kills_the_process_group(studio, tmp_path):
    marker = tmp_path / "child-survived"
    script = _fake_tool(tmp_path, f"""
import subprocess
subprocess.Popen([sys.executable, "-c", "import time, pathlib; time.sleep(3); pathlib.Path({str(marker)!r}).write_text('x')"])
print("started", flush=True)
time.sleep(60)
""")
    started = time.monotonic()
    result = studio.service._run_tool([sys.executable, str(script)], timeout_s=0.8)
    assert result["timed_out"] is True and result["exit_code"] != 0
    assert time.monotonic() - started < 10
    assert result["stdout_tail"] == "started\n"
    time.sleep(3.5)
    assert not marker.exists(), "children of the timed-out tool are killed with it"


def test_extract_report_variants():
    extract = studio_service.extract_report
    assert extract("") is None and extract("plain text\n") is None
    assert extract('{"status": "ok", "processes": []}\n') == {"status": "ok", "processes": []}
    assert extract('noise\n{"status": "failed"}\n') == {"status": "failed"}
    lines = 'boot\nWF_RESULT {"process": "apu_main", "status": "ok"}\nWF_RESULT {"process": "rpu_main", "status": "failed"}\nWF_RESULT {broken\n'
    assert extract(lines) == {"processes": [{"process": "apu_main", "status": "ok"}, {"process": "rpu_main", "status": "failed"}]}


def test_build_and_run_with_the_installed_tools(studio, workdir):
    """Generate, build and run the reference waveform through the API with the real `wf build` and `wf run`."""
    import shutil
    _, session = studio.get("/api/session")
    if not (session["capabilities"]["build"] and session["capabilities"]["run"]):
        pytest.skip("`wf build` / `wf run` are not part of this installation")
    user_code = REFERENCE_MODEL.parent / "user"
    if not user_code.is_dir():
        pytest.skip("the reference waveform has no user code directory to build")
    shutil.copytree(user_code, workdir / "user")

    _, generated = studio.post("/api/generate", {"deployment": "host_linux"})
    assert generated["ok"] is True, generated
    status, built = studio.post("/api/build", {"deployment": "host_linux"})
    assert status == 200 and built["available"] is True
    if built["exit_code"] == 3:
        pytest.skip("`wf build` reports a missing tool chain: " + built["stderr_tail"][-300:])
    assert built["exit_code"] == 0, built["stderr_tail"][-2000:]
    assert built["command"] == "wf build out/host_linux"

    status, ran = studio.post("/api/run", {"deployment": "host_linux"})
    assert status == 200 and ran["available"] is True
    assert ran["exit_code"] == 0 and ran["timed_out"] is False, ran["stdout_tail"][-2000:]
    report = ran["report"]
    assert report["ok"] is True and report["deployment"] == "host_linux"
    result = report["processes"]["apu_main"]["result"]
    assert result["status"] == "ok" and set(result["instances"]) == {"app", "mac", "phy"}
    assert set(result["connections"]) == {"c_app_mac", "c_mac_phy", "c_phy_mac", "c_mac_app"}


# ---------------------------------------------------------------- guards


def test_host_header_guard(studio):
    for host in ("evil.example", f"evil.example:{studio.port}", "127.0.0.1.evil.example", "localhost.evil.example", "", "127.0.0.1:80:80"):
        status, _headers, body = studio.raw("GET", "/api/session", headers={"Host": host})
        assert status == 403, host
        assert json.loads(body)["error"]["code"] == "forbidden_host"
        assert b"token" not in body
    status, _headers, _body = studio.raw("GET", "/", headers={"Host": "attacker.test"})
    assert status == 403, "static files are guarded as well"
    for host in (f"127.0.0.1:{studio.port}", f"localhost:{studio.port}", "localhost", f"LOCALHOST:{studio.port}", f"[::1]:{studio.port}"):
        status, _headers, _body = studio.raw("GET", "/api/status", headers={"Host": host})
        assert status == 200, host
    status, _headers, _body = studio.raw("GET", "/api/status", headers={"Host": None})
    assert status == 403, "a request without a Host header is refused"


def test_state_changing_requests_need_token_json_and_same_origin(studio):
    payload = {"model": studio.model()}
    body = json.dumps(payload).encode()
    token = studio.token
    good = {"Content-Type": "application/json", "X-WF-Token": token}

    assert studio.raw("POST", "/api/validate", body, good)[0] == 200
    assert studio.raw("POST", "/api/validate", body, {"Content-Type": "application/json"})[0] == 403          # no token
    assert studio.raw("POST", "/api/validate", body, {**good, "X-WF-Token": "x" * len(token)})[0] == 403        # wrong token
    assert studio.raw("POST", "/api/validate", body, {**good, "Content-Type": "text/plain"})[0] == 415          # a "simple" cross-site form post
    assert studio.raw("POST", "/api/validate", body, {**good, "Origin": "https://attacker.test"})[0] == 403
    assert studio.raw("POST", "/api/validate", body, {**good, "Origin": f"http://localhost:{studio.port}"})[0] == 403, \
        "the origin must be the very host the request was addressed to"
    assert studio.raw("POST", "/api/validate", body, {**good, "Origin": f"http://127.0.0.1:{studio.port}"})[0] == 200
    assert studio.raw("GET", "/api/session", headers={"Origin": "https://attacker.test"})[0] == 403
    before = studio.model_path.read_bytes()
    assert studio.raw("PUT", "/api/model", body, {"Content-Type": "application/json"})[0] == 403
    assert studio.model_path.read_bytes() == before

    status, headers, _ = studio.raw("OPTIONS", "/api/validate", headers={"Origin": "https://attacker.test", "Access-Control-Request-Method": "POST"})
    assert status in (403, 404, 405) and "Access-Control-Allow-Origin" not in headers


def test_body_limits_and_strict_json(studio):
    headers = {"Content-Type": "application/json", "X-WF-Token": studio.token}
    too_big = str(studio_service.MAX_BODY_BYTES + 1)
    status, _headers, body = studio.raw("POST", "/api/validate", None, {**headers, "Content-Length": too_big})
    assert status == 413 and json.loads(body)["error"]["code"] == "too_large"
    assert studio.raw("POST", "/api/validate", None, headers)[0] == 411
    assert studio.raw("POST", "/api/validate", b"{nope", headers)[0] == 400
    assert studio.raw("POST", "/api/validate", b'{"model": 1, "model": 2}', headers)[0] == 400, "duplicate keys are rejected"
    assert studio.raw("POST", "/api/validate", b'{"model": NaN}', headers)[0] == 400
    assert studio.raw("POST", "/api/validate", b"[1, 2]", headers)[0] == 400
    assert studio.raw("POST", "/api/validate", b"\xff\xfe", headers)[0] == 400

    assert studio.get("/api/nothing")[0] == 404
    assert studio.raw("DELETE", "/api/model", None, headers)[0] == 405
    assert studio.raw("POST", "/api/session", b"{}", headers)[0] == 405
    assert studio.raw("POST", "/index.html", b"{}", headers)[0] == 405


def test_static_files_and_headers(studio):
    status, headers, body = studio.raw("GET", "/")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert b"WaveForge Studio" in body
    assert headers["X-Content-Type-Options"] == "nosniff"
    built = (REPO / "studio" / "dist" / "index.html").is_file()
    if built:
        assert "default-src 'self'" in headers["Content-Security-Policy"] and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        for asset in re.findall(rb'(?:src|href)="\./(assets/[^"]+)"', body):
            status, asset_headers, data = studio.raw("GET", "/" + asset.decode())
            assert status == 200 and len(data) > 1000, asset
            assert asset_headers["Content-Type"].split(";")[0] in ("text/javascript", "text/css")
        assert studio.raw("GET", "/some/client/route")[0] == 200, "unknown routes get the application shell"
        assert studio.raw("GET", "/assets/missing.js")[0] == 404
    for path in ("/../pyproject.toml", "/../../pyproject.toml", "/assets/../../package.json", "/..%2f..%2fpyproject.toml", "/%2e%2e/pyproject.toml"):
        status, _headers, data = studio.raw("GET", path)
        assert b"[project]" not in data and b'"devDependencies"' not in data, path
        assert status in (200, 403, 404), path
    assert studio.raw("GET", "/../pyproject.toml")[0] == 403


def test_ui_not_built_page(workdir, tmp_path):
    server = studio_service.make_server(workdir / "model.json", port=0, dist_dir=tmp_path / "no-dist")
    import threading
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        from studio_support import Client
        status, _headers, body = Client(server, workdir / "model.json").raw("GET", "/")
        assert status == 200 and b"has not been built" in body and b"npm run build" in body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------- command line


def test_wf_studio_command_serves_until_interrupted(workdir):
    proc = subprocess.Popen([sys.executable, "-u", "-m", "wf", "studio", str(workdir / "model.json"), "--port", "0", "--no-browser"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        url = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and url is None:
            line = proc.stdout.readline()
            if not line:
                break
            match = re.search(r"http://127\.0\.0\.1:(\d+)/", line)
            if match:
                url = match.group(0)
        assert url, f"no URL announced; stderr: {proc.stderr.read() if proc.poll() is not None else ''}"
        import urllib.request
        with urllib.request.urlopen(url + "api/session", timeout=10) as response:
            session = json.load(response)
        assert session["model"]["id"] == "RefWaveform"
    finally:
        proc.terminate()
        proc.wait(timeout=10)

    # A path that is not a .json file, or a directory, is refused; a new .json path opens the template gallery
    # (covered by test_new_path_offers_templates_and_creates_the_model).
    missing = subprocess.run([sys.executable, "-m", "wf", "studio", str(workdir / "absent.txt"), "--no-browser", "--port", "0"],
                             capture_output=True, text=True, check=False, timeout=30)
    assert missing.returncode == 2 and "not found" in missing.stderr
    remote = subprocess.run([sys.executable, "-m", "wf", "studio", str(workdir / "model.json"), "--no-browser", "--port", "0",
                             "--host", "0.0.0.0"], capture_output=True, text=True, check=False, timeout=30)
    assert remote.returncode == 2 and "--i-understand-remote" in remote.stderr and "session token" in remote.stderr
    folder = subprocess.run([sys.executable, "-m", "wf", "studio", str(workdir), "--no-browser", "--port", "0"],
                            capture_output=True, text=True, check=False, timeout=30)
    assert folder.returncode == 2 and "not a model file" in folder.stderr
    helped = subprocess.run([sys.executable, "-m", "wf", "studio", "--help"], capture_output=True, text=True, check=False)
    assert helped.returncode == 0 and "--no-browser" in helped.stdout and "--port" in helped.stdout


# ---------------------------------------------------------------- templates, new models, test, output state


@pytest.fixture()
def new_studio(tmp_path):
    """A service started on a model path that does not exist yet."""
    import threading
    from studio_support import Client
    target = tmp_path / "fresh" / "project" / "model.json"
    server = studio_service.make_server(target, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield Client(server, target)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_templates_are_listed_and_valid(studio):
    status, listing = studio.get("/api/templates")
    assert status == 200 and listing["errors"] == []
    by_id = {t["id"]: t for t in listing["templates"]}
    assert set(by_id) >= {"linux_rtos_fpga", "linux_chain", "dual_link_router", "linux_fpga_accelerator"}
    assert by_id["linux_fpga_accelerator"]["thumbnail"]["domains"] == ["linux", "fpga"]
    assert by_id["linux_chain"]["thumbnail"]["domains"] == ["linux"]
    assert {i["component"] for i in by_id["dual_link_router"]["model"]["assembly"]["instances"]} >= {"PduRouter", "TdmaMac", "LoopbackPhy"}
    for template in listing["templates"]:
        assert template["title"] and template["description"] and template["thumbnail"]["domains"]
        _, checked = studio.post("/api/validate", {"model": template["model"]})
        assert checked["counts"]["error"] == 0 and checked["counts"]["warning"] == 0, template["id"]


def test_new_path_offers_templates_and_creates_the_model(new_studio):
    target = new_studio.model_path
    _, session = new_studio.get("/api/session")
    assert session["missing"] is True and session["model"] is None and session["diagnostics"] == []
    assert not target.parent.exists(), "nothing is created before the user chooses"

    assert new_studio.post("/api/new", {"template": "no_such_template"})[0] == 404
    status, created = new_studio.post("/api/new", {"template": "linux_chain"})
    assert status == 200 and created["created"] is True and created["counts"]["error"] == 0
    assert Path(created["model_path"]) == target and target.is_file()
    assert target.read_text().endswith("}\n")
    _, session = new_studio.get("/api/session")
    assert session["missing"] is False and session["model"]["id"] == "LinuxProcessingChain"

    # The new model generates for its host deployment (user code skeletons come from the generator).
    _, generated = new_studio.post("/api/generate", {"deployment": "host_linux"})
    assert generated["ok"] is True, generated
    assert (target.parent / "out" / "host_linux" / "wf-manifest.json").is_file()
    if generated["summary"]["backends"]:
        assert any(f.startswith("user/") for f in generated["summary"]["written"])


def test_new_from_template_beside_an_open_model(studio, workdir):
    before = (workdir / "model.json").read_bytes()
    for bad in (None, "", "../x", "a/b", ".hidden", "x" * 80):
        status, result = studio.post("/api/new", {"template": "linux_chain", "name": bad})
        assert status == 400, bad
    status, created = studio.post("/api/new", {"template": "linux_fpga_accelerator", "name": "accel-demo"})
    assert status == 200 and created["created"] is True
    target = workdir.parent / "accel-demo" / "model.json"
    assert Path(created["model_path"]) == target and target.is_file()
    assert (workdir / "model.json").read_bytes() == before, "the model that was open is untouched"
    _, session = studio.get("/api/session")
    assert session["model"]["id"] == "LinuxFpgaAccelerator" and session["model_path"] == str(target)
    assert session["layout"] == {"version": 1, "nodes": {}}
    # The session now works on the new project: files, saves and jobs are confined to its directory.
    status, again = studio.post("/api/new", {"template": "linux_chain", "name": "accel-demo"})
    assert status == 409 and again["error"]["code"] == "exists"
    assert studio.post("/api/new", {"template": "linux_chain", "name": workdir.name})[0] == 409, "an existing project is never overwritten"


def test_every_template_generates_its_host_deployments(tmp_path):
    listing = studio_service.StudioService(tmp_path / "x" / "model.json").templates()["templates"]
    assert len(listing) >= 4
    for template in listing:
        project = tmp_path / template["id"] / "model.json"
        service = studio_service.StudioService(project)
        assert service.new_model({"template": template["id"]})["created"] is True
        hosts = [d["id"] for d in template["deployments"] if d["board"] == "host_sim"]
        assert hosts, template["id"]
        for dep in hosts:
            result = service.generate({"deployment": dep})
            assert result["ok"] is True, (template["id"], dep, result.get("message"), result.get("diagnostics"))


def test_template_suggestion_is_keyword_based(studio):
    _, pick = studio.post("/api/templates/suggest", {"description": "A Linux app that offloads processing to an FPGA accelerator, no RTOS"})
    assert pick["method"] == "keywords" and pick["template"] == "linux_fpga_accelerator" and pick["matched"]
    _, pick = studio.post("/api/templates/suggest", {"description": "traffic router feeding two links with a mac and phy each"})
    assert pick["template"] == "dual_link_router"
    _, none = studio.post("/api/templates/suggest", {"description": "zzz qqq"})
    assert none["template"] is None and len(none["ranking"]) >= 4
    assert studio.post("/api/templates/suggest", {"description": ""})[0] == 400


def test_layout_sidecar_keeps_positions_per_mode(studio, workdir):
    layout = {"version": 1, "nodes": {"app": {"x": 10, "y": 20}}, "lane_nodes": {"app": {"x": 40, "y": 300}, "bad id": {"x": 1, "y": 1}},
              "mode": "lanes", "viewport": {"zoom": 9}, "junk": True}
    assert studio.put("/api/layout", {"layout": layout})[1]["layout_saved"] is True
    stored = json.loads((workdir / "model.layout.json").read_text())
    assert stored == {"version": 1, "nodes": {"app": {"x": 10.0, "y": 20.0}}, "lane_nodes": {"app": {"x": 40.0, "y": 300.0}}, "mode": "lanes"}
    assert studio.get("/api/session")[1]["layout"] == stored
    assert studio.put("/api/layout", {"layout": {"nodes": {}, "mode": "sideways"}})[1]["layout_saved"] is True
    assert json.loads((workdir / "model.layout.json").read_text()) == {"version": 1, "nodes": {}}


def test_output_state_reports_generated_and_stale(studio, workdir):
    _, state = studio.get("/api/output?deployment=host_linux")
    assert state["generated"] is False and state["stale"] is False and state["out"] == "out/host_linux"
    assert studio.get("/api/output?deployment=../x")[0] == 400
    studio.post("/api/generate", {"deployment": "host_linux"})
    _, state = studio.get("/api/output?deployment=host_linux")
    assert state["generated"] is True and state["stale"] is False
    model = studio.model()
    model["assembly"]["instances"][0]["properties"] = {"total_pdus": 7}
    assert studio.put("/api/model", {"model": model})[1]["saved"] is True
    _, state = studio.get("/api/output?deployment=host_linux")
    assert state["generated"] is True and state["stale"] is True



def test_output_state_is_not_stale_for_a_model_with_operations(studio, workdir):
    """DEMO-AUDIT: the manifest's digest is of the lowered model; the SCA showcase (request/reply and
    operations interfaces) is not reported stale right after Generate."""
    import shutil
    shutil.copyfile(REPO / "examples" / "sca_showcase" / "model.json", workdir / "model.json")
    studio.post("/api/generate", {"deployment": "host_linux"})
    _, state = studio.get("/api/output?deployment=host_linux")
    assert state["generated"] is True and state["stale"] is False, state
    model = studio.model()
    model["description"] = model.get("description", "") + " (changed)"
    assert studio.put("/api/model", {"model": model})[1]["saved"] is True
    assert studio.get("/api/output?deployment=host_linux")[1]["stale"] is True

def test_test_endpoint_runs_wf_test(studio, workdir):
    import shutil
    _, session = studio.get("/api/session")
    if not session["capabilities"]["test"]:
        pytest.skip("`wf test` is not part of this installation")
    status, early = studio.post("/api/test", {"deployment": "host_linux"})
    assert status == 200 and early["exit_code"] is None and "Generate first" in early["message"]
    user_code = REFERENCE_MODEL.parent / "user"
    if not user_code.is_dir():
        pytest.skip("the reference waveform has no user code directory to build")
    shutil.copytree(user_code, workdir / "user")
    assert studio.post("/api/generate", {"deployment": "host_linux"})[1]["ok"] is True
    status, tested = studio.post("/api/test", {"deployment": "host_linux"})
    assert status == 200 and tested["command"] == "wf test out/host_linux --json"
    if tested["exit_code"] == 3:
        pytest.skip("`wf test` reports a missing tool chain: " + tested["stderr_tail"][-300:])
    assert tested["exit_code"] == 0, tested["stderr_tail"][-2000:]
    report = tested["report"]
    assert report["verdict"] == "PASS" and report["component_tests"]["failed"] == 0
    assert set(report["component_tests"]["tests"]) >= {"test_AppSource", "test_MacScheduler", "test_PhyLoopback"}
    assert report["system"]["run"]["summary"]["connections"]["c_app_mac"]["delivered"] > 0
