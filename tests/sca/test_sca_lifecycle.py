"""Review 04, B1: the application life cycle goes through the per-component SCA adapters.

Generation checks (no compiler needed):
  - wf_sca::Resource counts its life-cycle calls (LifecycleCalls);
  - wf_sca::ApplicationManager::start / stop / releaseObject call the adapters, not
    wf_app_start / wf_app_stop / wf_app_release;
  - the framework facade's Application::start / stop / releaseObject, create()'s initialize and
    the component factories' release go through the adapters (wf_sca/AdapterControl.hpp).

Build check: tests/sca/cpp/sca_lifecycle_adapters.cpp, linked with the generated adapter library
and the real runtime, checks the order, the counts and the rollback of start.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import sca
from wf.paths import repo_root, runtime_dir

SHOWCASE = repo_root() / "examples" / "sca_showcase"
CPP = Path(__file__).parent / "cpp" / "sca_lifecycle_adapters.cpp"


def _plan(deployment: str) -> dict[str, str]:
    ir, diags = compiler.compile_file(SHOWCASE / "model.json", deployment)
    assert ir is not None, [d.format() for d in diags.items]
    return {a.path[len("gen/sca/"):]: a.content for a in sca.plan(ir)}


@pytest.fixture(scope="module")
def files() -> dict[str, str]:
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return _plan("host_linux")


def _body(text: str, signature: str) -> str:
    """The text of one function definition, from its signature to the next definition."""
    start = text.index(signature)
    end = text.find("\n}\n", start)
    return text[start:end]


def test_resource_counts_its_life_cycle_calls(files):
    hpp, cpp = files["include/wf_sca/Resource.hpp"], files["src/Resource.cpp"]
    assert "struct LifecycleCalls" in hpp and "lifecycleCalls() const noexcept" in hpp
    for op, field in (("initialize", "initialize"), ("releaseObject", "release"), ("start", "start"), ("stop", "stop")):
        assert f"++calls_.{field};" in _body(cpp, f"CF::Status Resource::{op}() noexcept {{"), op


def test_application_manager_goes_through_the_adapters(files):
    cpp = files["src/ApplicationManager.cpp"]
    for op, call in (("start", "Op::START"), ("stop", "Op::STOP"), ("releaseObject", "Op::RELEASE")):
        body = _body(cpp, f"CF::Status ApplicationManager::{op}() noexcept {{")
        assert call in body, op
        assert not re.search(r"wf_app_(start|stop|release)\(", body), f"{op} still calls the whole-application function"
    lifecycle = _body(cpp, "CF::Status ApplicationManager::lifecycle(")
    assert "resource.start()" in lifecycle and "resource.stop()" in lifecycle
    assert "resource.Resource::releaseObject()" in lifecycle


def test_the_facade_drives_the_life_cycle_through_the_adapters(files):
    fw = files["framework/src/Framework.cpp"]
    assert '#include "wf_sca/AdapterControl.hpp"' in fw
    for op in ("start", "stop"):
        body = _body(fw, f"CF::Status Application::{op}() noexcept {{")
        assert "processManager(" in body, op
        assert not re.search(r"wf_app_(start|stop)\(", body), op
    teardown = _body(fw, "bool Application::teardown() noexcept {")
    assert "LifecycleOp::STOP" in teardown and "LifecycleOp::RELEASE" in teardown
    assert "wf_app_component_stop" not in teardown and "wf_app_component_release" not in teardown
    create = _body(fw, "CF::FrameworkStatus ApplicationFactory::create(\n")
    assert "LifecycleOp::INITIALIZE" in create and "wf_app_component_initialize" not in create
    factory = files["framework/src/ComponentFactory.cpp"]
    release = _body(factory, "CF::Status ApplicationComponentFactory::releaseObject() noexcept {")
    assert "LifecycleOp::RELEASE" in release and "wf_app_component_release" not in release
    # The facade owns the one assembly of adapters of its process; the demo uses the same object.
    header, source = files["framework/include/wf_sca/ProcessAdapters.hpp"], files["framework/src/framework_adapters.cpp"]
    assert "#define WF_SCA_FW_PROCESS_ADAPTERS 1" in header and '#include "apu_main_sca.hpp"' in header
    # Framework.cpp needs only the generic declarations (no include directory of the adapters).
    assert "_sca.hpp" not in files["framework/include/wf_sca/AdapterControl.hpp"]
    assert "new (g_storage) apu_main_ScaAssembly(app)" in source
    assert "src/framework_adapters.cpp" in files["framework/CMakeLists.txt"]
    demo = files["framework/demo/sca_demo.cpp"]
    assert "g_assembly = &fw::processAssembly(wf_assembly_app);" in demo
    assert '#include "sca_demo_lifecycle.inc"' in demo
    assert "using B1Assembly = apu_main_ScaAssembly;" in files["framework/demo/sca_demo_lifecycle.inc"]


def test_split_deployment_gets_the_adapter_control_too():
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    split = _plan("host_split")
    if "framework/src/Framework.cpp" not in split:
        pytest.skip("host_split has no facade library")
    assert "framework/src/framework_adapters.cpp" in split
    assert "WF_SCA_FW_PROCESS_ADAPTERS" in split["framework/include/wf_sca/ProcessAdapters.hpp"]


def _need_tools() -> str:
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    if shutil.which("g++") is None or shutil.which("cc") is None:
        pytest.skip("a C and a C++ compiler are needed")
    if not (runtime_dir() / "CMakeLists.txt").is_file():
        pytest.skip("the runtime has no CMakeLists.txt in this checkout")
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return cmake


def test_application_manager_order_counts_and_rollback(tmp_path):
    cmake = _need_tools()
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(SHOWCASE / "user", user)
    gen = subprocess.run([sys.executable, "-m", "wf", "generate", str(SHOWCASE / "model.json"),
                          "--deployment", "host_linux", "--out", str(out), "--user-dir", str(user),
                          "--backends", "native,sca"], capture_output=True, text=True, timeout=300)
    assert gen.returncode == 0, gen.stdout + gen.stderr
    project = tmp_path / "project"
    project.mkdir()
    (project / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(sca_lifecycle_adapters C CXX)\n"
        'set(WF_FREERTOS_DIR "/nonexistent" CACHE PATH "" FORCE)\n'
        f'add_subdirectory("{runtime_dir().as_posix()}" wf_runtime)\n'
        f'add_subdirectory("{(out / "gen" / "sca").as_posix()}" sca)\n'
        f'add_executable(sca_lifecycle_adapters "{CPP.as_posix()}")\n'
        "target_compile_features(sca_lifecycle_adapters PRIVATE cxx_std_17)\n"
        "target_compile_options(sca_lifecycle_adapters PRIVATE -fno-exceptions -fno-rtti -Wall -Wextra -Werror)\n"
        "target_link_libraries(sca_lifecycle_adapters PRIVATE wf_sca_adapters wf_runtime wf_osal_posix)\n")
    build = tmp_path / "build"
    configure = subprocess.run([cmake, "-S", str(project), "-B", str(build)], capture_output=True, text=True,
                               timeout=600)
    assert configure.returncode == 0, configure.stdout[-4000:] + configure.stderr[-4000:]
    compiled = subprocess.run([cmake, "--build", str(build), "--target", "sca_lifecycle_adapters", "-j2"],
                              capture_output=True, text=True, timeout=900)
    assert compiled.returncode == 0, compiled.stdout[-6000:] + compiled.stderr[-6000:]
    exe = next(p for p in build.rglob("sca_lifecycle_adapters") if p.is_file())
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    lines = run.stdout.strip().splitlines()
    assert run.returncode == 0 and lines[-1] == "RESULT ok", run.stdout + run.stderr
    assert [line for line in lines if not line.startswith("RESULT")] == [
        "start", "component", "stop", "rollback", "releaseObject", "refused stop"], run.stdout   # STOP-BUG
