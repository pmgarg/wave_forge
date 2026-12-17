"""SCA-LAST: stack size and priority as deployment options, and the built-in users capacity through query.

SCA 4.1 3.1.3.4.1.6.3.6 .. .11 (the execute options STACK_SIZE and PRIORITY); SCA75 (create passes the
SPD's stacksize and priority as execute options), SCA226 (the DeviceManager passes them as createComponent
qualifiers), SCA287 (InvalidOptions), SCA288 (ExecuteFail). The facade has no OS process to start: the
values go to the execution contexts of the static image before their threads start, within the model's
limits (priority 0 .. 99, stack 1024 .. 16777216 bytes, never beyond static stack storage), and a value
it cannot honour is refused, never ignored.

Generation is checked for every example deployment; the reference waveform is built once and its
sca_demo run as built and with the SPD table edited (accepted values show on the contexts, refused ones
refuse create or registerDevice). The step order on both demos is checked in test_fw_demo.py.
"""
from __future__ import annotations

import json
import re
import subprocess
import xml.etree.ElementTree as ET

import pytest

from fw_support import CASES, CASE_IDS, REF_MODEL, build_demo, load_ir, plan_files, run_demo, steps

TABLE = "framework/src/ExecOptions.cpp"
ROW = re.compile(r'^    \{"(\w+)", "([\w.]+\.spd\.xml)", "(DCE:[0-9a-f-]+)", (true|false), (\d+)u, (true|false), (\d+)u\},$',
                 re.M)


def detail(lines: list[str], marker: str, nth: int = 1) -> str:
    """The `nth` detail line after the (first) step line whose title holds `marker` (SCA-LAST: the
    demo keeps step titles short and gives the values on the lines below)."""
    (at,) = [i for i, line in enumerate(lines) if line.startswith("[") and line.endswith(" OK") and marker in line][:1]
    return lines[at + nth].strip()


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"ir": load_ir(model, deployment), "files": plan_files(model, deployment)}


def test_spd_table_is_read_from_the_generated_spds(case):
    """Every row of the table is the stacksize / priority of the implementation the SPD names for the
    component's process; every component of the facade's process with an SPD that gives them has a row."""
    files = case["files"]
    if TABLE not in files:
        pytest.skip("no facade library in this deployment")
    rows = ROW.findall(files[TABLE])
    for component, spd_name, impl_id, has_stack, stack, has_prio, prio in rows:
        spd = ET.fromstring(files[spd_name])
        (impl,) = [i for i in spd.findall("implementation") if i.get("id") == impl_id]
        code = impl.find("code")
        assert (has_stack == "true") == (code.find("stacksize") is not None)
        assert (has_prio == "true") == (code.find("priority") is not None)
        if has_stack == "true":
            assert int(code.findtext("stacksize")) == int(stack)
        if has_prio == "true":
            assert int(code.findtext("priority")) == int(prio)
    assert len({r[0] for r in rows}) == len(rows), "one row per component"
    # Every component placed on a CPU has execution contexts in the model: its SPD gives both values.
    assert rows and all(r[3] == "true" and r[5] == "true" for r in rows)


def test_execute_checks_the_options_before_refusing(case):
    """SCA287 before SCA288: the executable devices check the options (INVALID_OPTIONS) and only then
    answer EXECUTE_FAIL (CF_ENOTSUP) for a static image."""
    files = case["files"]
    if "src/Device.cpp" not in files:
        pytest.skip("no SCA adapter library in this deployment")
    assert "INVALID_OPTIONS" in files["include/CF/CF.hpp"]
    assert "static bool optionsComply(const Properties &options) noexcept" in files["include/CF/CFDevice.hpp"]
    for name in ("src/Device.cpp", "src/PlatformDevice.cpp"):
        if name not in files:
            continue
        (match,) = re.finditer(r"CF::Status \w+::execute\(", files[name])
        body = files[name][match.end():match.end() + 1500]
        assert body.index("optionsComply") < body.index("EXECUTE_FAIL"), name


