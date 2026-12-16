#!/usr/bin/env python3
"""Take the Studio screenshots of the illustrated user guide.

    python3 scripts/guide/shots.py WORK_DIR IMAGE_DIR

Starts three Studio services on free loopback ports, the way `wf studio MODEL` does:
  A  WORK_DIR/studio/my_waveform/model.json  (does not exist yet: the template gallery)
  B  WORK_DIR/studio/radio/model.json         (does not exist yet: the SCA showcase template)
  C  WORK_DIR/studio/ref/model.json           (the reference waveform with its user code and one pending
                                               proposal that needs the shared-state acknowledgement)
then drives them with scripts/guide/shots.cjs (Node Playwright, headless Chromium, 1440x900 at 2x).
Writes WORK_DIR/shots.json with the result of the browser script.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from wf import service as studio_service

REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).with_name("shots.cjs")
SPLIT = {"component": "MacScheduler", "implementation": "linux_c", "port": "from_app", "context": "from_app_ctx",
         "create_context": {"priority": 50, "stack_bytes": 65536}}


def serve(model: Path):
    server = studio_service.make_server(model, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread


def main() -> int:
    work, images = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    root = work / "studio"
    if root.exists():
        shutil.rmtree(root)
    for name in ["my_waveform", "radio", "ref"]:
        (root / name).mkdir(parents=True)
    shutil.copyfile(REPO / "examples/ref_waveform/model.json", root / "ref/model.json")
    shutil.copytree(REPO / "examples/ref_waveform/user", root / "ref/user")
    images.mkdir(parents=True, exist_ok=True)

    servers = [serve(root / "my_waveform/model.json"), serve(root / "radio/model.json"), serve(root / "ref/model.json")]
    try:
        # The proposal shown by service C is made outside the canvas (command line or assistant).
        # Turn the agent layer on for C, as the "AI" switch in the toolbar does; the Proposals panel needs it.
        base = servers[2][0].url.rstrip("/")
        token = json.load(urllib.request.urlopen(f"{base}/api/session", timeout=30))["token"]
        req = urllib.request.Request(f"{base}/api/agent/switch", data=json.dumps({"enabled": True}).encode(),
                                     headers={"Content-Type": "application/json", "X-WF-Token": token}, method="POST")
        urllib.request.urlopen(req, timeout=30).read()
        from wf.agent.tools import ToolKernel
        proposal = ToolKernel(root / "ref/model.json", cppcheck="off").call("set_handler_context", SPLIT)
        urls = [s.url for s, _ in servers]
        proc = subprocess.run(["node", str(SCRIPT), *urls, proposal["id"], str(images)], capture_output=True,
                              text=True, timeout=2400, check=False, cwd=REPO)
    finally:
        for server, thread in servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    if proc.stderr.strip():
        print(proc.stderr[-3000:], file=sys.stderr)
    if not lines:
        print(f"shots: the browser script printed no result (exit {proc.returncode})\n{proc.stdout[-3000:]}", file=sys.stderr)
        return 1
    result = json.loads(lines[-1])
    (work / "shots.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"shots: {len(result.get('shots', []))} screenshot(s); ok={result.get('ok')}")
    if not result.get("ok"):
        print(f"shots: {result.get('failure')}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
