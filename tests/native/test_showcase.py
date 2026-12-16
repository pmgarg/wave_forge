"""The showcase example (examples/sca_showcase) end to end, and the generated-code items of review 02.

Covers what the reference waveform does not have: string, struct and sequence properties,
property kinds, a device component, request/reply and operations interfaces (lowered to push
interfaces before the backend sees them), the connection table with disconnect / connect on
the running assembly, and shared user logic of two implementations of one component.

Host simulation proves function, not timing: nothing here asserts on deadline misses.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from native_support import (REF_MODEL, SHOW_MODEL, SHOW_USER, generate, need_freertos, need_runtime, need_tools, plan_ir,
                            run_json, wf)

LOWERED = {"c_radio__call", "c_radio__call_reply", "c_mgmt__set_mode", "c_mgmt__set_mode_reply", "c_mgmt__reset_stats"}


def build(tmp: Path, model: Path, deployment: str, user_src: Path | None) -> tuple[Path, Path]:
    out, user = tmp / deployment / "out", tmp / "user"
    if user_src is not None and not user.exists():
        shutil.copytree(user_src, user)
    generate(model, deployment, out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    log = (out / "build" / "wf-build-host.log").read_text()
    assert "warning:" not in log, "\n".join(line for line in log.splitlines() if "warning:" in line)
    return out, user


def props(report: dict, instance: str) -> dict:
    return report["summary"]["instances"][instance]["properties"]


def assert_showcase_ok(report: dict, frames: int = 400) -> None:
    assert report["ok"], json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    summary = report["summary"]
    assert summary["heap_guard"] is True and summary["heap_violations"] == 0
    assert summary["dropped"] == 0
    assert set(summary["connections"]) == {"c_tx", "c_rx"} | LOWERED
    modem = props(report, "modem")
    assert modem["total_frames"] == frames and modem["frames_ok"] == frames
    assert modem["status_text"] == "done" and modem["mode"] == 1 and modem["resets"] == 1
    assert props(report, "ctl") == {"tune_khz": 433920, "tunes_acked": 1, "modes_acked": 1}
    radio = props(report, "radio")
    assert radio["tuned_khz"] == 433920 and radio["frames_looped"] >= frames
    for cid in LOWERED:           # one request, one reply, one command: each crossed exactly once
        assert summary["connections"][cid]["sent"] == summary["connections"][cid]["delivered"] == 1, cid


@pytest.fixture(scope="module")
def show_linux(tmp_path_factory):
    need_runtime()
    out, user = build(tmp_path_factory.mktemp("show"), SHOW_MODEL, "host_linux", SHOW_USER)
    return {"out": out, "user": user}


# --------------------------------------------------------------------------- generated text (no compiler)

@pytest.mark.parametrize("deployment", ["host_linux", "host_split"])
def test_showcase_generated_text(deployment):
    from wf.generators import native
    ir = plan_ir(SHOW_MODEL, deployment)
    files = {a.path: a.content for a in native.plan(ir)}
    header = files["gen/components/Modem/Modem.h"]
    assert "#define MODEM_WAVEFORM_NAME_MAX_LENGTH 31u" in header
    assert "} Modem_framing_t;" in header and "} Modem_hop_set_t;" in header
    assert "void Modem_get_hop_set(const Modem *self, Modem_hop_set_t *out);" in header
    assert "void Modem_get_waveform_name(const Modem *self, char *out);" in header
    assert "void Modem_set_status_text(Modem *self, const char *text);" in header
    assert "wf_timer_call_missed()" in header and "_PERIOD_US" in header
    gen = files["gen/components/Modem/Modem_gen.c"]
    assert ".type = WF_T_SEQUENCE" in gen and ".type = WF_T_STRUCT" in gen and ".type = WF_T_STRING" in gen
    assert ".max_count = MODEM_HOP_SET_MAX_COUNT" in gen and "#define MODEM_HOP_SET_MAX_COUNT 8u" in header
    radio = files["gen/components/RadioDevice/RadioDevice_gen.c"]
    assert "WF_PK_QUERY | WF_PK_ALLOCATION" in radio
    # the connection table of every process, with where a lowered connection comes from
    assemblies = [text for path, text in files.items() if path.endswith("/assembly.c")]
    assert len(assemblies) == (1 if deployment == "host_linux" else 2)
    for text in assemblies:
        assert "static wf_connection app_connections[]" in text and ".connection_count" in text
    table = "\n".join(assemblies)
    for cid in {"c_tx", "c_rx"} | LOWERED:
        assert f'.id = "{cid}"' in table
    assert "operation `call` of interface `RadioControl`" in table and "interface `ModemMgmt`" in table
    readme = files["gen/README.md"]
    assert "Request/reply and operations interfaces" in readme and "--cycle-connection" in readme
    assert "Sharing logic between implementations" in readme
    for needle in ("wf-ir.json", "_internal.h", "assembly.h", "build/", "run/"):
        assert needle in readme, needle
    for text in files.values():
        if isinstance(text, str):
            low = text.lower()
            assert "sca compliant" not in low and "conformant" not in low and "certified" not in low


def test_reference_waveform_scalars_are_unchanged_by_the_new_property_code():
    """The reference waveform has scalar properties only: no table, no parser, no type for the new shapes."""
    from wf.generators import native
    files = {a.path: a.content for a in native.plan(plan_ir(REF_MODEL, "host_linux"))}
    support = files["gen/common/wf_support.c"]
    assert "wfgen_shape" not in support and "parse_shaped" not in support
    header = files["gen/components/AppSource/AppSource.h"]
    assert "uint32_t AppSource_get_total_pdus(const AppSource *self);" in header
    assert "_MAX_LENGTH" not in header and "_MAX_COUNT" not in header
    assert "Request/reply and operations interfaces" not in files["gen/README.md"]


# --------------------------------------------------------------------------- host_linux

def test_showcase_host_linux_run(show_linux):
    code, report = run_json(show_linux["out"])
    assert code == 0
    assert_showcase_ok(report)
    assert props(report, "modem")["waveform_name"] == "SHOWCASE-1"
    assert props(report, "modem")["framing"] == {"preamble_len": 4, "sync_word": 2596069104, "crc": True}
    assert props(report, "modem")["hop_set"] == [433050, 433450, 434050, 434450]
    assert props(report, "radio")["channel"] == {"center_khz": 433920, "bandwidth_khz": 2000, "gain_db": -1.5,
                                                 "label": "CH-A"}
    assert props(report, "radio")["tx_channels"] == 2 and props(report, "radio")["tx_power_dbm"] == 14


def test_showcase_overrides_in_json_form(show_linux):
    code, report = run_json(show_linux["out"], "--set", "modem.hop_set=[433100, 433200]",
                            "--set", 'modem.framing={"preamble_len": 8}', "--set", "modem.waveform_name=DEMO-2",
                            "--set", 'radio.channel={"label": "CH \\"B\\"", "gain_db": 2.25}',
                            "--set", "modem.total_frames=0100")
    assert code == 0
    assert_showcase_ok(report, frames=100)       # 0100 is one hundred: a leading 0 is not octal
    modem = props(report, "modem")
    assert modem["hop_set"] == [433100, 433200]
    assert modem["framing"] == {"preamble_len": 8, "sync_word": 2596069104, "crc": True}   # unnamed fields keep their value
    assert modem["waveform_name"] == "DEMO-2"
    assert props(report, "radio")["channel"] == {"center_khz": 433920, "bandwidth_khz": 2000, "gain_db": 2.25,
                                                 "label": 'CH "B"'}


@pytest.mark.parametrize("spec,why", [
    ("modem.hop_set=[1]", "element outside the declared range"),
    ("modem.hop_set=[433100,433200,433300,433400,433500,433600,433700,433800,433900]", "more than max_count"),
    ("modem.hop_set=[]", "refused by on_configure"),
    ('modem.framing={"preamble_len": 17}', "refused by on_configure"),
    ('modem.framing={"nosuch": 1}', "unknown field"),
    ('modem.framing={"crc": 2}', "not a bool"),
    ("modem.waveform_name=\"" + "x" * 32 + "\"", "longer than max_length"),
    ("radio.tx_power_dbm=31", "outside the declared range"),
    ("modem.total_frames=0x", "not a number"),
])
def test_showcase_rejected_overrides_fail_the_run(show_linux, spec, why):
    proc = wf("run", show_linux["out"], "--json", "--set", spec)
    if proc.returncode == 2:
        return                                   # refused by the tool before anything was started
    assert proc.returncode == 1, f"{spec} ({why}) was accepted:\n{proc.stdout[-800:]}"
    report = json.loads(proc.stdout)
    result = report["processes"]["apu_main"]["result"]
    assert result["status"] == "failed" and result["failed_step"] == "overrides", why
    assert props(report, "modem")["frames_ok"] == 0
    assert props(report, "modem")["hop_set"] == [433050, 433450, 434050, 434450]   # nothing rejected was published


def test_showcase_overrides_refused_before_launch(show_linux):
    for spec, why in (("radio.tx_channels=3", "read-only"), ("modem.status_text=x", "read-only"),
                      ("modem.waveform_name=" + "y" * 32, "longer than max_length")):
        proc = wf("run", show_linux["out"], "--set", spec)
        assert proc.returncode == 2 and why in proc.stderr, f"{spec}: {proc.returncode} {proc.stderr}"


def test_set_is_only_for_properties_of_kind_configure():
    from wf import buildsys
    ir = {"deployment": "d", "instances": [{"id": "a", "properties": [
        {"id": "p", "type": "u32", "access": "readwrite", "kinds": ["allocation", "query"]},
        {"id": "q", "type": "u32", "access": "readwrite", "kinds": ["configure", "query"]},
        {"id": "r", "type": "u32", "access": "readwrite"}]}]}
    buildsys.check_overrides(ir, ["a.q=1", "a.r=010"])
    with pytest.raises(buildsys.BuildsysError) as err:
        buildsys.check_overrides(ir, ["a.p=1"])
    assert "not of kind 'configure'" in str(err.value) and err.value.code == 2
    with pytest.raises(buildsys.BuildsysError):
        buildsys.check_overrides(ir, ["a.q=08x"])


@pytest.mark.parametrize("connection", ["c_tx", "c_rx"])
def test_showcase_disconnect_and_reconnect_a_running_connection(show_linux, connection):
    """Generated system test: sends are refused and counted while disconnected, traffic resumes after."""
    code, report = run_json(show_linux["out"], "--cycle-connection", connection)
    assert code == 0
    assert_showcase_ok(report)                   # the modem retries what was refused: every frame still arrives
    test = report["summary"]["connection_test"]
    assert test["connection"] == connection and test["passed"] is True
    assert test["sent_before"] > 0 and test["refused"] > 0
    assert test["sent_while_disconnected"] == 0 and test["sent_after"] > test["sent_before"]
    assert report["summary"]["connections"][connection]["refused"] >= test["refused"]


def test_showcase_connection_test_fails_honestly(show_linux):
    proc = wf("run", show_linux["out"], "--cycle-connection", "nope")
    assert proc.returncode == 2 and "no such connection" in proc.stderr
    # A connection that carries one message only: nothing is sent while disconnected, so no refusal is seen.
    code, report = run_json(show_linux["out"], "--cycle-connection", "c_mgmt__set_mode")
    assert code == 1 and report["ok"] is False
    assert report["summary"]["connection_test"]["passed"] is False
    assert report["processes"]["apu_main"]["result"]["failed_step"] == "connection_test"


def test_showcase_wf_test(show_linux):
    proc = wf("test", show_linux["out"], "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    tests = report["component_tests"]
    assert tests["passed"] == 3 and tests["failed"] == 0
    assert set(tests["tests"]) == {"test_Controller", "test_Modem", "test_RadioDevice"}
    for name, entry in tests["tests"].items():
        result = entry["result"]
        assert result["failed"] == 0 and result["heap_violations"] == 0, name
        names = set(result.get("names", [])) or None
        if names:                                # generated checks of the new features are part of every test
            assert any(n.endswith("configure_candidate") for n in names) or name == "test_Controller"
    assert report["system"]["ok"] is True


def test_showcase_user_code_is_not_touched(show_linux):
    for path in sorted(SHOW_USER.rglob("*")):
        if path.is_file():
            assert (show_linux["user"] / path.relative_to(SHOW_USER)).read_bytes() == path.read_bytes()


# --------------------------------------------------------------------------- review 02: G3, G4, G5

def test_help_exits_zero_without_a_result_line(show_linux):
    exe = show_linux["out"] / "build" / "wf_apu_main"
    for flag in ("--help", "-h"):
        proc = subprocess.run([str(exe), flag], capture_output=True, text=True, timeout=20, check=False)
        assert proc.returncode == 0
        assert "usage:" in proc.stdout + proc.stderr
        assert "WF_RESULT" not in proc.stdout + proc.stderr


def test_result_line_is_valid_json_for_any_run_id(show_linux):
    exe = show_linux["out"] / "build" / "wf_apu_main"
    env = dict(os.environ)
    env_bytes = {k.encode(): v.encode() for k, v in env.items()}
    env_bytes[b"WF_RUN_ID"] = b'r\xff\x80\x01"\\x'
    proc = subprocess.run([str(exe), "--quiet"], capture_output=True, timeout=60, env=env_bytes, check=False)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith(b"WF_RESULT ")]
    assert len(lines) == 1
    result = json.loads(lines[0][len(b"WF_RESULT "):].decode("utf-8"))      # strict UTF-8, strict JSON
    assert result["process"] == "apu_main" and isinstance(result["run_id"], str)


def test_numbers_are_decimal_or_explicit_hex(show_linux):
    exe = show_linux["out"] / "build" / "wf_apu_main"
    code, report = run_json(show_linux["out"], "--set", "modem.total_frames=0x20", "--set", "ctl.tune_khz=0433920")
    assert code == 0 and props(report, "modem")["total_frames"] == 32 and props(report, "ctl")["tune_khz"] == 433920
    # --duration-ms 010 is ten milliseconds, 08 is eight (it used to be refused as bad octal)
    for text in ("010", "08"):
        proc = subprocess.run([str(exe), "--quiet", "--duration-ms", text], capture_output=True, text=True, timeout=30,
                              check=False)
        assert "needs a number" not in proc.stdout + proc.stderr, text


# --------------------------------------------------------------------------- host_split (FreeRTOS simulator)

def test_showcase_host_split(tmp_path):
    need_freertos()
    out, _user = build(tmp_path, SHOW_MODEL, "host_split", SHOW_USER)
    code, report = run_json(out)
    assert code == 0
    assert set(report["processes"]) == {"apu_main", "rpu_main"}
    assert_showcase_ok(report)
    assert report["summary"]["instances"]["modem"]["process"] == "rpu_main"
    code, report = run_json(out, "--cycle-connection", "c_rx", "--set", "modem.hop_set=[433100]")
    assert code == 0
    assert_showcase_ok(report)
    assert report["summary"]["connection_test"]["passed"] is True
    assert props(report, "modem")["hop_set"] == [433100]
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    assert json.loads(proc.stdout)["component_tests"]["failed"] == 0


# --------------------------------------------------------------------------- components without (writable) properties

def test_components_without_writable_properties_build_strict(tmp_path):
    """A component with no property at all and one with read-only properties only, fresh templates, -Werror."""
    need_runtime()
    model = json.loads(REF_MODEL.read_text())
    for comp in model["components"]:
        if comp["id"] == "PhyLoopback":
            comp["properties"] = []
        if comp["id"] == "MacScheduler":
            comp["properties"] = [p for p in comp["properties"] if p["access"] == "readonly"]
    for inst in model["assembly"]["instances"]:
        if inst["component"] in ("PhyLoopback", "MacScheduler"):
            inst.pop("properties", None)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model, indent=2) + "\n")
    out, _user = build(tmp_path, path, "host_linux", None)
    gen = (out / "gen" / "components" / "PhyLoopback" / "PhyLoopback_gen.c").read_text()
    assert "has_candidate" not in gen
    assert "has_candidate" not in (out / "gen" / "components" / "MacScheduler" / "MacScheduler_gen.c").read_text()
    proc = wf("test", out, "--strict", "--duration-ms", "200", "--json")
    # Empty templates send nothing: the tool calls that INCOMPLETE (exit code 3), not a failure.
    assert proc.returncode in (0, 3), proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["passed"] == 3 and report["component_tests"]["failed"] == 0
    assert all(p["ok"] for p in report["system"]["run"]["processes"].values())
    assert props(report["system"]["run"], "phy") == {}
    assert props(report["system"]["run"], "mac") == {"slots": 0}


# --------------------------------------------------------------------------- shared user sources (F-12)

def test_shared_user_sources_are_compiled_and_other_implementations_are_not(tmp_path):
    need_runtime()
    need_tools("nm")
    user = tmp_path / "user"
    generate(REF_MODEL, "host_linux", tmp_path / "first", user)          # creates the templates
    src = user / "AppSource"
    # another implementation of the same component: defines every hook again, must not be linked twice
    shutil.copy(src / "AppSource_linux_c.c", src / "AppSource_rtos_c.c")
    (src / "AppSource_shared.c").write_text(
        '#include "AppSource.h"\n\nuint32_t appsource_shared_budget(const AppSource *self);\n\n'
        "uint32_t appsource_shared_budget(const AppSource *self)\n{\n    return AppSource_get_total_pdus(self) / 2u;\n}\n")
    out, _user = build(tmp_path, REF_MODEL, "host_linux", None)
    archive = out / "build" / "libwf_component_AppSource_linux_c.a"
    assert archive.is_file()
    symbols = subprocess.run(["nm", "--defined-only", str(archive)], capture_output=True, text=True, check=True).stdout
    assert " T appsource_shared_budget" in symbols
    assert symbols.count(" T AppSource_on_initialize") == 1
    code, report = run_json(out, "--duration-ms", "200")
    assert code == 0 and report["ok"]


def test_showcase_modem_shares_logic_between_linux_and_rtos():
    """The example itself: both implementations of Modem call the same Modem_logic.h."""
    for name in ("Modem_linux_c.c", "Modem_rtos_c.c"):
        text = (SHOW_USER / "Modem" / name).read_text()
        assert '#include "Modem_logic.h"' in text, name
    assert copy.copy((SHOW_USER / "Modem" / "Modem_logic.h").read_text()).count("static inline") >= 3
