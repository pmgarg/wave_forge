"""SCA-REST: event-channel connections of the domain profile (gap row 56; SCA 4.1 3.1.3.3.2.2.3, SCA88, SCA89).

A model connection of class `event` with `event_channel` is written as two connectinterface
halves (`<id>.supplier` in the descriptor of the producer, `<id>.consumer` in the descriptor of
the consumer) whose other end is `domainfinder type="eventchannel"`. The facade reads the halves
back from the SAD and DCDs, makes them in create() (creating a missing channel) and breaks them in
releaseObject().

The model used is examples/transceiver_loopback with standard "sca" and two of its event
connections routed through channels: c_events through a new channel (created by create()) and
c_errors through IDM_Channel. c_gain stays a point-to-point event connection.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from fw_support import REF_MODEL, REPO, SHOWCASE_MODEL, build_demo, need_build_tools, run_demo, steps
from wf import compiler
from wf.generators import sca

HERE = Path(__file__).resolve().parent
XCVR = REPO / "examples" / "transceiver_loopback"
NEW_CHANNEL = "XcvrEventChannel"


def variant(root: Path, channels: dict[str, str] | None = None, edit=None) -> Path:
    """A copy of the transceiver example (model and user code) with SCA standard and event channels."""
    if not (XCVR / "model.json").is_file():
        pytest.skip("examples/transceiver_loopback does not exist")
    target = root / "xcvr_events"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(XCVR, target)
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    model["standard"] = json.loads(SHOWCASE_MODEL.read_text(encoding="utf-8"))["standard"]
    channels = {"c_events": NEW_CHANNEL, "c_errors": "IDM_Channel"} if channels is None else channels
    for conn in model["assembly"]["connections"]:
        if conn["id"] in channels:
            conn["event_channel"] = channels[conn["id"]]
    if edit is not None:
        edit(model)
    (target / "model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
    return target / "model.json"


def plan(model: Path, deployment: str = "host_linux") -> dict[str, str]:
    ir, diags = compiler.compile_file(model, deployment)
    assert ir is not None, [d.format() for d in diags.items]
    return {a.path[len("gen/sca/"):]: a.content for a in sca.plan(ir)}


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    return plan(variant(tmp_path_factory.mktemp("ev_plan")))


def connects(text: str) -> dict[str, ET.Element]:
    root = ET.fromstring(text.encode("utf-8"))
    return {ci.get("id"): ci for ci in root.iter("connectinterface")}


def one(files: dict[str, str], suffix: str) -> str:
    found = [t for rel, t in files.items() if rel.endswith(suffix) and "/" not in rel]
    assert len(found) == 1, suffix
    return found[0]


# --------------------------------------------------------------------------- descriptors

def test_sad_has_the_consumer_halves(files):
    sad = connects(one(files, ".sad.xml"))
    assert "c_events" not in sad and "c_errors" not in sad, "a channel connection is not also point-to-point"
    assert "c_gain" in sad, "an event connection without event_channel stays point-to-point"
    for cid, channel, port in (("c_events", NEW_CHANNEL, "events"), ("c_errors", "IDM_Channel", "errors")):
        half = sad[f"{cid}.consumer"]
        uses, provides = half.find("usesport"), half.find("providesport")
        finder = uses.find("domainfinder")
        assert finder is not None and finder.get("type") == "eventchannel" and finder.get("name") == channel
        assert uses.findtext("identifier") == channel
        assert provides.findtext("identifier") == port
        assert provides.find("componentinstantiationref").get("refid") == "app"
    assert not [i for i in sad if i.endswith(".supplier")], "the producer is a device: its half is in the DCD"


def test_dcd_has_the_supplier_halves(files):
    dcd = connects(one(files, ".dcd.xml"))
    for cid, channel, port in (("c_events", NEW_CHANNEL, "events"), ("c_errors", "IDM_Channel", "errors")):
        half = dcd[f"{cid}.supplier"]
        uses, provides = half.find("usesport"), half.find("providesport")
        assert uses.findtext("identifier") == port and uses.find("componentinstantiationref").get("refid") == "xcvr"
        finder = provides.find("domainfinder")
        assert finder.get("type") == "eventchannel" and finder.get("name") == channel
        assert provides.findtext("identifier") == channel
    assert not [i for i in dcd if i.endswith(".consumer")]


def test_both_halves_in_the_sad_when_both_ends_are_application_components(tmp_path):
    """Producer and consumer both in the SAD: both halves there, ids unique."""
    from wf.generators.sca import event_connections
    from wf.generators.sca.common import View
    ir, _diags = compiler.compile_file(variant(tmp_path), "host_linux")
    assert ir is not None
    view = View(ir)
    view.placed_in["xcvr"] = "sad"   # as if the transceiver were an application component
    halves = event_connections.halves(view, "sad")
    ids = [h["id"] for h in halves]
    assert ids == ["c_events.supplier", "c_events.consumer", "c_errors.supplier", "c_errors.consumer"]
    assert event_connections.halves(view, "apu") == []


def test_descriptors_are_valid_against_the_official_dtds(files):
    from test_fw_descriptors import load_dtd
    checked = 0
    for suffix, name in ((".sad.xml", "softwareassembly.4.1.dtd"), (".dcd.xml", "deviceconfiguration.4.1.dtd")):
        etree, dtd = load_dtd(name)
        for rel, content in files.items():
            if rel.endswith(suffix) and "/" not in rel:
                doc = etree.fromstring(content.encode("utf-8"))
                assert dtd.validate(doc), f"{rel}: " + "; ".join(str(e) for e in dtd.error_log.filter_from_errors())
                checked += 1
    assert checked >= 2
    # Not vacuous: the DTD refuses a finder type it does not list.
    etree, dtd = load_dtd("softwareassembly.4.1.dtd")
    bad = one(files, ".sad.xml").replace('type="eventchannel"', 'type="event_channel"', 1)
    assert not dtd.validate(etree.fromstring(bad.encode("utf-8")))


def test_table_is_read_back_from_the_descriptors(files):
    src = files["framework/src/EventConnections.cpp"]
    rows = re.findall(r'\{"([\w.]+)", Role::(SUPPLIER|CONSUMER), "(\w+)", "(\w+)", "(\w+)", "([\w.]+)", (true|false)\}', src)
    got = {(r[0], r[1], r[2], r[3], r[4], r[6]) for r in rows}
    assert got == {("c_events.consumer", "CONSUMER", NEW_CHANNEL, "app", "events", "true"),
                   ("c_errors.consumer", "CONSUMER", "IDM_Channel", "app", "errors", "true"),
                   ("c_events.supplier", "SUPPLIER", NEW_CHANNEL, "xcvr", "events", "true"),
                   ("c_errors.supplier", "SUPPLIER", "IDM_Channel", "xcvr", "errors", "true")}
    descriptors = {r[5] for r in rows}
    assert any(d.endswith(".sad.xml") for d in descriptors) and any(d.endswith(".dcd.xml") for d in descriptors)
    assert "src/EventConnections.cpp" in files["framework/CMakeLists.txt"]
    assert "eventconn::connectAll" in files["framework/src/Framework.cpp"]
    assert "eventconn::disconnectAll" in files["framework/src/Framework.cpp"]


def test_halves_of_another_process_are_not_local(tmp_path):
    """host_split: the transceiver runs in the RTOS process; its supplier halves are in the table
    but not made by this process's create()."""
    files = plan(variant(tmp_path), "host_split")
    src = files["framework/src/EventConnections.cpp"]
    assert re.search(r'"c_events\.supplier", Role::SUPPLIER, "XcvrEventChannel", "xcvr", "events", "[\w.]+", false', src)
    assert re.search(r'"c_events\.consumer", Role::CONSUMER, "XcvrEventChannel", "app", "events", "[\w.]+", true', src)


