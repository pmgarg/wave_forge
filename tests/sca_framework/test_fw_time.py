"""WINNF-TIME2: the time service queries of the facade (wf_sca/TimeService.hpp, TS-3004-aligned).

Generation: the header for every deployment with a Linux process, the demo steps for the
one-process ones, the README section. Behaviour: tests/sca_framework/time_service_check.cpp
linked with the runtime of a generated build (conversions, queries without a reference,
provision only when better, specific times, values that do not fit), and the steps of sca_demo.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from fw_support import CASE_IDS, CASES, REPO, SHOWCASE_MODEL, build_demo, plan_files, run_demo, steps, write_tree

HERE = Path(__file__).resolve().parent
HEADER = "framework/include/wf_sca/TimeService.hpp"
DEMO_INC = "framework/demo/sca_demo_time.inc"
TIME_SHARED_MODEL = REPO / "tests" / "native" / "fixtures" / "time_shared" / "model.json"
FORBIDDEN = re.compile(r"\b(SCA[- ]compliant|compliant|conformant|conformance|certified)\b", re.IGNORECASE)


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return plan_files(model, deployment)


def test_header_and_demo_steps_where_the_facade_has_code(case):
    has_code = "framework/src/Framework.cpp" in case
    assert (HEADER in case) == has_code
    one_process_demo = "framework/demo/sca_demo.cpp" in case
    assert (DEMO_INC in case) == one_process_demo
    if one_process_demo:
        demo = case["framework/demo/sca_demo.cpp"]
        assert demo.count('#include "sca_demo_time.inc"') == 1 and demo.count("tsf_steps();") == 1
        # after the freeze point, before the application is started
        assert demo.index("g_node.freeze();") < demo.index("tsf_steps();") < demo.index("application->start()")
    for name in (HEADER, DEMO_INC, "framework/README.md"):
        if name in case:
            assert not FORBIDDEN.search(case[name]), name


def test_readme_section(case):
    readme = case["framework/README.md"]
    if HEADER not in case:
        assert "## Time service" not in readme
        return
    assert readme.count("## Time service (TS-3004-aligned queries)") == 1
    for name in ("getCurrentTAI", "getLastUpdateUTC", "provideUTC", "setSpecificTime", "wf_time_subscribe",
                 "UnknownTimeUncertainty"):
        assert name in readme, name
    assert "`wf_sca/TimeService.hpp`" in readme and "TimeService.hpp` |" in readme   # and in the file table
    assert "own time table" in readme


def test_readme_says_when_the_table_is_shared():
    shared = plan_files(TIME_SHARED_MODEL, "split")["framework/README.md"]
    assert "shares one time table between its processes" in shared
    alone = plan_files(TIME_SHARED_MODEL, "one")["framework/README.md"]
    assert "Each process of this deployment has its own time table" in alone


def _compiler() -> str:
    for name in ("g++", "clang++"):
        if shutil.which(name):
            return name
    pytest.skip("no C++ compiler (g++ or clang++)")


@pytest.mark.parametrize("std", ["c++11", "c++17"])
def test_header_compiles_alone(tmp_path, std):
    files = plan_files(CASES[0][1], CASES[0][2])
    root = write_tree({HEADER: files[HEADER]}, tmp_path)
    source = tmp_path / "use.cpp"
    source.write_text('#include "wf_sca/TimeService.hpp"\nint main() { return 0; }\n')
    proc = subprocess.run([_compiler(), f"-std={std}", "-fsyntax-only", "-fno-exceptions", "-fno-rtti", "-Wall",
                           "-Wextra", "-Wpedantic", "-Werror", f"-I{REPO / 'runtime' / 'include'}",
                           f"-I{root / 'framework' / 'include'}", str(source)],
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-3000:]


# --------------------------------------------------------------------------- built

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return build_demo(tmp_path_factory.mktemp("fw_time"), SHOWCASE_MODEL, "host_linux")


def test_time_service_behaviour(built, tmp_path):
    build = built["build"]
    runtime = build / "wf_runtime" / "libwf_runtime.a"
    osal = sorted(build.rglob("wf_osal_posix.c.o"))
    if not runtime.is_file() or len(osal) != 1:
        pytest.skip(f"the build tree has no runtime library or POSIX OSAL object ({runtime}, {osal})")
    exe = tmp_path / "time_service_check"
    proc = subprocess.run([_compiler(), "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic",
                           "-Werror", "-O1", f"-I{REPO / 'runtime' / 'include'}",
                           f"-I{built['out'] / 'gen' / 'sca' / 'framework' / 'include'}",
                           str(HERE / "time_service_check.cpp"), str(osal[0]), str(runtime), "-lpthread", "-lrt",
                           "-o", str(exe)], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-4000:]
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    failed = [line for line in proc.stdout.splitlines() if line.startswith("CHECK ") and line.endswith(" FAILED")]
    assert proc.returncode == 0 and not failed, "\n".join(failed) or proc.stdout[-3000:] + proc.stderr[-2000:]
    result = json.loads(next(line for line in proc.stdout.splitlines()
                             if line.startswith("TSF_CHECK_RESULT "))[len("TSF_CHECK_RESULT "):])
    assert result["failed"] == 0 and result["checks"] >= 40, result


def test_sca_demo_reads_tai_and_utc_with_their_uncertainty(built):
    code, lines, result = run_demo(built["exe"], "--quiet")
    assert code == 0 and result["status"] == "ok" and result["heap_violations"] == 0, result
    found = steps(lines)
    titles = [t for _n, t, _ok in found]
    mine = [(n, t, ok) for n, t, ok in found if t.startswith("TimeService")]
    assert mine and all(ok for _n, _t, ok in mine), mine
    freeze = next(n for n, t, _ok in found if t.startswith("freeze point"))
    heap = next(n for n, t, _ok in found if t.startswith("heap after the freeze point"))
    assert all(freeze < n < heap for n, _t, _ok in mine)
    text = "\n".join(titles)
    assert re.search(r"TimeService\.getTerminalTime -> \d+\.\d{9} s, never backwards", text)
    assert re.search(r"getCurrentTAI before a reference: UndefinedTime, uncertainty unknown; "
                     r"provideUTC\(host clock, \d+ ns\) -> ok, taken yes", text)
    tai = re.search(r"getCurrentTAI -> (\d+)\.\d{9} s \+- (\d+) ns, getCurrentUTC -> (\d+)\.\d{9} s \+- (\d+) ns "
                    r"\(TAI - UTC (\d+) s\)", text)
    assert tai, text
    # the host clock as UTC since 2000-01-01, with the assumed 1 ms and the read window
    assert int(tai.group(1)) - int(tai.group(3)) in (int(tai.group(5)), int(tai.group(5)) - 1, int(tai.group(5)) + 1)
    assert 1000000 <= int(tai.group(2)) < 2000000 and int(tai.group(4)) == int(tai.group(2))
    assert int(tai.group(3)) > 25 * 365 * 86400   # after 2025
    assert re.search(r"provideTAI\(\+- \d+ ns\) -> ok, not taken \(not better\)", text)
    assert re.search(r"setSpecificTime\(15, 100 s, \+- 500 ns\), getSpecificTime -> 100\.\d{9} s \+- \d+ ns; "
                     r"id 16 -> invalid", text)
    assert "the demo's host-clock reference forgotten, getCurrentUTC -> unavailable" in text
