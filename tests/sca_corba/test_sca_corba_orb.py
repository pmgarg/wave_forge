"""sca_corba end to end: omniidl compiles the generated IDL, and a generated server and client
run the reference waveform through CORBA calls on Linux.

Every test here needs omniORB and omniidl; without them it is skipped with the reason
(see corba_support.missing_build_tools). The build is done once per session.
"""
from __future__ import annotations

import json
import re
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest

from corba_support import (REF_MODEL, SHOWCASE_MODEL, Server, build_targets, configure, generate, have_omniorb,
                           missing_build_tools, omniidl_command, run_client, steps)

REF_USER = REF_MODEL.parent / "user"
SERVER = "refwaveform_corba_server"
CLIENT = "sca_corba_client"
PDUS = 2000


@pytest.fixture(scope="module")
def corba_build(tmp_path_factory):
    """The reference waveform, deployment host_linux, generated with the default backends and
    built with the heap guard linked (WF_STRICT=ON), as `wf build --strict` does for the native process."""
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    root = tmp_path_factory.mktemp("sca_corba")
    out, build = root / "out", root / "build"
    done = generate(REF_MODEL, "host_linux", out)     # the user code of the example
    assert done.returncode == 0, done.stdout + done.stderr
    conf = configure(out, build, REF_USER, strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    assert "sca_corba: omniORB" in conf.stdout, conf.stdout[-2000:]
    made = build_targets(build, [SERVER, CLIENT])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]
    return {"root": root, "out": out, "build": build, "server": build / SERVER, "client": build / CLIENT}


def idl_files(gen: Path) -> list[Path]:
    return sorted(gen.rglob("*.idl"))


@pytest.mark.parametrize("model, deployment", [(REF_MODEL, "host_linux"), (REF_MODEL, "host_full"),
                                               (SHOWCASE_MODEL, "host_linux")])
