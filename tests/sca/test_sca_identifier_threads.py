"""Review 05, S-13 (component identifier) and S-12 (thread safety) of the SCA adapters (FIX-SCA).

S-13 (SCA 4.1 SCA6, SCA77, SCA387, SCA388, SCA442): an application component deployed by
ApplicationFactory::create() through its ApplicationComponentFactory gets the Component Identifier
"<componentinstantiation id>:<application name>"; a device keeps its DCD componentinstantiation id.
The adapter keeps the identifier in fixed static storage (WF_SCA_IDENTIFIER_MAX), and every lookup by
identifier (assembly find, ApplicationManager::adapter, the facade's Node::findComponent, the
component factory) accepts both forms.

S-12: each wf_sca::Resource serialises its operations through a gate made of the runtime OSAL lock
and event. tests/sca/cpp/sca_identifier_threads.cpp drives one adapter from two threads; it is
built once normally and once with -fsanitize=thread (as tests/runtime does its TSan run), and must
report no data race.
"""
from __future__ import annotations

import os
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
CPP = Path(__file__).parent / "cpp" / "sca_identifier_threads.cpp"


@pytest.fixture(scope="module")
def files() -> dict[str, str]:
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    ir, diags = compiler.compile_file(SHOWCASE / "model.json", "host_linux")
    assert ir is not None, [d.format() for d in diags.items]
    return {a.path[len("gen/sca/"):]: a.content for a in sca.plan(ir)}


def _body(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start:text.find("\n}\n", start)]


# ---- S-13: generation -----------------------------------------------------------------------
def test_resource_keeps_the_identifier_in_fixed_storage(files):
    hpp, cpp = files["include/wf_sca/Resource.hpp"], files["src/Resource.cpp"]
    assert "#define WF_SCA_IDENTIFIER_MAX" in hpp
    assert "char identifier_[WF_SCA_IDENTIFIER_MAX]" in hpp
    for decl in ("bool setIdentifier(const char *identifier) noexcept;",
                 "bool assignApplicationIdentifier(const char *applicationName) noexcept;",
                 "const char *instanceId() const noexcept;", "bool identifiedBy(const char *id) const noexcept;"):
        assert decl in hpp, decl
    assign = _body(cpp, "bool Resource::assignApplicationIdentifier(")
    assert "identifier_[a] = ':';" in assign and "WF_SCA_IDENTIFIER_MAX" in assign
    assert "malloc" not in cpp and "new " not in _body(cpp, "bool Resource::setIdentifier(")


def test_the_factory_assigns_the_sca77_identifier(files):
    factory = files["framework/src/ComponentFactory.cpp"]
    create = _body(factory, "wf_status createThroughFactory(Node &node, const char *componentId, const char *applicationName)")
    assert "identifier[a] = ':';" in create and "createComponent(identifier," in create
    made = _body(factory, "CF::FrameworkStatus ApplicationComponentFactory::createComponent(")
    assert "setIdentifier(stored)" in made and "ids_[created_.length]" in made
    header = files["framework/include/wf_sca/ComponentFactory.hpp"]
    assert "char ids_[WF_SCA_FW_MAX_COMPONENTS][WF_SCA_IDENTIFIER_MAX];" in header
    framework = files["framework/src/Framework.cpp"]
    assert "createThroughFactory(*node_, entry.identifier, a.name_)" in framework
    assert "deployedIdentifier(*node_, entry.identifier)" in framework
    assert "identifier[len] == ':'" in _body(framework, "const ComponentEntry *Node::findComponent(")


def test_lookups_accept_both_identifier_forms(files):
    assembly = files["processes/apu_main/apu_main_sca.cpp"]
    assert "components_[i]->identifiedBy(identifier)" in assembly
    manager = files["src/ApplicationManager.cpp"]
    assert "adapters_[i]->identifiedBy(identifier)" in _body(manager, "Resource *ApplicationManager::adapter(")
    assert "known->identifier()" in _body(manager, "CF::Status ApplicationManager::getComponents(")


def test_the_corba_server_assigns_and_the_client_checks_the_identifier():
    templates = repo_root() / "host" / "wf" / "generators" / "sca_corba" / "templates"
    server = (templates / "server.cpp.tmpl").read_text(encoding="utf-8")
    assert "core.assignApplicationIdentifier(application_name)" in server
    client = (templates / "client.cpp.tmpl").read_text(encoding="utf-8")
    assert 'c.kind == "application" ? c.id + ":" + application_name.in() : c.id' in client
    servants = (templates / "servants.cpp.tmpl").read_text(encoding="utf-8")
    assert "return resource_.instanceId();" in servants


# ---- S-12: generation -----------------------------------------------------------------------
GATED = ("CF::Status Resource::initialize() noexcept {", "CF::Status Resource::releaseObject() noexcept {",
         "bool Resource::started() const noexcept {", "CF::Status Resource::start() noexcept {",
         "CF::Status Resource::stop() noexcept {", "CF::Status Resource::configure(", "CF::Status Resource::query(",
         "CF::Status Resource::runTest(", "CF::Status Resource::connectUsesPorts(",
         "CF::Status Resource::disconnectPorts(", "CF::Status Resource::getProvidesPorts(",
         "wf_status Resource::lastRuntimeStatus() const noexcept {")


