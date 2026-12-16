"""Fixtures for the pack SDK tests.

The tests never write into packs/boards or examples/: packs are scaffolded or copied into
pytest's temporary directory and found through the --packs mechanism.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import pytest

from wf import packsdk
from wf.commands import pack as pack_cmd

from packsupport import FROZEN, REPO, digest


@pytest.fixture(scope="session", autouse=True)
def frozen_inputs_untouched():
    """The frozen packs and the reference model must be byte-identical after the tests."""
    before = {p: digest(p) for p in FROZEN}
    yield
    assert {p: digest(p) for p in FROZEN} == before, "a test modified a frozen input"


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
