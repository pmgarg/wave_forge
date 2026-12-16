"""Shared helpers for the SCA backend tests.

Everything is planned in memory with `wf.generators.sca.plan`; tests that need files write
them under pytest's tmp_path. Nothing is written into the examples directory.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import sca
from wf.paths import repo_root

REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
NATIVE_MODEL = Path(__file__).parent / "fixtures" / "native_model.json"
DEPLOYMENTS = ("host_linux", "host_split", "host_full", "zcu102")

_IR_CACHE: dict[tuple[str, str], dict] = {}


def load_ir(deployment: str, model: Path = REF_MODEL) -> dict:
    key = (str(model), deployment)
    if key not in _IR_CACHE:
        ir, diags = compiler.compile_file(model, deployment)
        assert ir is not None, [d.format() for d in diags.items]
        _IR_CACHE[key] = ir
    return copy.deepcopy(_IR_CACHE[key])


def plan_files(ir: dict) -> dict[str, str]:
    files = {}
    for art in sca.plan(ir):
        assert art.path.startswith("gen/sca/"), art.path
        assert art.ownership == "generated"
        assert art.path not in files, f"duplicate artifact {art.path}"
        files[art.path[len("gen/sca/"):]] = art.content
    return files


def write_tree(files: dict[str, str], root: Path) -> Path:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


@pytest.fixture(params=DEPLOYMENTS)
def deployment(request) -> str:
    return request.param


@pytest.fixture()
def ir(deployment) -> dict:
    return load_ir(deployment)


@pytest.fixture()
def files(ir) -> dict[str, str]:
    return plan_files(ir)


@pytest.fixture()
def helpers():
    """Access to the module-level helpers from test modules (conftest is not importable by name)."""
    class Helpers:
        pass
    h = Helpers()
    h.load_ir = load_ir
    h.plan_files = plan_files
    h.write_tree = write_tree
    h.REF_MODEL = REF_MODEL
    h.NATIVE_MODEL = NATIVE_MODEL
    h.DEPLOYMENTS = DEPLOYMENTS
    return h
