"""Studio v2 service tests: reference logic shipped with templates and library components, the agent
endpoints behind the AI switch, and their guards. Everything talks to a real service on a loopback port."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from wf import service as studio_service

from studio_support import REPO, Client

TEMPLATES = ["linux_rtos_fpga", "linux_chain", "dual_link_router", "linux_fpga_accelerator", "sca_showcase",
             "transceiver_loopback"]   # WINNF-XCVR: points at examples/transceiver_loopback
LIBRARY_USER = REPO / "library" / "user"


def _serve(target: Path):
    server = studio_service.make_server(target, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread


@pytest.fixture()
def fresh(tmp_path):
    """A service started on a model path that does not exist yet (an empty project folder)."""
    target = tmp_path / "empty" / "model.json"
    server, thread = _serve(target)
    try:
        yield Client(server, target)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _tools_or_skip(client: Client) -> None:
    capabilities = client.get("/api/session")[1]["capabilities"]
    if not (capabilities["build"] and capabilities["run"]):
        pytest.skip("`wf build` / `wf run` are not part of this installation")


def _build_and_run(client: Client, deployment: str) -> dict:
    """Generate, build with the heap guard and run one deployment; returns the run report."""
    status, generated = client.post("/api/generate", {"deployment": deployment})
    assert status == 200 and generated["ok"] is True, (deployment, generated.get("message"), generated.get("diagnostics"))
    status, built = client.post("/api/build", {"deployment": deployment, "strict": True})
    assert status == 200
    if built["exit_code"] == 3:
        pytest.skip("`wf build` reports a missing tool chain: " + built["stderr_tail"][-300:])
    assert built["exit_code"] == 0, (deployment, built["stderr_tail"][-3000:])
    status, ran = client.post("/api/run", {"deployment": deployment, "duration_ms": 8000})
    assert status == 200
    if ran["exit_code"] == 3:
        pytest.skip("`wf run` reports a missing tool: " + ran["stderr_tail"][-300:])
    assert ran["exit_code"] == 0, (deployment, ran["stderr_tail"][-3000:], json.dumps(ran.get("report"))[:2000])
    return ran["report"]


# ---------------------------------------------------------------- templates carry working logic (audit M1, M2)
@pytest.mark.parametrize("template_id", TEMPLATES)
def test_template_created_through_the_api_runs_with_real_traffic(fresh, template_id):
    """Empty folder -> Create from template -> Generate -> Build -> Run: messages cross every connection."""
    _tools_or_skip(fresh)
    if template_id == "sca_showcase" and not (REPO / "examples" / "sca_showcase" / "model.json").is_file():
        pytest.skip("the SCA showcase template is offered only while examples/sca_showcase exists")
    status, created = fresh.post("/api/new", {"template": template_id})
    assert status == 200 and created["created"] is True and created["counts"]["error"] == 0
    model = fresh.model()
    seeded = {entry["component"]: entry for entry in created["seeded"]}
    assert set(seeded) == {c["id"] for c in model["components"]}, "every component of a template ships with logic"
    project = fresh.model_path.parent
    for entry in seeded.values():
        assert entry["files"] and all((project / entry["dir"] / name).is_file() for name in entry["files"])

    hosts = [d["id"] for d in model["deployments"] if d["board"] == "host_sim"]
    assert hosts
    for deployment in hosts:
        report = _build_and_run(fresh, deployment)
        assert report["ok"] is True and report["timed_out"] is False, (template_id, deployment)
        connections = report["summary"]["connections"]
        # A request/reply or operations link is carried by one lowered connection per direction (<id>__<operation>...).
        assert {conn_id.split("__")[0] for conn_id in connections} == {c["id"] for c in model["assembly"]["connections"]}
        for conn_id, counters in connections.items():
            assert counters["sent"] > 0, (template_id, deployment, conn_id, "no message crossed this connection")
            assert counters["delivered"] == counters["sent"] and counters["dropped"] == 0, (template_id, deployment, conn_id, counters)
        for name, process in report["processes"].items():
            assert process["ok"] is True, (name, process.get("problem"))
            result = process.get("result") or {}
            if "heap_guard" in result:
                assert result["heap_guard"] is True and result["heap_violations"] == 0, name


def test_template_passes_wf_test_with_the_heap_guard(fresh):
    _tools_or_skip(fresh)
    if not fresh.get("/api/session")[1]["capabilities"]["test"]:
        pytest.skip("`wf test` is not part of this installation")
    assert fresh.post("/api/new", {"template": "linux_chain"})[1]["created"] is True
    assert fresh.post("/api/generate", {"deployment": "host_linux"})[1]["ok"] is True
    status, tested = fresh.post("/api/test", {"deployment": "host_linux", "strict": True})
    assert status == 200
    if tested["exit_code"] == 3:
        pytest.skip("`wf test` reports a missing tool chain: " + tested["stderr_tail"][-300:])
    assert tested["exit_code"] == 0, tested["stderr_tail"][-3000:]
    report = tested["report"]
    assert report["verdict"] == "PASS" and report["strict"] is True and report["heap_violations"] == 0
    assert report["component_tests"]["failed"] == 0 and report["component_tests"]["passed"] >= 3
    connections = report["system"]["run"]["summary"]["connections"]
    assert all(c["sent"] > 0 and c["delivered"] == c["sent"] for c in connections.values()), connections


def _source_sink_model(library: list[dict]) -> dict:
    """What dragging TrafficGenerator and StatsSink from the palette and connecting them produces."""
    by_id = {entry["component"]["id"]: entry for entry in library}
    source, sink = by_id["TrafficGenerator"], by_id["StatsSink"]
    return {
        "schema_version": "0.2", "id": "DragDropDemo", "description": "Source to sink, drawn by hand.",
        "standard": {"name": "native"},
        "messages": copy.deepcopy(source["messages"]), "interfaces": copy.deepcopy(source["interfaces"]),
        "components": [copy.deepcopy(source["component"]), copy.deepcopy(sink["component"])],
        "assembly": {
            "instances": [{"id": "source", "component": "TrafficGenerator", "properties": {"total_pdus": 300}},
                          {"id": "sink", "component": "StatsSink"}],
            "connections": [{"id": "c_source_sink", "from": "source.out", "to": "sink.input", "class": "data",
                             "queue_depth": 16, "overflow": "return_full"}]},
        "deployments": [{"id": "host_linux", "board": "host_sim",
                         "placements": [{"instance": "source", "domain": "apu", "implementation": "linux_c"},
                                        {"instance": "sink", "domain": "apu", "implementation": "linux_c"}],
                         "bindings": [{"connection": "c_source_sink", "transport": "local_queue"}]}],
    }


def test_library_components_dragged_into_a_model_send_and_count_messages(studio, workdir):
    """Audit M1: a drag-and-drop source -> sink demo must show traffic, not empty skeletons."""
    _tools_or_skip(studio)
    _, session = studio.get("/api/session")
    model = _source_sink_model(session["library"])
    model["standard"] = copy.deepcopy(session["model"]["standard"])
    model["schema_version"] = session["model"]["schema_version"]
    status, saved = studio.put("/api/model", {"model": model})
    assert status == 200 and saved["saved"] is True and saved["counts"]["error"] == 0, saved.get("diagnostics")
    assert {entry["component"] for entry in saved["seeded"]} == {"TrafficGenerator", "StatsSink"}
    assert all(entry["source"].startswith("library component") for entry in saved["seeded"])
    assert (workdir / "user" / "TrafficGenerator" / "TrafficGenerator_logic.h").is_file()
    assert studio.put("/api/model", {"model": model})[1]["seeded"] == [], "the copy happens once"

    report = _build_and_run(studio, "host_linux")
    link = report["summary"]["connections"]["c_source_sink"]
    assert link["sent"] == 300 and link["delivered"] == 300 and link["dropped"] == 0
    instances = report["summary"]["instances"]
    assert instances["source"]["properties"]["pdus_sent"] == 300
    assert instances["sink"]["properties"]["pdus_received"] == 300
    assert report["timed_out"] is False and report["elapsed_s"] < 6, "the source asks to stop when it is done"


def test_reference_logic_never_overwrites_and_needs_a_matching_definition(fresh):
    assert fresh.post("/api/new", {"template": "linux_chain"})[1]["created"] is True
    project = fresh.model_path.parent
    mine = project / "user" / "StatsSink" / "StatsSink_logic.h"
    mine.write_text("/* my own logic */\n", encoding="utf-8")
    model = fresh.model()
    # A hand edit of a component definition: the shipped code no longer fits, so nothing is copied for it.
    (project / "user" / "PduFilter").rename(project / "user_PduFilter_moved_away")
    filt = next(c for c in model["components"] if c["id"] == "PduFilter")
    filt["properties"].append({"id": "extra", "type": "u8", "default": 0, "access": "readwrite"})
    saved = fresh.put("/api/model", {"model": model})[1]
    assert saved["saved"] is True and saved["seeded"] == []
    assert not (project / "user" / "PduFilter").exists()
    generated = fresh.post("/api/generate", {"deployment": "host_linux"})[1]
    assert generated["ok"] is True and generated["seeded"] == []
    assert mine.read_text(encoding="utf-8") == "/* my own logic */\n", "a user file is never overwritten"
    # A directory that already holds a file is left alone even when the definition matches.
    sink_dir = project / "user" / "StatsSink"
    for path in sink_dir.iterdir():
        if path != mine:
            path.unlink()
    assert fresh.put("/api/model", {"model": model})[1]["seeded"] == []
    assert sorted(p.name for p in sink_dir.iterdir()) == ["StatsSink_logic.h"]


def test_every_library_component_ships_reference_logic_for_each_implementation():
    for path in sorted((REPO / "library" / "components").glob("*.json")):
        component = json.loads(path.read_text(encoding="utf-8"))["component"]
        folder = LIBRARY_USER / component["id"]
        assert folder.is_dir(), f"{component['id']} has no reference logic"
        names = {p.name for p in folder.iterdir()}
        assert f"{component['id']}_state.h" in names or all(i["target_kind"] == "fpga" for i in component["implementations"])
        for impl in component["implementations"]:
            expected = f"{component['id']}_core.sv" if impl["target_kind"] == "fpga" else f"{component['id']}_{impl['id']}.c"
            assert expected in names, (component["id"], impl["id"])
        for name in names:
            text = (folder / name).read_text(encoding="utf-8")
            assert "malloc(" not in text and "TODO" not in text, name


# ---------------------------------------------------------------- the agent layer behind the AI switch
AGENT_POSTS = {
    "/api/agent/checks": {"deployment": "host_split"},
    "/api/agent/explain": {"rule_id": "A-ARCH-03"},
    "/api/agent/propose": {"action": "set_deadline", "args": {"connection": "c_app_mac", "deadline_us": 5000}},
    "/api/agent/proposals": {},
    "/api/agent/proposal": {"id": "p0123456789ab"},
    "/api/agent/apply": {"id": "p0123456789ab", "approved": True},
    "/api/agent/discard": {"id": "p0123456789ab"},
    "/api/agent/ask": {"question": "validate"},
    "/api/agent/draft": {"description": "a linux chain", "name": "drafted"},
}


def test_ai_switch_is_off_by_default_and_gates_every_agent_endpoint(studio, workdir):
    _, session = studio.get("/api/session")
    assert session["agent"]["enabled"] is False
    before = (workdir / "model.json").read_bytes()
    for path, body in AGENT_POSTS.items():
        status, answer = studio.post(path, body)
        assert status == 409 and answer["error"]["code"] == "agent_off", (path, status, answer)
    assert (workdir / "model.json").read_bytes() == before and not (workdir / ".wf").exists()
    assert studio.post("/api/agent/switch", {"enabled": "yes"})[0] == 400
    status, state = studio.post("/api/agent/switch", {"enabled": True})
    assert status == 200 and state["enabled"] is True
    assert studio.get("/api/session")[1]["agent"]["enabled"] is True
    assert studio.post("/api/agent/switch", {"enabled": False})[1]["enabled"] is False
    assert studio.post("/api/agent/checks", {"deployment": "host_split"})[0] == 409


def test_agent_endpoints_use_the_same_request_guards(studio):
    studio.post("/api/agent/switch", {"enabled": True})
    for path, body in {"/api/agent/switch": {"enabled": True}, **AGENT_POSTS}.items():
        data = json.dumps(body).encode()
        json_type = {"Content-Type": "application/json"}
        assert studio.raw("POST", path, data, json_type)[0] == 403, f"{path}: no session token"
        assert studio.raw("POST", path, data, {**json_type, "X-WF-Token": "0" * 43})[0] == 403, f"{path}: wrong token"
        assert studio.raw("POST", path, data, {"Content-Type": "text/plain", "X-WF-Token": studio.token})[0] == 415, path
        assert studio.raw("POST", path, data, {**json_type, "X-WF-Token": studio.token, "Host": "evil.example"})[0] in (400, 403), path
        assert studio.raw("POST", path, data, {**json_type, "X-WF-Token": studio.token, "Origin": "http://evil.example"})[0] == 403, path
        assert studio.raw("GET", path)[0] in (404, 405), f"{path} is POST only"


def test_ai_off_means_the_agent_package_is_never_imported(workdir):
    """While the switch is off the service must not import wf.agent at all; the switch loads it."""
    script = r"""
