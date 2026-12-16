"""The SCA-completion model shapes: string/struct/sequence properties with kinds, request_reply and
operations interfaces (lowered to push connections by the loader), and the showcase example.

The analysers and the typed tools must work on them without an internal error, and the rules
added for them must fire on the right thing.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from agent_support import LOWERING_FIXTURE, SHOWCASE, by_rule, new_shapes, rule_ids

from wf.agent import checks
from wf.agent.catalogue import interface_messages
from wf.agent.project import validate_model_obj
from wf.agent.tools import ToolError, ToolKernel


@pytest.fixture()
def shapes(ref: dict) -> dict:
    return new_shapes(ref)


@pytest.fixture()
def shapes_kernel(shapes: dict, tmp_path: Path, library: Path) -> ToolKernel:
    root = tmp_path / "shapes"
    root.mkdir()
    (root / "model.json").write_text(json.dumps(shapes, indent=2), encoding="utf-8")
    return ToolKernel(root / "model.json", library_dirs=[library], cppcheck="off")


def test_the_fixture_is_a_valid_model_for_the_compiler(shapes: dict) -> None:
    irs, diags = validate_model_obj(shapes)
    assert not diags.has_errors, [d for d in diags.to_list() if d["severity"] == "error"]
    ir = irs["host_linux"]
    assert {"c_mgmt__set_slot", "c_mgmt__set_slot_reply", "c_mgmt__flush", "c_radio__call"} <= {c["id"] for c in ir["connections"]}


# -- analysers ----------------------------------------------------------------------------------------
def test_architecture_rules_read_the_lowered_model(shapes: dict) -> None:
    before = json.dumps(shapes, sort_keys=True)
    findings = checks.check_architecture(shapes)
    assert json.dumps(shapes, sort_keys=True) == before, "the rules never change the model they are given"
    # Messages carried by request/reply and operations interfaces are in use, and so are the interfaces.
    assert by_rule(findings, "A-ARCH-10") == []
    assert not {"A-ARCH-14", "A-ARCH-15", "A-ARCH-16"} & set(rule_ids(findings))
    # The lowered connections take part in the per-connection rules like any other.
    view = checks.build_view(checks.lowered_view(shapes), checks.lowered_view(shapes)["deployments"][0], None)
    assert {"c_mgmt__set_slot", "c_radio__call_reply"} <= {c["id"] for c in view["conns"]}
    assert checks.lowered_view(shapes) is not shapes and checks.lowered_view({"interfaces": 3}) == {"interfaces": 3}


def test_unused_request_reply_interface_is_reported_once_under_its_own_id(shapes: dict) -> None:
    shapes["interfaces"].append({"id": "Spare", "version": "1.0.0", "style": "request_reply",
                                 "request": "TuneReq", "reply": "TuneAck"})
    unused = by_rule(checks.check_architecture(shapes), "A-ARCH-10")
    assert [f.subject for f in unused] == ["interface:Spare"]


def test_arch14_allocation_property_on_a_non_device(shapes: dict) -> None:
    comps = {c["id"]: c for c in shapes["components"]}
    cap = {"id": "tx_channels", "type": "u8", "default": 4, "access": "readonly", "kinds": ["allocation", "query"]}
    comps["AppSource"]["properties"].append(dict(cap))
    hits = by_rule(checks.check_architecture(shapes), "A-ARCH-14")
    assert [f.subject for f in hits] == ["component:AppSource/property:tx_channels"]
    assert hits[0].severity == "warning" and hits[0].evidence["component_kind"] == "application"
    # The same property on a device component is what the kind is for.
    comps["AppSource"]["properties"].pop()
    device = next(c for c in shapes["components"] if c.get("kind") == "device")
    device["properties"].append(dict(cap))
    assert by_rule(checks.check_architecture(shapes), "A-ARCH-14") == []
    # A property without kinds, or with other kinds, is not reported.
    comps["AppSource"]["properties"].append({**cap, "kinds": ["query"]})
    assert by_rule(checks.check_architecture(shapes), "A-ARCH-14") == []


def test_arch15_request_without_a_reply_handler(shapes: dict) -> None:
    app = next(c for c in shapes["components"] if c["id"] == "AppSource")
    for impl in app["implementations"]:
        impl["handlers"] = [h for h in impl["handlers"] if h["port"] != "mgmt_set_slot_reply"]
    hits = by_rule(checks.check_architecture(shapes), "A-ARCH-15")
    assert [f.subject for f in hits] == ["component:AppSource/linux_c"]
    f = hits[0]
    assert f.severity == "warning" and f.evidence["operation"] == "set_slot" and f.evidence["port"] == "mgmt"
    assert f.evidence["reply_port"] == "mgmt_set_slot_reply" and "mgmt_set_slot_reply" in f.suggestion
    # The compiler is the authority and reports the missing handler as an error; the rule explains it.
    _, diags = validate_model_obj(shapes)
    assert "E-EXEC-03" in {d["rule_id"] for d in diags.to_list()}
    # A one-way operation (no reply) needs no reply handler.
    assert not any(f.evidence["operation"] == "flush" for f in hits)


def test_arch16_reply_without_a_common_field(shapes: dict) -> None:
    assert by_rule(checks.check_architecture(shapes), "A-ARCH-16") == []
    ack = next(m for m in shapes["messages"] if m["id"] == "SlotAck")
    ack["fields"] = [{"id": "status", "type": "u8"}]
    hits = by_rule(checks.check_architecture(shapes), "A-ARCH-16")
    assert [f.subject for f in hits] == ["interface:MacMgmt.set_slot"]
    assert hits[0].severity == "info" and hits[0].evidence == {"interface": "MacMgmt", "operation": "set_slot",
                                                               "request": "SlotReq", "reply": "SlotAck"}
    # Same field id with another type does not correlate either.
    tune = next(m for m in shapes["messages"] if m["id"] == "TuneAck")
    tune["fields"][0]["type"] = "u32"
    assert sorted(f.subject for f in by_rule(checks.check_architecture(shapes), "A-ARCH-16")) == [
        "interface:MacMgmt.set_slot", "interface:RadioControl"]


def test_code_rules_use_the_lowered_hook_names(shapes: dict, tmp_path: Path) -> None:
    user = tmp_path / "user" / "AppSource"
    user.mkdir(parents=True)
    (user / "AppSource_linux_c.c").write_text("""
        void AppSource_on_mgmt_set_slot_reply(AppSource *self, const SlotAck *msg) { self->last = msg; }
        void AppSource_on_rx(AppSource *self, const Pdu *msg) { (void)self; (void)msg; }
    """, encoding="utf-8")
    findings, stats = checks.check_code(shapes, tmp_path / "user", cppcheck="off")
    kept = by_rule(findings, "A-CODE-05")
    assert [f.evidence["function"] for f in kept] == ["AppSource_on_mgmt_set_slot_reply"]
    missing = {f.evidence["hook"] for f in by_rule(findings, "A-CODE-08") if "hook" in f.evidence}
    assert "AppSource_on_timer_tick" in missing and "AppSource_on_mgmt_set_slot_reply" not in missing
    assert not any("AppSource_on_mgmt" == h for h in missing), "the port as written has no hook of its own"
    assert stats["aep"]["status"] == "ran"


def test_run_checks_reports_on_a_model_file_with_the_new_shapes(shapes: dict, tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    path.write_text(json.dumps(shapes), encoding="utf-8")
    report = checks.run_checks(path, cppcheck="off")
    assert report["compiler"]["ok"] is True and report["summary"]["errors"] == 0
    json.dumps(report)
    assert checks.format_report(report)
    for rule_id in ("E-PROP-01", "E-PROP-03", "E-PROP-05", "E-PROP-06", "E-IFACE-01", "E-IFACE-07", "E-IFACE-09",
                    "W-LINK-02", "A-ARCH-14", "A-ARCH-15", "A-ARCH-16"):
        row = checks.explain_rule(rule_id)
        assert row is not None and row["rationale"] and row["fix"], rule_id


# -- typed tools -------------------------------------------------------------------------------------
def sweep(kernel: ToolKernel, calls: list[tuple[str, dict]]) -> dict[str, dict]:
    """Call each tool; an ``internal`` error is a crash in a handler and fails the test."""
    results = {}
    for name, args in calls:
        try:
            results[f"{name} {json.dumps(args, sort_keys=True)}"] = kernel.call(name, args)
        except ToolError as exc:
            assert exc.code != "internal", f"{name}({args}) crashed: {exc.message}"
            results[f"{name} {json.dumps(args, sort_keys=True)}"] = {"error": exc.code}
    return results


def test_read_and_compute_tools_tolerate_the_new_shapes(shapes_kernel: ToolKernel) -> None:
    k = shapes_kernel
    summary = k.call("project_summary")
    assert summary["counts"]["interfaces"] == 4 and all(d["valid"] for d in summary["deployments"])
    assert k.call("validate")["ok"] is True
    plan = k.call("plan_summary", {"deployment": "host_linux"})
    assert plan["ok"] is True and "c_mgmt__set_slot_reply" in {c["id"] for c in plan["connections"]}
    assert k.call("run_checks", {"deployment": "host_linux"})["summary"]["errors"] == 0
    entry = next(e for e in k.call("catalogue_search", {"query": "AppSource", "kind": "component"})["items"]
                 if e.get("component") == "AppSource" or e.get("name") == "AppSource")
    detail = k.call("catalogue_get", {"id": entry["id"]})["entry"]
    props = {p["id"]: p for p in detail["properties"]}
    assert props["waveform_name"] == {"id": "waveform_name", "type": "string", "access": "readwrite",
                                      "default": "demo", "max_length": 31}
    assert props["hop_set"]["elem"] == "u32" and props["hop_set"]["max_count"] == 16
    assert [f["id"] for f in props["channel"]["fields"]] == ["freq_hz", "label"] and "default" not in props["channel"]
    assert k.call("model_slice", {"element": "interface:MacMgmt"})["value"]["style"] == "operations"
    transports = k.call("list_transports", {"deployment": "host_linux", "connection": "c_mgmt"})
    assert transports["messages"] == ["FlushCmd", "SlotAck", "SlotReq"] and transports["message_max_wire_bytes"] >= 3
    assert transports["current"] == "local_queue" and any(c["valid"] for c in transports["candidates"])
    assert k.call("interface_diff", {"other_model_path": "model.json"})["identical"] is True


def test_propose_tools_tolerate_the_new_shapes_and_the_compiler_decides(shapes_kernel: ToolKernel) -> None:
    k = shapes_kernel

    def propose(name: str, **args) -> dict:
        try:
            return k.call(name, args)
        except ToolError as exc:
            assert exc.code != "internal", f"{name}({args}) crashed: {exc.message}"
            raise

    def codes(p: dict) -> list[str]:
        return sorted({e["rule_id"] for e in p["new_errors"]})

    # Instance overrides of the new property types: shape and size are checked by the compiler.
    assert propose("set_property", instance_id="app", property="waveform_name", value="alpha")["ok"] is True
    assert propose("set_property", instance_id="app", property="hop_set", value=[4, 5, 6])["ok"] is True
    assert propose("set_property", instance_id="app", property="channel", value={"freq_hz": 915000000})["ok"] is True
    assert codes(propose("set_property", instance_id="app", property="waveform_name", value="x" * 40)) == ["E-PROP-01"]
    assert codes(propose("set_property", instance_id="app", property="hop_set", value=list(range(20)))) == ["E-PROP-01"]
    assert codes(propose("set_property", instance_id="app", property="channel", value={"nope": 1})) == ["E-PROP-01"]
    for bad in ("x" * 300, list(range(300)), {"a": {"nested": 1}}, [[1]], ["text"]):
        with pytest.raises(ToolError) as err:
            k.call("set_property", {"instance_id": "app", "property": "hop_set", "value": bad})
        assert err.value.code == "invalid_input"

    # Connections between request/reply and operations ports keep their id as written.
    assert propose("set_connection_qos", connection_id="c_mgmt", queue_depth=8)["ok"] is True
    assert propose("bind_transport", deployment="host_linux", connection_id="c_radio", transport="local_queue")["ok"] is True
    cut = propose("disconnect", connection_id="c_mgmt")
    assert "E-PORT-04" in codes(cut)
    again = propose("connect_ports", **{"from": "app.mgmt", "to": "mac.mgmt", "connection_id": "c_mgmt2",
                                         "proposal_id": cut["id"]})
    assert again["ok"] is True
    assert codes(propose("connect_ports", **{"from": "mac.mgmt", "to": "app.mgmt", "connection_id": "c_back"})) == ["E-IFACE-07"]
    assert codes(propose("connect_ports", **{"from": "app.mgmt", "to": "mac.from_app", "connection_id": "c_mix"})) == ["E-IFACE-06"]
    for name, args in (("add_instance", {"instance_id": "app2", "component": "AppSource"}),
                       ("remove_instance", {"instance_id": "phy"}),
                       ("place_instance", {"deployment": "host_linux", "instance_id": "app", "domain": "apu",
                                           "implementation": "linux_c"}),
                       ("add_deployment", {"deployment_id": "second", "board": "host_sim"})):
        assert "id" in propose(name, **args)


# -- the showcase example (owner K) ---------------------------------------------------------------------
@pytest.fixture()
def showcase(tmp_path: Path) -> Path:
    if not SHOWCASE.is_file():
        pytest.skip("examples/sca_showcase/model.json is not present in this checkout")
    root = tmp_path / "showcase"
    root.mkdir()
    shutil.copyfile(SHOWCASE, root / "model.json")
    if (SHOWCASE.parent / "user").is_dir():
        shutil.copytree(SHOWCASE.parent / "user", root / "user")
    return root / "model.json"


def test_showcase_passes_the_analysers(showcase: Path) -> None:
    model = json.loads(showcase.read_text(encoding="utf-8"))
    findings = checks.check_architecture(model)
    for f in findings:
        assert set(f.to_dict()) == {"rule_id", "severity", "subject", "message", "evidence", "suggestion"}
    report = checks.run_checks(showcase, cppcheck="off")
    assert report["compiler"]["ok"] is True, report["compiler"]["diagnostics"][:3]
    assert report["summary"]["errors"] == 0, [f for f in report["findings"] if f["severity"] == "error"]
    assert report["summary"]["warnings"] == 0, [f for f in report["findings"] if f["severity"] == "warning"]
    assert by_rule(report["findings"], "A-CODE-10") == []
    assert report["code_scan"]["aep"]["status"] == "ran"
    assert checks.format_report(report)


def test_showcase_works_with_every_read_compute_and_propose_tool(showcase: Path, library: Path) -> None:
    k = ToolKernel(showcase, library_dirs=[library], cppcheck="off")
    model = json.loads(showcase.read_text(encoding="utf-8"))
    dep = model["deployments"][0]["id"]
    inst = model["assembly"]["instances"][0]
    conn = model["assembly"]["connections"][0]
    placement = model["deployments"][0]["placements"][0]
    calls = [("project_summary", {}), ("validate", {}), ("run_checks", {"deployment": dep}),
             ("plan_summary", {"deployment": dep}), ("catalogue_search", {"query": ""}),
             ("list_user_files", {}), ("proposal_list", {}),
             ("interface_diff", {"other_model_path": "model.json"})]
    calls += [("model_slice", {"element": f"{kind}:{item['id']}"})
              for kind, items in (("interface", model["interfaces"]), ("component", model["components"]),
                                  ("message", model["messages"]), ("connection", model["assembly"]["connections"]))
              for item in items]
    calls += [("list_transports", {"deployment": dep, "connection": c["id"]}) for c in model["assembly"]["connections"]]
    calls += [("set_connection_qos", {"connection_id": conn["id"], "queue_depth": 9}),
              ("disconnect", {"connection_id": conn["id"]}),
              ("remove_instance", {"instance_id": inst["id"]}),
              ("add_instance", {"instance_id": "extra_one", "component": inst["component"]}),
              ("place_instance", {"deployment": dep, "instance_id": placement["instance"],
                                  "domain": placement["domain"], "implementation": placement["implementation"]}),
              ("bind_transport", {"deployment": dep, "connection_id": conn["id"], "transport": "local_queue"}),
              ("add_deployment", {"deployment_id": "another", "board": model["deployments"][0]["board"]})]
    comps = {c["id"]: c for c in model["components"]}
    for instance in model["assembly"]["instances"]:
        for prop in comps[instance["component"]].get("properties", []):
            if prop["access"] == "readwrite" and "default" in prop:
                calls.append(("set_property", {"instance_id": instance["id"], "property": prop["id"],
                                               "value": prop["default"]}))
    results = sweep(k, calls)
    assert results["validate {}"]["ok"] is True
    assert results[f'plan_summary {json.dumps({"deployment": dep})}']["ok"] is True
    assert not [key for key, value in results.items() if key.startswith("set_property") and value.get("error")]
    catalogue_ids = [e["id"] for e in results['catalogue_search {"query": ""}']["items"]]
    sweep(k, [("catalogue_get", {"id": cid}) for cid in catalogue_ids[:40]])
    assert showcase.read_text(encoding="utf-8") == SHOWCASE.read_text(encoding="utf-8"), "nothing was applied"


# -- source-model walks: interfaces without a ``message`` key ---------------------------------------------
def test_interface_messages_for_every_style() -> None:
    assert interface_messages({"id": "P", "style": "push", "message": "Pdu"}) == ["Pdu"]
    assert interface_messages({"id": "R", "style": "request_reply", "request": "Q", "reply": "A"}) == ["Q", "A"]
    assert interface_messages({"id": "O", "style": "operations", "operations": [
        {"id": "a", "request": "Q", "reply": "A"}, {"id": "b", "request": "F"}, {"id": "c", "request": "Q"}]}) == ["Q", "A", "F"]
    assert interface_messages({"id": "X", "operations": 3, "message": 7}) == []


def test_catalogue_package_carries_request_and_reply_messages(shapes_kernel: ToolKernel, shapes: dict) -> None:
    cat = shapes_kernel.catalogue()
    pkg = cat.package(cat.resolve_component("MacScheduler"))
    assert {i["id"] for i in pkg["interfaces"]} == {"PduPush", "BurstPush", "MacMgmt", "RadioControl"}
    assert {m["id"] for m in pkg["messages"]} == {"Pdu", "Burst", "TuneReq", "TuneAck", "SlotReq", "SlotAck", "FlushCmd"}
    phy = cat.package(cat.resolve_component("PhyLoopback"))
    assert {"TuneReq", "TuneAck"} <= {m["id"] for m in phy["messages"]}
    assert "SlotReq" not in {m["id"] for m in phy["messages"]}


def test_component_with_operations_port_is_added_from_a_library(ref: dict, shapes: dict, tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    ctl = {"id": "MgmtConsole", "kind": "application", "description": "Sends management requests.",
           "ports": [{"id": "mgmt", "direction": "uses", "interface": "MacMgmt"}],
           "properties": [],
           "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "STATIC_ONLY",
                                "contexts": [{"id": "main", "priority": 10, "stack_bytes": 65536}],
                                "timers": [{"id": "tick", "period_us": 100000, "overrun": "skip", "context": "main"}],
                                "handlers": [{"port": "mgmt_set_slot_reply", "context": "main"}]}]}
    (lib / "console.json").write_text(json.dumps({
        "library_version": "1", "title": "Management console", "summary": "Client of MacMgmt.", "tags": ["mgmt"],
        "messages": shapes["messages"], "interfaces": shapes["interfaces"], "component": ctl}), encoding="utf-8")
    root = tmp_path / "plain"
    root.mkdir()
    (root / "model.json").write_text(json.dumps(ref, indent=2), encoding="utf-8")
    k = ToolKernel(root / "model.json", library_dirs=[lib], cppcheck="off")
    entry = next(e for e in k.call("catalogue_search", {"query": "console"})["items"])
    p = k.call("add_component_from_library", {"library_id": entry["id"]})
    after = k.proposals.load(p["id"])["resulting_model"]
    assert "MacMgmt" in {i["id"] for i in after["interfaces"]} and "RadioControl" not in {i["id"] for i in after["interfaces"]}
    assert {"SlotReq", "SlotAck", "FlushCmd"} <= {m["id"] for m in after["messages"]}
    assert "TuneReq" not in {m["id"] for m in after["messages"]}
    assert p["new_errors"] == [], p["new_errors"]


def test_interface_diff_reports_operations_structurally(shapes_kernel: ToolKernel, shapes: dict) -> None:
    other = json.loads(json.dumps(shapes))
    mgmt = next(i for i in other["interfaces"] if i["id"] == "MacMgmt")
    mgmt["operations"][0]["reply"] = "TuneAck"
    mgmt["operations"].pop()
    mgmt["operations"].append({"id": "reset", "request": "FlushCmd"})
    radio = next(i for i in other["interfaces"] if i["id"] == "RadioControl")
    radio["version"] = "1.1.0"
    (shapes_kernel.project.root / "other.json").write_text(json.dumps(other), encoding="utf-8")
    diff = shapes_kernel.call("interface_diff", {"other_model_path": "other.json"})
    changed = {c["id"]: c for c in diff["interfaces"]["changed"]}
    assert changed["MacMgmt"]["operations"] == {
        "added": ["reset"], "removed": ["flush"],
        "changed": [{"id": "set_slot", "request": ["SlotReq", "SlotReq"], "reply": ["SlotAck", "TuneAck"]}]}
    assert "message" not in changed["MacMgmt"] and changed["MacMgmt"]["style"] == ["operations", "operations"]
    assert changed["RadioControl"]["version"] == ["1.0.0", "1.1.0"]
    assert changed["RadioControl"]["operations"] == {"added": [], "removed": [], "changed": []}
    assert "interface MacMgmt: operations removed or their messages changed" in diff["breaking"]
    assert not any("RadioControl" in b for b in diff["breaking"])


# -- the lowering fixture of the core tests (owner X) ---------------------------------------------------
@pytest.fixture()
def lowering(tmp_path: Path) -> Path:
    if not (LOWERING_FIXTURE / "model.json").is_file():
        pytest.skip("tests/core/fixtures/lowering_waveform is not present in this checkout")
    shutil.copytree(LOWERING_FIXTURE, tmp_path / "lowering")
    return tmp_path / "lowering" / "model.json"


def test_lowering_fixture_passes_the_analysers(lowering: Path) -> None:
    source = json.loads(lowering.read_text(encoding="utf-8"))
    assert any("message" not in i for i in source["interfaces"]), "the fixture has interfaces without a message key"
    report = checks.run_checks(lowering, cppcheck="off")
    assert report["compiler"]["ok"] is True
    assert report["summary"]["errors"] == 0 and report["summary"]["warnings"] == 0, [
        f for f in report["findings"] if f["severity"] != "info"]
    assert not {"A-ARCH-10", "A-ARCH-15", "A-CODE-08", "A-CODE-10"} & {f["rule_id"] for f in report["findings"]}
    assert report["code_scan"]["files"] >= 1 and report["code_scan"]["aep"]["status"] == "ran"


def test_lowering_fixture_works_with_the_typed_tools(lowering: Path, library: Path) -> None:
    k = ToolKernel(lowering, library_dirs=[library], cppcheck="off")
    model = json.loads(lowering.read_text(encoding="utf-8"))
    dep = model["deployments"][0]["id"]
    calls = [("project_summary", {}), ("validate", {}), ("run_checks", {}), ("plan_summary", {"deployment": dep}),
             ("catalogue_search", {"query": ""}), ("list_user_files", {}),
             ("interface_diff", {"other_model_path": "model.json"})]
    calls += [("model_slice", {"element": f"interface:{i['id']}"}) for i in model["interfaces"]]
    calls += [("list_transports", {"deployment": dep, "connection": c["id"]}) for c in model["assembly"]["connections"]]
    calls += [("set_connection_qos", {"connection_id": c["id"], "queue_depth": 5}) for c in model["assembly"]["connections"]]
    calls += [("bind_transport", {"deployment": dep, "connection_id": c["id"], "transport": "local_queue"})
              for c in model["assembly"]["connections"]]
    results = sweep(k, calls)
    assert not [key for key, value in results.items() if value.get("error")], results
    assert results['interface_diff {"other_model_path": "model.json"}']["identical"] is True
    for entry in results['catalogue_search {"query": ""}']["items"]:
        if entry["kind"] != "component" or entry.get("source") != "model":
            continue
        pkg = k.catalogue().package(entry["id"])
        declared = {m["id"] for m in model["messages"]}
        needed = {name for i in pkg["interfaces"] for name in interface_messages(i)}
        assert needed <= declared and needed == {m["id"] for m in pkg["messages"]}
    assert lowering.read_text(encoding="utf-8") == (LOWERING_FIXTURE / "model.json").read_text(encoding="utf-8")
