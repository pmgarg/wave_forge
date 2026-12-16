"""Helpers shared by the agent-layer tests (kept out of conftest so they can be imported by name)."""
from __future__ import annotations

import copy
import json

from wf.paths import repo_root

REF = repo_root() / "examples" / "ref_waveform" / "model.json"


def dep_of(model: dict, dep_id: str) -> dict:
    return next(d for d in model["deployments"] if d["id"] == dep_id)


def impl_of(model: dict, comp_id: str, impl_id: str) -> dict:
    comp = next(c for c in model["components"] if c["id"] == comp_id)
    return next(i for i in comp["implementations"] if i["id"] == impl_id)


def conn_of(model: dict, conn_id: str) -> dict:
    return next(c for c in model["assembly"]["connections"] if c["id"] == conn_id)


def binding_of(model: dict, dep_id: str, conn_id: str) -> dict:
    return next(b for b in dep_of(model, dep_id)["bindings"] if b["connection"] == conn_id)


def clone(model: dict) -> dict:
    return copy.deepcopy(model)


def load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rule_ids(findings) -> list[str]:
    return [f.rule_id if hasattr(f, "rule_id") else f["rule_id"] for f in findings]


def by_rule(findings, rule_id: str) -> list:
    return [f for f in findings if (f.rule_id if hasattr(f, "rule_id") else f["rule_id"]) == rule_id]
