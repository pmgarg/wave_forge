"""WP-G: the facilities of the core framework facade served over CORBA.

The server serves CF::FileManager (the domain profile at /domain, read-only) and
CF::EventChannelRegistry (push consumers on IDM_Channel and ODM_Channel) next to the application
object, and the channels IDM_Channel / ODM_Channel as CosEventChannelAdmin::EventChannel objects
(push model). These tests check the generated files and the declarations of the framework IDL the
servants implement against the official SCA 4.1 Appendix C IDL (git-ignored; skipped when absent).
The end-to-end run (server + client, the client steps on both objects) is part of
test_sca_corba_orb.py::test_full_scenario_2000_pdus_verified_through_corba.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from corba_support import load_ir, omniidl_command
from wf.generators import sca_corba
from wf.paths import repo_root

ROOT = "gen/sca_corba/"
BACK_END = Path(__file__).resolve().parent / "omniidl_be"
OFFICIAL = repo_root() / "third_party" / "sca41-official" / "idl"
# The interfaces and types of the framework IDL that the servants implement or exchange.
SERVED_SCOPES = ("CF::File", "CF::FileSystem", "CF::FileManager", "CF::EventChannelRegistry", "CF::FileException",
                 "StandardEvent::StateChangeCategoryType", "StandardEvent::StateChangeType",
                 "StandardEvent::StateChangeEventType", "StandardEvent::ComponentChangeType",
                 "StandardEvent::ComponentChangeEventType")


def plan_files(ir: dict) -> dict[str, str]:
    return {a.path[len(ROOT):]: a.content for a in sca_corba.plan(ir)}


@pytest.fixture(scope="module")
def files():
    return plan_files(load_ir("host_linux"))


def test_framework_objects_are_generated(files):
    assert "#define WF_CORBA_HAS_FRAMEWORK 1" in files["include/wf_corba/idl_features.hpp"]
    for name in ("include/wf_corba/framework.hpp", "src/framework.cpp", "client/sca_corba_client_framework.inc",
                 "idl/WFLog.idl"):
        assert name in files, name
    cmake = files["CMakeLists.txt"]
    for idl in ("framework/idl/CF_framework.idl", "framework/idl/CF_StandardEvent.idl", "framework/idl/CosEventComm.idl"):
        assert f"${{WF_CORBA_SCA_DIR}}/{idl}" in cmake, idl
    # CF_framework.idl defines CF::FileSystem: the empty placeholder is not compiled with it
    assert "idl/WFPlaceholders.idl\"" not in cmake.split("set(WF_CORBA_IDL_FILES", 1)[1].split(")", 1)[0]
    assert '"${CMAKE_CURRENT_SOURCE_DIR}/idl/WFLog.idl"' in cmake
    assert "WaveForge-specific" in files["idl/WFLog.idl"] and "interface LogConsumer : LogStatus" in files["idl/WFLog.idl"]
    assert "target_compile_definitions(wf_corba_file_services PRIVATE CF=WFCF)" in cmake
    assert "framework/src/FileServices.cpp" in cmake and "framework/src/framework_files.cpp" in cmake
    assert re.search(r"target_link_libraries\(refwaveform_corba_server PRIVATE wf_corba_servants wf_corba_framework",
                     cmake)
    server = files["src/server.cpp"]
    assert "WP-G hook" in server and "wf_event_publish_component_change" in server
    framework = files["src/framework.cpp"]
    for servant in ("POA_CF::File", "POA_CF::FileSystem", "POA_CF::FileManager", "POA_CF::EventChannelRegistry",
                    "POA_WFLog::LogConsumer"):
        assert servant in framework, servant
    client = files["client/sca_corba_client.cpp"]
    assert '#include "sca_corba_client_framework.inc"' in client
    assert "POA_CosEventComm::PushConsumer" in files["client/sca_corba_client_framework.inc"]


def test_cos_event_comm_has_the_omg_repository_ids(tmp_path):
    """CosEventComm.idl carries #pragma prefix "omg.org": the repository ids omniidl puts into the
    stubs are the OMG ones (IDL:omg.org/CosEventComm/PushConsumer:1.0)."""
    from wf.generators import sca

    text = next(a.content for a in sca.plan(load_ir("host_linux")) if a.path.endswith("/CosEventComm.idl"))
    assert '#pragma prefix "omg.org"' in text
    cmd = omniidl_command()
    if cmd is None:
        pytest.skip("omniidl is not installed or does not run (package omniidl)")
    (tmp_path / "CosEventComm.idl").write_text(text)
    run = subprocess.run(cmd + ["-bcxx", f"-C{tmp_path}", str(tmp_path / "CosEventComm.idl")],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    stubs = (tmp_path / "CosEventCommSK.cc").read_text()
    assert '"IDL:omg.org/CosEventComm/PushConsumer:1.0"' in stubs
    assert '"IDL:omg.org/CosEventComm/PushSupplier:1.0"' in stubs


def test_cos_event_channel_admin_has_the_omg_repository_ids(tmp_path, files):
    """idl/CosEventChannelAdmin.idl (push model) compiles against CosEventComm.idl, with OMG ids."""
    from wf.generators import sca

    comm = next(a.content for a in sca.plan(load_ir("host_linux")) if a.path.endswith("/CosEventComm.idl"))
    admin = files["idl/CosEventChannelAdmin.idl"]
    assert '"${CMAKE_CURRENT_SOURCE_DIR}/idl/CosEventChannelAdmin.idl"' in files["CMakeLists.txt"]
    cmd = omniidl_command()
    if cmd is None:
        pytest.skip("omniidl is not installed or does not run (package omniidl)")
    (tmp_path / "CosEventComm.idl").write_text(comm)
    (tmp_path / "CosEventChannelAdmin.idl").write_text(admin)
    run = subprocess.run(cmd + ["-bcxx", f"-C{tmp_path}", f"-I{tmp_path}", str(tmp_path / "CosEventChannelAdmin.idl")],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    stubs = (tmp_path / "CosEventChannelAdminSK.cc").read_text()
    for name in ("EventChannel", "ConsumerAdmin", "SupplierAdmin", "ProxyPushSupplier", "ProxyPushConsumer",
                 "AlreadyConnected", "TypeError"):
        assert f'"IDL:omg.org/CosEventChannelAdmin/{name}:1.0"' in stubs, name


def test_channel_servants_are_generated(files):
    framework = files["src/framework.cpp"]
    for servant in ("POA_CosEventChannelAdmin::EventChannel", "POA_CosEventChannelAdmin::ConsumerAdmin",
                    "POA_CosEventChannelAdmin::SupplierAdmin", "POA_CosEventChannelAdmin::ProxyPushSupplier",
                    "POA_CosEventChannelAdmin::ProxyPushConsumer"):
        assert servant in framework, servant
    # the channels are static: destroy is refused
    destroy = framework.split("void destroy()", 1)[1].split("\n", 1)[0]
    assert "NO_PERMISSION" in destroy
    # one EventChannel object per static runtime channel, published under the channel's name
    assert "for (const char *channel : {WF_EVENT_IDM_CHANNEL, WF_EVENT_ODM_CHANNEL})" in framework


def test_the_runtime_callback_does_not_allocate(files):
    """The channel's consumer callback can run in a strict execution context: it only copies the
    event into the fixed ring (no new, no std::string, no CORBA call)."""
    framework = files["src/framework.cpp"]
    body = framework.split("void FrameworkServices::Impl::onEvent(", 1)[1].split("\n}\n", 1)[0]
    for word in ("new ", "std::string", "push(", "CORBA::", "emplace", "push_back"):
        assert word not in body, word


def test_no_framework_without_the_facade():
    """A model whose sca backend writes no framework facade keeps the placeholder and serves no
    framework objects."""
    ir = load_ir("host_linux")
    plan = sca_corba.Plan(ir)
    assert plan.has_framework
    plan.sca = {k: v for k, v in plan.sca.items() if not k.startswith("gen/sca/framework/")}
    plan.has_framework = (all(f"gen/sca/{p}" in plan.sca for p in plan.framework_idl + plan.framework_sources))
    assert not plan.has_framework
    plan.domain = plan._find_domain()   # WP-G: no facade, no domain server
    assert plan.domain is None
    cmake = sca_corba._cmakelists(plan)
    assert "wf_corba_framework" not in cmake and "CF_framework.idl" not in cmake
    assert "wf_corba_facade" not in cmake and "_corba_domain" not in cmake
    if plan.placeholders:
        assert "idl/WFPlaceholders.idl" in cmake


def _signatures(cmd: list[str], includes: list[Path], idl_files: list[Path]) -> set[str]:
    lines: set[str] = set()
    for idl in idl_files:
        run = subprocess.run(cmd + ["-p", str(BACK_END), "-b", "wf_signatures", *[f"-I{d}" for d in includes],
                                    str(idl)], capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"omniidl {idl}:\n{run.stdout}{run.stderr}"
        lines |= {line for line in run.stdout.splitlines() if line}
    return lines


def _in_scope(line: str, scope: str) -> bool:
    declared = line.split(" ")[1]
    return declared == scope or declared.startswith(scope + "::")


def test_served_framework_idl_matches_the_official_appendix_c_idl(tmp_path):
    cmd = omniidl_command()
    if cmd is None:
        pytest.skip("omniidl is not installed or does not run (package omniidl)")
    if not (OFFICIAL / "CF.idl").is_file():
        pytest.skip("no official SCA 4.1 IDL in third_party/sca41-official/idl")
    from wf.generators import sca

    gen = tmp_path / "gen"
    for art in sca.plan(load_ir("host_linux")):
        if art.path.endswith(".idl"):
            target = tmp_path / art.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(art.content)
    framework = gen / "sca" / "framework" / "idl"
    ours = _signatures(cmd, [gen / "sca" / "idl", framework],
                       [framework / "CF_framework.idl", framework / "CF_StandardEvent.idl"])
    official_files = sorted(p for p in OFFICIAL.glob("*.idl") if "template <" not in p.read_text(errors="replace"))
    official = _signatures(cmd, [OFFICIAL], official_files)
    for scope in SERVED_SCOPES:
        # a forward declaration (CF_device.idl declares CF::FileSystem) is not a difference
        mine = {line for line in ours if _in_scope(line, scope) and not line.startswith("forward ")}
        theirs = {line for line in official if _in_scope(line, scope)}
        assert mine, scope
        assert mine == theirs, (f"{scope} differs from the official IDL:\n  only here: {sorted(mine - theirs)}\n"
                                f"  only there: {sorted(theirs - mine)}")
