"""Locations of repository resources (schemas, packs, runtime)."""
from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """Root of the WaveForge checkout (overridable with WF_HOME)."""
    env = os.environ.get("WF_HOME")
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


def schemas_dir() -> Path:
    return repo_root() / "schemas"


def packs_dir() -> Path:
    return repo_root() / "packs"


def runtime_dir() -> Path:
    return repo_root() / "runtime"
