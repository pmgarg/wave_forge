"""Shared helpers for the pack SDK tests.

The tests never write into packs/boards or examples/: packs are scaffolded or copied into
pytest's temporary directory and found through the --packs mechanism.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from wf import packsdk
from wf.commands import pack as pack_cmd

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
FROZEN = [REPO / "packs" / "boards" / "host_sim.json", REPO / "packs" / "boards" / "zcu102.json", REF_MODEL]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="session", autouse=True)
def frozen_inputs_untouched():
    """The frozen packs and the reference model must be byte-identical after the tests."""
    before = {p: _digest(p) for p in FROZEN}
    yield
    assert {p: _digest(p) for p in FROZEN} == before, "a test modified a frozen input"


@pytest.fixture
def cli(capsys):
    """Run `wf [--packs DIR] pack ...` through this package's own argparse registration.

    Only the pack command is registered, so a half-written command of another package
    cannot break these tests.
    """
    def run(*argv: str, packs: Path | None = None) -> tuple[int, str, str]:
        parser = argparse.ArgumentParser(prog="wf")
        parser.add_argument("--packs", action="append")
        sub = parser.add_subparsers(dest="command", required=True)
        pack_cmd.register(sub)
        full = (["--packs", str(packs)] if packs else []) + ["pack", *argv]
        capsys.readouterr()
        try:
            args = parser.parse_args(full)
            code = int(args.func(args) or 0)
        except SystemExit as exc:   # argparse usage errors
            code = int(exc.code or 0)
        captured = capsys.readouterr()
        return code, captured.out, captured.err
    return run


@pytest.fixture
def zynq_pack() -> dict:
    """A valid illustrative Zynq UltraScale+ pack, scaffolded from the family template."""
    return packsdk.scaffold_pack("tboard", "zynqmp", "Test board", part="xczu9eg-ffvb1156-2-e")


@pytest.fixture
def host_pack() -> dict:
    return packsdk.scaffold_pack("thost", "host", "Test host board")


@pytest.fixture
def packs_tmp(tmp_path) -> Path:
    """A private pack directory holding copies of the four repository packs."""
    target = tmp_path / "packs"
    target.mkdir()
    for path in (REPO / "packs" / "boards").glob("*.json"):
        shutil.copy(path, target / path.name)
    return target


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
