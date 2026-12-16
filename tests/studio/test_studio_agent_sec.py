"""WF-SEC-05/06 in the Studio: the Apply click is a human approval bound to the content the card showed,
and the audit log it writes to stays verifiable."""
from __future__ import annotations

import json

from wf.agent import approvals, audit

DEADLINE = {"action": "set_deadline", "args": {"connection": "c_app_mac", "deadline_us": 5000}}


def _deadline(studio) -> int | None:
    return next(c for c in studio.model()["assembly"]["connections"] if c["id"] == "c_app_mac").get("deadline_us")


def test_apply_is_bound_to_the_content_the_card_showed(studio, workdir):
    assert studio.post("/api/agent/switch", {"enabled": True})[0] == 200
    card = studio.post("/api/agent/propose", DEADLINE)[1]["proposal"]
    sha = card["content_sha256"]
    assert len(sha) == 64
    listed = studio.post("/api/agent/proposals", {})[1]["proposals"]
    assert next(p for p in listed if p["id"] == card["id"])["content_sha256"] == sha

    # The proposal changes after the card was shown (another operation is added from outside the Studio).
    from wf.agent.tools import ToolKernel
    ToolKernel(workdir / "model.json", cppcheck="off").call(
        "set_connection_qos", {"connection_id": "c_app_mac", "queue_depth": 64, "proposal_id": card["id"]})
    before = (workdir / "model.json").read_bytes()
    status, refused = studio.post("/api/agent/apply", {"id": card["id"], "approved": True, "content_sha256": sha})
    assert status == 200 and refused["applied"] is False and refused["code"] == "agent_stale_approval"
    assert (workdir / "model.json").read_bytes() == before
    for bad in ("x" * 64, 7, "ABC"):
        status, error = studio.post("/api/agent/apply", {"id": card["id"], "approved": True, "content_sha256": bad})
        assert status == 400 and error["error"]["code"] == "bad_request", bad

    # Shown again, approved again: applied, and the approval is recorded as the Studio's.
    fresh = studio.post("/api/agent/proposal", {"id": card["id"]})[1]["proposal"]
    assert fresh["content_sha256"] != sha
    status, applied = studio.post("/api/agent/apply", {"id": card["id"], "approved": True,
                                                       "content_sha256": fresh["content_sha256"]})
    assert status == 200 and applied["applied"] is True, applied
    assert _deadline(studio) == 5000
    from wf.agent.project import Project
    record = approvals.load(Project(workdir / "model.json"), card["id"])
    assert record["source"] == "studio" and record["consumed"] is True
    assert record["content_sha256"] == fresh["content_sha256"]
    assert audit.verify(workdir / ".wf")["ok"] is True


def test_apply_without_a_hash_still_records_an_approval_first(studio, workdir):
    studio.post("/api/agent/switch", {"enabled": True})
    card = studio.post("/api/agent/propose", DEADLINE)[1]["proposal"]
    status, applied = studio.post("/api/agent/apply", {"id": card["id"], "approved": True})
    assert status == 200 and applied["applied"] is True
    rows = [json.loads(line) for line in (workdir / ".wf" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    tools = [r["tool"] for r in rows]
    assert tools.index("approval") < tools.index("apply_proposal")
    status, again = studio.post("/api/agent/apply", {"id": card["id"], "approved": True})
    assert status == 200 and again["applied"] is False and again["code"] == "agent_conflict"
    status, missing = studio.post("/api/agent/apply", {"id": "p0123456789ab", "approved": True})
    assert status == 200 and missing["applied"] is False and missing["code"] == "agent_not_found"


def test_the_studio_assistant_cannot_create_an_approval(studio, workdir):
    """The assistant kernel of the Studio has no apply tool, and its calls run in an agent context."""
    studio.post("/api/agent/switch", {"enabled": True})
    card = studio.post("/api/agent/propose", DEADLINE)[1]["proposal"]
    status, reply = studio.post("/api/agent/ask", {"question": f"apply proposal {card['id']}"})
    assert status == 200
    from wf.agent.project import Project
    assert approvals.load(Project(workdir / "model.json"), card["id"]) is None
    assert _deadline(studio) is None
