"""Human approvals bound to proposal content (WF-SEC-06, no self-approval).

A proposal is applied only when an approval record for it exists under ``<project>/.wf/approvals/`` and
names the sha256 of the proposal's content as it is now. An approval is created only by ``grant``, which
the two front ends where a person acts call: the command line (`wf agent apply MODEL ID --approve`) and
the Studio's Apply button. No tool of the kernel calls it, so neither an MCP client nor the assistant
can create one, and as a second barrier ``grant`` refuses:

* inside an agent context: an assistant turn or a tool call made from it (``agent_context``), or a
  process that serves MCP (``deny_in_process``);
* a source other than "cli" or "studio";
* an approver name that is an agent identity (the proposer approving itself);
* a content hash other than the one the person reviewed (``expected_sha256``).

An approval is single-use and becomes stale as soon as the proposal changes (another operation, a
different revision, an edited file): ``require`` compares the stored hash with the current one.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime
import hashlib
import json

from .project import PathRejected, Project, atomic_write, canonical_json

HUMAN_SOURCES = ("cli", "studio")
AGENT_IDENTITIES = frozenset({"assistant", "assistant-router", "mcp", "agent", "model", "llm", "provider"})
_IN_AGENT: contextvars.ContextVar[bool] = contextvars.ContextVar("wf_agent_context", default=False)
_PROCESS_DENIED = False


class ApprovalError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@contextlib.contextmanager
def agent_context():
    """Mark the code inside as acting for an agent: no approval can be granted or used there."""
    token = _IN_AGENT.set(True)
    try:
        yield
    finally:
        _IN_AGENT.reset(token)


def deny_in_process() -> None:
    """Called by the MCP server: from then on this process never grants an approval."""
    global _PROCESS_DENIED
    _PROCESS_DENIED = True


def in_agent_context() -> bool:
    return _PROCESS_DENIED or _IN_AGENT.get()


def content_sha256(proposal: dict) -> str:
    """sha256 of what applying the proposal would do (and of its identity and revision)."""
    content = proposal.get("resulting_content")
    bound = {
        "id": proposal.get("id"), "kind": proposal.get("kind"), "target": proposal.get("target"),
        "revision": proposal.get("revision"), "operations": proposal.get("operations"),
        "base_model_digest": proposal.get("base_model_digest"),
        "base_file_sha256": proposal.get("base_file_sha256"),
        "resulting_model_digest": proposal.get("resulting_model_digest"),
        "resulting_content_sha256": (hashlib.sha256(content.encode("utf-8")).hexdigest()
                                     if isinstance(content, str) else None),
        "needs_acknowledgement": proposal.get("needs_acknowledgement"),
    }
    return hashlib.sha256(canonical_json(bound).encode("utf-8")).hexdigest()


def _dir(project: Project):
    path = project.state_dir / "approvals"
    if path.is_symlink():
        raise PathRejected("approvals directory is a symbolic link")
    return path


def _path(project: Project, proposal_id: str):
    from .proposals import PROPOSAL_ID_RE
    if not isinstance(proposal_id, str) or not PROPOSAL_ID_RE.match(proposal_id):
        raise ApprovalError("invalid_input", "malformed proposal id")
    path = _dir(project) / f"{proposal_id}.json"
    if path.is_symlink():
        raise PathRejected("approval record is a symbolic link")
    return path


def _audit(project: Project, record: dict) -> None:
    from .project import append_audit
    record = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"), **record}
    append_audit(project.root, record)


def grant(project: Project, proposal: dict, approved_by: str, source: str,
          expected_sha256: str | None = None) -> dict:
    """Record that a person approved ``proposal`` as it is now. Raises ``ApprovalError``."""
    pid = proposal.get("id")
    try:
        if in_agent_context():
            raise ApprovalError("not_permitted", "an approval cannot be created by an agent, an MCP client or a tool "
                                                 "call; a person approves on the command line or in the Studio")
        if source not in HUMAN_SOURCES:
            raise ApprovalError("not_permitted", "approvals come only from the command line or the Studio")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise ApprovalError("not_permitted", "the approval must name the person who approved")
        who = approved_by.strip()[:200]
        if who.lower() in AGENT_IDENTITIES:
            raise ApprovalError("self_approval", f"'{who}' is an agent identity; an agent cannot approve a proposal")
        if proposal.get("status") != "pending":
            raise ApprovalError("conflict", f"proposal '{pid}' is {proposal.get('status')}, not pending")
        current = content_sha256(proposal)
        if expected_sha256 is not None and expected_sha256 != current:
            raise ApprovalError("stale_approval", "the proposal changed after it was reviewed; review it again")
    except ApprovalError as err:
        try:
            _audit(project, {"tool": "approval", "effect": "approve", "caller": str(source)[:40], "ok": False,
                             "proposal": pid if isinstance(pid, str) else None, "error_code": err.code})
        except (OSError, PathRejected):
            pass
        raise
    record = {"proposal_id": pid, "content_sha256": current, "approved_by": who, "source": source,
              "proposal_created_by": proposal.get("created_by", ""), "revision": proposal.get("revision"),
              "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
              "consumed": False}
    _dir(project).mkdir(parents=True, exist_ok=True)
    path = _path(project, pid)
    atomic_write(path, (json.dumps(record, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    try:
        _audit(project, {"tool": "approval", "effect": "approve", "caller": source, "ok": True, "proposal": pid,
                         "content_sha256": current, "approved_by": who})
    except BaseException:
        path.unlink(missing_ok=True)        # an approval that is not in the audit log does not count
        raise
    return record


def load(project: Project, proposal_id: str) -> dict | None:
    path = _path(project, proposal_id)
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def require(project: Project, proposal: dict) -> dict:
    """The approval that lets ``proposal`` be applied now. Raises ``ApprovalError`` if there is none."""
    if in_agent_context():
        raise ApprovalError("not_permitted", "a proposal cannot be applied from an agent context")
    record = load(project, proposal.get("id"))
    if record is None or record.get("consumed"):
        raise ApprovalError("not_approved", f"proposal '{proposal.get('id')}' has no human approval; approve it with "
                                            "`wf agent apply MODEL ID --approve` or in the Studio")
    if record.get("source") not in HUMAN_SOURCES or record.get("proposal_id") != proposal.get("id"):
        raise ApprovalError("not_approved", "the approval record is not valid")
    if record.get("content_sha256") != content_sha256(proposal):
        raise ApprovalError("stale_approval", "the proposal changed after it was approved; it was not applied. "
                                              "Review and approve it again")
    return record


def consume(project: Project, proposal_id: str) -> None:
    record = load(project, proposal_id)
    if record is not None:
        record["consumed"] = True
        atomic_write(_path(project, proposal_id), (json.dumps(record, indent=1, sort_keys=True) + "\n").encode("utf-8"))


__all__ = ["grant", "require", "consume", "load", "content_sha256", "agent_context", "deny_in_process",
           "in_agent_context", "ApprovalError", "HUMAN_SOURCES", "AGENT_IDENTITIES"]
