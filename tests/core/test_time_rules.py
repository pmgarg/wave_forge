"""WINNF-TIME: W-TIME-01, a deadline across domains that share no timebase in the board pack."""
from __future__ import annotations

import json
from pathlib import Path

from wf import compiler
from wf.agent import checks
from wf.paths import repo_root

REF = repo_root() / "examples" / "ref_waveform" / "model.json"
HOST_SIM = repo_root() / "packs" / "boards" / "host_sim.json"


def _ids(diags) -> list[str]:
    return [d.rule_id for d in diags.items]


def test_shared_timebase_raises_nothing() -> None:
    """host_sim declares one terminal timebase readable from apu, rpu and pl."""
    _, diags = compiler.compile_file(REF, "host_split")
    assert "W-TIME-01" not in _ids(diags)


def test_deadline_without_a_shared_timebase_is_warned(tmp_path: Path) -> None:
    pack = json.loads(HOST_SIM.read_text())
    pack["timebases"][0]["readable_from"] = ["apu"]          # the RTOS domain cannot read it
    (tmp_path / "host_sim.json").write_text(json.dumps(pack))
    ir, diags = compiler.compile_file(REF, "host_split", pack_dirs=[tmp_path])
    assert ir is not None and not diags.has_errors
    hits = [d for d in diags.items if d.rule_id == "W-TIME-01"]
    # c_mac_phy (rpu -> apu) is the only connection of host_split with a deadline
    assert len(hits) == 1 and hits[0].severity == "warning" and "c_mac_phy" in hits[0].message
    assert ir["board"]["timebases"][0]["readable_from"] == ["apu"]


def test_pack_without_timebases_is_not_judged(tmp_path: Path) -> None:
    pack = json.loads(HOST_SIM.read_text())
    del pack["timebases"]
    (tmp_path / "host_sim.json").write_text(json.dumps(pack))
    ir, diags = compiler.compile_file(REF, "host_split", pack_dirs=[tmp_path])
    assert ir is not None and "W-TIME-01" not in _ids(diags)
    assert "timebases" not in ir["board"]


def test_rule_has_an_explanation() -> None:
    row = checks.explain_rule("W-TIME-01")
    assert row is not None and row["rationale"] and row["fix"]
