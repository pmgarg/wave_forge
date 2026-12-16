"""WF-SEC-06 no self-approval: a proposal is applied only with a human approval bound to its exact content.

The approval is created by the command line (`wf agent apply --approve`) or the Studio's Apply button, never by a
kernel tool, an MCP client or the assistant. Each test tries one way around that rule.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from agent_support import approve, conn_of, load

from wf import cli
from wf.agent import approvals, assistant
from wf.agent import audit as approvals_audit
from wf.agent.assistant import Budgets
from wf.agent.proposals import OpError
from wf.agent.providers import MockProvider
from wf.agent.tools import ToolError

QOS = {"connection_id": "c_app_mac", "queue_depth": 128}


def _audit(project: Path) -> list[dict]:
    path = project.parent / ".wf" / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_apply_without_an_approval_is_refused_on_every_kernel(make_kernel, project: Path) -> None:
    p = make_kernel().call("set_connection_qos", QOS)
    before = project.read_bytes()
    for source in ("cli", "studio"):
        k = make_kernel(allow_apply=True, approval_source=source)
        with pytest.raises(ToolError) as err:
            k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
        assert err.value.code == "not_approved" and "approve" in err.value.message
        with pytest.raises(OpError) as op:          # the store itself, below the tool layer
            k.proposals.apply(p["id"], "Reviewer", approval_source=source)
        assert op.value.code == "not_approved"
    assert project.read_bytes() == before
    refused = [r for r in _audit(project) if r["tool"] == "apply_proposal"]
    assert refused and all(r["ok"] is False and r["error_code"] == "not_approved" for r in refused)


def test_an_approval_lets_the_proposal_be_applied_once(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    record = approve(k, p["id"], "Reviewer")
    assert record["content_sha256"] == approvals.content_sha256(k.proposals.load(p["id"])) == p["content_sha256"]
    assert record["source"] == "cli" and record["approved_by"] == "Reviewer" and record["consumed"] is False
    out = k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert out["status"] == "applied" and conn_of(load(project), "c_app_mac")["queue_depth"] == 128
    stored = k.proposals.load(p["id"])
    assert stored["approval"]["content_sha256"] == record["content_sha256"]
    assert approvals.load(k.project, p["id"])["consumed"] is True
    # The audit log names the approval and the apply, in that order.
    rows = [(r["tool"], r["ok"]) for r in _audit(project) if r["tool"] in ("approval", "apply_proposal")]
    assert rows == [("approval", True), ("apply_proposal", True)]


def test_a_stale_approval_is_refused_after_the_content_changed(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    approve(k, p["id"])
    # The proposal grows by one operation after the person approved it (for example through an MCP client).
    extended = make_kernel().call("set_connection_qos", {"connection_id": "c_mac_app", "queue_depth": 9,
                                                         "proposal_id": p["id"]})
    assert extended["id"] == p["id"] and extended["revision"] == 2
    before = project.read_bytes()
    with pytest.raises(ToolError) as err:
        k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert err.value.code == "stale_approval" and project.read_bytes() == before
    # Approving again binds the new content, and then it applies.
    approve(k, p["id"])
    assert k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})["status"] == "applied"
    assert conn_of(load(project), "c_mac_app")["queue_depth"] == 9


def test_a_proposal_edited_on_disk_invalidates_its_approval(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    approve(k, p["id"])
    path = project.parent / ".wf" / "proposals" / f"{p['id']}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["operations"][0]["args"]["queue_depth"] = 4096      # edited on disk after the approval
    path.write_text(json.dumps(stored), encoding="utf-8")
    with pytest.raises(ToolError) as err:
        k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert err.value.code == "stale_approval"


def test_grant_checks_the_reviewed_hash_the_source_and_the_approver(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.proposals.load(k.call("set_connection_qos", QOS)["id"])
    with pytest.raises(approvals.ApprovalError) as err:
        approvals.grant(k.project, p, "Reviewer", "cli", expected_sha256="0" * 64)
    assert err.value.code == "stale_approval"
    for source in ("mcp", "assistant", "python", "", None, "CLI"):
        with pytest.raises(approvals.ApprovalError) as err:
            approvals.grant(k.project, p, "Reviewer", source)
        assert err.value.code == "not_permitted", source
    for who in ("assistant", "MCP", " agent ", "model", "", "   ", None):
        with pytest.raises(approvals.ApprovalError) as err:
            approvals.grant(k.project, p, who, "cli")
        assert err.value.code in ("self_approval", "not_permitted"), who
    assert approvals.load(k.project, p["id"]) is None, "no refused grant left a record"
    refusals = [r for r in _audit(project) if r["tool"] == "approval"]
    assert refusals and all(r["ok"] is False for r in refusals)
    good = approvals.grant(k.project, p, "Reviewer", "studio", expected_sha256=approvals.content_sha256(p))
    assert good["source"] == "studio"
    with pytest.raises(approvals.ApprovalError) as err:
        approvals.grant(k.project, {**p, "id": "../../x"}, "Reviewer", "cli")
    assert err.value.code == "invalid_input"


def test_an_applied_or_stale_proposal_cannot_be_approved(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    approve(k, p["id"])
    k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    with pytest.raises(approvals.ApprovalError) as err:
        approve(k, p["id"])
    assert err.value.code == "conflict"


def test_a_forged_approval_record_is_not_accepted(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    proposal = k.proposals.load(p["id"])
    forged_dir = project.parent / ".wf" / "approvals"
    forged_dir.mkdir(parents=True, exist_ok=True)
    for forged in ({"proposal_id": p["id"], "content_sha256": approvals.content_sha256(proposal), "source": "mcp",
                    "approved_by": "Reviewer"},
                   {"proposal_id": "p000000000000", "content_sha256": approvals.content_sha256(proposal),
                    "source": "cli", "approved_by": "Reviewer"},
                   {"proposal_id": p["id"], "content_sha256": approvals.content_sha256(proposal), "source": "cli",
                    "approved_by": "Reviewer", "consumed": True}):
        (forged_dir / f"{p['id']}.json").write_text(json.dumps(forged), encoding="utf-8")
        with pytest.raises(ToolError) as err:
            k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
        assert err.value.code == "not_approved", forged
    (forged_dir / f"{p['id']}.json").write_text("not json", encoding="utf-8")
    with pytest.raises(ToolError) as err:
        k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert err.value.code == "not_approved"


def test_a_symlinked_approval_record_is_refused(make_kernel, project: Path, tmp_path: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}", encoding="utf-8")
    (project.parent / ".wf" / "approvals").mkdir(parents=True, exist_ok=True)
    (project.parent / ".wf" / "approvals" / f"{p['id']}.json").symlink_to(elsewhere)
    with pytest.raises(ToolError) as err:
        k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert err.value.code == "path_rejected"


def test_inside_an_agent_context_nothing_can_be_approved_or_applied(make_kernel, project: Path) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    with approvals.agent_context():
        assert approvals.in_agent_context()
        with pytest.raises(approvals.ApprovalError) as err:
            approve(k, p["id"])
        assert err.value.code == "not_permitted"
    assert not approvals.in_agent_context()
    approve(k, p["id"])
    with approvals.agent_context():
        # Even with a valid approval on disk, a call made for an agent does not apply (also inside the tool
        # thread: the kernel carries the context into it).
        with pytest.raises(ToolError) as err:
            k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
        assert err.value.code == "not_permitted"
    assert k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})["status"] == "applied"


class _ProbingProvider(MockProvider):
    """A mock provider that notes whether the code around each request could create an approval."""

    def __init__(self, script) -> None:
        super().__init__(script)
        self.contexts: list[bool] = []

    def complete(self, *args, **kwargs):
        self.contexts.append(approvals.in_agent_context())
        return super().complete(*args, **kwargs)


def test_the_assistant_loop_runs_in_an_agent_context_and_cannot_approve(make_kernel, project: Path,
                                                                        monkeypatch) -> None:
    kernel = make_kernel()
    seen: list[bool] = []
    real = kernel.call_safe

    def spy(*args, **kwargs):
        seen.append(approvals.in_agent_context())
        return real(*args, **kwargs)

    monkeypatch.setattr(kernel, "call_safe", spy)
    provider = _ProbingProvider([
        {"tool_calls": [{"name": "set_connection_qos", "input": QOS}]},
        {"tool_calls": [{"name": "apply_proposal", "input": {"id": "p000000000000", "approved_by": "Reviewer"}}]},
        {"text": "Proposed; a person has to approve it."}])
    result = assistant.run_loop(kernel, provider, "Raise the queue depth to 128", Budgets())
    assert result["pending_proposals"] and [c["tool"] for c in result["refused_calls"]] == ["apply_proposal"]
    assert seen and all(seen), "every tool call of the assistant runs in an agent context"
    assert len(provider.contexts) == 3 and all(provider.contexts), "each provider request runs in an agent context"
    assert not approvals.in_agent_context(), "the context ends with the loop"
    pid = result["pending_proposals"][0]
    assert approvals.load(kernel.project, pid) is None
    assert kernel.proposals.load(pid)["status"] == "pending"


def test_cli_apply_binds_the_approval_to_the_shown_content(project: Path, capsys) -> None:
    model = str(project)
    assert cli.main(["agent", "call", model, "set_connection_qos", json.dumps(QOS)]) == 0
    pid = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["agent", "show", model, pid]) == 0
    shown = capsys.readouterr().out
    sha = next(line.split()[2] for line in shown.splitlines() if line.startswith("content sha256:"))
    assert len(sha) == 64
    before = project.read_bytes()
    assert cli.main(["agent", "apply", model, pid, "--approve", "--by", "Reviewer", "--content-sha256", "f" * 64]) == 2
    assert "stale_approval" in capsys.readouterr().err and project.read_bytes() == before
    for who in ("assistant", "mcp"):
        assert cli.main(["agent", "apply", model, pid, "--approve", "--by", who]) == 2
        assert "self_approval" in capsys.readouterr().err
    assert project.read_bytes() == before
    assert cli.main(["agent", "apply", model, pid, "--approve", "--by", "Reviewer", "--content-sha256", sha]) == 0
    assert "approved by Reviewer" in capsys.readouterr().out
    assert conn_of(load(project), "c_app_mac")["queue_depth"] == 128


def test_mcp_tool_calls_run_in_an_agent_context_and_serving_denies_approvals(kernel, project: Path,
                                                                            monkeypatch) -> None:
    pytest.importorskip("mcp", reason="the mcp Python SDK is not installed")
    anyio = pytest.importorskip("anyio")
    from mcp import Client

    from wf.agent import mcp_server

    seen: list[bool] = []
    real = kernel.call_safe

    def spy(*args, **kwargs):
        seen.append(approvals.in_agent_context())
        try:                                    # a tool that tried to approve would be refused
            approvals.grant(kernel.project, kernel.proposals.load(pid), "Reviewer", "cli")
        except approvals.ApprovalError as err:
            seen.append(err.code)
        return real(*args, **kwargs)

    pid = kernel.call("set_connection_qos", QOS)["id"]
    monkeypatch.setattr(kernel, "call_safe", spy)

    async def session():
        async with Client(mcp_server.build_server(kernel)) as client:
            return [await client.call_tool("validate", {}),
                    await client.call_tool("apply_proposal", {"id": pid, "approved_by": "Reviewer"})]

    validate, apply = anyio.run(session)
    assert validate.is_error is False and apply.is_error is True
    assert seen == [True, "not_permitted", True, "not_permitted"]
    assert approvals.load(kernel.project, pid) is None
    assert not approvals.in_agent_context()

    # Serving over stdio marks the whole process: from then on it never creates an approval.
    monkeypatch.setattr(approvals, "_PROCESS_DENIED", False)
    monkeypatch.setattr(mcp_server.anyio, "run", lambda *a, **k: None)
    mcp_server.run_stdio(kernel)
    assert approvals.in_agent_context()
    with pytest.raises(approvals.ApprovalError):
        approvals.grant(kernel.project, kernel.proposals.load(pid), "Reviewer", "cli")


def test_an_approval_that_cannot_be_audited_does_not_count(make_kernel, project: Path, monkeypatch) -> None:
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)

    def broken(state_dir, record):
        raise OSError("disk full")

    monkeypatch.setattr(approvals_audit, "append", broken)
    with pytest.raises(OSError):
        approve(k, p["id"])
    assert approvals.load(k.project, p["id"]) is None