@pytest.mark.parametrize("model", [REF_MODEL, SHOWCASE_MODEL], ids=["ref_waveform", "sca_showcase"])
def test_models_without_channels_have_an_empty_table(model):
    files = plan(model)
    assert "const Tables k_tables = {k_entries, 0};" in files["framework/src/EventConnections.cpp"]
    for rel, text in files.items():
        if rel.endswith((".sad.xml", ".dcd.xml")):
            assert 'type="eventchannel"' not in text


# --------------------------------------------------------------------------- model checks

def test_event_channel_needs_an_event_connection(tmp_path):
    model = variant(tmp_path, {"c_tx0": "SomeChannel"})
    ir, diags = compiler.compile_file(model, "host_linux")
    assert ir is None
    assert any("E-PORT-05" in d.format() and "event_channel" in d.format() for d in diags.items), \
        [d.format() for d in diags.items]


@pytest.mark.parametrize("name", ["bad channel", "1abc", "", "x" * 65])
def test_schema_refuses_a_bad_channel_name(tmp_path, name):
    model = variant(tmp_path, {"c_events": name})
    ir, diags = compiler.compile_file(model, "host_linux")
    assert ir is None, f"{name!r} must be refused"


def test_native_output_is_unchanged_by_the_channel(tmp_path):
    """The field only changes the SCA output: the IR connection keeps its transport and queue."""
    with_channel, _ = compiler.compile_file(variant(tmp_path), "host_linux")
    plain, _ = compiler.compile_file(variant(tmp_path / "plain", {}), "host_linux")
    a = {c["id"]: c for c in with_channel["connections"]}
    b = {c["id"]: c for c in plain["connections"]}
    assert a["c_events"]["event_channel"] == NEW_CHANNEL and "event_channel" not in b["c_events"]
    stripped = copy.deepcopy(a["c_events"])
    del stripped["event_channel"]
    assert stripped == b["c_events"]


