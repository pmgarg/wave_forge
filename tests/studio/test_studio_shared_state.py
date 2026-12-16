"""Rule A-CODE-11 in the Studio: a proposal that puts callbacks sharing user state on different contexts shows
its warning and the shared state, and is applied only with the user's explicit acknowledgement
(the tick-box "I have made this state safe or accept the risk", sent as `accept_shared_state`)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from wf.paths import repo_root

REF_USER = repo_root() / "examples" / "ref_waveform" / "user"
# Moving the MAC's from_app handler to a context of its own: the handler and the slot timer share the
# transmit FIFO of the MAC state (see tests/agent/test_agent_shared_state.py).
SPLIT = {"component": "MacScheduler", "implementation": "linux_c", "port": "from_app", "context": "from_app_ctx",
         "create_context": {"priority": 50, "stack_bytes": 65536}}


def _handler_context(model: dict) -> str:
    mac = next(c for c in model["components"] if c["id"] == "MacScheduler")
    impl = next(i for i in mac["implementations"] if i["id"] == "linux_c")
    return next(h["context"] for h in impl["handlers"] if h["port"] == "from_app")


def test_shared_state_proposal_needs_the_acknowledgement_in_the_studio(studio, workdir):
    shutil.copytree(REF_USER, workdir / "user")
    assert studio.post("/api/agent/switch", {"enabled": True})[0] == 200
    # The proposal is made outside the canvas (command line or assistant); the Studio lists and applies it.
    from wf.agent.tools import ToolKernel
    proposal = ToolKernel(workdir / "model.json", cppcheck="off").call("set_handler_context", SPLIT)
    assert proposal["needs_acknowledgement"] == "shared_state"

    status, body = studio.post("/api/agent/proposal", {"id": proposal["id"]})
    assert status == 200
    card = body["proposal"]
    assert card["needs_acknowledgement"] == "shared_state"
    assert [s["rule_id"] for s in card["shared_state"]] == ["A-CODE-11"]
    assert card["shared_state"][0]["message"]
    assert card["warning"].startswith("WARNING")

    before = (workdir / "model.json").read_bytes()
    original = _handler_context(json.loads(before))
    # Without the tick-box the kernel refuses and nothing is written.
    status, refused = studio.post("/api/agent/apply", {"id": proposal["id"], "approved": True})
    assert status == 200 and refused["applied"] is False
    assert refused["code"] == "agent_needs_acknowledgement" and refused["message"]
    status, refused = studio.post("/api/agent/apply", {"id": proposal["id"], "approved": True, "accept_shared_state": False})
    assert status == 200 and refused["applied"] is False
    for bad in ("true", 1, None):
        status, error = studio.post("/api/agent/apply", {"id": proposal["id"], "approved": True, "accept_shared_state": bad})
        assert status == 400 and error["error"]["code"] == "bad_request", bad
    assert (workdir / "model.json").read_bytes() == before

    # With it, the proposal is applied.
    status, applied = studio.post("/api/agent/apply", {"id": proposal["id"], "approved": True, "accept_shared_state": True})
    assert status == 200 and applied["applied"] is True, applied
    assert original != "from_app_ctx" and _handler_context(studio.model()) == "from_app_ctx"
    listed = studio.post("/api/agent/proposals", {})[1]["proposals"]
    assert next(p for p in listed if p["id"] == proposal["id"])["status"] == "applied"


def test_a_proposal_without_shared_state_needs_no_acknowledgement(studio, workdir):
    studio.post("/api/agent/switch", {"enabled": True})
    card = studio.post("/api/agent/propose", {"action": "set_deadline", "args": {"connection": "c_app_mac", "deadline_us": 5000}})[1]["proposal"]
    assert "shared_state" not in card and "needs_acknowledgement" not in card
    applied = studio.post("/api/agent/apply", {"id": card["id"], "approved": True})[1]
    assert applied["applied"] is True


def test_shared_state_tick_box_in_a_browser(studio, workdir, tmp_path):
    """The Proposals panel shows the warning and the shared state, keeps Apply disabled until the user ticks
    "I have made this state safe or accept the risk", then applies with the acknowledgement."""
    import os
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    if not (repo_root() / "studio" / "dist" / "index.html").is_file():
        pytest.skip("studio/dist is not built")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True, check=False).returncode != 0:
        pytest.skip("the Playwright package is not available to node")
    shutil.copytree(REF_USER, workdir / "user")
    studio.post("/api/agent/switch", {"enabled": True})
    from wf.agent.tools import ToolKernel
    pid = ToolKernel(workdir / "model.json", cppcheck="off").call("set_handler_context", SPLIT)["id"]
    shot = (repo_root() / "docs" / "review" / "assets" / "studio" / "12-shared-state-acknowledgement.png"
            if os.environ.get("WF_STUDIO_UPDATE_SCREENSHOTS") == "1" else tmp_path / "shared.png")
    proc = subprocess.run([node, str(Path(__file__).with_name("browser_shared_state.cjs")), studio.url, pid, str(shot)],
                          capture_output=True, text=True, timeout=300, check=False)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"no result (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    result = json.loads(lines[-1])
    if result.get("unavailable"):
        pytest.skip(f"browser not available: {result['failure']}")
    assert result["ok"], result
    assert _handler_context(studio.model()) == "from_app_ctx"
