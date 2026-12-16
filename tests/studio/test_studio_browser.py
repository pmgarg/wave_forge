"""End-to-end smoke test of the Studio UI in a real browser (Playwright, driven by a Node script)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from studio_support import REPO

SCRIPT = Path(__file__).with_name("browser_smoke.cjs")
DIST = REPO / "studio" / "dist"


def test_studio_in_a_browser(studio, tmp_path):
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

    proc = subprocess.run([node, str(SCRIPT), studio.url, str(shots)], capture_output=True, text=True, timeout=240, check=False)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"the browser script printed no result (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    result = json.loads(lines[-1])
    if result.get("unavailable"):
        pytest.skip(f"browser not available: {result['failure']}")
    assert result["ok"], f"{result.get('failure')}\nsteps passed: {result.get('steps')}\nconsole: {result.get('console_errors')}"
    assert result["console_errors"] == []
    assert len(result["steps"]) == 11
    for name in ("studio-canvas.png", "studio-deployment.png"):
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
    status, check = studio.post("/api/validate", {"model": model})
    assert status == 200 and check["counts"]["error"] == 0
    layout = json.loads(studio.model_path.with_name("model.layout.json").read_text())
    assert {"traffic_generator", "stats_sink"} <= set(layout["nodes"])