@pytest.fixture(scope="module")
def ref(tmp_path_factory):
    files = plan_files(REF_MODEL, "host_linux")
    built = build_demo(tmp_path_factory.mktemp("fw_exec_options"), REF_MODEL, "host_linux", strict=True)
    built["files"] = files
    built["ir"] = load_ir(REF_MODEL, "host_linux")
    return built


def model_contexts(ir: dict, instance: str) -> dict[str, tuple[int, int]]:
    """'<instance>.<context>' -> (stack bytes, priority) of the model."""
    (inst,) = [i for i in ir["instances"] if i["id"] == instance]
    out = {}
    for c in inst.get("contexts") or inst.get("impl", {}).get("contexts", []):
        out[f"{instance}.{c['id']}"] = (int(c["stack_bytes"]), int(c["priority"]))
    return out


def test_demo_applies_the_spd_values_and_returns_the_users_capacity(ref):
    code, lines, result = run_demo(ref["exe"])
    assert code == 0 and result["status"] == "ok" and result["heap_violations"] == 0, "\n".join(lines[-40:])
    titles = [t for _n, t, ok in steps(lines) if ok]
    assert "ApplicationFactory.create: SPD stacksize/priority, 2 component(s) (SCA75)" in titles
    sca75 = detail(lines, "(SCA75)")
    # the SPD's values are the largest stack and highest priority of the model's contexts: unchanged
    assert sca75.startswith("execute options in place before the threads ran: "), sca75
    assert re.search(r"app 65536/30 -> app\.gen 65536/20, app\.rxc 65536/30", sca75), sca75
    assert re.search(r"mac 65536/50 -> mac\.sched 65536/50", sca75), sca75
    assert "registerDevice(phy): SPD STACK_SIZE 65536, PRIORITY 60 as qualifiers (SCA226)" in titles
    assert detail(lines, "(SCA226)") == "createComponent qualifiers from the SPD -> phy.phy 65536/60"
    assert detail(lines, "(SCA226)", 2) == ("refused: PRIORITY 100, STACK_SIZE 512, STACK_SIZE as a string; set again "
                                            "once running -> refused (state)")
    text = "\n".join(lines)
    for why in ("PRIORITY outside the model's limits (0 .. 99)", "STACK_SIZE outside the model's limits",
                "STACK_SIZE is no unsigned long"):
        assert f"- createComponent phy: invalid ({why}" in text
    assert "phy.query(wf.users, wf.users.allocated): total 1, allocated 1" in titles
    assert detail(lines, "phy.query(wf.users, wf.users.allocated)") == (
        "query -> OK (the built-in capacity, also in query of all properties); configure -> INVALID_CONFIGURATION "
        "(query only)")
    assert re.search(r"phy\.wf\.users\s+= 1\n\s+phy\.wf\.users\.allocated\s+= 1", text)
    assert any(t.startswith("execute options for phy once its threads run -> refused (state)") for t in titles)
    assert sum(1 for t in titles if t.endswith(".execute: options checked first (SCA287, SCA288)")) >= 1
    assert detail(lines, "(SCA287, SCA288)") == ('STACK_SIZE 512, PRIORITY "high", STACK -> INVALID_OPTIONS, '
                                                 '3 option(s) flagged (SCA287)')
    assert detail(lines, "(SCA287, SCA288)", 2) == ("STACK_SIZE 65536, PRIORITY 50 -> EXECUTE_FAIL (CF_ENOTSUP, "
                                                    "SCA288): a static image has no execute")