def test_every_adapter_operation_goes_through_the_gate(files):
    hpp, cpp = files["include/wf_sca/Resource.hpp"], files["src/Resource.cpp"]
    assert '#include "wf/wf_osal.h"' in hpp
    assert "mutable wf_osal_lock gate_lock_;" in hpp and "mutable wf_osal_event gate_event_;" in hpp
    for signature in GATED:
        assert "const Gate gate(*this);" in _body(cpp, signature), signature
    enter = _body(cpp, "void Resource::gateEnter() const noexcept {")
    # The OSAL short lock is held only around the busy flag, never across the runtime call.
    assert "wf_osal_lock_acquire" in enter and "wf_osal_event_wait" in enter and "wf_app_" not in enter
    assert "std::atomic<std::uint32_t> g_lifecycle_sequence" in cpp


# ---- build and run: S-13 behaviour and the two-thread stress test, plain and under TSan ------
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


@pytest.fixture(scope="module")
def generated(tmp_path_factory) -> Path:
    _need_tools()
    tmp = tmp_path_factory.mktemp("fixsca_gen")
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(SHOWCASE / "user", user)
    gen = subprocess.run([sys.executable, "-m", "wf", "generate", str(SHOWCASE / "model.json"),
                          "--deployment", "host_linux", "--out", str(out), "--user-dir", str(user),
                          "--backends", "native,sca"], capture_output=True, text=True, timeout=300)
    assert gen.returncode == 0, gen.stdout + gen.stderr
    return out / "gen" / "sca"


def _tsan_reason(tmp: Path) -> str | None:
    src = tmp / "probe.cpp"
    src.write_text("#include <thread>\nint main() { std::thread t([] {}); t.join(); return 0; }\n")
    exe = tmp / "probe"
    proc = subprocess.run(["g++", "-fsanitize=thread", "-pthread", str(src), "-o", str(exe)],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        return "g++ cannot link -fsanitize=thread (runtime library not installed)"
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        return f"a -fsanitize=thread program does not run on this host: {proc.stderr.strip()[-300:]}"
    return None


def _build_and_run(tmp: Path, gen_sca: Path, sanitize: str) -> subprocess.CompletedProcess:
    cmake = _need_tools()
    project = tmp / "project"
    project.mkdir()
    flags = "-fsanitize=thread;-fno-omit-frame-pointer" if sanitize == "thread" else ""
    text = ("cmake_minimum_required(VERSION 3.16)\n"
            "project(sca_identifier_threads C CXX)\n"
            'set(WF_FREERTOS_DIR "/nonexistent" CACHE PATH "" FORCE)\n'
            f'set(WF_SANITIZE "{sanitize}" CACHE STRING "" FORCE)\n'
            "find_package(Threads REQUIRED)\n"
            f'add_subdirectory("{runtime_dir().as_posix()}" wf_runtime)\n'
            f'add_subdirectory("{gen_sca.as_posix()}" sca)\n'
            f'add_executable(sca_identifier_threads "{CPP.as_posix()}")\n'
            "target_compile_features(sca_identifier_threads PRIVATE cxx_std_17)\n"
            "target_compile_options(sca_identifier_threads PRIVATE -fno-exceptions -fno-rtti -Wall -Wextra -Werror)\n"
            "target_link_libraries(sca_identifier_threads PRIVATE wf_sca_adapters wf_runtime wf_osal_posix "
            "Threads::Threads)\n")
    if flags:
        text += (f'target_compile_options(wf_sca_adapters PRIVATE "{flags}")\n'
                 f'target_compile_options(sca_identifier_threads PRIVATE "{flags}")\n'
                 'target_link_options(sca_identifier_threads PRIVATE "-fsanitize=thread")\n')
    (project / "CMakeLists.txt").write_text(text)
    build = tmp / "build"
    configure = subprocess.run([cmake, "-S", str(project), "-B", str(build)], capture_output=True, text=True,
                               timeout=600)
    assert configure.returncode == 0, configure.stdout[-4000:] + configure.stderr[-4000:]
    compiled = subprocess.run([cmake, "--build", str(build), "--target", "sca_identifier_threads", "-j2"],
                              capture_output=True, text=True, timeout=900)
    assert compiled.returncode == 0, compiled.stdout[-6000:] + compiled.stderr[-6000:]
    exe = next(p for p in build.rglob("sca_identifier_threads") if p.is_file() and os.access(p, os.X_OK))
    env = dict(os.environ, TSAN_OPTIONS="halt_on_error=1 exitcode=66 second_deadlock_stack=1")
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=300, env=env)


def _assert_ran(run: subprocess.CompletedProcess) -> None:
    lines = run.stdout.strip().splitlines()
    assert run.returncode == 0 and lines and lines[-1] == "RESULT ok", run.stdout + run.stderr[-6000:]
    assert "identifier" in lines and "state" in lines and "testValues" in lines and any(re.fullmatch(r"threads \d+", line) for line in lines), run.stdout
    assert "WARNING: ThreadSanitizer" not in run.stderr, run.stderr[-6000:]


def test_identifier_and_two_threads(tmp_path, generated):
    _assert_ran(_build_and_run(tmp_path, generated, ""))


def test_two_threads_under_thread_sanitizer(tmp_path, generated):
    reason = _tsan_reason(tmp_path)
    if reason is not None:
        pytest.skip(reason)
    _assert_ran(_build_and_run(tmp_path, generated, "thread"))
