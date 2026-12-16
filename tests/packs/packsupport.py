"""Helpers shared by the pack SDK tests (kept out of conftest.py so the module name is unique)."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from wf import packsdk

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
FROZEN = [REPO / "packs" / "boards" / "host_sim.json", REPO / "packs" / "boards" / "zcu102.json", REF_MODEL]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_pack(directory: Path, pack: dict, name: str | None = None) -> Path:
    path = Path(directory) / f"{name or pack['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(packsdk.format_pack(pack), encoding="utf-8")
    return path


def rule_ids(diags, severity: str | None = None) -> set[str]:
    return {d.rule_id for d in diags.items if severity is None or d.severity == severity}


def link_of(pack: dict, a: str, b: str) -> dict:
    return next(link for link in pack["links"] if {link["a"], link["b"]} == {a, b})


def transport_of(pack: dict, a: str, b: str, tid: str) -> dict:
    return next(t for t in link_of(pack, a, b)["transports"] if t["id"] == tid)


def retargeted_model(tmp_path: Path, deployment: str, board: str) -> Path:
    """A temporary copy of the reference model in which one deployment targets another board."""
    model = json.loads(REF_MODEL.read_text())
    changed = copy.deepcopy(model)
    next(d for d in changed["deployments"] if d["id"] == deployment)["board"] = board
    # Only the board id differs from the reference model.
    assert sum(1 for a, b in zip(model["deployments"], changed["deployments"]) if a != b) == 1
    path = tmp_path / "model.json"
    path.write_text(json.dumps(changed, indent=2))
    return path
