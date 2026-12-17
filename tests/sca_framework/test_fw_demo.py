"""Build and run `sca_demo`: the complete SCA sequence in one Linux process.

For examples/ref_waveform (deployment host_linux) and, when it exists, examples/sca_showcase:
`wf generate` (native + sca), `wf build --strict`, then the generated program with and without
the injected initialise failure. The tests skip, with the reason, when the build tools or the
runtime are missing.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys   # WP-D: the deployment plan verifier runs with this interpreter

import pytest

from fw_support import REF_MODEL, SHOWCASE_MODEL, build_demo, load_ir, plan_files, run_demo, steps

# What the step log must show, in this order (regular expressions on the step titles).
SEQUENCE = [
    r"Node\.boot: static assembly wired -> OK",
    r"InitialReferences\.bind\(\w+, DomainManager\) -> OK",   # SCA-FINAL (S-06)
    r"DeviceManager\(\w+\)\.registerDevice\(\w+\) -> OK",
    r"DeviceManager\(\w+\)\.createFileSystem\(sca_fs/\w+\) -> OK",   # WP-E
    r"DomainManager\.registerComponent\(DeviceManager \w+\) -> OK, found through its DCD's domainmanager "
    r"\(resolve_initial_reference \w+\)",   # SCA-FINAL (S-06)
    r"registerWithDomainManager\(\w+\): type ior_string -> NOT_SUPPORTED, unbound name -> INVALID_OBJECT_REFERENCE, "
    r"registered twice -> REGISTER_ERROR",   # SCA-FINAL (S-06)
    r"DomainManager\.fileMgr\.list\(/\) -> OK: /domain, /\w+ \(FILE_SYSTEM\)",   # WP-E
    r"DomainManager\.installApplication\([\w.]+\.sad\.xml\) -> OK",
    r"static deployment: fileMgr INVALID_FILE_NAME, event channel INVALID_OBJECT_REFERENCE",
    r"ApplicationFactory\.create\(\w+\) -> OK",
    # SCA-LAST: the SPDs' stacksize / priority on the execution contexts before they start (SCA75), the
    # DeviceManager's createComponent qualifiers (SCA226)
    r"ApplicationFactory\.create: SPD stacksize/priority as execute options of [1-9]\d* component\(s\), set "
    r"before the threads started \(SCA75\)",
    r"DeviceManager\.registerDevice\(\w+\): createComponent qualifiers STACK_SIZE \d+, PRIORITY \d+ from its SPD "
    r"\(SCA226\) -> .*; refused: PRIORITY 100, STACK_SIZE 512, STACK_SIZE as a string; set again once running "
    r"-> refused \(state\)",
    r"freeze point: heap frozen",
    # WP-E: the SAD read through the file manager, file operations under the root, refused escapes.
    r"FileManager\.open\(/domain/[\w.]+\.sad\.xml\), read -> OK: [1-9]\d* octets, a softwareassembly",
    r"FileManager create, write, close, open, read, remove\(/\w+/wf_check\.txt\) -> OK",
    r"FileManager\.copy\(/domain/[\w.]+\.sad\.xml, /\w+/[\w.]+\.sad\.xml\) -> OK: [1-9]\d* octets",
    r"FileManager\.create\(/\w+/\.\./escape\.txt\) -> INVALID_FILE_NAME, 41-character name -> INVALID_FILE_NAME",
    # SCA-LAST: execute options checked (SCA287) before the static image refuses execute (SCA288)
    r"ExecutableDevice\(\w+\)\.execute\(STACK_SIZE 512, PRIORITY \"high\", STACK\) -> INVALID_OPTIONS, 3 option\(s\) "
    r"flagged \(SCA287\); STACK_SIZE 65536, PRIORITY 50 -> EXECUTE_FAIL \(CF_ENOTSUP, SCA288\)",
    r"ApplicationManager\.configure\([\w.]+\) -> OK, query -> OK, value read back",
    r"\w+_ScaAssembly: \d+ adapter\(s\) bound, wf_sca::ApplicationManager\.getComponents -> OK",
    r"\w+_(Resource|Device|Service)\(\w+\)\.identifier -> \w+(:\w+)?$",   # FIX-SCA S-13: SCA77 form
    r"\w+_(Resource|Device|Service)\(\w+\)\.query\(all properties\) -> OK",
    r"\w+_(Resource|Device|Service)\(\w+\)\.runTest\(1\) -> OK \(self check\)",
    r"\w+_(Resource|Device|Service)\(\w+\)\.runTest\(99\) -> UNKNOWN_TEST",
    r"\w+_(Resource|Device|Service)\(\w+\)\.start -> OK: started true",
    r"\w+_(Resource|Device|Service)\(\w+\)\.stop -> OK: started false",
    r"\w+_(Resource|Device|Service)\(\w+\)\.start -> OK: started true",
    r"\w+_(Resource|Device|Service)\(\w+\)\.disconnectPorts\(\w+ on \w+\) -> OK: a send is refused \(not_connected\)",
    r"\w+_(Resource|Device|Service)\(\w+\)\.connectUsesPorts\(\w+ on \w+\) -> OK: a send is accepted again",
    r"ApplicationManager\.start -> OK",
    r"traffic flows: \d+ message\(s\) sent after \d+ ms, counters through query -> OK",
    r"the application finished its run \(it requested stop\)",
    r"\w+_(Resource|Device|Service)\(\w+\) after its stop and start: [1-9]\d* message\(s\) on its connections "
    r"during the run, started true",
    r"ApplicationManager\.disconnect\(\w+\) -> OK: a send is refused \(not_connected\)",
    r"ApplicationManager\.connect\(\w+\) -> OK: a send is accepted again",
    r"ApplicationManager\.stop -> OK",
    r"run verdict of the application: (ok|none)",
    r"ApplicationManager\.releaseObject -> OK",
    r"DomainManager\.uninstallApplication\(DCE:[0-9a-f-]+\) -> OK",
    # WP-C: a device's own releaseObject sets LOCKED and unregisters it (SCA237, SCA241); with a single
    # device per manager it replaces the explicit DeviceManager.unregisterDevice step.
    r"DeviceComponent\(\w+\)\.releaseObject -> OK: adminState UNLOCKED -> LOCKED, unregistered from "
    r"DeviceManager\(\w+\)",
    r"DeviceManager\(\w+\)\.shutdown: \d+ more component\(s\) released and unregistered -> OK",
    # WP-C: the board aggregate releases its children (SCA238, SCA239) and publishes their state changes.
    r"AggregateDevice\(\w+_board_device\)\.releaseObject -> OK: \d+ child device\(s\) released and removed, all LOCKED",
    r"IDM_Channel: [1-9]\d* StateChangeEventType\(s\) from the platform devices, the last \w+_board_device "
    r"OPERATIONAL_STATE_EVENT -> DISABLED",
    r"DomainManager: managers=0, registered components=0",
    r"DomainManager\.fileMgr\.getMounts after the shutdown -> 1 mount\(s\): /domain",   # WP-E
    r"Node\.halt: links released -> OK",
    r"heap after the freeze point: 0 violation\(s\)",
]


def demo_case(tmp_path_factory, model, label):
    if not model.is_file():
        pytest.skip(f"{model.parent.name} does not exist")
    files = plan_files(model, "host_linux")      # skips when the adapter layer cannot plan this model
    assert "framework/demo/sca_demo.cpp" in files
    built = build_demo(tmp_path_factory.mktemp(label), model, "host_linux", strict=True)
    built["ir"] = load_ir(model, "host_linux")
    built["files"] = files
    return built


@pytest.fixture(scope="module")
def ref(tmp_path_factory):
    return demo_case(tmp_path_factory, REF_MODEL, "fw_ref")


@pytest.fixture(scope="module")
def showcase(tmp_path_factory):
    return demo_case(tmp_path_factory, SHOWCASE_MODEL, "fw_showcase")


def assert_sequence(lines: list[str]) -> list[tuple[int, str, bool]]:
    found = steps(lines)
    assert [n for n, _t, _ok in found] == list(range(1, len(found) + 1)), "step numbers must count from 1"
    failed = [f"[{n}] {title}" for n, title, ok in found if not ok]
    assert not failed, "failed steps:\n" + "\n".join(failed) + "\n\n" + "\n".join(lines[-60:])
    position = 0
    for pattern in SEQUENCE:
        while position < len(found) and not re.search(pattern, found[position][1]):
            position += 1
        assert position < len(found), f"no step matches {pattern!r} after the previous ones:\n" + "\n".join(
            f"[{n}] {title}" for n, title, _ok in found)
        position += 1
    return found


def assert_complete_run(built: dict) -> list[str]:
    code, lines, result = run_demo(built["exe"])
    found = assert_sequence(lines)
    assert code == 0, "\n".join(lines[-40:])
    assert result["status"] == "ok" and result["failed"] == 0 and result["failed_step"] == ""
    assert result["steps"] == len(found)
    assert result["connection_switch"] == "ok"
    assert result["verdict"] in ("ok", "none"), "the components' own verdict of the run (wf_app_report_result)"
    assert any(re.search(r"run verdict of the application: (ok|none)", title) and ok for _n, title, ok in found)
    assert result["heap_guard"] is True, "the strict build must run with the heap guard"
    assert result["heap_violations"] == 0
    # Without --quiet every runtime call the facade made is traced; the order is the SCA order.
    ir = built["ir"]
    devices = [i["id"] for i in ir["instances"] if i["kind"] != "application"]
    applications = [i["id"] for i in ir["instances"] if i["kind"] == "application"]
    text = "\n".join(lines)
    first_create = text.index("ApplicationFactory.create(")
    for device in devices:
        assert text.index(f"registerDevice({device})") < first_create, f"{device} is registered before create()"
    for instance in applications:
        # FIX-SCA S-13 (SCA77, SCA387): the deployed identifier is "<componentinstantiation id>:<application name>".
        assert re.search(rf"deployed MANAGEABLE_APPLICATION_COMPONENT {instance}:\w+ \([\w.]+\.spd\.xml\): initialized", text)
    return lines


def assert_failure_path(built: dict, instance: str, before: list[str]) -> None:
    code, lines, result = run_demo(built["exe"], "--quiet", "--fail-initialize", instance)
    assert code == 1, "a failed create() must end in exit code 1:\n" + "\n".join(lines[-30:])
    found = steps(lines)
    failed = [title for _n, title, ok in found if not ok]
    assert len(failed) == 1 and "ApplicationFactory.create(" in failed[0] and "CREATE_APPLICATION_ERROR" in failed[0], failed
    assert result["status"] == "failed" and result["failed"] == 1
    assert result["failed_step"] == "ApplicationFactory.create"
    assert result["rollback"] == "verified"
    assert result["heap_violations"] == 0
    text = "\n".join(lines)
    assert re.search(rf"reason: initialize {instance}: LifeCycle::initialize failed", text)
    assert "released in reverse order" in text
    # What was initialised before the failing component is released again, and so is the one that failed.
    for name in before + [instance]:
        assert re.search(rf"^\s+{name}: released$", text, re.M), f"{name} is not reported as released:\n{text}"
    titles = [title for _n, title, _ok in found]
    assert any(t.startswith("create() rollback: no application, components released, capacity returned") for t in titles)
    # The domain is still taken down in order after the failure.
    for pattern in (r"DomainManager\.uninstallApplication", r"DeviceManager\(\w+\)\.shutdown", r"Node\.halt"):
        assert any(re.search(pattern, t) for t in titles), pattern
    assert not any("ApplicationManager.start" in t for t in titles), "nothing may be started after a failed create()"


def adapter_classes(built: dict) -> dict[str, str]:
    """instance -> adapter class, as sca_demo.cpp lists them (the process's <process>_ScaAssembly)."""
    rows = re.findall(r'^    \{"(\w+)", "(\w+)"\},$', built["files"]["framework/demo/sca_demo.cpp"], re.M)
    assert rows, "sca_demo.cpp names no adapter"
    return dict(rows)


def assert_drives_the_adapters(built: dict) -> None:
    """Review 04, B1: sca_demo links the per-component adapters and calls every one of them through the CF
    base classes, and each of those calls is a step that is ok."""
    classes = adapter_classes(built)
    sca_symbols(built["exe"])   # skips when nm is missing
    symbols = subprocess.run(["nm", "-C", str(built["exe"])], capture_output=True, text=True,
                             timeout=120).stdout.splitlines()
    text = "\n".join(symbols)
    adapters = [line for line in symbols if re.search(r"_Resource::|wf_sca::ApplicationManager::", line)]
    assert adapters, "nm -C sca_demo | grep -e _Resource:: -e wf_sca::ApplicationManager:: counts nothing"
    for name in ("wf_sca::ApplicationManager::getComponents", "wf_sca::Resource::query", "wf_sca::Resource::configure",
                 "wf_sca::Resource::runTest", "wf_sca::Resource::start", "wf_sca::Resource::stop",
                 "wf_sca::Resource::disconnectPorts", "wf_sca::Resource::connectUsesPorts"):
        assert name in text, f"{name} is not linked into sca_demo"
    for cls in set(classes.values()):
        # <C>_Device / <C>_Service construct inline over <C>_Resource: their vtable is what is linked.
        base = re.sub(r"_(Device|Service)$", "_Resource", cls)
        assert f"{base}::{base}(" in text, f"the constructor of {base} is not linked into sca_demo"
        assert f"vtable for {cls}" in text, f"{cls} is not linked into sca_demo"
    assert re.search(r"\w+_ScaAssembly::\w+_ScaAssembly\(", text), "the process assembly of adapters is not linked"

    code, lines, result = run_demo(built["exe"])
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-60:])
    found = assert_sequence(lines)
    titles = [title for _n, title, _ok in found]
    # FIX-SCA S-13: CF::ComponentIdentifier::identifier is "<componentinstantiation id>:<create() name>"
    # for an application component (SCA77) and the DCD componentinstantiation id for a device (SCA442).
    app_name = next(m.group(1) for t in titles if (m := re.match(r"ApplicationFactory\.create\((\w+)\) -> OK", t)))
    kinds = {i["id"]: i["kind"] for i in built["ir"]["instances"]}
    for instance, cls in classes.items():
        mine = [t for t in titles if t.startswith(f"{cls}({instance})")]
        expected = f"{instance}:{app_name}" if kinds.get(instance) == "application" else instance
        assert any(t == f"{cls}({instance}).identifier -> {expected}" for t in mine), mine
        assert any(re.match(rf"{cls}\({instance}\)\.query\(all properties\) -> OK: [1-9]\d* value", t) for t in mine), mine
        assert any(re.match(rf"{cls}\({instance}\)\.configure(\(\w+\) with its current value -> OK, query -> OK, "
                            r"value unchanged|: the component has no property of kind configure)", t) for t in mine), mine
        assert any(t == f"{cls}({instance}).runTest(1) -> OK (self check)" for t in mine), mine
        assert any(t == f"{cls}({instance}).runTest(99) -> UNKNOWN_TEST (not declared)" for t in mine), mine
    restarted = [t for t in titles if re.search(r"\)\.(start|stop) -> OK: started", t)]
    assert len(restarted) == 3, restarted
    # Each adapter step is numbered like the facade's: the count went up by at least 4 per component + 6.
    assert result["steps"] == len(found) >= 22 + 4 * len(classes) + 6


