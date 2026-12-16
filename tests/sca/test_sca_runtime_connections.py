"""Review 05, S-08 (FIX-SCA): CF::PortAccessor connections made at run time.

SCA 4.1 SCA7 has connectUsesPorts make the connection the caller names: its connectionId and the
provides port reference. The adapters used to accept only the connections of the model. Now a
new connectionId with the reference of a provides port of the same interface in the process (from
getProvidesPorts) connects the uses port to that port: the runtime points the uses port's own
sending connection at it (wf_app_connect_ports), and the connection is recorded in a static table
of WF_SCA_RUNTIME_CONNECTIONS slots sized at generation time. InvalidPort errorCode follows
section 3.1.3.2.1.2.3.6 (1 reference, 2 connectionId, 3 port, 4 maximum connections).

The behaviour is checked by tests/sca/cpp/sca_runtime_connections.cpp (built plain and with
-fsanitize=thread), the runtime side by runtime/tests/test_conn_retarget.c, the generated tables
here, and the showcase's sca_demo by tests/sca_framework/test_fw_runtime_connections.py.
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
from wf.generators import native, sca
from wf.paths import repo_root, runtime_dir

SHOWCASE = repo_root() / "examples" / "sca_showcase"
CPP = Path(__file__).parent / "cpp" / "sca_runtime_connections.cpp"


def _ir(deployment: str = "host_linux") -> dict:
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    ir, diags = compiler.compile_file(SHOWCASE / "model.json", deployment)
    assert ir is not None, [d.format() for d in diags.items]
    return ir


@pytest.fixture(scope="module")
def files() -> dict[str, str]:
    return {a.path[len("gen/sca/"):]: a.content for a in sca.plan(_ir())}


@pytest.fixture(scope="module")
def assembly() -> str:
    arts = {a.path: a.content for a in native.plan(_ir())}
    return arts["gen/processes/apu_main/assembly.c"]


def _body(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start:text.find("\n}\n", start)]


# ---- generation ---------------------------------------------------------------------------------
def test_the_error_codes_are_the_specifications(files):
    cf = files["include/CF/CF.hpp"]
    for name, value in (("ERROR_INVALID_REFERENCE", 1), ("ERROR_INVALID_CONNECTION", 2), ("ERROR_UNKNOWN_PORT", 3),
                        ("ERROR_MAX_CONNECTIONS", 4)):
        assert re.search(rf"\b{name} = {value},", cf), name
    assert "3.1.3.2.1.2.3.6" in cf
    assert "the specification leaves them to the implementation" not in cf


def test_the_process_lists_its_ports_and_the_queues_have_room(assembly):
    # Every port of the process, with the sending connection of a uses port and the context and
    # handler of a provides port; the context queues of the provides ports that a uses port of
    # the same interface could be pointed at get that connection's depth as well.
    assert "static const wf_port_entry app_ports[] = {" in assembly
    assert '.instance = "modem", .port = "to_radio", .provides = false, .interface_id = "FramePush"' in assembly
    assert ".conn = &conn_c_tx, .kind = WF_CONN_LOCAL_QUEUE" in assembly
    assert ('.instance = "modem", .port = "from_radio", .provides = true' in assembly
            and ".handler = Modem_handle_from_radio, .dst_instance = &inst_modem" in assembly)
    assert ".ports = app_ports," in assembly and ".port_count = (uint32_t)COUNT_OF(app_ports)," in assembly
    modem = re.search(r"static wf_event queue_ctx_modem_main\[(\d+)\];\s+/\* (.*) \*/", assembly)
    assert modem and "32 (c_tx at run time)" in modem.group(2)
    radio = re.search(r"static wf_event queue_ctx_radio_io\[(\d+)\];\s+/\* (.*) \*/", assembly)
    assert radio and "32 (c_rx at run time)" in radio.group(2)
    # request/reply ports keep their own interfaces: no extra room for them here
    assert "c_radio__call at run time" not in assembly


def test_the_slot_table_is_sized_at_generation(files):
    cmake = files["CMakeLists.txt"]
    # host_linux: c_tx and c_rx are the in-process connections that are not request/reply parts
    assert 'set(WF_SCA_RUNTIME_CONNECTIONS "2" CACHE STRING' in cmake
    assert "target_compile_definitions(wf_sca_adapters PUBLIC WF_SCA_RUNTIME_CONNECTIONS=${WF_SCA_RUNTIME_CONNECTIONS})" in cmake
    hpp = files["include/wf_sca/Resource.hpp"]
    assert "#ifndef WF_SCA_RUNTIME_CONNECTIONS" in hpp and "static_assert(WF_SCA_RUNTIME_CONNECTIONS >= 1" in hpp
    assert "const char *lastInvalidReason() const noexcept" in hpp
    cpp = files["src/Resource.cpp"]
    assert "RuntimeSlot g_runtime[WF_SCA_RUNTIME_CONNECTIONS];" in cpp
    assert "char id[WF_SCA_IDENTIFIER_MAX];" in cpp
    assert not re.search(r"\b(malloc|calloc|realloc)\s*\(", cpp)
    assert not re.search(r"\bnew\s+[A-Za-z_][\w:<>]*\s*[\(\[{;]", cpp)


def test_split_deployment_has_fewer_slots():
    ir = _ir("host_split")
    cmake = {a.path: a.content for a in sca.plan(ir)}["gen/sca/CMakeLists.txt"]
    # only c_radio's request/reply parts stay in one process; they are not counted: one slot minimum
    assert 'set(WF_SCA_RUNTIME_CONNECTIONS "1" CACHE STRING' in cmake


def test_connect_uses_ports_makes_new_connections(files):
    cpp = files["src/Resource.cpp"]
    connect = _body(cpp, "CF::Status Resource::connectUsesPorts(")
    assert "const PortScope port_scope;" in connect
    assert "checkNewConnection(entry, named, planned, planned_count, &uses, &target)" in connect
    assert "wf_app_connect_ports(app_, uses->instance, uses->port, target->instance" in connect
    assert "undo();" in connect   # SCA519
    check = _body(cpp, "CF::Status Resource::checkNewConnection(")
    for code in ("ERROR_INVALID_REFERENCE", "ERROR_INVALID_CONNECTION", "ERROR_MAX_CONNECTIONS", "ERROR_REFUSED"):
        assert code in check, code
    disconnect = _body(cpp, "CF::Status Resource::disconnectPorts(")
    assert "endSlot(app_, slot)" in disconnect and "slotEndIs(*slot, me, id.portName)" in disconnect
    release = _body(cpp, "CF::Status Resource::releaseObject() noexcept {")
    assert "endRuntimeConnectionsOfThis();" in release and "const PortScope port_scope;" in release


def test_readme_states_what_can_be_connected(files):
    readme = files["README.md"]
    assert "Connections made at run time (FIX-SCA S-08, SCA7)" in readme
    assert "`WF_SCA_RUNTIME_CONNECTIONS`" in readme and "3.1.3.2.1.2.3.6" in readme
    assert "The set of connections that can be made is the model's" not in readme
    assert "cannot be made" not in readme
    assert "`wf_app_connect_ports`" in readme
    assert "so it is made again there" in readme and "`BAD_INV_ORDER` / `OBJECT_NOT_EXIST`" in readme


# ---- build and run ------------------------------------------------------------------------------
def _need_tools() -> str:
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    if shutil.which("g++") is None or shutil.which("cc") is None:
        pytest.skip("a C and a C++ compiler are needed")
    if not (runtime_dir() / "CMakeLists.txt").is_file():
        pytest.skip("the runtime has no CMakeLists.txt in this checkout")
    return cmake


@pytest.fixture(scope="module")
def generated(tmp_path_factory) -> Path:
    _need_tools()
    _ir()
    tmp = tmp_path_factory.mktemp("fixsca_rtconn")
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
            "project(sca_runtime_connections C CXX)\n"
            'set(WF_FREERTOS_DIR "/nonexistent" CACHE PATH "" FORCE)\n'
            f'set(WF_SANITIZE "{sanitize}" CACHE STRING "" FORCE)\n'
            # two slots, whatever the model; a short drain timeout for the SCA519 case
            'set(WF_SCA_RUNTIME_CONNECTIONS "2" CACHE STRING "" FORCE)\n'
            "find_package(Threads REQUIRED)\n"
            f'add_subdirectory("{runtime_dir().as_posix()}" wf_runtime)\n'
            f'add_subdirectory("{gen_sca.as_posix()}" sca)\n'
            "target_compile_definitions(wf_sca_adapters PRIVATE WF_SCA_DRAIN_TIMEOUT_US=500000u)\n"
            f'add_executable(sca_runtime_connections "{CPP.as_posix()}")\n'
            "target_compile_features(sca_runtime_connections PRIVATE cxx_std_17)\n"
            "target_compile_options(sca_runtime_connections PRIVATE -fno-exceptions -fno-rtti -Wall -Wextra -Werror)\n"
            "target_link_libraries(sca_runtime_connections PRIVATE wf_sca_adapters wf_runtime wf_osal_posix "
            "Threads::Threads)\n")
    if flags:
        text += (f'target_compile_options(wf_sca_adapters PRIVATE "{flags}")\n'
                 f'target_compile_options(sca_runtime_connections PRIVATE "{flags}")\n'
                 'target_link_options(sca_runtime_connections PRIVATE "-fsanitize=thread")\n')
    (project / "CMakeLists.txt").write_text(text)
    build = tmp / "build"
    configure = subprocess.run([cmake, "-S", str(project), "-B", str(build)], capture_output=True, text=True,
                               timeout=600)
    assert configure.returncode == 0, configure.stdout[-4000:] + configure.stderr[-4000:]
    compiled = subprocess.run([cmake, "--build", str(build), "--target", "sca_runtime_connections", "-j2"],
                              capture_output=True, text=True, timeout=900)
    assert compiled.returncode == 0, compiled.stdout[-6000:] + compiled.stderr[-6000:]
    exe = next(p for p in build.rglob("sca_runtime_connections") if p.is_file() and os.access(p, os.X_OK))
    env = dict(os.environ, TSAN_OPTIONS="halt_on_error=1 exitcode=66 second_deadlock_stack=1")
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=600, env=env)


def _assert_ran(run: subprocess.CompletedProcess) -> None:
    lines = run.stdout.strip().splitlines()
    assert run.returncode == 0 and lines and lines[-1] == "RESULT ok", run.stdout + run.stderr[-6000:]
    assert "walk" in lines, run.stdout
    threads = next((line for line in lines if line.startswith("threads ")), "")
    made, _cut, sent = (int(x) for x in threads.split()[1:4])
    assert made > 0 and sent > 0, run.stdout
    assert "WARNING: ThreadSanitizer" not in run.stderr, run.stderr[-6000:]


def test_runtime_connections_through_the_adapters(tmp_path, generated):
    _assert_ran(_build_and_run(tmp_path, generated, ""))


def test_runtime_connections_under_thread_sanitizer(tmp_path, generated):
    reason = _tsan_reason(tmp_path)
    if reason is not None:
        pytest.skip(reason)
    _assert_ran(_build_and_run(tmp_path, generated, "thread"))