def test_omniidl_compiles_all_generated_idl(tmp_path, model, deployment):
    cmd = omniidl_command()
    if cmd is None:
        pytest.skip("omniidl is not installed or does not run (package omniidl)")
    if not model.is_file():
        pytest.skip(f"{model} is not in this checkout")
    out = tmp_path / "out"
    done = generate(model, deployment, out, user=tmp_path / "user")
    assert done.returncode == 0, done.stdout + done.stderr
    files = idl_files(out / "gen")
    names = {f.name for f in files}
    assert "CF_base.idl" in names and "WFRemote.idl" in names and len(files) >= 5, names
    include = sorted({f.parent for f in files})
    produced = tmp_path / "cxx"
    placeholder_file = out / "gen" / "sca_corba" / "idl" / "WFPlaceholders.idl"
    placeholders = placeholder_file.read_text() if placeholder_file.is_file() else ""
    for idl in files:
        target = produced / idl.parent.name
        target.mkdir(parents=True, exist_ok=True)
        run = subprocess.run(cmd + ["-bcxx", "-Wba", "-Wbh=.hh", "-Wbs=SK.cc", "-Wbd=DynSK.cc",
                                    *[f"-I{d}" for d in include], f"-C{target}", str(idl)],
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"omniidl {idl.relative_to(out)}:\n{run.stdout}{run.stderr}"
        # No warning, except the one for an interface that gen/sca/idl declares and never defines
        # (reported to the owner of that IDL); idl/WFPlaceholders.idl must then cover it.
        for line in run.stderr.splitlines():
            known = re.search(r"Forward declared interface 'CF::(\w+)' was never fully defined", line)
            if known:
                assert f"interface {known.group(1)} {{" in placeholders, line
            else:
                assert re.fullmatch(r"omniidl: \d+ warnings?\.", line.strip()) or not line.strip(), \
                    f"omniidl warns about {idl.relative_to(out)}:\n{run.stderr}"
        stem = idl.name[:-len(".idl")]
        assert (target / f"{stem}.hh").is_file() and (target / f"{stem}SK.cc").is_file()


def test_full_scenario_2000_pdus_verified_through_corba(corba_build, tmp_path):
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server,
                            ["--set", f"app.total_pdus={PDUS}", "--expect", f"app.pdus_ok={PDUS}"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    log = steps(client.stdout)
    assert client.stdout.strip().splitlines()[-1] == "RESULT ok"
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout
    # SCA-LAST: the server ends quietly: no POA call after ORB::destroy (which re-created the ORB and
    # tried to open its endpoints again); the run made a provides port object (see below)
    assert "omniORB: " not in server.output(), server.output()

    # life cycle on the application object, in order
    order = [name for name in log if name.startswith("application.")]
    assert order == ["application.initialize", "application.start", "application.stop", "application.releaseObject"]
    # configure and query through CF::PropertySet of the component object, values in CORBA::Any
    assert log[f"configure app.total_pdus={PDUS}"][1] == f"query returns {PDUS}"
    assert log["query app"][1] == f"total_pdus={PDUS} payload_len=64 pdus_ok=0"
    # the counters, read through CORBA after the traffic
    assert log["wait for traffic"][1].startswith(f"app.pdus_ok={PDUS} after ")
    assert log["query app (counters)"][1] == f"total_pdus={PDUS} payload_len=64 pdus_ok={PDUS}"
    assert log["query phy (counters)"][1] == f"gain=1 loop_count={PDUS}"
    assert log["query mac (counters)"][1].startswith("slot_budget=8 slots=")
    # one refused request is part of every run
    name = next(n for n in log if n.startswith("configure read-only "))
    assert log[name][1].startswith("refused as expected: CF::PropertySet::InvalidConfiguration")
    # ports through CF::PortAccessor, identifiers through CF::ComponentIdentifier
    assert log["ports of mac"][1] == "provides: from_app from_phy"
    # FIX-SCA S-08: a connection made at run time (SCA7) with the WFRemote::ProvidesPort reference of
    # app.rx: app.tx leaves c_app_mac for it, the refusals carry the errorCode values of SCA 4.1
    # section 3.1.3.2.1.2.3.6, and c_app_mac is connected again before the start (all PDUs arrive).
    runtime = [name for name in log if "wf_rt_app_tx" in name or name.startswith("provides port object")
               or name.endswith("was not made (SCA519)") or name.startswith(("disconnect c_app_mac", "connect c_app_mac"))]
    assert runtime == [
        "provides port object app.rx",
        "connect wf_rt_app_tx while c_app_mac holds the port",
        "disconnect c_app_mac at app.tx",
        "connect wf_rt_app_tx with a reference that is not a port",
        "connect wf_rt_app_tx to a port of another interface",
        "connect wf_rt_app_tx and an unknown port at once (none made)",
        "wf_rt_app_tx was not made (SCA519)",
        "connect wf_rt_app_tx to app.rx",
        "connect c_app_mac while wf_rt_app_tx holds the port",
        "disconnect wf_rt_app_tx at the provides end app.rx",
        "disconnect wf_rt_app_tx again",
        "connect c_app_mac again",
    ], runtime
    assert log["provides port object app.rx"][1] == "WFRemote::ProvidesPort app.rx"
    assert log["connect wf_rt_app_tx to app.rx"][1] == "app.tx -> app.rx (known at both ends)"
    assert log["connect a second one to app.tx"][1].endswith("errorCode 4")  # SCA-LAST: said once
    for name, error_code in (("connect wf_rt_app_tx while c_app_mac holds the port", 4),
                             ("connect wf_rt_app_tx with a reference that is not a port", 1),
                             ("connect wf_rt_app_tx to a port of another interface", 1),
                             ("connect wf_rt_app_tx and an unknown port at once (none made)", 3),
                             ("wf_rt_app_tx was not made (SCA519)", 2),
                             ("connect c_app_mac while wf_rt_app_tx holds the port", 4),
                             ("disconnect wf_rt_app_tx again", 2)):
        assert log[name][1].startswith("refused as expected: CF::PortAccessor::InvalidPort"), (name, log[name])
        assert log[name][1].endswith(f"errorCode {error_code}"), (name, log[name])
        assert log[name][1].count("errorCode") == 1, (name, log[name])  # SCA-LAST
    # the base device interfaces of the device component, and the connection table through
    # CF::ApplicationManager, when the sca backend generates them
    features = (corba_build["out"] / "gen/sca_corba/include/wf_corba/idl_features.hpp").read_text()
    if "#define WF_CORBA_HAS_DEVICE_IDL 1" in features:
        assert log["device phy"][1] == "operational=ENABLED admin=UNLOCKED usage=IDLE"
    if "#define WF_CORBA_HAS_APPLICATION_MANAGER 1" in features:
        table = log["connections of the application"][1].split(" ")
        assert sorted(table) == sorted(["c_app_mac->mac.from_app", "c_mac_phy->phy.tx", "c_phy_mac->mac.from_phy",
                                        "c_mac_app->app.rx"])
    assert log["resolve components"][1] == ("phy (PhyLoopback, device), app (AppSource, application), "
                                            "mac (MacScheduler, application)")
    # WP-G: the facade's file manager and event channel registry, served next to the application
    if "#define WF_CORBA_HAS_FRAMEWORK 1" in features:
        assert log["resolve framework objects"][1] == "fileManager, eventChannelRegistry, logConsumer"
        assert log["LogConsumer.retrieve_records_by_producer_id"][1].startswith(
            "ADMINISTRATIVE_EVENT 'initialize: application RefWaveform.apu_main of RefWaveform initialized'")
        assert log["FileManager.getMounts"][1] == "/domain"
        assert re.fullmatch(r"RefWaveform\.sad\.xml \(PLAIN, \d+ octets\)", log["FileManager.list /domain/*.sad.xml"][1])
        assert re.fullmatch(r"/domain/RefWaveform\.sad\.xml: \d+ octets, <softwareassembly> found, closed",
                            log["FileManager.open+read the SAD"][1])
        assert log["FileManager.open /domain/../x"][1].startswith("refused as expected: CF::InvalidFileName")
        assert log["FileManager.remove in /domain"][1] == "refused as expected: CF::FileException: read-only file system"
        assert log["register again on IDM_Channel"][1].endswith("CF::EventChannelRegistry::AlreadyConnected")
        assert log["register on NO_Channel"][1].endswith("CF::EventChannelRegistry::InvalidEventChannelName")
        assert log["ODM_Channel event"][1] == ("ComponentChangeEventType ADDED RefWaveform.apu_main "
                                               "from RefWaveform.apu_main")
        assert log["IDM_Channel event"][1] == "StateChangeEventType ADMINISTRATIVE_STATE_EVENT phy -> LOCKED from phy"
        assert log["unregister again from IDM_Channel"][1].endswith("CF::EventChannelRegistry::NotConnected")
        # CosEventChannelAdmin on IDM_Channel: a supplier's push reaches a consumer through the channel
        assert log["IDM_Channel connect_push_consumer"][1] == "for_consumers, obtain_push_supplier, connect_push_consumer"
        assert log["connect_push_consumer again"][1].endswith("CosEventChannelAdmin::AlreadyConnected")
        assert log["connect_push_consumer nil"][1].startswith("refused as expected: CORBA::BAD_PARAM")
        assert log["push before connect_push_supplier"][1].endswith("CosEventComm::Disconnected")
        assert log["IDM_Channel push"][1].startswith("StateChangeEventType through ProxyPushConsumer")
        assert log["push a string"][1].startswith("refused as expected: CORBA::BAD_PARAM")
        assert log["push after disconnect"][1].startswith("refused as expected: CORBA::OBJECT_NOT_EXIST")
        assert log["EventChannel.destroy"][1].startswith("refused as expected: CORBA::NO_PERMISSION")
        assert log["disconnect_push_supplier"][1] == "1 event(s) received"
        assert re.search(r"event channels: [1-9]\d* event\(s\) pushed to remote consumers, 0 failed",
                         server.output())

    # the server: same result line as the native process, plus the transfer mechanism
    assert code == 0, server.output()
    result = server.result()
    assert result["status"] == "ok" and result["transfer"] == "corba" and result["process"] == "apu_main"
    assert result["instances"]["app"]["properties"]["pdus_ok"] == PDUS
    assert result["instances"]["app"]["state"].lower() == "released"
    for conn in result["connections"].values():
        assert conn["sent"] == PDUS and conn["delivered"] == PDUS and conn["dropped"] == 0
    assert not server.ior_file.exists(), "the server removes its reference file when it ends"


def test_heap_guard_counts_no_violation_for_the_waveform_threads(corba_build, tmp_path):
    """The guard is linked (WF_STRICT=ON) and armed: after start the strict execution contexts
    of the waveform make no allocator call, while the ORB threads serve requests in the same
    process. The guard marks threads, so the ORB's own allocations are outside its claim."""
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server, ["--expect", f"app.pdus_ok={PDUS}"])
        server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + server.output()
    process = steps(client.stdout)["query application (process)"][1]
    assert "wf.heap_guard=true" in process and "wf.heap_frozen=true" in process
    assert "wf.heap_violations=0" in process, process
    result = server.result()
    assert result["heap_guard"] is True
    assert result["heap_violations"] == 0
    strict = [name for name, ctx in result["contexts"].items() if ctx["dispatched"] > 0 or ctx["timer_fired"] > 0]
    assert len(strict) == 4, "all four execution contexts of the waveform ran under the guard"


def test_per_component_scenario_drives_each_component_object(corba_build, tmp_path):
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server,
                            ["--scenario", "per-component", "--expect", f"app.pdus_ok={PDUS}"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    log = steps(client.stdout)
    names = list(log)
    for op in ("initialize", "start"):      # start order: devices first
        assert names.index(f"phy.{op}") < names.index(f"app.{op}") < names.index(f"mac.{op}")
    for op in ("stop", "releaseObject"):    # reverse order
        assert names.index(f"mac.{op}") < names.index(f"app.{op}") < names.index(f"phy.{op}")
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout
    assert log["query app (counters)"][1].endswith(f"pdus_ok={PDUS}")
    # FIX-SCA S-08: the state is wrong, not the property or the test: CORBA system exceptions
    assert log["query phy before initialize"][1].startswith("refused as expected: CORBA::BAD_INV_ORDER")
    assert log["runTest(1) on phy before initialize"][1].startswith("refused as expected: CORBA::BAD_INV_ORDER")
    assert log["query phy after releaseObject"][1].startswith("refused as expected: CORBA::OBJECT_NOT_EXIST")
    assert names.index("query phy before initialize") < names.index("phy.initialize")
    assert names.index("phy.releaseObject") < names.index("query phy after releaseObject")
    # a connection of the model disconnected and connected again before the start: all PDUs still arrive
    reconnect = [name for name in log if name.startswith("disconnect and connect ")]
    features = (corba_build["out"] / "gen/sca_corba/include/wf_corba/idl_features.hpp").read_text()
    assert len(reconnect) == (1 if "#define WF_CORBA_HAS_APPLICATION_MANAGER 1" in features else 0)
    assert code == 0 and server.result()["status"] == "ok", server.output()
    assert server.result()["heap_violations"] == 0


def test_negative_requests_raise_the_cf_exceptions_at_the_client(corba_build, tmp_path):
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server, ["--scenario", "negative"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    log = steps(client.stdout)
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout

    def refused(prefix: str) -> str:
        name = next(n for n in log if n.startswith(prefix))
        detail = log[name][1]
        assert detail.startswith("refused as expected: "), detail
        return detail[len("refused as expected: "):]

    # configure of a read-only property: CF::PropertySet::InvalidConfiguration naming the property
    readonly = refused("configure read-only phy.loop_count")
    assert readonly.startswith("CF::PropertySet::InvalidConfiguration: ")
    assert "read-only property" in readonly and "[invalidProperties: loop_count=0]" in readonly
    assert log["invalidProperties names it"] == ("ok", "loop_count")
    assert log["value unchanged"] == ("ok", "loop_count=0")
    assert refused("configure phy.gain with a wrong type").startswith("CF::PropertySet::InvalidConfiguration: ")
    assert refused("configure phy writable + read-only") == \
        "CF::PropertySet::PartialConfiguration [invalidProperties: loop_count=0]"
    assert refused("configure unknown property").startswith("CF::PropertySet::InvalidConfiguration: ")
    assert refused("query unknown property").startswith("CF::UnknownProperties ")
    assert refused("runTest(4294967295)") == "CF::TestableInterface::UnknownTest"
    assert refused("connectUsesPorts with an unknown port").startswith("CF::PortAccessor::InvalidPort")
    assert refused("getProvidesPorts with an unknown port").startswith("CF::PortAccessor::InvalidPort")
    features = (corba_build["out"] / "gen/sca_corba/include/wf_corba/idl_features.hpp").read_text()
    if "#define WF_CORBA_INVALID_PORT_HAS_CONNECTION 1" in features:
        assert refused("connectUsesPorts with an unknown port") == \
            "CF::PortAccessor::InvalidPort: port 'wf_no_such_port', connection 'wf_no_such_connection', errorCode 3"
        # FIX-SCA S-08: errorCode values of SCA 4.1 section 3.1.3.2.1.2.3.6 (3: the port does not exist)
        assert refused("getProvidesPorts with an unknown port") == \
            "CF::PortAccessor::InvalidPort: port 'wf_no_such_port', connection '', errorCode 3"
    if "#define WF_CORBA_HAS_DEVICE_IDL 1" in features:
        capacity = refused("allocateCapacity of an unknown capacity on phy")
        assert capacity.startswith("CF::CapacityManagement::InvalidCapacity: ")
        assert capacity.endswith("[capacities: wf_no_such_capacity=1]")
    if "#define WF_CORBA_HAS_APPLICATION_MANAGER 1" in features:
        assert refused("application.disconnectPorts with an unknown connection").startswith(
            "CF::PortAccessor::InvalidPort")
        if "#define WF_CORBA_INVALID_PORT_HAS_CONNECTION 1" in features:   # FIX-SCA S-08: invalid connectionId
            assert refused("application.disconnectPorts with an unknown connection").endswith("errorCode 2")
    assert refused("application.configure wf.heap_violations").startswith("CF::PropertySet::InvalidConfiguration")
    assert refused("application.query unknown id").startswith("CF::UnknownProperties ")
    assert refused("call after releaseObject").startswith("CORBA::")
    # refused requests are not failures of the waveform
    assert code == 0 and server.result()["status"] == "ok", server.output()


def test_showcase_string_struct_sequence_and_device_capacity_through_corba(tmp_path):
    """examples/sca_showcase: a string, a struct (written field by field) and a sequence
    property are configured and read back in CORBA::Any, a capacity of the device is allocated
    and given back through CF::CapacityManagement, and the frames still arrive."""
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    out, build = tmp_path / "out", tmp_path / "build"
    done = generate(SHOWCASE_MODEL, "host_linux", out)
    assert done.returncode == 0, done.stdout + done.stderr
    features = (out / "gen/sca_corba/include/wf_corba/idl_features.hpp").read_text()
    conf = configure(out, build, SHOWCASE_MODEL.parent / "user", strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    made = build_targets(build, ["scashowcase_corba_server", CLIENT])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]
    server = Server(build / "scashowcase_corba_server", tmp_path / "run")
    try:
        client = run_client(build / CLIENT, server, [
            "--set", "modem.waveform_name=DEMO-PSK",
            "--set", "modem.hop_set=[433100,433500,434100,434500,435100]",
            "--set", "modem.framing={preamble_len=8,crc=false}",
            "--set", "radio.channel={label=ISM-B,gain_db=-6.5}",
            "--set", "radio.tx_power_dbm=-5",
            "--set", "modem.total_frames=300", "--expect", "modem.frames_ok=300"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    log = steps(client.stdout)
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout
    # FIX-SCA S-08: modem.to_radio leaves c_tx for modem.from_radio and comes back before the start;
    # no provides port of another interface here, so that refusal is not tried
    assert log["provides port object modem.from_radio"][1] == "WFRemote::ProvidesPort modem.from_radio"
    assert log["connect wf_rt_modem_to_radio to modem.from_radio"][1] == \
        "modem.to_radio -> modem.from_radio (known at both ends)"
    assert log["connect wf_rt_modem_to_radio while c_tx holds the port"][1].endswith("errorCode 4")
    assert log["disconnect wf_rt_modem_to_radio again"][1].endswith("errorCode 2")  # SCA-LAST
    assert log["connect c_tx again"][0] == "ok"
    assert not any("another interface" in name for name in log)
    assert log["configure modem.waveform_name=DEMO-PSK"][1] == "query returns DEMO-PSK"
    assert log["configure modem.hop_set=[433100,433500,434100,434500,435100]"][1] == \
        "query returns [433100,433500,434100,434500,435100]"
    # the struct fields that were not named keep their value
    assert log["configure modem.framing={preamble_len=8,crc=false}"][1] == \
        "query returns {preamble_len=8 sync_word=2596069104 crc=false}"
    channel = log["configure radio.channel={label=ISM-B,gain_db=-6.5}"][1]
    assert "gain_db=-6.5 label=ISM-B}" in channel and "center_khz=" in channel
    assert log["configure radio.tx_power_dbm=-5"][1] == "query returns -5"      # i8 carried as short
    after = log["query modem (counters)"][1]
    assert "waveform_name=DEMO-PSK" in after and "hop_set=[433100,433500,434100,434500,435100]" in after
    assert "frames_ok=300" in after
    if "#define WF_CORBA_HAS_DEVICE_IDL 1" in features:
        assert log["device radio"][1] == "operational=ENABLED admin=UNLOCKED usage=IDLE"
        allocated = log["allocate radio.tx_channels"][1]
        assert allocated.startswith("1 allocated (") and "usage=ACTIVE" in allocated
        assert allocated.endswith("usage=IDLE)")
    assert code == 0, server.output()
    result = server.result()
    assert result["status"] == "ok" and result["heap_violations"] == 0


def test_client_fails_when_the_expected_traffic_does_not_arrive(corba_build, tmp_path):
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server,
                            ["--expect", f"app.pdus_ok={PDUS + 1}", "--timeout-ms", "1500"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 1, client.stdout
    log = steps(client.stdout)
    assert log["wait for traffic"][0] == "FAILED" and f"app.pdus_ok={PDUS}" in log["wait for traffic"][1]
    assert client.stdout.strip().splitlines()[-1] == "RESULT failed"
    assert log["application.releaseObject"][0] == "ok", "the client still releases the application"
    assert code == 0, server.output()


def test_stop_and_release_while_the_traffic_runs(corba_build, tmp_path):
    """STOP-BUG: application.stop after 300 ms, while the 2000 PDUs (at least 500 ms) are still under
    way. The stop and the releaseObject succeed and every component ends released; that the run was
    incomplete is the application's verdict, not a failed stop."""
    server = Server(corba_build["server"], tmp_path / "run")
    try:
        client = run_client(corba_build["client"], server, ["--run-ms", "300"])
        code = server.wait_exit()
    finally:
        server.close()
    log = steps(client.stdout)
    assert log["application.stop"][0] == "ok", client.stdout + server.output()
    assert log["application.releaseObject"][0] == "ok", client.stdout + server.output()
    assert client.returncode == 0 and client.stdout.strip().splitlines()[-1] == "RESULT ok", client.stdout
    result = server.result()
    assert "failed_step" not in result, server.output()
    assert {i["state"] for i in result["instances"].values()} == {"RELEASED"}, result["instances"]
    pdus_ok = result["instances"]["app"]["properties"]["pdus_ok"]
    assert 0 < pdus_ok < PDUS
    assert result["result"] == "failed" and "incomplete" in result["result_reason"], server.output()
    assert code == 1 and result["heap_violations"] == 0


def test_client_fails_without_a_server(corba_build, tmp_path):
    run = subprocess.run([str(corba_build["client"]), "--ior-file", str(tmp_path / "nothing.ior"),
                          "--wait-server-ms", "300"], capture_output=True, text=True, timeout=60)
    assert run.returncode == 1
    assert "resolve application" in run.stdout and "FAILED" in run.stdout
    assert run.stdout.strip().splitlines()[-1] == "RESULT failed"


def test_server_releases_the_assembly_on_sigterm(corba_build, tmp_path):
    server = Server(corba_build["server"], tmp_path / "run", ["--set", "app.total_pdus=10"])
    try:
        server.wait_ready()
        lines = server.ior_file.read_text().split("\n")
        names = [line.split(" ")[0] for line in lines if line]
        features = (corba_build["out"] / "gen/sca_corba/include/wf_corba/idl_features.hpp").read_text()
        framework = (["fileManager", "eventChannelRegistry", "logConsumer", "IDM_Channel", "ODM_Channel"]
                     if "#define WF_CORBA_HAS_FRAMEWORK 1" in features else [])
        assert names == ["application", "component:phy", "component:app", "component:mac"] + framework   # WP-G
        assert all(line.split(" ")[1].startswith("IOR:") for line in lines if line)
        server.proc.send_signal(signal.SIGTERM)
        code = server.wait_exit()
    finally:
        server.close()
    result = server.result()
    assert code == 0 and result["status"] == "ok", server.output()
    assert not server.ior_file.exists()


def test_server_rejects_unknown_options(corba_build, tmp_path):
    run = subprocess.run([str(corba_build["server"]), "--no-such-option"], capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    assert run.returncode == 1
    assert "unknown or incomplete option '--no-such-option'" in run.stdout
    result = json.loads(next(line for line in run.stdout.splitlines()
                             if line.startswith("WF_RESULT "))[len("WF_RESULT "):])
    assert result["status"] == "failed" and result["failed_step"] == "arguments"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_naming_service_registration(corba_build, tmp_path):
    names = shutil.which("omniNames")
    if names is None or not have_omniorb():
        pytest.skip("omniNames is not installed (package omniorb-nameserver)")
    port = _free_port()
    store = tmp_path / "names"
    store.mkdir()
    ref = ["-ORBInitRef", f"NameService=corbaname::127.0.0.1:{port}"]
    naming = subprocess.Popen([names, "-start", str(port), "-datadir", str(store), "-ORBendPoint",
                               f"giop:tcp:127.0.0.1:{port}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    server = None
    try:
        end = time.monotonic() + 15
        while time.monotonic() < end:      # wait until the naming service accepts connections
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert naming.poll() is None, "omniNames ended during start-up"
            time.sleep(0.05)
        server = Server(corba_build["server"], tmp_path / "run", ["--naming", *ref])
        server.wait_ready()
        client = subprocess.run([str(corba_build["client"]), "--naming", *ref, "--expect", f"app.pdus_ok={PDUS}"],
                                capture_output=True, text=True, timeout=120, cwd=tmp_path)
        code = server.wait_exit()
    finally:
        if server is not None:
            server.close()
        naming.terminate()
        naming.wait(timeout=10)
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    assert "references from the naming service" in client.stdout
    assert steps(client.stdout)["query app (counters)"][1].endswith(f"pdus_ok={PDUS}")
    assert code == 0 and "and in the naming service" in server.output()
