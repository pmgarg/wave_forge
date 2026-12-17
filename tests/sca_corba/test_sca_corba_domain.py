"""WP-G: the CORBA domain server, <model>_corba_domain.

The server boots the core framework facade like the SCA main of the process (Node.boot, the
DeviceManagers with their POSIX file systems, registerComponent, installApplication) and serves
CF::DomainManager (+ DomainInstallation, EventChannelRegistry), each DeviceManager, the
ApplicationFactory, and, after create(), the ApplicationManager. The generated client drives it
with --scenario domain: create with initConfiguration, start, stop, releaseObject, uninstall /
install, the file systems of the DeviceManagers through CF::FileManager and DeviceManager.fileSys,
ODM_Channel through CosEventChannelAdmin, every refused request, and DeviceManager.shutdown, which
ends the server.

Generation tests need no ORB; the others build the reference waveform once for host_linux and
once for host_split, where the domain server drives the RTOS-simulator process rpu_main over the
control link.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

import pytest

from corba_support import (REF_DEPLOYMENTS, REF_MODEL, Server, build_targets, configure, generate, have_omniorb,
                           load_ir, missing_build_tools, run_client, steps)
from wf.generators import sca_corba

REF_USER = REF_MODEL.parent / "user"
DOMAIN = "refwaveform_corba_domain"
SERVER = "refwaveform_corba_server"
CLIENT = "sca_corba_client"
PDUS = 2000
ROOT = "gen/sca_corba/"
DOMAIN_FILES = ("idl/WFDomain.idl", "include/wf_corba/domain.hpp", "src/domain.cpp",
                "processes/apu_main/domain_main.cpp", "client/sca_corba_client_domain.inc")
PUBLISHED = ["domainManager", "deviceManager:host_sim_apu", "fileManager", "eventChannelRegistry", "logConsumer",
             "IDM_Channel", "ODM_Channel"]


def _files(deployment: str) -> dict[str, str]:
    return {a.path[len(ROOT):]: a.content for a in sca_corba.plan(load_ir(deployment))}


# --------------------------------------------------------------------------- generation

@pytest.mark.parametrize("deployment", REF_DEPLOYMENTS)
def test_domain_server_only_with_the_application_manager_of_the_facade(deployment):
    files = _files(deployment)
    features = files.get("include/wf_corba/idl_features.hpp", "")
    present = [name for name in DOMAIN_FILES if name in files]
    if "#define WF_CORBA_HAS_DOMAIN 1" in features:
        assert present == list(DOMAIN_FILES)
        assert "#define WF_CORBA_HAS_FRAMEWORK 1" in features
        cmake = files["CMakeLists.txt"]
        assert f"add_executable({DOMAIN}" in cmake and "add_library(wf_corba_facade STATIC" in cmake
        assert "wf_heap_guard" in cmake.split(f"add_executable({DOMAIN}", 1)[1]
    else:
        assert present == [], deployment
        assert DOMAIN not in files.get("CMakeLists.txt", "")


def test_domain_idl_extends_the_cf_interfaces():
    idl = _files("host_linux")["idl/WFDomain.idl"]
    assert re.search(r"interface DomainManagerComponent\s*:\s*CF::DomainManager,\s*CF::DomainInstallation,"
                     r"\s*CF::EventChannelRegistry", idl)
    assert re.search(r"interface DeviceManagerComponent\s*:\s*CF::ComponentIdentifier,", idl)
    assert "readonly attribute CF::FileSystem fileSys;" in idl
    assert re.search(r"interface ApplicationFactoryComponent\s*:\s*CF::ComponentIdentifier,\s*CF::ApplicationFactory",
                     idl)
    assert re.search(r"interface ApplicationManagerComponent\s*:\s*CF::ApplicationManager,", idl)


def test_cos_event_channel_admin_has_the_omg_repository_ids():
    idl = _files("host_linux")["idl/CosEventChannelAdmin.idl"]
    assert '#include "CosEventComm.idl"' in idl
    assert idl.index('#pragma prefix "omg.org"') > idl.index('#include "CosEventComm.idl"')
    for name in ("ProxyPushConsumer", "ProxyPushSupplier", "ConsumerAdmin", "SupplierAdmin", "EventChannel"):
        assert re.search(rf"interface {name}\b", idl), name
    # the push model only: no pull proxies
    assert "PullSupplier" not in idl and "PullConsumer" not in idl


def test_client_knows_the_scalar_properties_of_the_domain_process():
    client = _files("host_linux")["client/sca_corba_client_domain.inc"]
    rows = re.findall(r'\{"([a-z_]+\.[a-z_]+)", "([a-z0-9]+)", (true|false)\},', client)
    # writable ones go into initConfiguration (--set); read-only ones can only be waited for (--expect)
    assert ("app.payload_len", "u16", "true") in rows and ("phy.gain", "u32", "true") in rows
    assert ("app.pdus_ok", "u32", "false") in rows and ("phy.loop_count", "u32", "false") in rows
    assert 'k_domain_application_instance = "app"' in client


# --------------------------------------------------------------------------- build and run

@pytest.fixture(scope="module")
def domain_build(tmp_path_factory):
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    root = tmp_path_factory.mktemp("sca_corba_domain")
    out, build = root / "out", root / "build"
    done = generate(REF_MODEL, "host_linux", out)
    assert done.returncode == 0, done.stdout + done.stderr
    if not (out / ROOT / "src/domain.cpp").is_file():
        pytest.skip("the sca backend generated no application manager for host_linux")
    conf = configure(out, build, REF_USER, strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    made = build_targets(build, [DOMAIN, SERVER, CLIENT])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]
    return {"out": out, "domain": build / DOMAIN, "server": build / SERVER, "client": build / CLIENT}


def _ior_names(server: Server) -> list[str]:
    return [line.split(" ")[0] for line in server.ior_file.read_text().split("\n") if line]


def test_domain_scenario_through_the_framework_interfaces(domain_build, tmp_path):
    fs_root = tmp_path / "fs"
    server = Server(domain_build["domain"], tmp_path / "run", ["--fs-root", str(fs_root)])
    try:
        server.wait_ready()
        assert _ior_names(server) == PUBLISHED
        client = run_client(domain_build["client"], server, ["--scenario", "domain", "--set", "app.payload_len=48",
                                                             "--expect", f"app.pdus_ok={PDUS}"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    assert client.stdout.strip().splitlines()[-1] == "RESULT ok"
    log = steps(client.stdout)
    assert all(verdict == "ok" for verdict, _ in log.values()), client.stdout
    assert "omniORB: " not in server.output(), server.output()   # SCA-LAST: a quiet shutdown
    detail = {name: text for name, (_, text) in log.items()}

    # the domain, its device manager and its application factory
    assert re.fullmatch(r"DCE:[0-9a-f-]{36} \(profile RefWaveform\.dmd\.xml\)", detail["resolve domainManager"])
    assert re.fullmatch(r"host_sim_apu \(DCE:[0-9a-f-]{36}\)", detail["DomainManager.managers"])
    deployed = re.fullmatch(r"host_sim_apu: (.+) \(host_sim_apu\.dcd\.xml\)", detail["DeviceManager.deployedComponents"])
    assert deployed and "phy" in deployed.group(1).split(", "), detail["DeviceManager.deployedComponents"]
    assert re.fullmatch(r"RefWaveform \(DCE:[0-9a-f-]{36}, RefWaveform\.sad\.xml\)",
                        detail["DomainManager.applicationFactories"])
    assert detail["DomainManager.applications"] == "none after releaseObject"

    # the POSIX file system of the device manager, mounted in the domain's file manager
    assert detail["DomainManager.fileMgr.getMounts"] == "/domain, /host_sim_apu"
    assert detail["DeviceManager.fileSys read back"].endswith("octets, the same")
    assert detail["FileManager.mount a nil file system"].endswith("CF::FileManager::InvalidFileSystem")
    assert detail["FileManager.mount at /domain"].endswith("CF::FileManager::MountPointAlreadyExists")
    assert detail["FileManager.unmount /nothing"].endswith("CF::FileManager::NonExistentMount")
    assert detail["FileManager.open /host_sim_apu/../escape"].startswith("refused as expected: CF::InvalidFileName")
    assert (fs_root / "host_sim_apu").is_dir() and list((fs_root / "host_sim_apu").iterdir()) == []
    assert not (fs_root / "escape").exists() and not (tmp_path / "escape").exists()

    # the channels: ODM_Channel through CosEventChannelAdmin, IDM_Channel through the DomainManager's registry
    assert detail["ODM_Channel connect_push_consumer"] == ("CosEventChannelAdmin: for_consumers, obtain_push_supplier, "
                                                           "connect_push_consumer")
    assert detail["DomainManager.registerWithEventChannel"].startswith("IDM_Channel through the DomainManager")

    # create: refused requests, then initConfiguration from --set
    assert detail["create with an unknown initConfiguration"].startswith(
        "refused as expected: CF::ApplicationFactory::InvalidInitConfiguration")
    assert detail["create with an unknown device"].endswith("[invalidAssignments: app -> no_such_device]")
    assert detail["create with an unknown DEPLOYMENT_CHANNEL"].startswith(
        "refused as expected: CF::ApplicationFactory::CreateApplicationRequestError")
    assert detail["create with a structured deploymentDependency"].startswith(
        "refused as expected: CF::ApplicationFactory::CreateApplicationError")
    assert detail["ApplicationFactory.create"] == "RefWaveform_1 (initConfiguration: 1 value(s))"
    assert detail["ODM_Channel event ADDED"] == "ComponentChangeEventType ADDED RefWaveform_1"
    assert detail["initConfiguration app.payload_len=48"] == "query returns 48"
    assert detail["ApplicationManager.query"] == "total_pdus=2000 payload_len=48 pdus_ok=0"

    # the application manager: refused requests, the life cycle, and the end of the application
    assert detail["configure an unknown property"].startswith("refused as expected: CF::PropertySet::InvalidConfiguration")
    assert detail["query an unknown property"].startswith("refused as expected: CF::UnknownProperties")
    assert detail["connectUsesPorts an unknown connection"].startswith(
        "refused as expected: CF::PortAccessor::InvalidPort")
    assert detail["DeviceManager.shutdown with an application"].startswith("refused as expected: CORBA::BAD_INV_ORDER")
    assert detail["create a second application"].startswith(
        "refused as expected: CF::ApplicationFactory::CreateApplicationError")
    assert re.fullmatch(r"1 value\(s\) reached after \d+ ms", detail["wait for traffic"])
    assert detail["ApplicationManager.query while running"] == f"total_pdus={PDUS} payload_len=48 pdus_ok={PDUS}"
    assert detail["start a stopped application"].startswith("refused as expected: CF::ControllableInterface::StartError")
    assert detail["ODM_Channel event REMOVED"] == "ComponentChangeEventType REMOVED RefWaveform_1"
    assert detail["start a released application"].startswith("refused as expected: CORBA::OBJECT_NOT_EXIST")
    assert detail["create after releaseObject"].startswith(
        "refused as expected: CF::ApplicationFactory::CreateApplicationError")

    # installation
    assert detail["uninstallApplication an unknown id"].endswith("CF::DomainInstallation::InvalidIdentifier")
    assert detail["ApplicationFactory.name when uninstalled"].startswith("refused as expected: CORBA::OBJECT_NOT_EXIST")
    assert detail["installApplication an unknown profile"].startswith("refused as expected: CF::InvalidFileName")
    assert detail["installApplication twice"].endswith("CF::DomainInstallation::ApplicationAlreadyInstalled")
    assert detail["ODM_Channel disconnect_push_supplier"] == "4 event(s) received"
    assert detail["DeviceManager.shutdown"] == "host_sim_apu: the server ends"

    # the server: the last device manager shut down ends it, with no heap use after the freeze
    assert code == 0, server.output()
    output = server.output()
    assert "DeviceManager.shutdown refused: shutdown host_sim_apu: an application exists" in output
    assert "the last device manager was shut down: ending" in output
    # SCA-FINAL (S-06): 2 more than before, phy's usage state IDLE -> BUSY -> IDLE now that create()
    # allocates its built-in users capacity (wf.users)
    assert "event channels: 6 event(s) pushed to remote consumers, 0 failed, 0 dropped" in output
    result = server.result()
    assert result["status"] == "ok" and result["heap_violations"] == 0 and result["heap_guard"] is True, result
    assert result["transfer"] == "corba" and result["sca"] == {"entry": "corba domain server",
                                                                 "application": "RefWaveform_1"}
    assert result["instances"]["app"]["properties"]["payload_len"] == 48
    assert result["instances"]["app"]["properties"]["pdus_ok"] == PDUS
    assert result["instances"]["app"]["state"].lower() == "released"
    assert not server.ior_file.exists(), "the server removes its reference file when it ends"


def test_domain_server_releases_a_running_application_on_sigterm(domain_build, tmp_path):
    server = Server(domain_build["domain"], tmp_path / "run")
    client = None
    try:
        server.wait_ready()
        # a short run (100 PDUs), so that the application is idle but started when the signal comes
        client = subprocess.Popen([str(domain_build["client"]), "--ior-file", str(server.ior_file), "--scenario",
                                   "domain", "--set", "app.total_pdus=100", "--run-ms", "6000", "--timeout-ms", "3000"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=server.workdir)
        seen = []
        for line in client.stdout:      # until the application runs
            seen.append(line)
            if "ApplicationManager.start" in line:
                break
        assert seen and re.search(r"ApplicationManager\.start\s+ok", seen[-1]), "".join(seen)
        time.sleep(1.5)
        server.proc.send_signal(signal.SIGTERM)
        code = server.wait_exit()
        rest, _ = client.communicate(timeout=120)
    finally:
        if client is not None and client.poll() is None:
            client.kill()
            client.wait()
        server.close()
    output = server.output()
    assert code == 0, output
    assert "termination signal: releasing what is left" in output
    for done in ("ApplicationManager.stop: ok", "ApplicationManager.releaseObject: ok",
                 "DomainManager.uninstallApplication: ok", "DeviceManager.shutdown: ok"):
        assert f"SCA {done}" in output, done
    result = server.result()
    assert result["status"] == "ok" and result["heap_violations"] == 0, result
    assert result["instances"]["app"]["state"].lower() == "released"
    assert result["instances"]["app"]["properties"]["pdus_ok"] == 100
    # the client loses its server mid-scenario and says so
    assert client.returncode == 1 and rest.strip().splitlines()[-1] == "RESULT failed", "".join(seen) + rest


def test_domain_scenario_needs_a_domain_server(domain_build, tmp_path):
    server = Server(domain_build["server"], tmp_path / "run")     # the application server
    try:
        server.wait_ready()
        client = run_client(domain_build["client"], server, ["--scenario", "domain"])
    finally:
        server.close()
    assert client.returncode == 1, client.stdout
    verdict, detail = steps(client.stdout)["resolve domainManager"]
    assert verdict == "FAILED" and detail.startswith("no 'domainManager' reference in "), detail
    assert client.stdout.strip().splitlines()[-1] == "RESULT failed"


def test_domain_client_fails_when_the_expected_traffic_does_not_arrive(domain_build, tmp_path):
    server = Server(domain_build["domain"], tmp_path / "run")
    try:
        server.wait_ready()
        client = run_client(domain_build["client"], server, ["--scenario", "domain", "--expect",
                                                             f"app.pdus_ok={PDUS + 1}", "--timeout-ms", "1500"])
        code = server.wait_exit()
    finally:
        server.close()
    assert client.returncode == 1 and client.stdout.strip().splitlines()[-1] == "RESULT failed", client.stdout
    log = steps(client.stdout)
    verdict, detail = log["wait for traffic"]
    assert verdict == "FAILED" and detail == f"not reached within 1500 ms: app.pdus_ok={PDUS}", detail
    # the other steps still run: the application is released and the server is shut down
    failed = [name for name, (v, _) in log.items() if v == "FAILED"]
    assert failed == ["wait for traffic"], client.stdout
    assert code == 0 and server.result()["status"] == "ok", server.output()


@pytest.mark.parametrize("spec, why", [
    ("app.pdus_ok=5", "'app.pdus_ok' is not a writable scalar property of the process"),
    ("app.payload_len=x", "'x' is not a value of the type of app.payload_len (u16)"),
    ("nobody.nothing=1", "'nobody.nothing' is not a writable scalar property of the process"),
])
def test_domain_client_refuses_a_bad_init_value(domain_build, tmp_path, spec, why):
    server = Server(domain_build["domain"], tmp_path / "run")
    try:
        server.wait_ready()
        run = run_client(domain_build["client"], server, ["--scenario", "domain", "--set", spec])
        assert server.proc.poll() is None, "a create refused in the client leaves the server running"
    finally:
        server.close()
    verdict, detail = steps(run.stdout)["ApplicationFactory.create"]
    assert verdict == "FAILED" and detail == why, run.stdout
    assert run.returncode == 1 and run.stdout.strip().splitlines()[-1] == "RESULT failed"
    # nothing was created: SIGTERM ends the domain, which uninstalls the application
    output = server.output()
    assert "SCA ApplicationManager.releaseObject" not in output and "SCA DomainManager.uninstallApplication: ok" in output
    assert server.result()["status"] == "ok"


def test_domain_server_fails_cleanly(domain_build, tmp_path):
    # an unknown option
    run = subprocess.run([str(domain_build["domain"]), "--no-such-option"], capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    assert run.returncode == 1
    assert "unknown or incomplete option '--no-such-option'" in run.stdout
    assert '"failed_step": "arguments"' in run.stdout and '"status": "failed"' in run.stdout
    # a file system root that cannot be created: boot stops at createFileSystem, nothing is published
    ior = tmp_path / "never.ior"
    run = subprocess.run([str(domain_build["domain"]), "--ior-file", str(ior), "--fs-root", "/dev/null/fs"],
                         capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert run.returncode == 1, run.stdout
    assert '"failed_step": "DeviceManager.createFileSystem"' in run.stdout and '"heap_violations": 0' in run.stdout
    assert not ior.exists()
    # --naming without a naming service: nothing is served
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    run = subprocess.run([str(domain_build["domain"]), "--ior-file", str(ior), "--naming", "-ORBInitRef",
                          f"NameService=corbaname::127.0.0.1:{port}"],
                         capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert run.returncode == 1, run.stdout
    assert "--naming: the naming service could not be used" in run.stdout
    assert '"failed_step": "publish"' in run.stdout
    assert not ior.exists(), "the reference file of objects that are not served is removed"


def test_domain_server_in_the_naming_service(domain_build, tmp_path):
    names = shutil.which("omniNames")
    if names is None or not have_omniorb():
        pytest.skip("omniNames is not installed (package omniorb-nameserver)")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    store = tmp_path / "names"
    store.mkdir()
    ref = ["-ORBInitRef", f"NameService=corbaname::127.0.0.1:{port}"]
    naming = subprocess.Popen([names, "-start", str(port), "-datadir", str(store), "-ORBendPoint",
                               f"giop:tcp:127.0.0.1:{port}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    server = None
    try:
        end = time.monotonic() + 15
        while time.monotonic() < end:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert naming.poll() is None, "omniNames ended during start-up"
            time.sleep(0.05)
        server = Server(domain_build["domain"], tmp_path / "run", ["--naming", *ref])
        server.wait_ready()
        client = subprocess.run([str(domain_build["client"]), "--naming", *ref, "--scenario", "domain",
                                 "--expect", f"app.pdus_ok={PDUS}"], capture_output=True, text=True, timeout=120,
                                cwd=tmp_path)
        code = server.wait_exit()
    finally:
        if server is not None:
            server.close()
        naming.terminate()
        naming.wait(timeout=10)
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    assert "references from the naming service" in client.stdout
    assert steps(client.stdout)["DeviceManager.shutdown"][1] == "host_sim_apu: the server ends"
    assert code == 0 and "and in the naming service" in server.output()
    assert server.result()["status"] == "ok"


# --------------------------------------------------------------------------- with an RTOS-simulator process

@pytest.fixture(scope="module")
def split_build(tmp_path_factory):
    """host_split: the domain server (process apu_main) plus the native RTOS-simulator process
    rpu_main, which the facade drives over the control link (attachRemoteProcesses)."""
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    root = tmp_path_factory.mktemp("sca_corba_domain_split")
    out, build = root / "out", root / "build"
    done = generate(REF_MODEL, "host_split", out)
    assert done.returncode == 0, done.stdout + done.stderr
    if not (out / ROOT / "src/domain.cpp").is_file():
        pytest.skip("the sca backend generated no application manager for host_split")
    native = subprocess.run([sys.executable, "-m", "wf", "build", str(out), "--strict", "--jobs", "2"],
                            capture_output=True, text=True, timeout=1800)
    assert native.returncode == 0, native.stdout[-3000:] + native.stderr[-6000:]
    rpu = out / "build" / "wf_rpu_main"
    assert rpu.is_file(), sorted(p.name for p in (out / "build").iterdir())
    conf = configure(out, build, REF_USER, strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    made = build_targets(build, [DOMAIN, CLIENT])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]
    return {"domain": build / DOMAIN, "client": build / CLIENT, "rpu": rpu}


def test_domain_server_drives_the_remote_process(split_build, tmp_path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    env = dict(os.environ, WF_RUN_ID=f"corba{os.getpid()}_{workdir.name}")   # the run id Server uses
    remote = subprocess.Popen([str(split_build["rpu"]), "--control"], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, env=env, cwd=workdir)
    server = None
    try:
        time.sleep(0.2)
        server = Server(split_build["domain"], workdir)
        server.wait_ready(timeout=60)
        assert _ior_names(server) == ["domainManager", "deviceManager:host_sim_apu", "deviceManager:host_sim_rpu",
                                      *PUBLISHED[2:]]
        client = run_client(split_build["client"], server, ["--scenario", "domain", "--expect", f"app.pdus_ok={PDUS}"])
        code = server.wait_exit()
        remote_out, _ = remote.communicate(timeout=60)
    finally:
        if server is not None:
            server.close()
        if remote.poll() is None:
            remote.kill()
            remote.communicate()
    assert client.returncode == 0, client.stdout + client.stderr + server.output()
    detail = {name: text for name, (_, text) in steps(client.stdout).items()}
    assert re.fullmatch(r"host_sim_apu \(DCE:[0-9a-f-]{36}\), host_sim_rpu \(DCE:[0-9a-f-]{36}\)",
                        detail["DomainManager.managers"])
    assert detail["DomainManager.fileMgr.getMounts"] == "/domain, /host_sim_apu, /host_sim_rpu"
    assert re.fullmatch(r"1 value\(s\) reached after \d+ ms", detail["wait for traffic"])
    output = server.output()
    assert "SCA attachRemoteProcesses: ok" in output
    assert code == 0, output
    result = server.result()
    assert result["status"] == "ok" and result["heap_violations"] == 0, result
    remote_result = json.loads(next(line for line in remote_out.splitlines()
                                    if line.startswith("WF_RESULT "))[len("WF_RESULT "):])
    assert remote.returncode == 0 and remote_result["status"] == "ok", remote_out[-3000:]
    assert remote_result["heap_violations"] == 0
