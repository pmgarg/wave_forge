"""End to end on Linux: the SCA adapters drive the real generated components.

`wf generate` (all backends) writes the reference waveform for deployment host_linux with fresh
user skeletons; a small CMake project builds the native backend's component libraries, the
runtime, the SCA adapter library and tests/sca/cpp/sca_real_components.cpp into one program;
the program drives app, mac and phy through CF::LifeCycle, CF::PropertySet,
CF::ControllableInterface, CF::TestableInterface and CF::PortAccessor and must print RESULT ok.

The names this test takes from the native backend's output (wf_assembly_app, wf_assembly_wire,
the wf_component_<Component>_<impl> targets) are not part of docs/contracts.md. When they are
not there the test skips and says so; see docs/contract-requests/sca.md, request C-2.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import generators
from wf.paths import repo_root, runtime_dir

CPP = Path(__file__).parent / "cpp" / "sca_real_components.cpp"
REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
COMPONENT_TARGETS = ["wf_component_AppSource_linux_c", "wf_component_MacScheduler_linux_c",
                     "wf_component_PhyLoopback_linux_c"]


def test_adapters_drive_the_real_generated_components_on_linux(tmp_path):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    if shutil.which("g++") is None or shutil.which("cc") is None:
        pytest.skip("a C and a C++ compiler are needed")
    if "native" not in generators.available_backends():
        pytest.skip("the native backend is not available in this checkout")
    if not (runtime_dir() / "CMakeLists.txt").is_file():
        pytest.skip("the runtime has no CMakeLists.txt in this checkout")

    out = tmp_path / "out"
    user = tmp_path / "user"
    gen = subprocess.run([sys.executable, "-m", "wf", "generate", str(REF_MODEL), "--deployment", "host_linux",
                          "--out", str(out), "--user-dir", str(user)], capture_output=True, text=True, timeout=300)
    assert gen.returncode == 0, gen.stdout + gen.stderr

    assembly_h = out / "gen" / "processes" / "apu_main" / "assembly.h"
    gen_cmake = out / "gen" / "CMakeLists.txt"
    missing = []
    if not assembly_h.is_file() or not gen_cmake.is_file():
        missing.append("gen/processes/apu_main/assembly.h or gen/CMakeLists.txt")
    else:
        header, project = assembly_h.read_text(), gen_cmake.read_text()
        missing += [n for n in ("wf_assembly_app", "wf_assembly_wire") if n not in header]
        missing += [t for t in COMPONENT_TARGETS + ["wf_gen_common"] if t not in project]
    if missing:
        pytest.skip("the native backend output does not provide " + ", ".join(missing)
                    + " (names that are not part of the contract)")

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (project_dir / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(sca_real_components C CXX)\n"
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
        f'add_executable(sca_real_components "{CPP.as_posix()}" "{(out / "gen/processes/apu_main/assembly.c").as_posix()}")\n'
        f'target_include_directories(sca_real_components PRIVATE "{(out / "gen/processes/apu_main").as_posix()}")\n'
        "target_compile_options(sca_real_components PRIVATE -fno-exceptions -fno-rtti)\n"
        "target_link_libraries(sca_real_components PRIVATE wf_sca_adapters\n  "
        + "\n  ".join(COMPONENT_TARGETS) + "\n  wf_gen_common wf_runtime wf_osal_posix)\n")
    build = tmp_path / "build"
    configure = subprocess.run([cmake, "-S", str(project_dir), "-B", str(build)],
                               capture_output=True, text=True, timeout=600)
    if configure.returncode != 0 and "WF_SKIP:" in configure.stderr:
        pytest.skip(configure.stderr.split("WF_SKIP:")[1].splitlines()[0].strip())
    assert configure.returncode == 0, configure.stdout[-4000:] + configure.stderr[-4000:]
    compiled = subprocess.run([cmake, "--build", str(build), "--target", "sca_real_components"],
                              capture_output=True, text=True, timeout=900)
    assert compiled.returncode == 0, compiled.stdout[-6000:] + compiled.stderr[-6000:]
    exe = next(build.rglob("sca_real_components"))
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    lines = run.stdout.strip().splitlines()
    assert lines[-1] == "RESULT ok", run.stdout
    for step in ("initialize", "configure", "ports", "start", "stop", "releaseObject"):
        assert step in lines, f"step {step} missing from the transcript"
    assert "  mac provides from_app (IDL:RefWaveform/PduPush:1.0)" in lines
    assert "  mac.to_phy / c_mac_phy: STATICALLY_CONNECTED" in lines
    assert any(line.startswith("  mac  started=1 properties: slot_budget=8 slots=0") for line in lines)
