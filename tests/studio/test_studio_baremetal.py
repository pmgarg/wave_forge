"""Bare-metal target kind in the Studio (studio/src/modelOps.ts addImplementation, smallTarget).

A bare-metal implementation gets RTOS-scale defaults (small stacks, priorities 1..7), no CPU affinity and
no `blocking` flag when it is derived from a Linux or RTOS implementation, and the Studio service offers
`baremetal` domains in template thumbnails."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MODEL_OPS = REPO / "studio" / "src" / "modelOps.ts"

SCRIPT = r"""
const { addImplementation, smallTarget } = await import(process.argv[2]);
const out = {};
const base = () => ({ id: "C", kind: "application", ports: [], properties: [], implementations: [] });
const fresh = base();
out.fresh = addImplementation(fresh, "baremetal", []);
const linux = base();
linux.implementations.push({ id: "linux_c", target_kind: "linux", language: "c", memory_profile: "INIT_ONLY",
  contexts: [{ id: "a", priority: 40, stack_bytes: 65536, affinity: [0, 1], blocking: true }], timers: [], handlers: [] });
out.from_linux = addImplementation(linux, "baremetal", []);
const rtos = base();
rtos.implementations.push({ id: "rtos_c", target_kind: "rtos", language: "c", memory_profile: "NO_HEAP",
  contexts: [{ id: "a", priority: 5, stack_bytes: 4096, affinity: [0], blocking: true }], timers: [], handlers: [] });
out.from_rtos = addImplementation(rtos, "baremetal", []);
const bm = base();
bm.implementations.push({ id: "baremetal_c", target_kind: "baremetal", language: "c", memory_profile: "NO_HEAP",
  contexts: [{ id: "a", priority: 5, stack_bytes: 4096 }], timers: [], handlers: [] });
out.to_linux = addImplementation(bm, "linux", []);
out.small = ["linux", "rtos", "fpga", "baremetal"].map(smallTarget);
console.log(JSON.stringify(out));
"""


def _run(tmp_path: Path) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "bm.mjs"
    script.write_text(SCRIPT)
    proc = subprocess.run([node, "--no-warnings", str(script), MODEL_OPS.as_uri()], capture_output=True, text=True,
                          timeout=60)
    if proc.returncode != 0 and ("ERR_UNKNOWN_FILE_EXTENSION" in proc.stderr or "strip-types" in proc.stderr):
        pytest.skip("this node cannot load TypeScript directly")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_add_baremetal_implementation(tmp_path: Path) -> None:
    out = _run(tmp_path)
    assert out["small"] == [False, True, False, True]
    fresh = out["fresh"]
    assert fresh["id"] == "baremetal_c" and fresh["target_kind"] == "baremetal" and fresh["language"] == "c"
    assert fresh["contexts"] == [{"id": "main", "priority": 5, "stack_bytes": 4096}]
    linux = out["from_linux"]
    assert linux["target_kind"] == "baremetal" and linux["memory_profile"] == "NO_HEAP"
    assert linux["contexts"] == [{"id": "a", "priority": 4, "stack_bytes": 8192}]     # no affinity, no blocking
    rtos = out["from_rtos"]
    assert rtos["contexts"] == [{"id": "a", "priority": 5, "stack_bytes": 4096}]      # same scale, one core
    back = out["to_linux"]
    assert back["target_kind"] == "linux" and back["contexts"][0]["stack_bytes"] == 65536
    assert back["contexts"][0]["priority"] == 50


def test_built_studio_knows_the_baremetal_kind() -> None:
    dist = REPO / "studio" / "dist" / "assets"
    if not (dist / "studio.js").is_file():
        pytest.skip("studio/dist is not built")
    js, css = (dist / "studio.js").read_text(), (dist / "studio.css").read_text()
    assert "Bare metal" in js and "baremetal" in js
    assert ".lane-baremetal" in css and "--baremetal" in css


def test_template_thumbnail_keeps_baremetal_domains(tmp_path: Path) -> None:
    import sys
    if str(REPO / "host") not in sys.path:
        sys.path.insert(0, str(REPO / "host"))
    from wf.service import StudioService
    model = json.loads((REPO / "examples" / "ref_waveform" / "baremetal" / "model.json").read_text())
    (tmp_path / "model.json").write_text(json.dumps(model))
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "bm.json").write_text(json.dumps({"id": "bm", "title": "Bare-metal MAC", "model": model,
                                                    "thumbnail": {"domains": ["linux", "baremetal", "bogus"]}}))
    service = StudioService(tmp_path / "model.json", templates_dir=templates)
    listing = service.templates()
    (entry,) = [t for t in listing["templates"] if t["id"] == "bm"]
    assert entry["thumbnail"]["domains"] == ["linux", "baremetal"]
    assert {d["board"] for d in entry["deployments"]} == {"host_sim_baremetal", "zcu102_baremetal"}