import json, sys
from pathlib import Path
from wf import service
svc = service.StudioService(Path(sys.argv[1]))
model = svc.session()["model"]
svc.status(); svc.templates(); svc.validate({"model": model})
svc.transports({"model": model, "deployment": "host_split"})
svc.generate({"deployment": "host_linux"}); svc.output_state("host_linux")
svc.suggest_template({"description": "linux chain"})
for name in ("agent_checks", "agent_proposals", "agent_ask"):
    try:
        getattr(svc, name)({"deployment": "host_split", "question": "validate"})
        raise SystemExit(name + " answered while the switch was off")
    except service.ApiError as exc:
        assert exc.code == "agent_off", exc.code
off = sorted(m for m in sys.modules if m == "wf.agent" or m.startswith("wf.agent."))
try:
    svc.agent_switch({"enabled": True})
except service.ApiError as exc:
    # The agent package refuses to start when its tool manifest does not match its source; it was
    # still imported, which is what this test is about.
    assert exc.code == "agent_unavailable", exc.code
on = sorted(m for m in sys.modules if m == "wf.agent" or m.startswith("wf.agent."))
print(json.dumps({"off": off, "on": on}))
"""
    env = {**os.environ, "PYTHONPATH": str(REPO / "host") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    for name in ("WF_AGENT_PROVIDER", "WF_AGENT_MOCK_SCRIPT"):
        env.pop(name, None)
    done = subprocess.run([sys.executable, "-c", script, str(workdir / "model.json")], capture_output=True, text=True,
                          timeout=120, env=env)
    assert done.returncode == 0, (done.stdout[-1000:], done.stderr[-3000:])
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen["off"] == [], "wf.agent was imported while the AI switch was off"
    assert any(name.startswith("wf.agent") for name in seen["on"]), "the switch loads the agent package"


def _audit(workdir: Path) -> list[dict]:
    rows = []
    for file in sorted((workdir / ".wf").rglob("*.jsonl")):
        rows += [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


def test_checks_explain_propose_apply_and_discard(studio, workdir):
    assert studio.post("/api/agent/switch", {"enabled": True})[1]["enabled"] is True
    status, checks = studio.post("/api/agent/checks", {"deployment": "host_split"})
    assert status == 200 and checks["deployment"] == "host_split" and checks["findings"]
    finding = next(f for f in checks["findings"] if f["rule_id"] == "A-ARCH-03" and f["subject"] == "connection:c_app_mac")
    assert finding["severity"] in ("warning", "info", "error") and finding["message"] and finding["suggestion"]
    assert "shm_ring" in finding["evidence"]
    assert finding["fix"] == {"label": "Propose a 5 ms deadline", "action": "set_deadline",
                              "args": {"connection": "c_app_mac", "deadline_us": 5000}}
    assert all(f["fix"] is None for f in checks["findings"] if not f["subject"].startswith("connection:"))

    status, explained = studio.post("/api/agent/explain", {"rule_id": "A-ARCH-03"})
    assert status == 200 and explained["found"] is True and "deadline" in explained["text"].lower()
    assert studio.post("/api/agent/explain", {"rule_id": "../../etc/passwd"})[0] == 400

    # The browser names an action, never a kernel tool.
    for action in ("apply_proposal", "set_connection_qos", "run_job", "write_file", "", None):
        assert studio.post("/api/agent/propose", {"action": action, "args": finding["fix"]["args"]})[0] == 400, action
    assert studio.post("/api/agent/propose", {"action": "set_deadline", "args": {**finding["fix"]["args"], "approved_by": "x"}})[0] == 400

    before = (workdir / "model.json").read_bytes()
    status, proposed = studio.post("/api/agent/propose", {"action": finding["fix"]["action"], "args": finding["fix"]["args"]})
    assert status == 200
    card = proposed["proposal"]
    assert card["status"] == "pending" and card["stale"] is False and card["new_errors"] == 0
    assert "deadline_us" in card["diff"] and "+" in card["diff"]
    assert (workdir / "model.json").read_bytes() == before, "a proposal changes nothing"
    listed = studio.post("/api/agent/proposals", {})[1]
    assert [p["id"] for p in listed["proposals"] if p["status"] == "pending"] == [card["id"]]

    # Apply is the human approval: the switch must be on and the flag must be the literal true.
    for flag in (None, False, "true", 1):
        body = {"id": card["id"]} if flag is None else {"id": card["id"], "approved": flag}
        status, refused = studio.post("/api/agent/apply", body)
        assert status == 400 and refused["error"]["code"] == "not_approved", flag
    studio.post("/api/agent/switch", {"enabled": False})
    assert studio.post("/api/agent/apply", {"id": card["id"], "approved": True})[0] == 409
    assert (workdir / "model.json").read_bytes() == before
    studio.post("/api/agent/switch", {"enabled": True})

    status, applied = studio.post("/api/agent/apply", {"id": card["id"], "approved": True})
    assert status == 200 and applied["applied"] is True, applied
    connection = next(c for c in studio.model()["assembly"]["connections"] if c["id"] == "c_app_mac")
    assert connection["deadline_us"] == 5000
    assert applied["model_sha256"] == studio.get("/api/status")[1]["model_sha256"]
    record = next(r for r in reversed(_audit(workdir)) if r.get("tool") == "apply_proposal")
    assert "studio user" in json.dumps(record) and record.get("ok") is not False
    after = studio.post("/api/agent/proposals", {})[1]
    assert next(p for p in after["proposals"] if p["id"] == card["id"])["status"] == "applied"
    assert any(row.get("tool") == "apply_proposal" for row in after["audit"])
    assert studio.post("/api/agent/apply", {"id": card["id"], "approved": True})[1]["applied"] is False, "not applied twice"
    remaining = studio.post("/api/agent/checks", {"deployment": "host_split"})[1]["findings"]
    assert not any(f["rule_id"] == "A-ARCH-03" and f["subject"] == "connection:c_app_mac" for f in remaining)

    # Discard removes a pending proposal and leaves the model alone; an applied one is kept as a record.
    second = studio.post("/api/agent/propose", {"action": "set_queue_depth", "args": {"connection": "c_mac_phy", "queue_depth": 48}})[1]["proposal"]
    snapshot = (workdir / "model.json").read_bytes()
    assert studio.post("/api/agent/proposal", {"id": second["id"]})[1]["proposal"]["diff"]
    status, gone = studio.post("/api/agent/discard", {"id": second["id"]})
    assert status == 200 and gone["discarded"] is True
    assert studio.post("/api/agent/proposal", {"id": second["id"]})[0] == 404
    assert (workdir / "model.json").read_bytes() == snapshot
    assert studio.post("/api/agent/discard", {"id": card["id"]})[0] == 409
    assert studio.post("/api/agent/discard", {"id": "../../model"})[0] == 400


def test_a_proposal_goes_stale_when_the_model_changes(studio, workdir):
    studio.post("/api/agent/switch", {"enabled": True})
    card = studio.post("/api/agent/propose", {"action": "set_deadline", "args": {"connection": "c_app_mac", "deadline_us": 5000}})[1]["proposal"]
    model = studio.model()
    model["description"] = "edited after the proposal was made"
    assert studio.put("/api/model", {"model": model})[1]["saved"] is True
    listed = studio.post("/api/agent/proposals", {})[1]["proposals"]
    assert next(p for p in listed if p["id"] == card["id"])["stale"] is True
    applied = studio.post("/api/agent/apply", {"id": card["id"], "approved": True})[1]
    assert applied["applied"] is False and applied["message"], "a stale proposal is refused by the kernel"
    assert "deadline_us" not in json.dumps(studio.model()["assembly"]["connections"][0])


def test_assistant_without_a_provider_is_deterministic_and_says_so(studio, monkeypatch):
    for name in ("WF_AGENT_PROVIDER", "WF_AGENT_MOCK_SCRIPT"):
        monkeypatch.delenv(name, raising=False)
    state = studio.post("/api/agent/switch", {"enabled": True})[1]
    assert state["enabled"] is True and state["provider"] is None
    status, reply = studio.post("/api/agent/ask", {"question": "validate the model", "deployment": "host_split"})
    assert status == 200 and reply["mode"] == "deterministic" and reply["provider"] is None
    assert "0 error" in reply["answer"] and "no language model" in reply["note"].lower()
    status, reply = studio.post("/api/agent/ask", {"question": "Why would a designer choose TDMA over CSMA here?"})
    assert status == 200 and reply["mode"] == "off"
    assert "WF_AGENT_PROVIDER" in reply["note"] and "wf studio" in reply["note"]
    assert studio.post("/api/agent/ask", {"question": ""})[0] == 400
    assert studio.post("/api/agent/ask", {"question": "x" * 4001})[0] == 400
    # Drafting needs a language model; without one nothing is written and the template suggestion is offered.
    status, draft = studio.post("/api/agent/draft", {"description": "a linux source and sink", "name": "drafted"})
    assert status == 200 and draft["created"] is False and draft["provider"] is None and "template" in draft["message"]
    assert not (studio.model_path.parent.parent / "drafted").exists()
    pick = studio.post("/api/templates/suggest", {"description": "linux source, filter and sink chain"})[1]
    assert pick["method"] == "keywords" and pick["template"] == "linux_chain"


def test_assistant_with_the_mock_provider(studio, workdir, tmp_path, monkeypatch):
    """No provider key exists in this environment: the language-model path is exercised with the mock provider."""
    script = tmp_path / "script.json"
    script.write_text(json.dumps([
        {"text": "", "tool_calls": [{"name": "validate", "input": {}}]},
        {"text": "The model validates. Consider a deadline on c_app_mac."},
    ]), encoding="utf-8")
    monkeypatch.setenv("WF_AGENT_PROVIDER", "mock")
    monkeypatch.setenv("WF_AGENT_MOCK_SCRIPT", str(script))
    state = studio.post("/api/agent/switch", {"enabled": True})[1]
    assert state["provider"] == "mock"
    before = (workdir / "model.json").read_bytes()
    status, reply = studio.post("/api/agent/ask", {"question": "Is this architecture sound, and what would you change first?",
                                                   "deployment": "host_split"})
    assert status == 200 and reply["mode"] not in ("off", "deterministic", "error"), reply
    assert reply["answer"] == "The model validates. Consider a deadline on c_app_mac."
    assert reply["usage"]["steps"] == 2 and reply["budgets"] and {"tool": "validate", "ok": True} in reply["tool_calls"]
    assert (workdir / "model.json").read_bytes() == before, "the assistant cannot apply anything"


def test_draft_with_the_mock_provider_opens_a_new_model(studio, workdir, tmp_path, monkeypatch):
    selection = {"board": "board:host_sim",
                 "components": ["library:model.AppSource", "library:model.MacScheduler", "library:model.PhyLoopback"], "missing": []}
    spec = {
        "model_id": "DraftLoop", "description": "Source, MAC and loopback PHY on the host simulator.", "deployment_id": "host",
        "instances": [{"id": "app", "component": "library:model.AppSource"}, {"id": "mac", "component": "library:model.MacScheduler"},
                      {"id": "phy", "component": "library:model.PhyLoopback"}],
        "connections": [
            {"from": "app.tx", "to": "mac.from_app", "class": "data", "queue_depth": 64, "overflow": "return_full", "deadline_us": None},
            {"from": "mac.to_phy", "to": "phy.tx", "class": "data", "queue_depth": 32, "overflow": "return_full", "deadline_us": 2000},
            {"from": "phy.rx", "to": "mac.from_phy", "class": "data", "queue_depth": 32, "overflow": "return_full", "deadline_us": None},
            {"from": "mac.to_app", "to": "app.rx", "class": "data", "queue_depth": 64, "overflow": "return_full", "deadline_us": None}],
        "placements": [{"instance": "mac", "domain": "rpu", "implementation": "rtos_c"}],
    }
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": json.dumps(selection)}, {"text": json.dumps(spec)}]), encoding="utf-8")
    monkeypatch.setenv("WF_AGENT_PROVIDER", "mock")
    monkeypatch.setenv("WF_AGENT_MOCK_SCRIPT", str(script))
    studio.post("/api/agent/switch", {"enabled": True})
    before = (workdir / "model.json").read_bytes()
    assert studio.post("/api/agent/draft", {"description": "x", "name": "../escape"})[0] == 400
    status, draft = studio.post("/api/agent/draft", {"description": "A source, a MAC on the RTOS core and a loopback PHY.",
                                                    "name": "drafted"})
    assert status == 200 and draft["created"] is True, draft
    target = workdir.parent / "drafted" / "model.json"
    assert Path(draft["model_path"]) == target and target.is_file()
    assert draft["counts"]["error"] == 0 and "draft" in draft["message"].lower()
    assert (workdir / "model.json").read_bytes() == before, "the open model is never overwritten by a draft"
    session = studio.get("/api/session")[1]
    assert session["model"]["id"] == "DraftLoop" and session["model_path"] == str(target)
    assert session["agent"]["enabled"] is True


# ---------------------------------------------------------------- additive model shapes (owner S follow-ups)
SHOWCASE = REPO / "examples" / "sca_showcase" / "model.json"
LOWERING_FIXTURE = REPO / "tests" / "core" / "fixtures" / "lowering_waveform" / "model.json"


def _round_trip(tmp_path: Path, source: Path, edit) -> None:
    project = tmp_path / source.parent.name
    project.mkdir()
    (project / "model.json").write_bytes(source.read_bytes())
    server, thread = _serve(project / "model.json")
    try:
        client = Client(server, project / "model.json")
        original = json.loads(source.read_text(encoding="utf-8"))
        _, session = client.get("/api/session")
        assert session["model"] == original, "the editor is given the SOURCE model, not the lowered one"
        assert not [d for d in session["diagnostics"] if d["severity"] == "error"]
        assert "lowered_from" not in json.dumps(session["model"])
        styles = {i.get("style", "push") for i in session["model"]["interfaces"]}
        assert {"request_reply", "operations"} & styles
        # Saved unchanged, the file holds exactly the source model again.
        assert client.put("/api/model", {"model": session["model"], "base_sha256": session["model_sha256"]})[1]["saved"] is True
        assert client.model() == original
        edited = copy.deepcopy(original)
        edit(edited)
        saved = client.put("/api/model", {"model": edited})[1]
        assert saved["saved"] is True and saved["counts"]["error"] == 0, saved["diagnostics"]
        assert client.model() == edited and "lowered_from" not in (project / "model.json").read_text(encoding="utf-8")
        # Transports are judged per connection of the source model, also for request/reply and operations links.
        for deployment in edited["deployments"]:
            _, judged = client.post("/api/transports", {"model": edited, "deployment": deployment["id"]})
            assert set(judged["connections"]) == {c["id"] for c in edited["assembly"]["connections"]}, deployment["id"]
            bound = {b["connection"]: b["transport"] for b in deployment["bindings"]}
            for conn in edited["assembly"]["connections"]:
                info = judged["connections"][conn["id"]]
                assert info["message"], f"{conn['id']}: a request/reply link still names its messages"
                chosen = [t for t in info["transports"] if t["id"] == bound.get(conn["id"])]
                assert chosen and chosen[0]["legal"] is True, (deployment["id"], conn["id"], chosen)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_showcase_model_with_new_property_and_interface_shapes_round_trips(tmp_path):
    """Properties of type string / struct / sequence with kinds, units and range, and interfaces of style
    request_reply / operations, are served, validated and saved without loss."""
    if not SHOWCASE.is_file():
        pytest.skip("examples/sca_showcase/model.json is not in this checkout")

    def edit(model):
        types = {p["type"] for c in model["components"] for p in c.get("properties", [])}
        assert {"string", "struct", "sequence"} <= types
        modem = next(i for i in model["assembly"]["instances"] if i["id"] == "modem")
        modem["properties"]["waveform_name"] = "EDITED-2"
        modem["properties"]["hop_set"] = [433050, 434450]
        radio = next(i for i in model["assembly"]["instances"] if i["id"] == "radio")
        radio["properties"]["channel"] = {**radio["properties"]["channel"], "label": "CH-B"}

    _round_trip(tmp_path, SHOWCASE, edit)


def test_lowering_fixture_round_trips_as_the_source_model(tmp_path):
    if not LOWERING_FIXTURE.is_file():
        pytest.skip("tests/core/fixtures/lowering_waveform/model.json is not in this checkout")

    def edit(model):
        model["description"] = "edited in the Studio"
        model["assembly"]["connections"][0]["queue_depth"] = 9

    _round_trip(tmp_path, LOWERING_FIXTURE, edit)


# ---------------------------------------------------------------- text the schema refuses is reported, not swallowed
def test_forbidden_characters_are_reported_with_the_compilers_diagnostic(studio):
    model = studio.model()
    model["description"] = "a <b>tag</b> and a /* comment */"
    status, checked = studio.post("/api/validate", {"model": model})
    assert status == 200
    schema_errors = [d for d in checked["diagnostics"] if d["severity"] == "error" and d["path"].startswith("/description")]
    assert schema_errors and schema_errors[0]["rule_id"].startswith("E-SCHEMA"), checked["diagnostics"][:3]
    saved = studio.put("/api/model", {"model": model})[1]
    assert saved["saved"] is False and "schema" in saved["message"]


def test_library_and_templates_conform_to_the_text_rules(studio):
    _, session = studio.get("/api/session")
    assert session["library_errors"] == [] and len(session["library"]) >= 7
    listing = studio.get("/api/templates")[1]
    assert listing["errors"] == [] and len(listing["templates"]) >= 4
