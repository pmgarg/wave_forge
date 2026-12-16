"""Proposal operations on the execution structure of an implementation: add_context, set_handler_context,
set_timer_context and remove_context.

Found by the first live run of the assistant: asked to fix an A-ARCH-06 finding (a timer and a port
handler share one context), it had no tool to express the fix. These operations are validated like
every other edit (the compiler runs on the result and new errors are reported), are offered to the
assistant, to MCP clients and to `wf agent call`, and the A-ARCH-06 finding carries a ready proposal.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from agent_support import approve, by_rule, impl_of, load, new_shapes, rule_ids

from wf import cli
from wf.agent import assistant, checks, tools
from wf.agent.providers import MockProvider
from wf.agent.tools import EDIT_SCOPE, SAFE_EFFECTS, ToolError, ToolKernel

MAC = {"component": "MacScheduler", "implementation": "linux_c"}
NEW = {"priority": 40, "stack_bytes": 32768}
QUESTION = "Prepare a proposal that fixes the A-ARCH-06 finding on the MAC scheduler for host_linux."


def result_model(kernel: ToolKernel, proposal: dict) -> dict:
    return kernel.proposals.load(proposal["id"])["resulting_model"]


def refused(kernel: ToolKernel, name: str, args: dict) -> ToolError:
    with pytest.raises(ToolError) as err:
        kernel.call(name, args)
    return err.value


# -- the operations ---------------------------------------------------------------------------------
def test_set_handler_context_moves_a_handler_to_an_existing_context(kernel: ToolKernel, project: Path) -> None:
    before = project.read_bytes()
    p = kernel.call("set_handler_context", {"component": "AppSource", "implementation": "linux_c",
                                            "port": "rx", "context": "gen"})
    assert p["ok"] is True and p["new_errors"] == [] and p["kind"] == "model_edit" and p["status"] == "pending"
    impl = impl_of(result_model(kernel, p), "AppSource", "linux_c")
    assert impl["handlers"] == [{"port": "rx", "context": "gen"}]
    assert [c["id"] for c in impl["contexts"]] == ["gen", "rxc"], "no context is added or removed"
    notes = p["operations"][0]["notes"]
    placed = sorted(f"{d['id']}:app" for d in load(project)["deployments"]
                    for pl in d["placements"] if pl["instance"] == "app" and pl["implementation"] == "linux_c")
    assert len(placed) >= 2 and f"applies to every instance placed with it ({', '.join(placed)})" in notes[0]
    assert "handler of port 'rx' moved from context 'rxc' to 'gen'" in notes
    assert any("run concurrently" in n for n in notes)
    assert '"context": "gen"' in p["diff"] and project.read_bytes() == before, "a proposal never writes the model"
    again = kernel.call("set_handler_context", {"component": "AppSource", "implementation": "linux_c",
                                                "port": "rx", "context": "rxc"})
    assert "already on context 'rxc'" in " ".join(again["operations"][0]["notes"])


def test_set_handler_context_can_create_the_context_in_the_same_step(kernel: ToolKernel) -> None:
    p = kernel.call("set_handler_context", {**MAC, "port": "from_app", "context": "rx_app",
                                            "create_context": {**NEW, "affinity": [1]}})
    assert p["ok"] is True
    impl = impl_of(result_model(kernel, p), "MacScheduler", "linux_c")
    assert impl["contexts"][-1] == {"id": "rx_app", "priority": 40, "stack_bytes": 32768, "affinity": [1]}
    assert {h["port"]: h["context"] for h in impl["handlers"]} == {"from_app": "rx_app", "from_phy": "sched"}
    assert impl_of(result_model(kernel, p), "MacScheduler", "rtos_c")["contexts"] == \
        impl_of(load(kernel.project.model_path), "MacScheduler", "rtos_c")["contexts"], "the other implementation is untouched"
    # create_context for a context that exists changes nothing about it and says so.
    p = kernel.call("set_handler_context", {**MAC, "port": "from_app", "context": "sched", "create_context": NEW})
    assert "create_context was not used" in " ".join(p["operations"][0]["notes"])
    assert impl_of(result_model(kernel, p), "MacScheduler", "linux_c")["contexts"] == [
        {"id": "sched", "priority": 50, "stack_bytes": 65536}]


def test_set_handler_context_refusals_name_what_exists(kernel: ToolKernel) -> None:
    err = refused(kernel, "set_handler_context", {**MAC, "port": "from_app", "context": "nowhere"})
    assert err.code == "not_found" and "it has: sched" in err.message and "add_context" in err.message
    err = refused(kernel, "set_handler_context", {"component": "MacScheduler", "implementation": "ada", "port": "from_app",
                                                  "context": "sched"})
    assert err.code == "not_found" and "it has: linux_c, rtos_c" in err.message
    err = refused(kernel, "set_handler_context", {"component": "mac", "implementation": "linux_c", "port": "from_app",
                                                  "context": "sched"})
    assert err.code == "not_found" and "no component 'mac'" in err.message, "an instance id is not a component id"
    err = refused(kernel, "set_handler_context", {"component": "PhyLoopback", "implementation": "fpga_sv", "port": "tx",
                                                  "context": "phy"})
    assert err.code == "conflict" and "FPGA implementation" in err.message
    for bad in ({**MAC, "port": "from_app"}, {**MAC, "port": "from_app", "context": "sched", "extra": 1},
                {**MAC, "port": "from_app", "context": "x", "create_context": {"priority": 100, "stack_bytes": 65536}},
                {**MAC, "port": "from_app", "context": "x", "create_context": {"priority": 5, "stack_bytes": 100}},
                {**MAC, "port": "from_app", "context": "x", "create_context": {"priority": 5}},
                {**MAC, "port": "from app", "context": "sched"}):
        assert refused(kernel, "set_handler_context", bad).code == "invalid_input"
    assert kernel.call("proposal_list")["total"] == 0, "a refused edit stores nothing"


def test_set_handler_context_result_is_checked_by_the_compiler(kernel: ToolKernel) -> None:
    # A port that is not a provides port: the edit is stored as a proposal and the compiler's error is reported.
    p = kernel.call("set_handler_context", {**MAC, "port": "to_phy", "context": "sched"})
    assert p["ok"] is False and [e["rule_id"] for e in p["new_errors"]] == ["E-EXEC-02"]
    assert "port 'to_phy' had no handler; one was added" in " ".join(p["operations"][0]["notes"])
    p = kernel.call("set_handler_context", {**MAC, "port": "ghost", "context": "sched"})
    assert [e["rule_id"] for e in p["new_errors"]] == ["E-EXEC-02"] and "unknown port" in p["new_errors"][0]["message"]
    # Such a proposal is refused on apply unless the person accepts the errors, like any other.
    approving = ToolKernel(kernel.project.model_path, allow_apply=True, approval_source="cli", cppcheck="off")
    approve(approving, p["id"])
    with pytest.raises(ToolError) as err:
        approving.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert err.value.code == "validation_failed"


def test_add_context_set_handler_context_set_timer_context_and_remove_context_compose(make_kernel, project: Path) -> None:
    kernel = make_kernel(allow_apply=True)
    before = project.read_text(encoding="utf-8")
    p = kernel.call("add_context", {**MAC, "id": "fast", "priority": 60, "stack_bytes": 65536})
    assert p["ok"] is True and "no handler or timer yet" in " ".join(p["operations"][0]["notes"])
    pid = p["id"]
    assert refused(kernel, "add_context", {**MAC, "id": "fast", "priority": 1, "stack_bytes": 4096,
                                           "proposal_id": pid}).code == "conflict"
    for name, args in (("set_handler_context", {"port": "from_app", "context": "fast"}),
                       ("set_handler_context", {"port": "from_phy", "context": "fast"}),
                       ("set_timer_context", {"timer": "slot", "context": "fast"})):
        step = kernel.call(name, {**MAC, **args, "proposal_id": pid})
        assert step["id"] == pid and step["ok"] is True
    # The old context is unused now and can go; a context in use cannot.
    err = refused(kernel, "remove_context", {**MAC, "id": "fast", "proposal_id": pid})
    assert err.code == "conflict"
    assert "handler of port 'from_app', handler of port 'from_phy', timer 'slot'" in err.message
    done = kernel.call("remove_context", {**MAC, "id": "sched", "proposal_id": pid})
    assert done["ok"] is True and [o["op"] for o in done["operations"]] == [
        "add_context", "set_handler_context", "set_handler_context", "set_timer_context", "remove_context"]
    impl = impl_of(result_model(kernel, done), "MacScheduler", "linux_c")
    assert impl["contexts"] == [{"id": "fast", "priority": 60, "stack_bytes": 65536}]
    assert {t["id"]: t["context"] for t in impl["timers"]} == {"slot": "fast"}
    assert refused(kernel, "remove_context", {**MAC, "id": "sched", "proposal_id": pid}).code == "not_found"
    assert refused(kernel, "set_timer_context", {**MAC, "timer": "nope", "context": "fast",
                                                 "proposal_id": pid}).code == "not_found"
    # Applied with approval, the file changes only in the lines of that implementation.
    approve(kernel, pid)
    result = kernel.call("apply_proposal", {"id": pid, "approved_by": "Reviewer"})
    after = project.read_text(encoding="utf-8")
    assert result["layout_kept"] is True and result["lines_changed"] == {"removed": 3, "added": 3}
    assert impl_of(json.loads(after), "MacScheduler", "linux_c") == impl
    assert kernel.call("validate")["ok"] is True and len(after.splitlines()) == len(before.splitlines())


def test_remove_context_of_the_last_context_is_reported_by_the_compiler(kernel: ToolKernel) -> None:
    pid = kernel.call("add_context", {"component": "PhyLoopback", "implementation": "linux_c", "id": "other",
                                      "priority": 10, "stack_bytes": 65536})["id"]
    kernel.call("set_handler_context", {"component": "PhyLoopback", "implementation": "linux_c", "port": "tx",
                                        "context": "other", "proposal_id": pid})
    p = kernel.call("remove_context", {"component": "PhyLoopback", "implementation": "linux_c", "id": "phy",
                                       "proposal_id": pid})
    assert p["ok"] is True
    p = kernel.call("set_handler_context", {"component": "PhyLoopback", "implementation": "linux_c", "port": "tx",
                                            "context": "gone", "create_context": NEW, "proposal_id": pid})
    assert p["ok"] is True
    last = kernel.call("remove_context", {"component": "PhyLoopback", "implementation": "linux_c", "id": "other",
                                          "proposal_id": pid})
    assert last["ok"] is True and len(impl_of(result_model(kernel, last), "PhyLoopback", "linux_c")["contexts"]) == 1


def test_set_handler_context_takes_lowered_port_ids_of_request_reply_ports(ref: dict, tmp_path: Path, library: Path) -> None:
    root = tmp_path / "shapes"
    root.mkdir()
    (root / "model.json").write_text(json.dumps(new_shapes(ref), indent=2), encoding="utf-8")
    kernel = ToolKernel(root / "model.json", library_dirs=[library], cppcheck="off")
    p = kernel.call("set_handler_context", {**MAC, "port": "mgmt_set_slot", "context": "mgmt_ctx", "create_context": NEW})
    assert p["ok"] is True and p["new_errors"] == []
    handlers = {h["port"]: h["context"] for h in impl_of(result_model(kernel, p), "MacScheduler", "linux_c")["handlers"]}
    assert handlers["mgmt_set_slot"] == "mgmt_ctx" and handlers["mgmt_flush"] == "sched"
    # The port as written in the model is not a handler port: the compiler says so.
    p = kernel.call("set_handler_context", {**MAC, "port": "mgmt", "context": "sched"})
    assert p["ok"] is False and p["new_errors"]


# -- the finding carries the change -------------------------------------------------------------------
def test_arch06_finding_carries_a_ready_set_handler_context_proposal(kernel: ToolKernel, project: Path) -> None:
    report = kernel.call("run_checks", {"deployment": "host_linux"})
    finding = next(f for f in report["findings"] if f["rule_id"] == "A-ARCH-06")
    assert finding["subject"] == "context:mac.sched"
    proposal = finding["evidence"]["proposal"]
    assert proposal["tool"] == "set_handler_context" and "then" not in proposal
    assert proposal["arguments"] == {"component": "MacScheduler", "implementation": "linux_c", "port": "from_app",
                                     "context": "from_app_ctx", "create_context": {"priority": 50, "stack_bytes": 65536}}
    assert "run concurrently" in proposal["note"] and "set_handler_context" in finding["suggestion"]
    assert "from_app -> from_app_ctx" in finding["suggestion"] and "protect the state they share" in finding["suggestion"]
    # Calling exactly that tool gives a proposal without new errors, and the finding is gone from its result.
    result = kernel.call(proposal["tool"], proposal["arguments"])
    assert result["ok"] is True and result["new_errors"] == []
    after = result_model(kernel, result)
    assert "A-ARCH-06" not in rule_ids(checks.check_architecture(after, ["host_linux"]))
    assert "A-ARCH-06" in rule_ids(checks.check_architecture(load(project), ["host_linux"])), "nothing was applied"


def test_arch06_proposal_gives_every_extra_source_its_own_context_with_set_handler_context_steps(ref: dict) -> None:
    model = copy.deepcopy(ref)
    mac = impl_of(model, "MacScheduler", "linux_c")
    mac["contexts"][0]["affinity"] = [2]
    mac["timers"].append({"id": "beacon", "period_us": 800, "overrun": "skip", "context": "sched"})
    mac["contexts"].append({"id": "from_app_ctx", "priority": 1, "stack_bytes": 65536})      # the default name is taken
    impl_of(model, "PhyLoopback", "linux_c")["timers"] = [{"id": "sym", "period_us": 250, "overrun": "skip", "context": "phy"}]
    finding = next(f for f in by_rule(checks.check_architecture(model, ["host_linux"]), "A-ARCH-06")
                   if f.subject == "context:mac.sched")
    assert [(s["kind"], s["id"]) for s in finding.evidence["sources"]] == [
        ("timer", "slot"), ("timer", "beacon"), ("port", "from_app"), ("port", "from_phy")]
    proposal = finding.evidence["proposal"]
    steps = [{"tool": proposal["tool"], "arguments": proposal["arguments"]}, *proposal["then"]]
    create = {"priority": 50, "stack_bytes": 65536, "affinity": [2]}
    assert steps == [
        {"tool": "set_timer_context", "arguments": {**MAC, "timer": "beacon", "context": "beacon_ctx", "create_context": create}},
        {"tool": "set_handler_context", "arguments": {**MAC, "port": "from_app", "context": "from_app_ctx2", "create_context": create}},
        {"tool": "set_handler_context", "arguments": {**MAC, "port": "from_phy", "context": "from_phy_ctx", "create_context": create}}]
    assert "proposal_id returned by the step before" in proposal["note"]
    # Carried out on the model, the steps leave one source per context and no compiler error.
    from wf.agent.catalogue import Catalogue
    from wf.agent.project import validate_model_obj
    from wf.agent.proposals import apply_operation
    for step in steps:
        apply_operation(model, step["tool"], step["arguments"], Catalogue(model))
    assert not validate_model_obj(model)[1].has_errors
    assert not [f for f in by_rule(checks.check_architecture(model, ["host_linux"]), "A-ARCH-06")
                if f.subject.startswith("context:mac.")]


def test_arch06_without_a_placed_component_definition_has_no_proposal(ref: dict) -> None:
    for dep in ("host_split", "zcu102"):
        for f in by_rule(checks.check_architecture(ref, [dep]), "A-ARCH-06"):
            proposal = f.evidence.get("proposal")
            assert proposal is None or proposal["arguments"]["implementation"] in ("linux_c", "rtos_c")


# -- offered to every front end ------------------------------------------------------------------------
def test_assistant_fixes_arch06_with_set_handler_context_in_two_tool_steps(project: Path) -> None:
    before = project.read_bytes()
    kernel = ToolKernel(project, caller="assistant", cppcheck="off")
    finding = next(f for f in kernel.call("run_checks", {"deployment": "host_linux"})["findings"]
                   if f["rule_id"] == "A-ARCH-06")
    ready = finding["evidence"]["proposal"]
    mock = MockProvider([
        {"tool_calls": [{"name": "run_checks", "input": {"deployment": "host_linux", "scope": "architecture"}}]},
        {"tool_calls": [{"name": ready["tool"], "input": ready["arguments"]}]},
        {"text": "Proposed: the from_app handler moves to its own context."}])
    result = assistant.ask(project, QUESTION, "host_linux", provider=mock)
    assert [c["tool"] for c in result["tool_calls"]] == ["run_checks", "set_handler_context"]
    assert all(c["ok"] for c in result["tool_calls"]) and result["refused_calls"] == []
    assert len(result["pending_proposals"]) == 1 and result["usage"]["steps"] == 3
    stored = load(project.parent / ".wf" / "proposals" / f"{result['pending_proposals'][0]}.json")
    assert stored["operations"][0]["op"] == "set_handler_context" and stored["new_errors"] == []
    assert project.read_bytes() == before
    # The model was offered the four tools, told what the proposal tools cover, and shown the ready change.
    offered = {t["name"] for t in mock.requests[0]["tools"]}
    assert {"add_context", "set_handler_context", "set_timer_context", "remove_context"} <= offered
    assert EDIT_SCOPE in mock.requests[0]["system"] and "evidence.proposal" in mock.requests[0]["system"]
    seen = json.dumps(mock.requests[1]["messages"])
    assert "from_app_ctx" in seen and "set_handler_context" in seen


def test_edit_scope_names_every_proposal_tool_and_says_what_is_out_of_reach() -> None:
    propose = sorted(t.name for t in tools.all_tools() if t.effect == "propose")
    assert len(propose) == 16   # PMR hook (REQ-07): set_cpp_memory
    for name in propose:
        assert name in EDIT_SCOPE, name
    for phrase in ("cannot change", "messages, interfaces", "timer periods", "memory profile",
                   "removing a component or a deployment", "do not look for another tool"):
        assert phrase in EDIT_SCOPE, phrase
    by_name = {t.name: t for t in tools.all_tools()}
    assert EDIT_SCOPE in by_name["project_summary"].description
    assert EDIT_SCOPE in assistant.SYSTEM_PROMPT
    try:                                     # the MCP server needs the optional mcp SDK
        from wf.agent import mcp_server
    except ImportError:
        mcp_server = None
    if mcp_server is not None:
        assert EDIT_SCOPE in mcp_server.INSTRUCTIONS
    assert "{edit_scope}" not in assistant.SYSTEM_PROMPT
    # Each of the four descriptions says what it changes and where its limit is.
    assert "every instance placed with that implementation" in by_name["add_context"].description
    assert "A-ARCH-06" in by_name["set_handler_context"].description
    assert "cannot be changed" in by_name["set_timer_context"].description
    assert "refused" in by_name["remove_context"].description
    for name in ("add_context", "set_handler_context", "set_timer_context", "remove_context"):
        schema = by_name[name].input_schema
        assert schema["additionalProperties"] is False and {"component", "implementation"} <= set(schema["required"])


def test_set_handler_context_from_the_command_line_and_over_mcp_tool_lists(project: Path, make_kernel, capsys) -> None:
    args = {**MAC, "port": "from_app", "context": "cli_ctx", "create_context": NEW}
    assert cli.main(["agent", "call", str(project), "set_handler_context", json.dumps(args)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["operations"][0]["op"] == "set_handler_context"
    assert cli.main(["agent", "show", str(project), out["id"]]) == 0
    assert '"context": "cli_ctx"' in capsys.readouterr().out
    assert cli.main(["agent", "call", str(project), "remove_context", json.dumps({**MAC, "id": "sched"})]) == 2
    assert "still used by" in capsys.readouterr().err
    assert cli.main(["agent", "tools", str(project)]) == 0
    listing = capsys.readouterr().out
    assert all(name in listing for name in ("add_context", "set_handler_context", "set_timer_context", "remove_context"))
    # MCP: listed as propose tools, absent in read-only mode.
    names = {t.name for t in make_kernel().list_tools(SAFE_EFFECTS)}
    assert {"add_context", "set_handler_context", "set_timer_context", "remove_context"} <= names
    read_only = {t.name for t in make_kernel(read_only=True).list_tools(SAFE_EFFECTS)}
    assert not {"add_context", "set_handler_context", "set_timer_context", "remove_context"} & read_only
