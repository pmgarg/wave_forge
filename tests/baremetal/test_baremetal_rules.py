"""Bare-metal target kind (review finding M6, plan item REQ-02): schema, packs and compiler rules.

E-BM-01 several contexts that need blocking, E-BM-02 an affinity across cores, E-BM-03 a
transport the bare-metal runtime does not have (host/wf/rules_baremetal.py).
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "host") not in sys.path:
    sys.path.insert(0, str(REPO / "host"))

from wf import compiler, packsdk  # noqa: E402
from wf.model import load_json  # noqa: E402

BM_MODEL = REPO / "examples" / "ref_waveform" / "baremetal" / "model.json"
BOARDS = REPO / "packs" / "boards"


def model() -> dict:
    return copy.deepcopy(load_json(BM_MODEL))


def mac_impl(m: dict) -> dict:
    comp = next(c for c in m["components"] if c["id"] == "MacScheduler")
    return next(i for i in comp["implementations"] if i["id"] == "baremetal_c")


def check(tmp_path: Path, m: dict, deployment: str = "host_baremetal", packs: list[Path] | None = None):
    path = tmp_path / "model.json"
    path.write_text(json.dumps(m))
    _, diags = compiler.validate_model_file(path, deployment, packs)
    return diags.items


def errors(items, rule: str | None = None):
    return [d for d in items if d.severity == "error" and (rule is None or d.rule_id == rule)]


@pytest.mark.parametrize("deployment", ["host_baremetal", "host_baremetal_full", "zcu102_baremetal"])
def test_example_deployments_are_clean(tmp_path, deployment):
    items = check(tmp_path, model(), deployment)
    assert not errors(items), [d.format() for d in items]
    assert not [d for d in items if d.severity == "warning"], [d.format() for d in items]


def test_ir_has_a_baremetal_process(tmp_path):
    ir, diags = compiler.compile_file(BM_MODEL, "host_baremetal")
    assert ir is not None, [d.format() for d in diags.items]
    procs = {p["id"]: p for p in ir["processes"]}
    assert procs["rpu_bm_main"]["kind"] == "baremetal"
    assert procs["rpu_bm_main"]["execution"] == "baremetal_host_sim"
    assert procs["rpu_bm_main"]["os"] == "none"
    from wf.generators.native import view
    m = view.build(ir)
    bm = next(p for p in m["processes"] if p["id"] == "rpu_bm_main")
    assert bm["platform"] == "wf_platform_baremetal_sim"
    assert not any(c["static_stack"] for c in bm["contexts"])     # one stack: no per-context stacks


@pytest.mark.parametrize("name", ["host_sim_baremetal", "zcu102_baremetal"])
def test_packs_validate_without_findings(name):
    pack, diags = packsdk.validate_pack_file(BOARDS / f"{name}.json")
    assert pack is not None and not diags.items, [d.format() for d in diags.items]
    assert any(d["kind"] == "baremetal" and d["os"] == "none" for d in pack["domains"])


def test_pack_os_must_be_none_for_baremetal(tmp_path):
    pack = load_json(BOARDS / "host_sim_baremetal.json")
    pack["domains"][1]["os"] = "freertos"
    path = tmp_path / "host_sim_baremetal.json"
    path.write_text(json.dumps(pack))
    _, diags = packsdk.validate_pack_file(path)
    assert "P-027" in {d.rule_id for d in diags.items if d.severity == "error"}


def test_schema_refuses_unknown_kind(tmp_path):
    m = model()
    mac_impl(m)["target_kind"] = "bare_metal"
    items = check(tmp_path, m)
    assert errors(items), "an unknown target kind must be refused by the schema"


# --------------------------------------------------------------------------- E-BM-01

def test_one_blocking_context_is_allowed(tmp_path):
    m = model()
    mac_impl(m)["contexts"][0]["blocking"] = True
    assert not errors(check(tmp_path, m))


def test_several_blocking_contexts_are_refused(tmp_path):
    m = model()
    impl = mac_impl(m)
    impl["contexts"][0]["blocking"] = True
    impl["contexts"].append({"id": "aux", "priority": 3, "stack_bytes": 4096, "blocking": True})
    found = errors(check(tmp_path, m), "E-BM-01")
    assert len(found) == 1
    d = found[0]
    assert d.path == "/deployments/0/placements/1"
    assert "2 contexts that need blocking" in d.message and "'mac.sched'" in d.message and "'mac.aux'" in d.message
    assert "one stack" in d.message and "rtos or linux domain" in d.hint


def test_blocking_is_informational_on_linux(tmp_path):
    m = model()
    comp = next(c for c in m["components"] if c["id"] == "AppSource")
    for ctx in comp["implementations"][0]["contexts"]:
        ctx["blocking"] = True                     # two blocking contexts on the Linux domain
    assert not errors(check(tmp_path, m))


# --------------------------------------------------------------------------- E-BM-02

def test_affinity_to_one_core_is_allowed(tmp_path):
    m = model()
    mac_impl(m)["contexts"][0]["affinity"] = [0]
    assert not errors(check(tmp_path, m))


def test_affinity_across_cores_in_one_context(tmp_path):
    m = model()
    mac_impl(m)["contexts"][0]["affinity"] = [0, 1]
    found = errors(check(tmp_path, m, "zcu102_baremetal"), "E-BM-02")
    assert len(found) == 1
    assert "affinity across cores" in found[0].message and "CPU 0" in found[0].message and "CPU 1" in found[0].message


def test_affinity_across_cores_in_two_contexts(tmp_path):
    m = model()
    impl = mac_impl(m)
    impl["contexts"][0]["affinity"] = [0]
    impl["contexts"].append({"id": "aux", "priority": 3, "stack_bytes": 4096, "affinity": [1]})
    found = errors(check(tmp_path, m), "E-BM-02")
    assert len(found) == 1 and "'mac.aux'" in found[0].message and "'mac.sched'" in found[0].message


# --------------------------------------------------------------------------- E-BM-03

def test_unsupported_transport_is_refused(tmp_path):
    pack = load_json(BOARDS / "host_sim_baremetal.json")
    link = next(lk for lk in pack["links"] if {lk["a"], lk["b"]} == {"apu", "rpu_bm"})
    link["transports"].append({"id": "unix_socket", "classes": ["control", "data", "event"],
                               "qualification": "experimental", "max_payload_bytes": 65536, "scope": "any"})
    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / "host_sim_baremetal.json").write_text(json.dumps(pack))
    m = model()
    dep = next(d for d in m["deployments"] if d["id"] == "host_baremetal")
    dep["bindings"][1]["transport"] = "unix_socket"           # c_mac_phy
    items = check(tmp_path, m, "host_baremetal", [packs])
    found = errors(items, "E-BM-03")
    assert len(found) == 1, [d.format() for d in items]
    d = found[0]
    assert d.path == "/deployments/0/bindings/1"
    assert "'c_mac_phy' is bound to 'unix_socket'" in d.message and "bare-metal domain 'rpu_bm'" in d.message
    assert "socket layer of an operating system" in d.message
    assert "shm_ring" in d.hint


def test_rpmsg_is_refused_on_a_baremetal_domain(tmp_path):
    pack = load_json(BOARDS / "zcu102_baremetal.json")
    link = next(lk for lk in pack["links"] if {lk["a"], lk["b"]} == {"apu", "rpu_bm"})
    link["transports"].append({"id": "rpmsg", "classes": ["control", "data", "event"], "qualification": "illustrative",
                               "max_payload_bytes": 496, "implementation": "openamp", "scope": "any"})
    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / "zcu102_baremetal.json").write_text(json.dumps(pack))
    m = model()
    dep = next(d for d in m["deployments"] if d["id"] == "zcu102_baremetal")
    dep["bindings"][0]["transport"] = "rpmsg"           # c_app_mac, Linux to the bare-metal R5
    found = errors(check(tmp_path, m, "zcu102_baremetal", [packs]), "E-BM-03")
    assert len(found) == 1 and "OpenAMP with libmetal" in found[0].message


def test_axi_links_to_the_fpga_are_allowed(tmp_path):
    for dep in ("host_baremetal_full", "zcu102_baremetal"):
        items = check(tmp_path, model(), dep)
        assert not errors(items), [d.format() for d in items]
    ir, diags = compiler.compile_file(BM_MODEL, "host_baremetal_full")
    assert ir is not None, [d.format() for d in diags.items]
    kinds = {p["id"]: (p["kind"], p["execution"]) for p in ir["processes"]}
    assert kinds["rpu_bm_main"] == ("baremetal", "baremetal_host_sim") and kinds["pl_sim"][0] == "fpga"


def test_rules_do_not_touch_other_kinds(tmp_path):
    """The reference model's deployments (Linux, RTOS, FPGA) get no E-BM finding."""
    ref = REPO / "examples" / "ref_waveform" / "model.json"
    for dep in ("host_linux", "host_split", "host_full", "zcu102"):
        _, diags = compiler.validate_model_file(ref, dep)
        assert not [d for d in diags.items if d.rule_id.startswith("E-BM-")]


# --------------------------------------------------------------------------- E-BM-04 / I-BM-01

def _with_contexts(total: int) -> dict:
    m = model()
    impl = mac_impl(m)
    impl["contexts"] += [{"id": f"aux{i}", "priority": 3, "stack_bytes": 4096} for i in range(total - 1)]
    return m


def test_task_table_limit_counts_the_io_poller(tmp_path):
    # 64 contexts plus the wf_io poller of the shm_ring links into the MAC: 65 tasks.
    found = errors(check(tmp_path, _with_contexts(64)), "E-BM-04")
    assert len(found) == 1 and "65 tasks (64 contexts and the wf_io poller" in found[0].message
    assert not errors(check(tmp_path, _with_contexts(63)), "E-BM-04")


def test_one_stack_note(tmp_path):
    notes = [d for d in check(tmp_path, model()) if d.rule_id == "I-BM-01"]
    assert len(notes) == 1 and notes[0].severity == "info"
    assert "one stack" in notes[0].message and "8192 bytes" in notes[0].message