# --------------------------------------------------------------------------- built program

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("ev_build")
    model = variant(root)
    return build_demo(root / "b", model, "host_linux", strict=True)


def test_demo_makes_and_breaks_the_channel_connections(built):
    code, lines, result = run_demo(built["exe"])
    assert code == 0 and result["status"] == "ok" and result["heap_violations"] == 0, "\n".join(lines[-40:])
    found = steps(lines)
    titles = [t for _n, t, ok in found if ok]
    made = [t for t in titles if t.startswith("create: 4 event-channel connection(s)")]
    assert made and "1 channel(s) created" in made[0] and "push reached 1/1 consumer(s)" in made[0], titles
    assert any(t.startswith("releaseObject: the event-channel connections of create() are broken") for t in titles)
    text = "\n".join(lines)
    assert f"c_events.consumer: PushConsumer app.events <- {NEW_CHANNEL} (channel created by create(), SCA89)" in text
    assert "c_errors.supplier: PushSupplier xcvr.errors -> IDM_Channel" in text
    # create(): after the port connections, before the execution contexts; releaseObject: before the ports.
    made_at = text.index("- connect event channels: ok")
    assert text.index("- connect c_gain: ok") < made_at < text.index("- start_contexts")
    broken_at = text.index("- disconnect event channels: ok")
    assert broken_at < text.index("- disconnect c_gain: ok", broken_at)


def test_generated_connect_code_failure_and_edge_cases(built, tmp_path):
    """event_conn_check.cpp against the generated EventConnections.cpp and the runtime built for it:
    a full channel table (WF_EXHAUSTED), a consumer id taken (WF_STATE), repeated connect and
    disconnect, a push reaches exactly the consumers of its channel."""
    need_build_tools()
    out = built["out"]
    gen = out / "gen" / "sca"
    runtime = sorted((out / "build").rglob("libwf_runtime.a"))
    osal = sorted((out / "build").rglob("wf_osal_posix.c.o"))
    if not runtime or not osal:
        pytest.skip("the runtime library or the POSIX OSAL object was not found in the build tree")
    exe = tmp_path / "event_conn_check"
    cmd = [shutil.which("c++") or "c++", "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic",
           "-Werror", "-O1", f"-I{gen / 'framework' / 'include'}", f"-I{REPO / 'runtime' / 'include'}",
           str(gen / "framework" / "src" / "EventConnections.cpp"), str(HERE / "event_conn_check.cpp"),
           str(runtime[0]), str(osal[0]), "-lpthread", "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    failed = [line for line in proc.stdout.splitlines() if line.endswith(" FAILED")]
    assert proc.returncode == 0 and not failed, "\n".join(failed) or proc.stdout[-3000:]
    result = json.loads(proc.stdout.splitlines()[-1][len("EVENT_CHECK_RESULT "):])
    assert result["failed"] == 0 and result["checks"] >= 20