# --------------------------------------------------------------------------- reference waveform

def test_ref_demo_is_built_by_wf_build(ref):
    assert ref["exe"] == ref["build"] / "sca" / "framework" / "sca_demo"
    state = json.loads((ref["build"] / "wf-build.json").read_text())
    assert state["strict"] is True and state["exit_code"] == 0
    log = (ref["build"] / "wf-build-host.log").read_text()
    mine = [line for line in log.splitlines() if "warning:" in line and "/sca/framework/" in line]
    assert not mine, "the facade must build without warnings:\n" + "\n".join(mine)


def sca_symbols(exe) -> list[str]:
    """`nm -C <exe> | grep -i "wf_sca\\|CF::"`: the facade and the CF interfaces linked into the program."""
    if shutil.which("nm") is None:
        pytest.skip("nm is not installed")
    proc = subprocess.run(["nm", "-C", str(exe)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    return [line for line in proc.stdout.splitlines() if re.search(r"wf_sca|CF::", line, re.I)]


def assert_runs_through_sca(built: dict) -> None:
    symbols = sca_symbols(built["exe"])
    assert symbols, "sca_demo holds no wf_sca or CF:: symbol: the waveform would not be driven through SCA"
    text = "\n".join(symbols)
    for name in ("wf_sca::framework::DomainManager::installApplication", "wf_sca::framework::ApplicationFactory::create",
                 "wf_sca::framework::Application::start", "wf_sca::framework::Application::releaseObject",
                 "wf_sca::framework::DeviceManager::registerDevice"):
        assert name in text, f"{name} is not linked into sca_demo"
    assert re.search(r"\bCF::\w+", text), "no CF:: symbol in sca_demo"


def test_ref_demo_contains_the_sca_symbols(ref):
    assert_runs_through_sca(ref)


def test_ref_demo_drives_the_component_adapters(ref):
    assert_drives_the_adapters(ref)


def test_ref_complete_sequence(ref):
    lines = assert_complete_run(ref)
    text = "\n".join(lines)
    assert "model RefWaveform, deployment host_linux" in text
    # Traffic was read through query: the counters of the three components moved.
    for counter in ("phy.loop_count", "app.pdus_ok", "mac.slots"):
        values = [int(v) for v in re.findall(rf"^\s+{re.escape(counter)}\s+= (\d+)$", text, re.M)]
        assert len(values) >= 2 and values[-1] > 0, f"{counter}: {values}"
    assert "ApplicationManager.disconnect(c_app_mac)" in text


def test_ref_sequence_is_repeatable(ref):
    for _ in range(3):
        code, lines, result = run_demo(ref["exe"], "--quiet")
        assert code == 0 and result["status"] == "ok", "\n".join(lines[-30:])
        assert_sequence(lines)


def test_ref_other_connection(ref):
    code, lines, result = run_demo(ref["exe"], "--quiet", "--connection", "c_mac_phy")
    assert code == 0 and result["connection_switch"] == "ok", "\n".join(lines[-30:])
    assert any("ApplicationManager.disconnect(c_mac_phy) -> OK" in line for line in lines)


def test_ref_unknown_connection_is_a_failed_step(ref):
    code, lines, result = run_demo(ref["exe"], "--quiet", "--connection", "no_such_connection")
    assert code == 1 and result["status"] == "failed" and result["connection_switch"] == "failed"
    assert any("ApplicationManager.disconnect(no_such_connection)" in title and not ok for _n, title, ok in steps(lines))
    # The run still ends in order.
    assert any("Node.halt" in title and ok for _n, title, ok in steps(lines))


def test_ref_create_failure_releases_what_was_initialised(ref):
    # Start order of the application components is app, mac: app is initialised when mac fails.
    assert_failure_path(ref, "mac", before=["app"])


def test_ref_create_failure_of_the_first_component(ref):
    assert_failure_path(ref, "app", before=[])


def test_ref_bad_arguments(ref):
    proc = subprocess.run([str(ref["exe"]), "--no-such-option"], capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0 and "usage: sca_demo" in proc.stdout + proc.stderr
    code, lines, result = run_demo(ref["exe"], "--quiet", "--fail-initialize", "no_such_instance")
    assert code == 1 and result["status"] == "failed"


def test_ref_demo_as_ctest(ref):
    """Opt-in registration: the sequence, the failure path (which must fail) and the symbol count."""
    build = ref["build"]
    proc = subprocess.run(["cmake", "-DWF_SCA_DEMO_CTEST=ON", str(build)], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    try:
        proc = subprocess.run(["ctest", "--test-dir", str(build), "-R", "sca_demo", "--timeout", "120"],
                              capture_output=True, text=True, timeout=400)
        assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
        assert "100% tests passed, 0 tests failed out of 3" in proc.stdout, proc.stdout[-2000:]
    finally:
        subprocess.run(["cmake", "-DWF_SCA_DEMO_CTEST=OFF", str(build)], capture_output=True, text=True, timeout=300)


# --------------------------------------------------------------------------- SCA showcase

def test_showcase_demo_contains_the_sca_symbols(showcase):
    assert_runs_through_sca(showcase)


def test_showcase_demo_drives_the_component_adapters(showcase):
    assert_drives_the_adapters(showcase)
    # The restarted component is an application component, not the assembly controller.
    code, lines, _result = run_demo(showcase["exe"], "--quiet")
    assert code == 0
    restarted = {m.group(1) for line in lines for m in [re.search(r"\w+_Resource\((\w+)\)\.stop -> OK", line)] if m}
    controller = next(m.group(1) for line in lines for m in [re.search(r"assembly controller (\w+)", line)] if m)
    assert len(restarted) == 1 and controller not in restarted, (restarted, controller)


def test_showcase_complete_sequence(showcase):
    lines = assert_complete_run(showcase)
    text = "\n".join(lines)
    ir = showcase["ir"]
    assert f"model {ir['model_id']}, deployment host_linux" in text
    # create() allocated device capacity from the allocation-kind properties of the model.
    tables = showcase["files"]["framework/src/framework_tables.cpp"]
    capacities = re.findall(r'^\s+\{"(\w+)", "(\w+)", UINT64_C\((\d+)\)', tables, re.M)
    for device, prop, amount in capacities:
        assert re.search(rf"capacity {device}\.{prop}: {amount} allocated, usage (ACTIVE|BUSY)", text), \
            f"no allocation of {device}.{prop} in the log"
    if capacities:
        assert "capacity returned" in text


def test_showcase_create_failure(showcase):
    applications = [i["id"] for i in showcase["ir"]["instances"] if i["kind"] == "application"]
    order = [i for i in showcase["ir"]["start_order"] if i in applications] or applications
    assert_failure_path(showcase, order[-1], before=order[:-1])


def test_showcase_live_switch(showcase):
    """The showcase tolerates refused sends, so the connection can be switched under traffic."""
    code, lines, result = run_demo(showcase["exe"], "--quiet", "--live-switch")
    assert code == 0 and result["status"] == "ok" and result["connection_switch"] == "ok", "\n".join(lines[-40:])
    assert any(re.search(r"disconnect\(\w+\) -> OK: \d+ sent, \d+ refused in 50 ms", line) for line in lines)


@pytest.mark.parametrize("which", ["ref", "showcase"])
def test_no_event_channel_connection_step(which, request):
    """SCA-REST: a model without event_channel connections says so in a step (SCA88 has nothing to make)."""
    code, lines, result = run_demo(request.getfixturevalue(which)["exe"], "--quiet")
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-40:])
    assert any(ok and title.startswith("create: no event-channel connection in the SAD or DCDs")
               for _n, title, ok in steps(lines))


@pytest.mark.parametrize("which", ["ref", "showcase"])
def test_platform_devices_deployed_with_exec_params(which, request):
    """SCA-REST (SCA442, SCA438, SCA458, SCA299, SCA152, SCA238): the DeviceManager starts the board
    aggregate of its DCD with DEVICE_ID / COMPONENT_REGISTRY_IOR, and its platform component factory
    creates the executable device (the board's child) with DEVICE_ID / Composite_DEVICE_IOR, before the
    model's devices; they are in registeredDevices; deployondevice holds; shutdown releases the board."""
    built = request.getfixturevalue(which)
    code, lines, result = run_demo(built["exe"])   # not --quiet: the trace lines are checked too
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-40:])
    found = steps(lines)
    titles = [title for _n, title, ok in found if ok]
    assert all(ok for _n, _t, ok in found)
    board = next(t for t in titles if re.match(r"DeviceManager\(\w+\) deploys AggregateDevice \w+_board_device with 2 "
                                                r"exec param\(s\) -> identifier \w+_board_device, no parent, registered$", t))
    child = next(t for t in titles if re.match(r"DeviceManager\(\w+\) deploys ExecutableDevice (\w+)_executable_device "
                                                r"through PlatformComponentFactory \1_platform_component_factory: 2 "
                                                r"qualifier\(s\) -> identifier \1_executable_device, child of the board "
                                                r"\(Composite_DEVICE_IOR\), registered$", t))
    model_device = next(t for t in titles if re.match(r"DeviceManager\(\w+\)\.registerDevice\(\w+\) -> OK", t))
    assert titles.index(board) < titles.index(child) < titles.index(model_device)
    params = [line.strip() for line in lines if line.strip().startswith("exec params of ")]
    assert any("COMPONENT_REGISTRY_IOR=wfref:ComponentRegistry:" in p and "COMPOSITE_DEVICE_IOR=-" in p
               and re.search(r"DEVICE_ID=\w+_board_device", p) for p in params), params
    qualifiers = [line.strip() for line in lines if line.strip().startswith("createComponent qualifiers of ")]
    assert any("Composite_DEVICE_IOR=wfref:AggregateDevice:" in q and "COMPONENT_REGISTRY_IOR=-" in q
               and "DEVICE_ID=apu_executable_device" in q for q in qualifiers), qualifiers
    assert any(re.match(r"platform: 1 executable device\(s\) without a DCD started with DEVICE_ID and "
                        r"COMPOSITE_DEVICE_IOR, registered nowhere -> OK", t) for t in titles)
    registered = next(t for t in titles if ".registeredDevices -> " in t)
    names = registered.split(": ", 1)[1].split(", ")
    assert names[:2] == [n for n in names if n.endswith(("_board_device", "_executable_device"))]
    assert any(n.endswith("_board_device") for n in names) and "apu_executable_device" in names
    assert any(re.match(r"\w+ deployondevice apu_executable_device: deployed and registered before \w+$", t)
               for t in titles)
    assert any(t.startswith("AggregateDevice(") and t.endswith("all LOCKED (by its DeviceManager's shutdown, SCA152)")
               for t in titles)
    assert result["heap_violations"] == 0
    # SCA-REST: the platform component factory of the DCD (SCA449, SCA438, SCA416)
    factory = next(t for t in titles if re.match(r"DeviceManager\(\w+\) deploys PlatformComponentFactory "
                                                 r"apu_platform_component_factory with COMPONENT_IDENTIFIER and "
                                                 r"COMPONENT_REGISTRY_IOR -> identifier apu_platform_component_factory, "
                                                 r"registered as PLATFORM_COMPONENT_FACTORY_COMPONENT$", t))
    created = next(t for t in titles if re.match(r"PlatformComponentFactory\(apu_platform_component_factory\) created "
                                                 r"(\d+) of \1 component\(s\) its componentfactoryrefs name \(board's "
                                                 r"child at deployPlatformDevices, the model's at registerDevice\): "
                                                 r"apu_executable_device, \w+", t))
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory).createComponent refused: "
                            "application component") for t in titles)
    assert "PlatformComponentFactory(apu_platform_component_factory).createComponent(apu_executable_device) refused: " \
           "no Composite_DEVICE_IOR, unknown aggregate, both spellings, other DEVICE_ID, SERVICE_NAME, undeclared " \
           "qualifier; again: created already (SCA438)" in titles
    assert any(t.startswith("PlatformComponentFactory.execute refused: no COMPONENT_IDENTIFIER") for t in titles)
    released = "PlatformComponentFactory(apu_platform_component_factory) released by DeviceManager shutdown: " \
               "unregistered, createComponent refused"
    assert titles.index(factory) < titles.index(created) < titles.index(released)
    trace = [line.strip() for line in lines]
    started = trace.index("- execute apu_platform_component_factory: ok (platform component factory (COMPONENT_IDENTIFIER, "
                          "COMPONENT_REGISTRY_IOR))")
    made = trace.index("- createComponent apu_executable_device: ok (apu_platform_component_factory)")
    assert started < made < trace.index(next(x for x in trace if re.match(
        r"- createComponent (?!apu_executable_device)\w+: ok \(apu_platform_component_factory\)", x)))


