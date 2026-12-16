"""Generator backends.

A backend is a module `wf.generators.<name>` exposing

    def plan(ir: dict) -> list[wf.artifacts.Artifact]

It must be a pure function of the IR: same IR, same artifacts, byte for byte. It never
writes files itself; `wf.artifacts.write_artifacts` does that and enforces ownership.
"""
from __future__ import annotations

import importlib

from wf.artifacts import Artifact

KNOWN_BACKENDS = ("native", "sca", "fpga", "docs", "sca_corba")


def available_backends() -> list[str]:
    found = []
    for name in KNOWN_BACKENDS:
        try:
            mod = importlib.import_module(f"wf.generators.{name}")
        except ImportError:
            continue
        if callable(getattr(mod, "plan", None)):
            found.append(name)
    return found


def plan(ir: dict, backends: list[str]) -> list[Artifact]:
    artifacts: list[Artifact] = []
    for name in backends:
        mod = importlib.import_module(f"wf.generators.{name}")
        for art in mod.plan(ir):
            artifacts.append(art if art.backend else Artifact(**{**art.__dict__, "backend": name}))
    return artifacts
