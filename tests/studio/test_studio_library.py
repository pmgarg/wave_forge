"""The starter component library: every fragment must be usable in the reference model."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wf import compiler

from studio_support import REFERENCE_MODEL, REPO, rule_ids

LIBRARY = sorted((REPO / "library" / "components").glob("*.json"))


def merge_fragment(model: dict, fragment: dict) -> dict:
    """What the palette does on insert: add messages, interfaces and the component when absent."""
    merged = copy.deepcopy(model)
    for key in ("messages", "interfaces"):
        known = {item["id"] for item in merged[key]}
        merged[key] += [copy.deepcopy(item) for item in fragment.get(key, []) if item["id"] not in known]
    if fragment["component"]["id"] not in {c["id"] for c in merged["components"]}:
        merged["components"].append(copy.deepcopy(fragment["component"]))
    return merged


def validate(model: dict, tmp_path: Path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(model), encoding="utf-8")
    checked, diags = compiler.validate_model_file(path)
    return checked, diags.to_list()


def test_the_library_is_not_empty():
    names = {path.stem for path in LIBRARY}
    assert {"traffic_generator", "pdu_router", "tdma_mac", "loopback_phy", "stats_sink"} <= names


@pytest.mark.parametrize("path", LIBRARY, ids=lambda p: p.stem)
def test_fragment_validates_when_inserted_into_the_reference_model(path: Path, tmp_path: Path):
    fragment = json.loads(path.read_text(encoding="utf-8"))
    assert set(fragment) >= {"title", "summary", "messages", "interfaces", "component"}
    reference = json.loads(REFERENCE_MODEL.read_text(encoding="utf-8"))
    assert fragment["component"]["id"] not in {c["id"] for c in reference["components"]}, "library ids must not shadow the reference"

    # 1. The definition alone: the model still resolves for every deployment.
    merged = merge_fragment(reference, fragment)
    checked, diagnostics = validate(merged, tmp_path)
    assert checked is not None
    assert rule_ids(diagnostics, "error") == set() and rule_ids(diagnostics, "warning") == set(), diagnostics

    # 2. Messages and interfaces shared with the reference are identical, so wiring to it works.
    for key in ("messages", "interfaces"):
        existing = {item["id"]: item for item in reference[key]}
        for item in fragment[key]:
            if item["id"] in existing:
                assert item == existing[item["id"]], f"{key[:-1]} {item['id']} differs from the reference definition"

    # 3. An instance placed on the host board: the only complaints are about ports nobody wired yet.
    component = fragment["component"]
    merged["assembly"]["instances"].append({"id": "lib_instance", "component": component["id"]})
    linux = next(impl for impl in component["implementations"] if impl["target_kind"] == "linux")
    for deployment in merged["deployments"]:
        deployment["placements"].append({"instance": "lib_instance", "domain": "apu", "implementation": linux["id"]})
    checked, diagnostics = validate(merged, tmp_path)
    assert checked is not None
    assert rule_ids(diagnostics, "error") <= {"E-PORT-04"}, diagnostics
    assert rule_ids(diagnostics, "warning") <= {"W-PORT-01"}, diagnostics
    required_uses = [p for p in component["ports"] if p["direction"] == "uses" and not p.get("optional")]
    assert ("E-PORT-04" in rule_ids(diagnostics)) == bool(required_uses)


def test_library_components_wire_into_a_working_chain(tmp_path: Path):
    """TrafficGenerator -> PduRouter -> (StatsSink, TdmaMac <-> LoopbackPhy -> StatsSink) resolves on host_sim."""
    fragments = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in LIBRARY}
    model = json.loads(REFERENCE_MODEL.read_text(encoding="utf-8"))
    for fragment in fragments.values():
        model = merge_fragment(model, fragment)
    model["assembly"]["instances"] += [
        {"id": "gen", "component": "TrafficGenerator"}, {"id": "router", "component": "PduRouter"},
        {"id": "sink_a", "component": "StatsSink"}, {"id": "lmac", "component": "TdmaMac"},
        {"id": "lphy", "component": "LoopbackPhy"}, {"id": "sink_b", "component": "StatsSink"}]
    links = [("gen.out", "router.input"), ("router.out_a", "sink_a.input"), ("router.out_b", "lmac.from_app"),
             ("lmac.to_phy", "lphy.tx"), ("lphy.rx", "lmac.from_phy"), ("lmac.to_app", "sink_b.input")]
    for index, (source, target) in enumerate(links):
        model["assembly"]["connections"].append({"id": f"l{index}", "from": source, "to": target, "class": "data",
                                                 "queue_depth": 16, "overflow": "drop_new"})
    host_full = next(d for d in model["deployments"] if d["id"] == "host_full")
    model["deployments"] = [host_full]
    placement = {"gen": ("apu", "linux_c"), "router": ("apu", "linux_c"), "sink_a": ("apu", "linux_c"),
                 "lmac": ("rpu", "rtos_c"), "lphy": ("pl", "fpga_sv"), "sink_b": ("rpu", "rtos_c")}
    for instance, (domain, implementation) in placement.items():
        host_full["placements"].append({"instance": instance, "domain": domain, "implementation": implementation})
    transports = ["local_queue", "local_queue", "shm_ring", "axi_stream", "axi_stream", "local_queue"]
    for index, transport in enumerate(transports):
        host_full["bindings"].append({"connection": f"l{index}", "transport": transport})
    checked, diagnostics = validate(model, tmp_path)
    assert checked is not None and rule_ids(diagnostics, "error") == set(), diagnostics
