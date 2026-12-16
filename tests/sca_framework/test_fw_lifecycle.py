"""Review 04, B1: in sca_demo the application life cycle goes through the per-component adapters.

The showcase is generated, built with `wf build --strict` and run. The facade's
ApplicationManager start, stop and releaseObject (and create()'s initialize) call the
components' `<C>_Resource` adapters; each adapter counts its calls, and sca_demo has a step for
each operation that checks the counts and their order. One component is stopped and started
through its Resource while the execution contexts run, and the runtime state follows.
"""
from __future__ import annotations

import re
import subprocess

import pytest

from fw_support import SHOWCASE_MODEL, build_demo, load_ir, plan_files, run_demo, steps


@pytest.fixture(scope="module")
def showcase(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    files = plan_files(SHOWCASE_MODEL, "host_linux")
    assert "framework/demo/sca_demo_lifecycle.inc" in files
    built = build_demo(tmp_path_factory.mktemp("fw_lifecycle"), SHOWCASE_MODEL, "host_linux", strict=True)
    built["ir"] = load_ir(SHOWCASE_MODEL, "host_linux")
    return built


def _titles(lines: list[str]) -> list[tuple[str, bool]]:
    return [(title, ok) for _n, title, ok in steps(lines)]


def _one(titles: list[tuple[str, bool]], pattern: str) -> re.Match:
    found = [(re.search(pattern, title), ok) for title, ok in titles]
    found = [(m, ok) for m, ok in found if m]
    assert len(found) == 1, f"expected one step matching {pattern!r}:\n" + "\n".join(t for t, _ in titles)
    match, ok = found[0]
    assert ok, match.string
    return match


def test_start_stop_release_go_through_the_adapters(showcase):
    code, lines, result = run_demo(showcase["exe"], "--quiet")
    assert code == 0 and result["status"] == "ok" and result["heap_violations"] == 0, "\n".join(lines[-40:])
    titles = _titles(lines)
    ir = showcase["ir"]
    process = [i for i in ir["start_order"]
               if next(x for x in ir["instances"] if x["id"] == i).get("process") == "apu_main"]
    applications = [i["id"] for i in ir["instances"] if i["kind"] == "application"]

    started = _one(titles, r"ApplicationManager\.start went through the adapters: Resource::start once on each of "
                           r"(\d+) component\(s\), in start order \(([\w, ]+)\), all running")
    assert int(started.group(1)) == len(process)
    assert started.group(2).split(", ") == process, "the adapters are started in the model's start order"

    stopped = _one(titles, r"ApplicationManager\.stop went through the adapters: Resource::stop once on each of "
                           r"(\d+) component\(s\), in reverse start order, none running")
    assert int(stopped.group(1)) == len(process)

    released = _one(titles, r"ApplicationManager\.releaseObject went through the adapters: Resource::releaseObject "
                            r"once on each of (\d+) application component\(s\) \(([\w, ]+)\), all released; "
                            r"create\(\) called Resource::initialize once on each")
    assert sorted(released.group(2).split(", ")) == sorted(applications)

    # The facade's own steps come first, then the adapter evidence for the same operation.
    order = [t for t, _ok in titles]
    for facade, evidence in (("ApplicationManager.start -> OK", "ApplicationManager.start went through"),
                             ("ApplicationManager.stop -> OK", "ApplicationManager.stop went through"),
                             ("ApplicationManager.releaseObject -> OK", "ApplicationManager.releaseObject went through")):
        first = next(i for i, t in enumerate(order) if t.startswith(facade))
        second = next(i for i, t in enumerate(order) if t.startswith(evidence))
        assert second == first + 1, (facade, order[first:second + 1])


def test_a_component_stopped_through_its_resource_stops_in_the_runtime(showcase):
    code, lines, result = run_demo(showcase["exe"], "--quiet")
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-40:])
    titles = _titles(lines)
    stop = _one(titles, r"ControllableInterface::stop of (\w+)_Resource\((\w+)\) during the run -> OK: runtime state "
                        r"running -> stopped, 0 call\(s\) into its code and (\d+) kept out by the stop gate in \d+ ms")
    start = _one(titles, r"ControllableInterface::start of (\w+)_Resource\((\w+)\) during the run -> OK: runtime state "
                         r"stopped -> running")
    assert stop.group(2) == start.group(2)
    instance = stop.group(2)
    assert next(i for i in showcase["ir"]["instances"] if i["id"] == instance)["kind"] == "application"
    # The showcase's modem has a periodic timer: its calls are kept out while it is stopped.
    assert int(stop.group(3)) > 0
    # The existing restart test still sees exactly one restarted component (its stop -> OK line).
    restarted = {m.group(1) for line in lines for m in [re.search(r"\w+_Resource\((\w+)\)\.stop -> OK", line)] if m}
    assert restarted == {instance}