def test_native_run_report_shows_the_stack_of_each_context(ref):
    """The run report of the native process gives each context's stack as created (stack_bytes)."""
    exe = ref["build"] / "wf_apu_main"
    if not exe.is_file():
        pytest.skip("no native process program")
    proc = subprocess.run([str(exe), "--duration-ms", "200", "--quiet"], capture_output=True, text=True,
                          timeout=60, cwd=exe.parent)
    (line,) = [x for x in proc.stdout.splitlines() if x.startswith("WF_RESULT ")]
    report = json.loads(line[len("WF_RESULT "):])
    assert report["heap_violations"] == 0
    contexts = report["contexts"]
    for name, sched in (("app.gen", 20), ("app.rxc", 30), ("mac.sched", 50), ("phy.phy", 60)):
        assert contexts[name]["stack_bytes"] == 65536, contexts[name]
        assert f"requested FIFO {sched}" in contexts[name]["sched"]


def rebuild_with(ref, old: str, new: str):
    """Edit one row of the SPD table, rebuild sca_demo, run it; the table is restored afterwards."""
    cpp = ref["out"] / "gen" / "sca" / "framework" / "src" / "ExecOptions.cpp"
    text = cpp.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    try:
        cpp.write_text(text.replace(old, new), encoding="utf-8")
        proc = subprocess.run(["cmake", "--build", str(ref["build"]), "--target", "sca_demo", "-j", "2"],
                              capture_output=True, text=True, timeout=900)
        assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
        return run_demo(ref["exe"])
    finally:
        cpp.write_text(text, encoding="utf-8")


APP_ROW = "true, 65536u, true, 30u},"


def app_row(ref) -> str:
    (row,) = [line for line in ref["files"][TABLE].splitlines() if line.startswith('    {"app", ')]
    assert row.endswith(APP_ROW)
    return row


def test_other_spd_values_reach_the_contexts_before_they_start(ref):
    """An SPD with stacksize 131072 and priority 45: the contexts keep their distances (gen 20 -> 35,
    rxc 30 -> 45) and the stacks scale to the SPD's largest; the run is complete."""
    row = app_row(ref)
    code, lines, result = rebuild_with(ref, row, row.replace(APP_ROW, "true, 131072u, true, 45u},"))
    assert code == 0 and result["status"] == "ok" and result["heap_violations"] == 0, "\n".join(lines[-40:])
    assert any(ok and "(SCA75)" in t for _n, t, ok in steps(lines))
    sca75 = detail(lines, "(SCA75)")
    assert "app 131072/45 -> app.gen 131072/35, app.rxc 131072/45" in sca75, sca75


@pytest.mark.parametrize("values, why", [
    ("true, 65536u, true, 120u},", "a context would leave the model's limits (priority 0 .. 99"),
    ("true, 512u, true, 30u},", "a context would leave the model's limits"),
])
def test_spd_values_the_model_cannot_honour_refuse_create(ref, values, why):
    """PRIORITY 120 or a 512-byte stack: create refuses with CREATE_APPLICATION_ERROR and says why."""
    row = app_row(ref)
    code, lines, result = rebuild_with(ref, row, row.replace(APP_ROW, values))
    assert code != 0 and result["status"] == "failed"
    failed = [t for _n, t, ok in steps(lines) if not ok]
    assert any(re.match(r"ApplicationFactory\.create\(\w+\) -> CREATE_APPLICATION_ERROR", t) for t in failed), failed
    text = "\n".join(lines)
    assert "executeOptions" in text and why in text, text[-3000:]


def test_spd_values_the_model_cannot_honour_refuse_the_device(ref):
    """PRIORITY 120 in the device's SPD: the factory refuses createComponent (SCA226 qualifiers checked)
    and registerDevice(phy) fails."""
    (row,) = [line for line in ref["files"][TABLE].splitlines() if line.startswith('    {"phy", ')]
    code, lines, result = rebuild_with(ref, row, row.replace("true, 60u},", "true, 120u},"))
    assert code != 0 and result["status"] == "failed"
    failed = [t for _n, t, ok in steps(lines) if not ok]
    assert any(t.startswith("DeviceManager(host_sim_apu).registerDevice(phy) -> REGISTER_ERROR") for t in failed), failed
    assert "PRIORITY outside the model's limits (0 .. 99)" in "\n".join(lines)
