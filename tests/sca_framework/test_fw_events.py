"""WP-B: events and logging in the framework facade.

Generation checks (fast) and one strict build of examples/sca_showcase whose `sca_demo` must show
the event channels (IDM_Channel, ODM_Channel), the standard events, the log records of create()
(ADMINISTRATIVE_EVENT on success, FAILURE_ALARM on failure) and PRODUCER_LOG_LEVEL, with no heap
use after the freeze point.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from fw_support import SHOWCASE_MODEL, build_demo, by_suffix, plan_files, run_demo, steps, write_tree

# Text that only the official SCA 4.1 IDL files carry; the WaveForge IDL is written anew.
OFFICIAL_MARKERS = ("RELEASE STATEMENT", "UNLIMITED RIGHTS", "Distribution Statement", "JTNC Standard")


@pytest.fixture(scope="module")
def files():
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    return plan_files(SHOWCASE_MODEL, "host_linux")


def test_event_files_are_generated(files):
    for rel in ("framework/include/wf_sca/Events.hpp", "framework/src/Events.cpp",
                "framework/idl/CF_StandardEvent.idl", "framework/idl/CosEventComm.idl",
                "framework/demo/sca_demo_events.inc"):
        assert rel in files, rel
    assert "src/Events.cpp" in files["framework/CMakeLists.txt"]
    header = files["framework/include/wf_sca/Events.hpp"]
    for name in ("StateChangeCategoryType", "StateChangeType", "StateChangeEventType", "ComponentChangeType",
                 "ComponentChangeEventType", "class PushConsumer", "class PushSupplier", "class EventProducer"):
        assert name in header, name
    framework = files["framework/src/Framework.cpp"]
    assert "events::connectConsumer" in framework and "events::applicationCreated" in framework
    assert "events::applicationCreateFailed" in framework


def test_idl_is_written_for_waveforge(files):
    standard = files["framework/idl/CF_StandardEvent.idl"]
    cos = files["framework/idl/CosEventComm.idl"]
    for text in (standard, cos):
        assert "Written for WaveForge" in text
        for marker in OFFICIAL_MARKERS:
            assert marker not in text
    for name in ("enum StateChangeCategoryType", "enum StateChangeType", "struct StateChangeEventType",
                 "enum ComponentChangeType", "struct ComponentChangeEventType"):
        assert name in standard, name
    assert "interface PushConsumer" in cos and "interface PushSupplier" in cos
    framework_idl = files["framework/idl/CF_framework.idl"]
    assert "Realised by DomainManager of the facade over the static channels" in framework_idl


def _omniidl():
    exe = shutil.which("omniidl")
    if exe is None:
        return None
    for command in ([exe], ["python3.12", exe]):
        if shutil.which(command[0]) is None:
            continue
        try:
            if subprocess.run([*command, "-V"], capture_output=True, text=True, timeout=30).returncode == 0:
                return command
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def test_event_idl_compiles_with_omniidl(files, tmp_path):
    command = _omniidl()
    if command is None:
        pytest.skip("omniidl is not installed (or does not start)")
    root = write_tree({rel: t for rel, t in files.items() if rel.endswith(".idl")}, tmp_path / "sca")
    out = tmp_path / "stubs"
    out.mkdir()
    for name in ("CF_StandardEvent.idl", "CosEventComm.idl"):
        proc = subprocess.run([*command, "-bcxx", f"-C{out}", f"-I{root / 'idl'}", f"-I{root / 'framework/idl'}",
                               str(root / "framework/idl" / name)], capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_descriptors_state_the_event_and_log_facilities(files):
    (_rel, dmd), = by_suffix({k: v for k, v in files.items() if "/" not in k}, ".dmd.xml").items()
    root = ET.fromstring(dmd)
    assert root.get("event_channel") == "true" and root.get("log_producer") == "true"
    dcds = by_suffix({k: v for k, v in files.items() if "/" not in k}, ".dcd.xml")
    assert dcds
    for rel, text in dcds.items():
        dcd = ET.fromstring(text)
        assert dcd.get("log_capable") == "true" and dcd.get("log_producer") == "true", rel


# --------------------------------------------------------------------------- the demo
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    plan_files(SHOWCASE_MODEL, "host_linux")
    return build_demo(tmp_path_factory.mktemp("fw_events"), SHOWCASE_MODEL, "host_linux", strict=True)


WPB_STEPS = [
    r"DomainManager\.registerWithEventChannel\(sca_demo, IDM_Channel\) -> OK, again -> ALREADY_CONNECTED, "
    r"NO_Channel -> INVALID_EVENT_CHANNEL_NAME",
    r"DomainManager\.registerWithEventChannel\(sca_demo_odm, ODM_Channel\) -> OK",
    r"create\(\): ODM_Channel ComponentChangeEventType ADDED \w+, log ADMINISTRATIVE_EVENT records of the factory: 1",
    r"adminState of radio set LOCKED: IDM_Channel delivered 1 StateChangeEventType \(ADMINISTRATIVE_STATE_EVENT, "
    r"UNLOCKED -> (LOCKED|SHUTTING_DOWN)\)",
    r"PRODUCER_LOG_LEVEL of \w+ = \[FAILURE_ALARM\]: ADMINISTRATIVE_EVENT dropped; = 1\.\.9: ok",
    r"releaseObject: ODM_Channel ComponentChangeEventType REMOVED \w+",
    r"DomainManager\.unregisterFromEventChannel\(sca_demo, IDM_Channel\) -> OK, again -> NOT_CONNECTED",
    r"log service: \d+ record\(s\), [1-9]\d* ADMINISTRATIVE_EVENT",
]


def test_demo_shows_events_and_log_records(built):
    _code, lines, result = run_demo(built["exe"], "--quiet")
    found = steps(lines)
    position = 0
    for pattern in WPB_STEPS:
        while position < len(found) and not re.search(pattern, found[position][1]):
            position += 1
        assert position < len(found), f"no step matches {pattern!r} in order:\n" + "\n".join(
            f"[{n}] {t} {'OK' if ok else 'FAILED'}" for n, t, ok in found)
        assert found[position][2], f"step failed: {found[position][1]}"
        position += 1
    assert result["heap_guard"] is True and result["heap_violations"] == 0


def test_failed_create_writes_a_failure_alarm(built):
    code, lines, result = run_demo(built["exe"], "--quiet", "--fail-initialize", "modem")
    assert code == 1
    found = steps(lines)
    alarm = [(t, ok) for _n, t, ok in found if t.startswith("create() failure:")]
    assert len(alarm) == 1 and alarm[0][1], alarm
    assert re.search(r"[1-9]\d* FAILURE_ALARM log record\(s\) of the factory, last: create failed in initialize "
                     r"\(modem\)", alarm[0][0])
    assert result["heap_violations"] == 0