def test_traced_runtime_calls_name_the_adapters(showcase):
    code, lines, _result = run_demo(showcase["exe"])
    assert code == 0
    text = "\n".join(lines)
    assert "- start every component of the process: ok (devices, services, application components, each through " \
           "its Resource adapter)" in text
    assert "- stop every component of the process: ok (reverse start order, each through its Resource adapter)" in text


def test_create_failure_rolls_back_through_the_adapters(showcase):
    applications = [i["id"] for i in showcase["ir"]["instances"] if i["kind"] == "application"]
    order = [i for i in showcase["ir"]["start_order"] if i in applications]
    code, lines, result = run_demo(showcase["exe"], "--quiet", "--fail-initialize", order[-1])
    assert code == 1 and result["failed_step"] == "ApplicationFactory.create" and result["rollback"] == "verified"
    assert not any("went through the adapters" in t for t, _ok in _titles(lines)), "nothing runs after a failed create"


def test_the_demo_binary_links_the_life_cycle_path(showcase):
    proc = subprocess.run(["nm", "-C", str(showcase["exe"])], capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        pytest.skip("nm is not available")
    text = proc.stdout
    for name in ("wf_sca::framework::processAssembly(wf_app&)", "wf_sca::framework::processManager(wf_app&)",
                 "wf_sca::framework::componentLifecycle(", "wf_sca::framework::adapterCalls(",
                 "wf_sca::ApplicationManager::lifecycle(", "wf_sca::ApplicationManager::start()",
                 "wf_sca::ApplicationManager::stop()", "wf_sca::ApplicationManager::releaseObject()"):
        assert name in text, f"{name} is not linked into sca_demo"


# ---- the deployed process under the facade: wf_<process>_sca and `wf run --sca` ------------------
def _sca_main(showcase):
    found = [p for p in sorted(showcase["build"].rglob("wf_apu_main_sca")) if p.is_file()]
    assert len(found) == 1, "wf build must build wf_apu_main_sca next to sca_demo"
    return found[0]


def test_the_sca_entry_point_runs_the_process_through_the_adapters(showcase, tmp_path):
    import json
    exe = _sca_main(showcase)
    proc = subprocess.run([str(exe), "--quiet"], capture_output=True, text=True, timeout=120, cwd=tmp_path,
                          env={"WF_RUN_ID": "b1sca", "PATH": "/usr/bin:/bin"})
    results = [line for line in proc.stdout.splitlines() if line.startswith("WF_RESULT ")]
    assert proc.returncode == 0 and len(results) == 1, proc.stdout[-3000:] + proc.stderr[-3000:]
    result = json.loads(results[0][len("WF_RESULT "):])
    assert result["status"] == "ok" and result["heap_guard"] is True and result["heap_violations"] == 0
    assert result["sca"]["entry"] == "framework facade"
    calls = result["sca"]["adapter_calls"]
    process = [i["id"] for i in showcase["ir"]["instances"] if i.get("process") == "apu_main"]
    assert sorted(calls) == sorted(process)
    for instance, counts in calls.items():
        assert counts == {"adapter": True, "initialize": 1, "start": 1, "stop": 1, "release": 1}, (instance, counts)
    assert all(inst["state"] == "RELEASED" for inst in result["instances"].values())
    symbols = subprocess.run(["nm", "-C", str(exe)], capture_output=True, text=True, timeout=120).stdout
    assert "wf_sca::framework::ApplicationFactory::create(" in symbols
    assert "wf_sca::framework::componentLifecycle(" in symbols


def test_wf_run_sca_uses_the_sca_entry_point(showcase):
    import json
    from fw_support import wf
    proc = wf("run", showcase["out"], "--sca", "--json", timeout=300)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    result = report["processes"]["apu_main"]["result"]
    assert report["ok"] and result["status"] == "ok" and result["heap_violations"] == 0
    assert result["sca"]["adapter_calls"]["modem"]["start"] == 1
