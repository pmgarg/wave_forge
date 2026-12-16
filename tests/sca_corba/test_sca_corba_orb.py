"""sca_corba end to end: omniidl compiles the generated IDL, and a generated server and client
run the reference waveform through CORBA calls on Linux.

Every test here needs omniORB and omniidl; without them it is skipped with the reason
(see corba_support.missing_build_tools). The build is done once per session.
"""
from __future__ import annotations

import json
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
    for idl in files:
        target = produced / idl.parent.name
        target.mkdir(parents=True, exist_ok=True)
        run = subprocess.run(cmd + ["-bcxx", "-Wba", "-Wbh=.hh", "-Wbs=SK.cc", "-Wbd=DynSK.cc",
                                    *[f"-I{d}" for d in include], f"-C{target}", str(idl)],
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"omniidl {idl.relative_to(out)}:\n{run.stdout}{run.stderr}"
        assert run.stderr.strip() == "", f"omniidl warns about {idl.relative_to(out)}:\n{run.stderr}"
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
    assert log["resolve components"][1] == ("phy (PhyLoopback, device), app (AppSource, application), "
                                            "mac (MacScheduler, application)")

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
    assert refused("application.configure wf.heap_violations").startswith("CF::PropertySet::InvalidConfiguration")
    assert refused("application.query unknown id").startswith("CF::UnknownProperties ")
    assert refused("call after releaseObject").startswith("CORBA::")
    # refused requests are not failures of the waveform
    assert code == 0 and server.result()["status"] == "ok", server.output()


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
        assert names == ["application", "component:phy", "component:app", "component:mac"]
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
