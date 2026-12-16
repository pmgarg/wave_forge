"""WINNF-TIME2: one time table for the processes of a deployment (`"time": {"shared": true}`).

A reference provided by TimeSource in the Linux process is read by TimeReader in the
FreeRTOS-simulator process within the uncertainty it is read with; without the option each
process keeps its own table and the reader sees TAI as unknown."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from native_support import generate, need_freertos, plan_ir, tree_digest, wf

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "time_shared"
MODEL = FIXTURE / "model.json"
USER = FIXTURE / "user"


def _model() -> dict:
    return json.loads(MODEL.read_text())


def _write(tmp: Path, model: dict) -> Path:
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    return path


def _gen(tmp: Path, model: Path, deployment: str) -> tuple[Path, Path]:
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(USER, user)
    generate(model, deployment, out, user)
    return out, user


def _main_sources(out: Path) -> dict[str, str]:
    return {p.parent.name: p.read_text() for p in sorted((out / "gen" / "processes").glob("*/wf_main.c"))}


def _diag_ids(proc) -> str:
    return proc.stdout + proc.stderr


def test_ir_names_one_owner_and_only_when_asked():
    ir = plan_ir(MODEL, "split")
    assert ir["time"] == {"shared": True, "owner_process": "apu_main"}   # the Linux process owns it
    assert "time" not in plan_ir(MODEL, "one")


def test_generated_main_opens_and_closes_the_table(tmp_path):
    out, _ = _gen(tmp_path, MODEL, "split")
    mains = _main_sources(out)
    assert set(mains) == {"apu_main", "rpu_main"}
    assert 'step("time_shared", wf_time_shared_open(WF_MODEL_DEPLOYMENT, true, WF_PEER_WAIT_MS))' in mains["apu_main"]
    assert 'step("time_shared", wf_time_shared_open(WF_MODEL_DEPLOYMENT, false, WF_PEER_WAIT_MS))' in mains["rpu_main"]
    for text in mains.values():
        assert text.count("wf_time_shared_close()") == 1
        assert '#include "wf/wf_time_ext.h"' in text
        # opened before the links come up, closed after they are gone
        assert text.index("wf_time_shared_open(") < text.index('step("link_up"')
        assert text.index("wf_assembly_unlink();") < text.index("wf_time_shared_close()")


def test_without_the_option_nothing_is_generated(tmp_path):
    model = _model()
    del model["deployments"][0]["time"]
    out, _ = _gen(tmp_path, _write(tmp_path, model), "split")
    for text in _main_sources(out).values():
        for marker in ("wf_time_shared", "wf_time_ext.h", "WINNF-TIME2"):
            assert marker not in text, marker


def test_shared_false_is_the_same_as_absent(tmp_path):
    model = _model()
    model["deployments"][0]["time"] = {"shared": False}
    assert "time" not in plan_ir(_write(tmp_path, model), "split")
    model["deployments"][0]["time"] = {}
    assert "time" not in plan_ir(_write(tmp_path, model), "split")


def test_schema_refuses_bad_values(tmp_path):
    for bad in ({"shared": "yes"}, {"shared": True, "owner": "apu_main"}, []):
        model = _model()
        model["deployments"][0]["time"] = bad
        proc = wf("plan", _write(tmp_path, model), "--deployment", "split")
        assert proc.returncode != 0 and "E-SCHEMA-01" in _diag_ids(proc), bad


def test_a_target_deployment_is_refused(tmp_path):
    model = _model()
    model["deployments"][0]["board"] = "zcu102"
    proc = wf("plan", _write(tmp_path, model), "--deployment", "split")
    assert proc.returncode != 0
    assert "E-TIME-02" in _diag_ids(proc)
    assert "apu_main" in _diag_ids(proc) and "rpu_main" in _diag_ids(proc)


def test_rule_is_explained():
    from wf.agent import checks
    row = checks.explain_rule("E-TIME-02")
    assert row is not None and row["source"] == "compiler" and "host" in row["rationale"]


def _run(tmp: Path, model: Path, deployment: str) -> dict:
    need_freertos()
    out, user = _gen(tmp, model, deployment)
    before = tree_digest(user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0
    assert tree_digest(user) == before
    run = report["system"]["run"]
    assert run["ok"] and run["acceptance"]["no_heap_violations"]
    for proc_report in run["processes"].values():
        assert proc_report["result"]["heap_violations"] == 0
    return run


def test_linux_reference_is_read_in_the_rtos_process(tmp_path):
    run = _run(tmp_path, MODEL, "split")
    rd = run["summary"]["instances"]["rd"]
    assert rd["process"] == "rpu_main"
    props = rd["properties"]
    assert props["checked"] == props["rounds"] == 20 and props["bad"] == 0, props
    assert 2000 <= props["uncertainty_ns"] < 100000, props   # the source's 2 us plus the stamping
    assert run["processes"]["rpu_main"]["result"]["result_reason"] == "TAI and UTC read within their uncertainty"
    assert run["summary"]["instances"]["src"]["properties"]["provided"] == 1
    assert run["shm_leaked"] == []


def test_without_the_option_each_process_has_its_own_table(tmp_path):
    model = copy.deepcopy(_model())
    del model["deployments"][0]["time"]
    inst = next(i for i in model["assembly"]["instances"] if i["id"] == "rd")
    inst["properties"] = {"expect_shared": False}
    run = _run(tmp_path, _write(tmp_path, model), "split")
    props = run["summary"]["instances"]["rd"]["properties"]
    assert props["checked"] == 20 and props["bad"] == 0, props
    assert run["processes"]["rpu_main"]["result"]["result_reason"] == "TAI stays unknown without a shared table"
