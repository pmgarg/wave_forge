"""New-user walkthrough of the Studio in a real browser: empty folder, template gallery, interfaces with
request/reply and operations, components with string, struct and sequence properties, linking, values in
the Inspector, a board deployment that cannot run, then Generate, Build, Test and Run (Playwright and
headless Chromium, driven by browser_walkthrough.cjs). Skips cleanly when Node, Playwright or Chromium
is not available."""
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

SCRIPT = Path(__file__).with_name("browser_walkthrough.cjs")
DIST = REPO / "studio" / "dist"
SHOTS = REPO / "docs" / "review" / "assets" / "studio"


def _serve(model_path: Path):
    server = studio_service.make_server(model_path, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread


def test_new_user_walkthrough(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the browser walkthrough needs Node and Playwright")
    if not (DIST / "index.html").is_file():
        pytest.skip("studio/dist is not built (run `npm install && npm run build` in studio/)")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        pytest.skip("the Playwright package is not available to node (require('playwright') failed)")

    # Screenshots go to a temporary directory; WF_STUDIO_UPDATE_SCREENSHOTS=1 refreshes docs/review/assets/studio.
    shots = SHOTS if os.environ.get("WF_STUDIO_UPDATE_SCREENSHOTS") == "1" else tmp_path / "shots"
    shots.mkdir(parents=True, exist_ok=True)

    own = tmp_path / "my_waveform" / "model.json"
    showcase = tmp_path / "radio" / "model.json"
    servers = [_serve(own), _serve(showcase)]
    try:
        proc = subprocess.run([node, str(SCRIPT), servers[0][0].url, servers[1][0].url, str(shots)],
                              capture_output=True, text=True, timeout=1500, check=False)
    finally:
        for server, thread in servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"the browser script printed no result (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    result = json.loads(lines[-1])
    if result.get("unavailable"):
        pytest.skip(f"browser not available: {result['failure']}")
    assert result["ok"], f"{result.get('failure')}\nsteps passed: {result.get('steps')}\nconsole: {result.get('console_errors')}"
    assert result["console_errors"] == []
    ran_tools = not result["skipped"]
    assert len(result["steps"]) == (14 if ran_tools else 12), (result["steps"], result["skipped"])
    for name in ["01-template-gallery.png", "03-types-interfaces.png", "04-component-server.png", "06-linked.png",
                 "08-board-cannot-run.png", "10-showcase-inspector.png"] + (["09-run-results.png"] if ran_tools else []):
        assert (shots / name).stat().st_size > 10_000, name

    # What the browser saved is the model a user would expect from those clicks.
    names = result["names"]
    model = json.loads(own.read_text(encoding="utf-8"))
    interfaces = {i["id"]: i for i in model["interfaces"]}
    assert interfaces[names["rr"]]["style"] == "request_reply"
    assert (interfaces[names["rr"]]["request"], interfaces[names["rr"]]["reply"]) == (names["request"], names["reply"])
    ops = interfaces[names["ops"]]
    assert ops["style"] == "operations" and [o["id"] for o in ops["operations"]] == ["call", "status"]
    assert "message" not in ops and "request" not in ops
    server = next(c for c in model["components"] if c["id"] == "Server")
    props = {p["id"]: p for p in server["properties"]}
    rate = props[names["rate"]]
    assert rate["kinds"] == ["configure", "query", "allocation"]
    assert rate["units"] == "Hz" and rate["range"] == {"min": 1, "max": 1000} and rate["default"] == 10
    assert props[names["label"]]["type"] == "string" and props[names["label"]]["max_length"] == 31
    assert props[names["shape"]]["type"] == "struct" and [f["id"] for f in props[names["shape"]]["fields"]] == ["field", "field_2"]
    hops = props[names["hops"]]
    assert (hops["type"], hops["elem"], hops["max_count"], hops["default"]) == ("sequence", "u32", 8, [1, 2, 3])
    assert sorted(h["port"] for h in server["implementations"][0]["handlers"]) == ["port_2_call", "port_2_status", "port_call"]
    client = next(c for c in model["components"] if c["id"] == "Client")
    assert sorted(h["port"] for h in client["implementations"][0]["handlers"]) == ["port_2_call_reply", "port_call_reply"]
    values = next(i for i in model["assembly"]["instances"] if i["id"] == "server")["properties"]
    assert values == {names["label"]: "north", names["shape"]: {"field_2": 7}, names["hops"]: [4, 5]}
    assert {c["id"] for c in model["assembly"]["connections"]} >= {"c_client_server", "c_client_server_2"}
    if ran_tools:
        assert (own.parent / "out" / "host_linux").is_dir()
        assert (showcase.parent / "out" / "host_linux").is_dir()
