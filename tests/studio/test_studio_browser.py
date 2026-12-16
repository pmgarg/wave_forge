"""End-to-end smoke test of the Studio UI in a real browser (Playwright, driven by a Node script)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from wf import service as studio_service

from studio_support import REPO

SCRIPT = Path(__file__).with_name("browser_smoke.cjs")
DIST = REPO / "studio" / "dist"


def test_studio_in_a_browser(studio, tmp_path):
    """Drives the built UI through the whole tour: the reference waveform (edit, lanes, quick connect,
    run with results on the canvas, checks and an approved fix) and an empty folder (template gallery,
    Create, Generate, Build, Run, Test). Steps that need the C tool chain are skipped by the script
    when `wf build` / `wf run` / `wf test` are not available; it reports them in "skipped"."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the browser smoke test needs Node and Playwright")
    if not (DIST / "index.html").is_file():
        pytest.skip("studio/dist is not built (run `npm install && npm run build` in studio/)")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        pytest.skip("the Playwright package is not available to node (require('playwright') failed)")

    # Screenshots go to a temporary directory; set WF_STUDIO_UPDATE_SCREENSHOTS=1 to refresh studio/docs.
    if os.environ.get("WF_STUDIO_UPDATE_SCREENSHOTS") == "1":
        shots = REPO / "studio" / "docs"
    else:
        shots = tmp_path / "shots"
    shots.mkdir(parents=True, exist_ok=True)

    # A second service on a model path that does not exist: `wf studio new/model.json` in an empty folder.
    empty = tmp_path / "new" / "model.json"
    fresh = studio_service.make_server(empty, host="127.0.0.1", port=0)
    thread = threading.Thread(target=fresh.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        proc = subprocess.run([node, str(SCRIPT), studio.url, str(shots), fresh.url], capture_output=True, text=True,
                              timeout=1500, check=False)
    finally:
        fresh.shutdown()
        fresh.server_close()
        thread.join(timeout=5)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"the browser script printed no result (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    result = json.loads(lines[-1])
    if result.get("unavailable"):
        pytest.skip(f"browser not available: {result['failure']}")
    assert result["ok"], f"{result.get('failure')}\nsteps passed: {result.get('steps')}\nconsole: {result.get('console_errors')}"
    assert result["console_errors"] == []
    ran_tools = not result["skipped"]
    assert len(result["steps"]) == (24 if ran_tools else 19), (result["steps"], result["skipped"])
    names = ["studio-canvas.png", "studio-deployment.png", "studio-lanes.png", "studio-checks.png", "studio-templates.png"]
    for name in names + (["studio-results.png"] if ran_tools else []):
        assert (shots / name).stat().st_size > 20_000, name

    # The browser saved through the service: the model file is valid JSON in the stable format,
    # contains the two library components that were dragged in, and holds no positions.
    text = studio.model_path.read_text(encoding="utf-8")
    model = json.loads(text)
    assert text == json.dumps(model, indent=2, ensure_ascii=False) + "\n"
    assert {"TrafficGenerator", "StatsSink"} <= {c["id"] for c in model["components"]}
    assert {i["id"] for i in model["assembly"]["instances"]} == {"app", "mac", "phy", "traffic_generator", "stats_sink"}
    new_link = next(c for c in model["assembly"]["connections"] if c["id"] == "c_traffic_generator_stats_sink")
    assert (new_link["from"], new_link["to"]) == ("traffic_generator.out", "stats_sink.input")
    for deployment in model["deployments"]:
        assert any(b["connection"] == new_link["id"] for b in deployment["bindings"]), deployment["id"]
    # The fix proposed in the Checks panel was applied by the user's click, through the kernel, and is in the file.
    assert sum(1 for c in model["assembly"]["connections"] if c.get("deadline_us") == 5000) == 1
    audit = [json.loads(line) for line in (studio.model_path.parent / ".wf" / "audit.jsonl").read_text().splitlines()]
    assert any(row.get("tool") == "apply_proposal" and "studio user" in json.dumps(row) for row in audit)
    status, check = studio.post("/api/validate", {"model": model})
    assert status == 200 and check["counts"]["error"] == 0
    layout = json.loads(studio.model_path.with_name("model.layout.json").read_text())
    assert {"traffic_generator", "stats_sink"} <= set(layout["nodes"])

    # The empty folder now holds a project made from the template, with the reference logic beside it.
    created = json.loads(empty.read_text(encoding="utf-8"))
    assert [i["id"] for i in created["assembly"]["instances"]] == ["source", "filter", "sink"]
    assert (empty.parent / "user" / "TrafficGenerator" / "TrafficGenerator_linux_c.c").is_file()
    if ran_tools:
        assert (empty.parent / "out" / "host_linux").is_dir()
