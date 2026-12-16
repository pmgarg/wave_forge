"""End to end on Linux: the SCA adapters drive the real generated components of the showcase.

`wf generate` (backends native and sca) writes examples/sca_showcase for deployment host_linux,
with a copy of the example's user logic; a small CMake project builds the native backend's
component libraries, the runtime, the SCA adapter library and tests/sca/cpp/sca_adapter_walk.cpp
into one program. The program walks

    initialize -> configure (scalar, string, struct, sequence) -> connect -> start -> traffic
    -> disconnect -> refused sends counted -> reconnect -> every frame returned -> stop
    -> releaseObject

and, on the device, allocate / deallocate with the usage state and the administrative state,
through the generated adapters, and must print RESULT ok.

The names this test takes from the native backend's output (wf_assembly_app, wf_assembly_wire,
the wf_component_<Component>_<impl> targets) are not part of docs/contracts.md. When they are
not there the test skips and says so.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import generators
from wf.paths import repo_root, runtime_dir

CPP = Path(__file__).parent / "cpp" / "sca_adapter_walk.cpp"
GENERIC_CPP = Path(__file__).parent / "cpp" / "sca_generic_adapters.cpp"
RTTI_CPP = Path(__file__).parent / "cpp" / "sca_rtti_consumer.cpp"
SHOWCASE = repo_root() / "examples" / "sca_showcase"
COMPONENT_TARGETS = ["wf_component_Controller_linux_c", "wf_component_Modem_linux_c",
                     "wf_component_RadioDevice_linux_c"]
STEPS = ("identify", "initialize", "configure", "exceptions", "ports", "start", "traffic", "disconnect",
         "reconnect", "device", "complete", "stop", "releaseObject")
ALLOCATORS = ("malloc", "calloc", "realloc", "free", "_Znwm", "_Znam", "_ZdlPv", "_ZdaPv", "_ZdlPvm",
              "aligned_alloc", "posix_memalign", "strdup")


def _need_tools() -> str:
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    if shutil.which("g++") is None or shutil.which("cc") is None:
        pytest.skip("a C and a C++ compiler are needed")
    if "native" not in generators.available_backends():
        pytest.skip("the native backend is not available in this checkout")
    if not (runtime_dir() / "CMakeLists.txt").is_file():
        pytest.skip("the runtime has no CMakeLists.txt in this checkout")
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return cmake


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The showcase generated and the walk program built; (program, build directory)."""
    cmake = _need_tools()
    tmp_path = tmp_path_factory.mktemp("sca_walk")
    out = tmp_path / "out"
    user = tmp_path / "user"
    shutil.copytree(SHOWCASE / "user", user)     # nothing is written into the examples directory
    gen = subprocess.run([sys.executable, "-m", "wf", "generate", str(SHOWCASE / "model.json"),
                          "--deployment", "host_linux", "--out", str(out), "--user-dir", str(user),
                          "--backends", "native,sca"], capture_output=True, text=True, timeout=300)
    assert gen.returncode == 0, gen.stdout + gen.stderr

    assembly_h = out / "gen" / "processes" / "apu_main" / "assembly.h"
    gen_cmake = out / "gen" / "CMakeLists.txt"
    missing = []
    if not assembly_h.is_file() or not gen_cmake.is_file():
        missing.append("gen/processes/apu_main/assembly.h or gen/CMakeLists.txt")
    else:
        header, project = assembly_h.read_text(), gen_cmake.read_text()
        missing += [n for n in ("wf_assembly_app", "wf_assembly_wire", "wf_assembly_start_contexts",
                                "wf_assembly_activate", "wf_assembly_deactivate") if n not in header]
        missing += [t for t in COMPONENT_TARGETS + ["wf_gen_common"] if t not in project]
    if missing:
        pytest.skip("the native backend output does not provide " + ", ".join(missing)
                    + " (names that are not part of the contract)")

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    process_dir = (out / "gen" / "processes" / "apu_main").as_posix()
    (project_dir / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(sca_adapter_walk C CXX)\n"
        f'set(WF_RUNTIME_DIR "{runtime_dir().as_posix()}")\n'
        f'set(WF_USER_DIR "{user.as_posix()}")\n'
        'set(WF_COMPONENT_TESTS OFF CACHE BOOL "" FORCE)\n'
        # only the POSIX platform is needed here; do not depend on the FreeRTOS checkout
        'set(WF_FREERTOS_DIR "/nonexistent" CACHE PATH "" FORCE)\n'
        f'add_subdirectory("{(out / "gen").as_posix()}" gen)\n'
        "if(NOT TARGET wf_sca_adapters)\n"
        f'  add_subdirectory("{(out / "gen" / "sca").as_posix()}" sca)\n'
        "endif()\n"
        "if(NOT TARGET wf_osal_posix)\n"
        '  message(FATAL_ERROR "WF_SKIP: the runtime has no target wf_osal_posix")\n'
        "endif()\n"
        f'add_executable(sca_adapter_walk "{CPP.as_posix()}" "{process_dir}/assembly.c")\n'
        f'target_include_directories(sca_adapter_walk PRIVATE "{process_dir}")\n'
        "target_compile_features(sca_adapter_walk PRIVATE cxx_std_17)\n"
        "target_compile_options(sca_adapter_walk PRIVATE -Wall -Wextra)\n"
        "target_link_libraries(sca_adapter_walk PRIVATE wf_sca_adapters\n  "
        + "\n  ".join(COMPONENT_TARGETS) + "\n  wf_gen_common wf_runtime wf_osal_posix)\n"
        f'add_executable(sca_generic_adapters "{GENERIC_CPP.as_posix()}")\n'
        "target_compile_features(sca_generic_adapters PRIVATE cxx_std_17)\n"
        "target_compile_options(sca_generic_adapters PRIVATE -fno-exceptions -fno-rtti -Wall -Wextra)\n"
        "target_link_libraries(sca_generic_adapters PRIVATE wf_sca_adapters wf_runtime wf_osal_posix)\n"
        # S-07: default compiler flags; -fno-rtti comes from wf_sca_adapters as a usage requirement
        f'add_executable(sca_rtti_consumer "{RTTI_CPP.as_posix()}")\n'
        "target_compile_features(sca_rtti_consumer PRIVATE cxx_std_17)\n"
        "target_link_libraries(sca_rtti_consumer PRIVATE wf_sca_adapters wf_runtime wf_osal_posix)\n")
    build = tmp_path / "build"
    configure = subprocess.run([cmake, "-S", str(project_dir), "-B", str(build)],
                               capture_output=True, text=True, timeout=600)
    if configure.returncode != 0 and "WF_SKIP:" in configure.stderr:
        pytest.skip(configure.stderr.split("WF_SKIP:")[1].splitlines()[0].strip())
    assert configure.returncode == 0, configure.stdout[-4000:] + configure.stderr[-4000:]
    compiled = subprocess.run([cmake, "--build", str(build), "--target", "sca_adapter_walk", "sca_generic_adapters",
                               "sca_rtti_consumer"],
                              capture_output=True, text=True, timeout=900)
    assert compiled.returncode == 0, compiled.stdout[-6000:] + compiled.stderr[-6000:]
    return next(p for p in build.rglob("sca_adapter_walk") if p.is_file()), build


