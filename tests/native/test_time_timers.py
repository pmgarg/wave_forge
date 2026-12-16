"""WINNF-TIME: timer `mode` (periodic / oneshot) and `timebase` carried from the model to generated C."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from native_support import generate, need_runtime, tree_digest, wf

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "time_alarm"
MODEL = FIXTURE / "model.json"
USER = FIXTURE / "user"


def _gen(tmp: Path, model: Path) -> tuple[Path, Path]:
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(USER, user)
    generate(model, "one", out, user)
    return out, user


def _text(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*")) if p.is_file()
            and p.suffix in (".c", ".h")}


def test_oneshot_and_timebase_reach_the_generated_code(tmp_path):
    out, _ = _gen(tmp_path, MODEL)
    files = _text(out / "gen")
    header = next(t for p, t in files.items() if p.endswith("/Alarm.h"))
    assert "wf_status Alarm_alarm_start_at(Alarm *self, const wf_time *at);" in header
    assert "wf_status Alarm_alarm_cancel(Alarm *self);" in header
    assert "#define ALARM_TIMER_ALARM_TIMEBASE WF_TB_TERMINAL" in header
    assert "Alarm_beat_start_at" not in header          # the periodic timer without new keys keeps its old API
    internal = next(t for p, t in files.items() if p.endswith("/Alarm_internal.h"))
    assert "wf_timer *timer_alarm;" in internal and "timer_beat;" not in internal
    assembly = next(t for p, t in files.items() if p.endswith("assembly.c"))
    assert ".oneshot = true," in assembly and assembly.count(".oneshot = true,") == 1
    assert ".timer_alarm = &timer_al_alarm," in assembly
    assert "if (k_timers[i].cfg->oneshot) {" in assembly     # not started with the component


def test_model_without_the_new_keys_has_no_time_api(tmp_path):
    model = json.loads(MODEL.read_text())
    stripped = copy.deepcopy(model)
    for timer in stripped["components"][0]["implementations"][0]["timers"]:
        timer.pop("mode", None)
        timer.pop("timebase", None)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(stripped))
    out, _ = _gen(tmp_path / "plain", path)
    text = "\n".join(_text(out / "gen").values())
    for marker in ("start_at", "oneshot", "_TIMEBASE", "WINNF-TIME", "wf_timer *timer_alarm"):
        assert marker not in text, marker


def test_schema_refuses_an_unknown_mode(tmp_path):
    model = json.loads(MODEL.read_text())
    model["components"][0]["implementations"][0]["timers"][0]["mode"] = "sometimes"
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    proc = wf("plan", path, "--deployment", "one")
    assert proc.returncode != 0 and "E-SCHEMA-01" in proc.stdout + proc.stderr


def test_oneshot_fires_at_absolute_times_end_to_end(tmp_path):
    need_runtime()
    out, user = _gen(tmp_path, MODEL)
    before = tree_digest(user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0
    run = report["system"]["run"]
    props = run["summary"]["instances"]["al"]["properties"]
    assert props["fired"] == 3 and props["early"] == 0 and props["beats"] > 0, props
    assert tree_digest(user) == before


# ---------------------------------------------------------------- library: TimeService fed by SimGnssSource
LIBRARY = Path(__file__).resolve().parents[2] / "library"


def _time_service_model(pps_us: int = 50000, stop_after: int = 5) -> dict:
    ts = json.loads((LIBRARY / "components" / "time_service.json").read_text())
    gnss = json.loads((LIBRARY / "components" / "sim_gnss_source.json").read_text())
    assert ts["messages"] == gnss["messages"] and ts["interfaces"] == gnss["interfaces"]
    gnss_comp = copy.deepcopy(gnss["component"])
    gnss_comp["implementations"][0]["timers"][0]["period_us"] = pps_us   # faster than 1 s for the test
    return {
        "schema_version": "0.2.0", "id": "TimeServiceDemo",
        "description": "A simulated GNSS source feeds the time service (WINNF-TIME).",
        "standard": {"name": "sca", "version": "4.1", "profile": "lightweight"},
        "messages": ts["messages"], "interfaces": ts["interfaces"],
        "components": [ts["component"], gnss_comp],
        "assembly": {
            "instances": [{"id": "ts", "component": "TimeService", "properties": {"rate_uncertainty_ppb": 20000}},
                          {"id": "gnss", "component": "SimGnssSource",
                           "properties": {"stop_after": stop_after, "offset_ns": 1500, "jitter_ns": 50}}],
            "connections": [{"id": "c_ref", "from": "gnss.references", "to": "ts.references", "class": "control",
                             "queue_depth": 8, "overflow": "return_full"}]},
        "deployments": [{"id": "one", "board": "host_sim", "description": "One Linux process.",
                         "placements": [{"instance": "ts", "domain": "apu", "implementation": "linux_c"},
                                        {"instance": "gnss", "domain": "apu", "implementation": "linux_c"}],
                         "bindings": [{"connection": "c_ref", "transport": "local_queue"}]}],
    }


def test_time_service_library_components_end_to_end(tmp_path):
    need_runtime()
    model = tmp_path / "model.json"
    model.write_text(json.dumps(_time_service_model()))
    out, user = tmp_path / "out", tmp_path / "user"
    for comp in ("TimeService", "SimGnssSource"):
        shutil.copytree(LIBRARY / "user" / comp, user / comp)
    generate(model, "one", out, user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    run = json.loads(proc.stdout)["system"]["run"]
    ts = run["summary"]["instances"]["ts"]["properties"]
    gnss = run["summary"]["instances"]["gnss"]["properties"]
    assert gnss["sent"] == 5
    assert ts["accepted"] == 5 and ts["refused"] == 0 and ts["last_source"] == 200   # WF_TIME_SOURCE_SIMULATED
    assert ts["system_time_known"] is True
    assert 100 <= ts["tai_uncertainty_ns"] < 1000000, ts   # reference + resolution + 20000 ppb x elapsed


def test_pack_rate_uncertainty_reaches_wf_main():
    """The board pack's terminal-time rate uncertainty is applied at start-up; null emits nothing."""
    import copy as _copy

    from native_support import plan_ir
    from wf.generators import native

    ir = plan_ir(MODEL, "one")
    tbs = ir["board"]["timebases"]
    assert tbs[0]["kind"] == "terminal" and tbs[0]["source"] == "host_monotonic"
    main = next(a.content for a in native.plan(ir) if a.path.endswith("wf_main.c"))
    assert "wf_time_set_rate_uncertainty_ppb" not in main            # host_sim states no rate (null)
    stated = _copy.deepcopy(ir)
    stated["board"]["timebases"][0]["rate_uncertainty_ppb"] = 20000
    main = next(a.content for a in native.plan(stated) if a.path.endswith("wf_main.c"))
    assert 'step("time_rate", wf_time_set_rate_uncertainty_ppb(20000u))' in main
