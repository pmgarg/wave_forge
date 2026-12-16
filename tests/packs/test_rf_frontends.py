"""WINNF-XCVR: the optional `rf_frontends` section of board packs (docs/review/07, section 4.2).

Negative cases of P-042/P-043 live in the rule table of test_validate.py."""
from __future__ import annotations

import json
from pathlib import Path

from wf import packsdk

BOARDS = Path(__file__).resolve().parents[2] / "packs" / "boards"


def _fe(**extra):
    return {"id": "fe0", "chip": "AD9361", "qualification": "illustrative", "values": "nominal",
            "control_path": "linux_iio", "control_domain": "apu", "stream_domain": "pl", **extra}


def test_valid_rf_frontends_raise_no_rule(zynq_pack, host_pack):
    zynq_pack["rf_frontends"] = [_fe(tx_channels=2, rx_channels=2, full_duplex=True, min_carrier_hz=70000000,
                                     max_carrier_hz=6000000000, max_sample_rate_hz=61440000, min_gain_mdb=None,
                                     max_gain_mdb=None, tuning_duration_ns=None, stream_bits=64),
                                 _fe(id="fe1", chip="RFDC", control_path="rfdc_driver", values="imported")]
    host_pack["rf_frontends"] = [_fe(values="host_model", control_path="host_loopback_model", qualification="experimental",
                                     stream_domain="apu")]
    for pack in (zynq_pack, host_pack):
        diags = packsdk.validate_pack(pack, file_stem=pack["id"])
        assert diags.items == [], [d.format() for d in diags.items]


def test_measured_values_need_a_qualified_pack(zynq_pack):
    zynq_pack["qualification"] = "qualified"
    zynq_pack["rf_frontends"] = [_fe(values="measured", qualification="qualified")]
    diags = packsdk.validate_pack(zynq_pack, file_stem=zynq_pack["id"])
    assert "P-043" not in {d.rule_id for d in diags.items}


def test_repository_packs_claim_no_measured_rf_values():
    seen = {}
    for path in sorted(BOARDS.glob("*.json")):
        pack = json.loads(path.read_text(encoding="utf-8"))
        for fe in pack.get("rf_frontends", []):
            assert fe["values"] != "measured", (path.name, fe["id"])
            if pack["qualification"] == "illustrative":
                assert fe["qualification"] == "illustrative" and "Illustrative" in fe.get("description", "")
            seen[(pack["id"], fe["id"])] = fe
    assert seen[("zcu102", "fmc_ad9361")]["chip"] == "AD9361"
    assert seen[("zcu111", "rfdc")]["control_path"] == "rfdc_driver"
    host = seen[("host_sim", "loopback")]
    assert host["values"] == "host_model" and host["control_path"] == "host_loopback_model"


def test_host_frontend_matches_the_library_transceiver_defaults():
    """The host pack describes the library model: the same capability values as its defaults."""
    fragment = json.loads((BOARDS.parents[1] / "library" / "components" / "transceiver.json").read_text(encoding="utf-8"))
    defaults = {p["id"]: p.get("default") for p in fragment["component"]["properties"]}
    host = json.loads((BOARDS / "host_sim.json").read_text(encoding="utf-8"))["rf_frontends"][0]
    for key in ("full_duplex", "min_carrier_hz", "max_carrier_hz", "max_sample_rate_hz",
                "min_gain_mdb", "max_gain_mdb", "tuning_duration_ns"):
        assert host[key] == defaults[key], key
    # channel counts are configure properties (WINNF-XCVR2): the pack gives the most the model takes
    ranges = {p["id"]: p.get("range") for p in fragment["component"]["properties"]}
    for key in ("tx_channels", "rx_channels"):
        assert host[key] == ranges[key]["max"], key