def test_adapters_walk_the_real_showcase_components_on_linux(built):
    exe, _build = built
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    lines = run.stdout.strip().splitlines()
    assert lines[-1] == "RESULT ok", run.stdout
    assert [line for line in lines if line in STEPS] == list(STEPS), run.stdout
    assert "  modem provides mgmt (IDL:ScaShowcase/ModemMgmt:1.0)" in lines
    assert "  component radio profile RadioDevice.spd.xml" in lines
    refused = [line for line in lines if line.startswith("  refused sends on c_tx: ")]
    assert refused and int(refused[0].rsplit(" ", 1)[1]) >= 3


def test_generic_adapters_remote_connection_refused_lifecycle_and_capacity_rollback(built):
    """A connection whose sending end is in another process is only recorded (a distinguishable
    status), a refused life-cycle call is reported with its cause, a capacity set is all or nothing."""
    _exe, build = built
    exe = next(p for p in build.rglob("sca_generic_adapters") if p.is_file())
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.strip().splitlines() == ["lifecycle", "remote connection", "capacity",
                                               "producer log level", "RESULT ok"]   # WP-B


def test_the_adapter_library_calls_no_allocator(built):
    """Zero-heap rule: the adapter library has no reference to an allocation function, so its
    operations cannot allocate, before or after the freeze point."""
    _exe, build = built
    nm = shutil.which("nm")
    if nm is None:
        pytest.skip("nm is not installed")
    library = next(build.rglob("libwf_sca_adapters.a"))
    listing = subprocess.run([nm, "-u", str(library)], capture_output=True, text=True, timeout=60)
    assert listing.returncode == 0, listing.stderr
    undefined = {line.split()[-1] for line in listing.stdout.splitlines() if line.strip().startswith("U ")}
    assert undefined, "nm listed no undefined symbol: the check would be vacuous"
    assert not undefined & set(ALLOCATORS), sorted(undefined & set(ALLOCATORS))
    assert not {s for s in undefined if s.startswith("__cxa_")}, "exception or RTTI support is referenced"


def test_a_consumer_with_default_flags_links_the_adapter_library(built):
    """Review 05 S-07: -fno-rtti is exported by wf_sca_adapters (C++ only), so a C++ file compiled with
    the default flags that derives from wf_sca::Resource links; the C file of the walk keeps its flags."""
    _exe, build = built
    exe = next(p for p in build.rglob("sca_rtti_consumer") if p.is_file())
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "RESULT ok", run.stdout + run.stderr
    commands = "\n".join(p.read_text(errors="replace") for p in build.rglob("*.ninja")) + "\n".join(
        p.read_text(errors="replace") for p in build.rglob("flags.make"))
    assert "-fno-rtti" in commands
