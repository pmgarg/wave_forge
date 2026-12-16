"""WP-D: the deployment plan of the facade and the deployment plan verifier (review 06, row 83).

create() checks requests against generated tables (wf_sca/DeploymentPlan.hpp): allocation-property
matching (SCA68), device assignments, capacity (SCA71) and execution affinity (SCA575). The
generated tests/verify_deployment_plan.py checks that the compiled-in tables (printed by the
generated wf_sca_plan_dump) equal the SAD, DCDs, PDD, ADD and software packages. Here the dump
program is compiled directly (no wf build) and the verifier is run on the planned files, then on
descriptors changed by hand, which it must reject. The behaviour of create() is in test_fw_demo.py.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fw_support import CASE_IDS, CASES, REF_MODEL, RUNTIME, SHOWCASE_MODEL, plan_files

PLAN_FILES = ("framework/include/wf_sca/DeploymentPlan.hpp", "framework/src/DeploymentPlan.cpp",
              "framework/src/deployment_plan_tables.cpp", "framework/tests/plan_dump.cpp",
              "framework/tests/verify_deployment_plan.py")
OS_NAME_ID = "DCE:80BF17F0-6C7F-11d4-A226-0050DA314CD6"


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"model": model, "deployment": deployment, "files": plan_files(model, deployment)}


def write_tree(files: dict[str, str], root: Path) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def compile_dump(files: dict[str, str], root: Path) -> Path:
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("no C++ compiler")
    if "include/CF/CF.hpp" not in files:
        pytest.skip("the backend emits no include/CF/CF.hpp")
    exe = root / "wf_sca_plan_dump"
    sources = [root / "framework/tests/plan_dump.cpp", root / "framework/src/deployment_plan_tables.cpp",
               root / "framework/src/framework_tables.cpp"]
    proc = subprocess.run([compiler, "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Werror",
                           f"-I{root / 'include'}", f"-I{root / 'framework/include'}", f"-I{RUNTIME / 'include'}",
                           *map(str, sources), "-o", str(exe)], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return exe


def verify(root: Path, exe: Path) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, "-I", str(root / "framework/tests/verify_deployment_plan.py"),
                           "--dump", str(exe), "--descriptors", str(root)], capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout + proc.stderr


def test_plan_files_are_generated_with_the_library(case):
    files = case["files"]
    has_library = "framework/src/Framework.cpp" in files
    for rel in PLAN_FILES:
        assert (rel in files) == has_library, rel
    if has_library:
        cmake = files["framework/CMakeLists.txt"]
        assert "src/DeploymentPlan.cpp" in cmake and "src/deployment_plan_tables.cpp" in cmake
        assert "add_executable(wf_sca_plan_dump" in cmake and "WF_SCA_PLAN_CTEST" in cmake
        assert '#include "wf_sca/DeploymentPlan.hpp"' in files["framework/src/Framework.cpp"]
        assert "plan::checkCreate(" in files["framework/src/Framework.cpp"]
    assert ("framework/demo/sca_demo_plan.inc" in files) == ("framework/demo/sca_demo.cpp" in files)


def test_tables_hold_the_requirements_of_the_descriptors():
    files = plan_files(SHOWCASE_MODEL, "host_linux")
    tables = files["framework/src/deployment_plan_tables.cpp"]
    rows = re.findall(r'\{"(\w+)", "(\w+)", "([^"]+)", "[^"]+", Action::(\w+), (nullptr|"[^"]*"), UINT64_C\((\d+)\)\}',
                      tables)
    external = sorted((c, d, p, int(a)) for c, d, p, act, _v, a in rows if act == "EXTERNAL")
    assert external == [("ctl", "radio", "tx_channels", 1), ("modem", "radio", "tx_channels", 1)]
    eq = sorted((c, d, p, v) for c, d, p, act, v, _a in rows if act == "EQ")
    assert eq == [("ctl", "apu_executable_device", OS_NAME_ID, '"Linux"'),
                  ("modem", "apu_executable_device", OS_NAME_ID, '"Linux"')]
    # the capacity create() allocates is the sum the descriptors ask
    assert '{"radio", "tx_channels", UINT64_C(2),' in files["framework/src/framework_tables.cpp"]


def test_create_no_longer_refuses_every_affinity_assignment(case):
    text = case["files"].get("framework/src/Framework.cpp")
    if text is None:
        pytest.skip("no facade library")
    assert "execution affinity is fixed by the model in a static deployment" not in text


@pytest.mark.parametrize("compiler_name", ["g++", "clang++"])
def test_plan_sources_compile_without_warnings(tmp_path, compiler_name):
    compiler = shutil.which(compiler_name)
    if compiler is None:
        pytest.skip(f"{compiler_name} is not installed")
    files = plan_files(REF_MODEL, "host_linux")
    root = write_tree({rel: t for rel, t in files.items() if rel.endswith((".hpp", ".h", ".cpp", ".inc"))}, tmp_path)
    for rel in ("framework/src/DeploymentPlan.cpp", "framework/src/deployment_plan_tables.cpp",
                "framework/tests/plan_dump.cpp"):
        proc = subprocess.run([compiler, "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic",
                               "-Werror", "-fsyntax-only", f"-I{root / 'include'}", f"-I{root / 'framework/include'}",
                               f"-I{RUNTIME / 'include'}", str(root / rel)], capture_output=True, text=True, timeout=180)
        assert proc.returncode == 0, f"{rel}:\n{proc.stdout}{proc.stderr}"


def test_verifier_accepts_the_generated_deployment(case, tmp_path):
    files = case["files"]
    if "framework/tests/plan_dump.cpp" not in files:
        pytest.skip("this deployment has no Linux process: no facade library")
    root = write_tree(files, tmp_path / "sca")
    exe = compile_dump(files, root)
    dump = json.loads(subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, check=True).stdout)
    assert dump["model"] and dump["components"]
    code, out = verify(root, exe)
    assert code == 0, out
    assert re.search(r'DEPLOYMENT_PLAN_VERIFIER \{"status": "ok", "checks": \d+, "mismatches": 0\}', out), out


def tamper(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {path.name}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize("change", ["deploymentdependencies", "usesdevice", "coreaffinity", "dcd", "pdd", "dependency"])
def test_verifier_rejects_descriptors_that_differ_from_the_tables(tmp_path, change):
    files = plan_files(SHOWCASE_MODEL, "host_linux")
    root = write_tree(files, tmp_path / "sca")
    exe = compile_dump(files, root)
    if change == "deploymentdependencies":
        tamper(root / "ScaShowcase.sad.xml", '<propertyref refid="tx_channels" value="1"/>',
               '<propertyref refid="tx_channels" value="2"/>')
    elif change == "usesdevice":
        tamper(root / "Modem.spd.xml", '<propertyref refid="tx_channels" value="1"/>',
               '<propertyref refid="tx_channels" value="1"/><propertyref refid="tx_power_dbm" value="1"/>')
    elif change == "coreaffinity":
        tamper(root / "ScaShowcase.sad.xml", '<componentinstantiation id="ctl" processcollocation="apu_main">',
               '<componentinstantiation id="ctl" processcollocation="apu_main"><coreaffinity>1</coreaffinity>')
    elif change == "dcd":
        tamper(root / "host_sim_apu.dcd.xml", "<usagename>radio</usagename>", "<usagename>radio2</usagename>")
    elif change == "pdd":
        pdd = next(root.glob("*.pdd.xml"))
        tamper(pdd, '<deviceref refid="radio"/>', '<deviceref refid="other"/>')
    else:
        tamper(root / "Modem.spd.xml", f'refid="{OS_NAME_ID}" value="Linux"', f'refid="{OS_NAME_ID}" value="VxWorks"')
    code, out = verify(root, exe)
    assert code == 1 and "MISMATCH" in out, out
    assert '"status": "failed"' in out
