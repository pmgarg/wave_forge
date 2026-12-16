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
