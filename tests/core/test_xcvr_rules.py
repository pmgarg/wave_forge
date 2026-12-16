"""WINNF-XCVR2: E-XCVR-01 and I-XCVR-01, a transceiver instance checked against the RF front ends of
the board pack (rf_frontends[], WINNF-XCVR). See host/wf/rules_xcvr.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from wf import compiler, rules_xcvr
from wf.agent import checks
from wf.paths import repo_root

EXAMPLE = repo_root() / "examples" / "transceiver_loopback" / "model.json"
REF = repo_root() / "examples" / "ref_waveform" / "model.json"
HOST_SIM = repo_root() / "packs" / "boards" / "host_sim.json"


def _pack(tmp_path: Path, **frontend) -> Path:
    """host_sim with its loopback front end changed (keys set to the given values)."""
    pack = json.loads(HOST_SIM.read_text())
    pack["rf_frontends"][0].update(frontend)
    pack_dir = tmp_path / "packs"
    pack_dir.mkdir(exist_ok=True)
    (pack_dir / "host_sim.json").write_text(json.dumps(pack))
    return pack_dir


def _pack_with(tmp_path: Path, frontends: list[dict] | None) -> Path:
    pack = json.loads(HOST_SIM.read_text())
    if frontends is None:
        del pack["rf_frontends"]
    else:
        pack["rf_frontends"] = frontends
    pack_dir = tmp_path / "packs"
    pack_dir.mkdir(exist_ok=True)
    (pack_dir / "host_sim.json").write_text(json.dumps(pack))
    return pack_dir


def _model(tmp_path: Path, declared: dict | None = None, **overrides) -> Path:
    """The transceiver example with instance property overrides on `xcvr` (readwrite properties)
    and changed declared defaults of the Transceiver component (`declared`, for readonly ones)."""
    model = json.loads(EXAMPLE.read_text())
    xcvr = next(i for i in model["assembly"]["instances"] if i["id"] == "xcvr")
    if overrides:
        xcvr["properties"] = dict(overrides)
    component = next(c for c in model["components"] if c["id"] == "Transceiver")
    for prop in component["properties"]:
        if prop["id"] in (declared or {}):
            prop["default"] = declared[prop["id"]]
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    return path


def _xcvr(diags) -> list:
    return [d for d in diags.items if d.rule_id in ("E-XCVR-01", "I-XCVR-01")]


@pytest.mark.parametrize("deployment", ["host_linux", "host_split"])
def test_the_example_fits_the_host_front_end(deployment: str) -> None:
    """host_linux places the transceiver on apu (the entry's domain); host_split on rpu, where the
    single entry of the pack serves every domain."""
    ir, diags = compiler.compile_file(EXAMPLE, deployment)
    assert ir is not None and _xcvr(diags) == []


def test_two_by_two_fits_the_host_model(tmp_path: Path) -> None:
    ir, diags = compiler.compile_file(_model(tmp_path, tx_channels=2, rx_channels=2), "host_linux")
    assert ir is not None and _xcvr(diags) == []
    props = {p["id"]: p["value"] for p in next(i for i in ir["instances"] if i["id"] == "xcvr")["properties"]}
    assert props["tx_channels"] == 2 and props["rx_channels"] == 2


def test_more_channels_than_the_front_end_is_an_error(tmp_path: Path) -> None:
    packs = _pack(tmp_path, tx_channels=1, rx_channels=2)
    ir, diags = compiler.compile_file(_model(tmp_path, tx_channels=2, rx_channels=2), "host_linux", pack_dirs=[packs])
    hits = _xcvr(diags)
    assert ir is None and [d.rule_id for d in hits] == ["E-XCVR-01"]
    d = hits[0]
    assert d.severity == "error" and "tx_channels 2" in d.message and "'loopback'" in d.message
    assert "host_sim" in d.message and "set tx_channels of instance 'xcvr' to at most 1" in d.hint
    assert d.path == "/deployments/0/placements/0"


@pytest.mark.parametrize("frontend, prop", [
    ({"max_carrier_hz": 3000000000}, "max_carrier_hz 6000000000 Hz, above"),
    ({"min_carrier_hz": 100000000}, "min_carrier_hz 70000000 Hz, below"),
    ({"max_sample_rate_hz": 20000000}, "max_sample_rate_hz 61440000 Hz, above"),
    ({"max_gain_mdb": 60000}, "max_gain_mdb 73000 mdB, above"),
    ({"min_gain_mdb": 1000}, "min_gain_mdb 0 mdB, below"),
])
def test_ranges_outside_the_front_end_are_errors(tmp_path: Path, frontend: dict, prop: str) -> None:
    ir, diags = compiler.compile_file(EXAMPLE, "host_linux", pack_dirs=[_pack(tmp_path, **frontend)])
    hits = _xcvr(diags)
    assert ir is None and len(hits) == 1 and prop in hits[0].message, [d.message for d in hits]
    assert "readonly capability of component 'Transceiver'" in hits[0].hint


def test_narrower_instance_ranges_are_accepted(tmp_path: Path) -> None:
    packs = _pack(tmp_path, max_carrier_hz=3000000000, max_sample_rate_hz=20000000)
    model = _model(tmp_path, {"max_carrier_hz": 2500000000, "max_sample_rate_hz": 10000000})
    ir, diags = compiler.compile_file(model, "host_linux", pack_dirs=[packs])
    assert ir is not None and _xcvr(diags) == []


def test_full_duplex_on_a_half_duplex_front_end(tmp_path: Path) -> None:
    packs = _pack(tmp_path, full_duplex=False)
    ir, diags = compiler.compile_file(EXAMPLE, "host_linux", pack_dirs=[packs])
    hits = _xcvr(diags)
    assert ir is None and len(hits) == 1 and "half duplex" in hits[0].message
    ir, diags = compiler.compile_file(_model(tmp_path, {"full_duplex": False}), "host_linux", pack_dirs=[packs])
    assert ir is not None and _xcvr(diags) == []


def test_several_errors_are_all_reported(tmp_path: Path) -> None:
    packs = _pack(tmp_path, tx_channels=1, max_carrier_hz=3000000000, full_duplex=False)
    _, diags = compiler.compile_file(_model(tmp_path, tx_channels=3), "host_linux", pack_dirs=[packs])
    messages = " | ".join(d.message for d in _xcvr(diags))
    assert len(_xcvr(diags)) == 3
    assert "tx_channels 3" in messages and "max_carrier_hz" in messages and "half duplex" in messages


def test_null_front_end_values_are_not_judged(tmp_path: Path) -> None:
    packs = _pack(tmp_path, tx_channels=None, rx_channels=None, max_carrier_hz=None, min_gain_mdb=None,
                  max_gain_mdb=None, full_duplex=None)
    ir, diags = compiler.compile_file(_model(tmp_path, tx_channels=4), "host_linux", pack_dirs=[packs])
    assert ir is not None and _xcvr(diags) == []


def test_pack_without_front_ends_is_not_judged(tmp_path: Path) -> None:
    ir, diags = compiler.compile_file(_model(tmp_path, tx_channels=4), "host_linux",
                                      pack_dirs=[_pack_with(tmp_path, None)])
    assert ir is not None and _xcvr(diags) == []


def _entry(fe_id: str, domain: str, **values) -> dict:
    entry = json.loads(HOST_SIM.read_text())["rf_frontends"][0]
    entry.update({"id": fe_id, "control_domain": domain, "stream_domain": domain}, **values)
    return entry


def test_the_front_end_on_the_instance_domain_is_used(tmp_path: Path) -> None:
    packs = _pack_with(tmp_path, [_entry("wide", "apu"), _entry("narrow", "rpu", max_carrier_hz=1000000000)])
    ir, diags = compiler.compile_file(EXAMPLE, "host_linux", pack_dirs=[packs])        # xcvr on apu
    assert ir is not None and _xcvr(diags) == []
    ir, diags = compiler.compile_file(EXAMPLE, "host_split", pack_dirs=[packs])        # xcvr on rpu
    hits = _xcvr(diags)
    assert ir is None and len(hits) == 1 and "'narrow'" in hits[0].message


def test_several_front_ends_none_on_the_domain_is_a_note(tmp_path: Path) -> None:
    packs = _pack_with(tmp_path, [_entry("a", "apu", max_carrier_hz=1000000000),
                                  _entry("b", "apu", max_carrier_hz=1000000000)])
    ir, diags = compiler.compile_file(EXAMPLE, "host_split", pack_dirs=[packs])        # xcvr on rpu
    hits = _xcvr(diags)
    assert ir is not None and [d.rule_id for d in hits] == ["I-XCVR-01"] and hits[0].severity == "info"
    assert "'a', 'b'" in hits[0].message


def test_other_components_are_not_transceivers(tmp_path: Path) -> None:
    packs = _pack(tmp_path, tx_channels=0, rx_channels=0, max_carrier_hz=1)
    ir, diags = compiler.compile_file(REF, "host_linux", pack_dirs=[packs])
    assert ir is not None and _xcvr(diags) == []
    assert not rules_xcvr.is_transceiver({"kind": "application", "properties": [{"id": "tx_channels"},
                                                                                {"id": "rx_channels"}]})
    assert not rules_xcvr.is_transceiver({"kind": "device", "properties": [{"id": "tx_channels"}]})


def test_frontend_choice() -> None:
    a, b = {"id": "a", "control_domain": "apu"}, {"id": "b", "stream_domain": "pl"}
    assert rules_xcvr.frontend_for({"rf_frontends": [a, b]}, "pl") == (b, False)
    assert rules_xcvr.frontend_for({"rf_frontends": [a]}, "rpu") == (a, False)
    assert rules_xcvr.frontend_for({"rf_frontends": [a, b]}, "rpu") == (None, True)
    assert rules_xcvr.frontend_for({}, "apu") == (None, False)


def test_rules_have_an_explanation() -> None:
    for rule_id in ("E-XCVR-01", "I-XCVR-01"):
        row = checks.explain_rule(rule_id)
        assert row is not None and row["rationale"] and row["fix"], rule_id
