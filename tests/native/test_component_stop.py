"""Per-component stop under traffic (docs/review/05-sca-and-fpga.md, finding S-01).

`wf_app_component_stop` is what the SCA adapter of `Resource::stop` calls. The runtime does not
gate delivery (contexts and connections are shared), so the generated code quiesces the
instance itself: stop closes a gate, waits for the instance's running handlers and timer hooks,
then calls on_stop; while the gate is closed no user handler or timer hook of that instance
runs and every refused call is counted. A stop that on_stop refuses opens the gate again: the
component stays RUNNING and keeps working. start opens it.

Shown here on the generated showcase waveform (examples/sca_showcase), with the generated
system test `--cycle-component` (three stop / start rounds under traffic) and the generated
component test `component_stop` (harness, every component).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from native_support import SHOW_MODEL, SHOW_USER, generate, need_freertos, need_runtime, plan_ir, run_json, wf

FRAMES = 2000          # long enough that every round of the test happens while frames are under way


def build(tmp: Path, deployment: str, refusing: bool = False) -> Path:
    out, user = tmp / deployment / "out", tmp / "user"
    if not user.exists():
        shutil.copytree(SHOW_USER, user)
        if refusing:
            refuse_stops_under_way(user)
    generate(SHOW_MODEL, deployment, out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    return out


# STOP-BUG: the showcase Modem gives its verdict with Modem_report_result and never refuses a
# stop. A refused stop is shown with a copy of the user code whose on_stop refuses while frames
# are under way (and accepts once the run is complete).
_REFUSING_ON_STOP = """wf_status Modem_on_stop(Modem *self)
{
    Modem_state *s = Modem_state_of(self);

    if (atomic_load(&s->transmitting) && !atomic_load(&s->finished)) {
        return WF_TIMEOUT;   /* test copy: refuses a stop while frames are under way */
    }
    return modem_stop(self);
}"""


def refuse_stops_under_way(user: Path) -> None:
    impl = user / "Modem" / "Modem_linux_c.c"
    text = impl.read_text()
    original = "wf_status Modem_on_stop(Modem *self)\n{\n    return modem_stop(self);\n}"
    assert original in text
    impl.write_text(text.replace(original, _REFUSING_ON_STOP))


@pytest.fixture(scope="module")
def show_linux(tmp_path_factory):
    need_runtime()
    return build(tmp_path_factory.mktemp("stop"), "host_linux")


@pytest.fixture(scope="module")
def show_linux_refusing(tmp_path_factory):
    need_runtime()
    return build(tmp_path_factory.mktemp("stop_refusing"), "host_linux", refusing=True)


def frames_ok(report: dict) -> None:
    assert report["ok"], json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    modem = report["summary"]["instances"]["modem"]["properties"]
    assert modem["frames_ok"] == FRAMES and modem["status_text"] == "done"
    assert report["summary"]["heap_violations"] == 0


# --------------------------------------------------------------------------- generated text (no compiler)

def test_component_stop_gate_is_generated():
    from wf.generators import native
    files = {a.path: a.content for a in native.plan(plan_ir(SHOW_MODEL, "host_linux"))}
    gen = files["gen/components/RadioDevice/RadioDevice_gen.c"]
    # every trampoline passes the gate before user code, and counts what it refuses
    for handler in ("RadioDevice_handle_tx", "RadioDevice_handle_ctl_call"):
        body = gen.split(f"void {handler}(", 1)[1].split("\n}\n", 1)[0]
        assert body.index("gate_enter(self)") < body.index("RadioDevice_on_"), handler
        assert "refused_messages" in body and "gate_leave(self)" in body
    timer = files["gen/components/Modem/Modem_gen.c"].split("void Modem_handle_timer_", 1)[1].split("\n}\n", 1)[0]
    assert "gate_enter(self)" in timer and "skipped_timer_calls" in timer
    # stop quiesces before on_stop and reopens on failure; start reopens; release closes for good
    op_stop = gen.split("static wf_status op_stop(", 1)[1].split("\n}\n", 1)[0]
    assert op_stop.index("gate_close(self, true)") < op_stop.index("RadioDevice_on_stop(self)")
    assert "gate_open(self)" in op_stop
    assert "gate_open(self)" in gen.split("static wf_status op_start(", 1)[1].split("\n}\n", 1)[0]
    assert "gate_close(self, false)" in gen.split("static wf_status op_release_object(", 1)[1].split("\n}\n", 1)[0]
    assert "wf_component_running(self->component)" in gen
    assert "bool RadioDevice_is_running(const RadioDevice *self);" in files["gen/components/RadioDevice/RadioDevice.h"]
    assert "--cycle-component" in files["gen/processes/apu_main/wf_main.c"]
    assert '"refused_while_stopped"' in files["gen/common/wf_support.c"]


# --------------------------------------------------------------------------- host_linux

def test_component_stop_under_traffic(show_linux):
    """The radio is stopped and started three times while the modem sends frames through it."""
    code, report = run_json(show_linux, "--cycle-component", "radio", "--set", f"modem.total_frames={FRAMES}")
    assert code == 0
    frames_ok(report)                      # the modem goes back after lost frames: every frame still arrives
    test = report["summary"]["component_test"]
    assert test["instance"] == "radio" and test["here"] is True and test["passed"] is True
    assert test["rounds"] == 3 and test["stops"] == 3 and test["stops_refused"] == 0
    assert test["calls_while_stopped"] == 0          # no handler of the stopped radio ran
    assert test["refused_while_stopped"] > 0         # traffic went on and was refused, not processed
    radio = report["summary"]["instances"]["radio"]
    assert radio["refused_while_stopped"] >= test["refused_while_stopped"] - radio["timer_calls_skipped"]


def test_component_stop_of_the_modem_under_traffic(show_linux):
    """STOP-BUG: the modem stops and starts three times while its frames are under way; the
    frames refused while it is stopped are sent again, and every frame arrives."""
    code, report = run_json(show_linux, "--cycle-component", "modem", "--set", f"modem.total_frames={FRAMES}")
    assert code == 0
    frames_ok(report)
    test = report["summary"]["component_test"]
    assert test["passed"] is True and test["rounds"] == 3
    assert test["stops"] == 3 and test["stops_refused"] == 0
    assert test["calls_while_stopped"] == 0
    modem = report["summary"]["instances"]["modem"]
    assert modem["stops_refused"] == 0 and modem["stop_drain_timeouts"] == 0


def test_component_stop_refused_by_on_stop_leaves_the_component_working(show_linux_refusing):
    """A test copy of the modem refuses a stop while frames are under way: it stays RUNNING and finishes."""
    code, report = run_json(show_linux_refusing, "--cycle-component", "modem", "--set", f"modem.total_frames={FRAMES}")
    assert code == 0
    frames_ok(report)
    test = report["summary"]["component_test"]
    assert test["passed"] is True and test["rounds"] == 3
    assert test["stops_refused"] == 3 and test["stops"] == 0
    assert test["calls_while_stopped"] == 0 and test["refused_while_stopped"] == 0
    modem = report["summary"]["instances"]["modem"]
    assert modem["stops_refused"] == 3 and modem["stop_drain_timeouts"] == 0   # STOP-BUG: counted per instance


def test_component_stop_of_a_component_with_a_timer(show_linux):
    code, report = run_json(show_linux, "--cycle-component", "ctl", "--set", f"modem.total_frames={FRAMES}")
    assert code == 0
    frames_ok(report)
    test = report["summary"]["component_test"]
    assert test["passed"] is True and test["stops"] == 3 and test["calls_while_stopped"] == 0
    assert report["summary"]["instances"]["ctl"]["timer_calls_skipped"] > 0


def test_component_stop_unknown_instance_is_a_usage_error(show_linux):
    proc = wf("run", show_linux, "--cycle-component", "nope")
    assert proc.returncode == 2 and "no such software instance" in proc.stderr


def test_generated_component_stop_test_runs_for_every_component(show_linux):
    proc = wf("test", show_linux, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0
    for exe in ("test_Controller", "test_Modem", "test_RadioDevice"):
        out = subprocess.run([str(show_linux / "build" / exe)], capture_output=True, text=True, timeout=60, check=False)
        # STOP-BUG: Controller and Modem tests report failed verdicts (a refused tune, a damaged
        # frame), which the runtime turns into exit status 1 (wf_exit_code); `wf test` ignores
        # that for component tests, and so does this check: every test and check passed.
        line = next(t for t in out.stdout.splitlines() if t.startswith("WF_TEST_RESULT "))
        result = json.loads(line[len("WF_TEST_RESULT "):])
        assert result["status"] == "ok" and result["failed"] == 0, out.stdout[-3000:]
        assert out.returncode in (0, 1), out.stdout[-3000:]
        assert "[  OK  ] " + exe[len("test_"):] + ".component_stop" in out.stdout + out.stderr, exe


# --------------------------------------------------------------------------- host_split (FreeRTOS simulator)

@pytest.mark.parametrize("instance,stops", [("radio", 3), ("modem", 3)])   # STOP-BUG: the modem stops now
def test_component_stop_under_traffic_host_split(tmp_path, instance, stops):
    """Same on two processes: the modem runs on the RTOS simulator, the radio on Linux."""
    need_freertos()
    out = build(tmp_path, "host_split")
    code, report = run_json(out, "--cycle-component", instance, "--set", f"modem.total_frames={FRAMES}")
    assert code == 0
    frames_ok(report)
    test = report["summary"]["component_test"]
    assert test["passed"] is True and test["stops"] == stops and test["calls_while_stopped"] == 0
    assert test["process"] == ("apu_main" if instance == "radio" else "rpu_main")