# ---- WP-D: deployment plan checks of create() (SCA68, SCA71, SCA575) and the plan verifier ----
def plan_step_lines(built) -> tuple[list[str], dict]:
    code, lines, result = run_demo(built["exe"], "--quiet")
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-40:])
    return lines, result


def test_showcase_create_refuses_a_device_whose_capacity_is_too_small(showcase):
    lines, _result = plan_step_lines(showcase)
    text = "\n".join(lines)
    assert re.search(r"ApplicationFactory\.create\(deploymentDependencies radio\.tx_channels=3\) -> "
                     r"CREATE_APPLICATION_ERROR: capacity 2 too small\s+OK", text), text[-3000:]
    assert "device radio is too small: tx_channels capacity 2, the application asks 3 (SCA71); nothing was allocated" in text
    assert re.search(r"ApplicationFactory\.create\(executionAffinity \w+ -> core \d+\) -> "
                     r"CREATE_APPLICATION_REQUEST_ERROR: not the model's\s+OK", text)
    assert re.search(r"executionAffinityAssignments equal to the model: \d+ accepted \(SCA575\)\s+OK", text)
    assert re.search(r"deviceAssignment \w+ -> radio \(the model's\): accepted \(SCA68\)\s+OK", text)
    # the real create() still succeeds afterwards, with the capacity of the model
    assert re.search(r"capacity radio\.tx_channels: 2 allocated", text)


def test_ref_create_refuses_a_device_assignment_without_a_matching_property(ref):
    lines, _result = plan_step_lines(ref)
    text = "\n".join(lines)
    assert re.search(r"ApplicationFactory\.create\(deviceAssignment app -> phy\) -> "
                     r"CREATE_APPLICATION_REQUEST_ERROR: no matching property\s+OK", text), text[-3000:]
    assert "device phy does not provide an allocation property that app requires (SCA68)" in text


@pytest.mark.parametrize("which", ["ref", "showcase"])
def test_deployment_plan_verifier_on_the_built_program(which, request):
    built = request.getfixturevalue(which)
    dumps = [p for p in built["build"].rglob("wf_sca_plan_dump") if p.is_file()]
    assert len(dumps) == 1, dumps
    gen = built["out"] / "gen" / "sca"
    proc = subprocess.run([sys.executable, "-I", str(gen / "framework/tests/verify_deployment_plan.py"), "--dump",
                           str(dumps[0]), "--descriptors", str(gen)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert '"status": "ok"' in proc.stdout
