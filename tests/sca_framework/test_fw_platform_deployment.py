"""SCA-REST: the platform devices of the DCDs started with execute parameters, and the DCD's
deployondevice and filesystemnames (gap rows 26 and 39; SCA442, SCA458, SCA299, SCA238, SCA152;
D-1.11.1.4.1.2 deployondevice, D-1.11.1.7 filesystemnames).

Generation is checked for every example deployment. exec_params_check.cpp exercises the failure
and edge cases of the generated wf_sca/ExecParams code (no build of the waveform needed). The
demo steps are checked in test_fw_demo.py (test_platform_devices_deployed_with_exec_params).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from fw_support import CASES, CASE_IDS, REF_MODEL, SHOWCASE_MODEL, load_ir, plan_files, write_tree
from wf.generators.sca.framework import platform_deploy

HERE = Path(__file__).resolve().parent
BOARD_SPD = "platform/BoardDevice.spd.xml"
EXEC_SPD = "framework/ExecutableDevice.spd.xml"
FACTORY_SPD = "framework/PlatformComponentFactory.spd.xml"


def manager_domain(ir: dict, dcd_name: str) -> str:
    return next(d["id"] for d in ir["domains"] if dcd_name.endswith(f"_{d['id']}.dcd.xml"))


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"ir": load_ir(model, deployment), "files": plan_files(model, deployment)}


def dcds(files: dict[str, str]) -> dict[str, ET.Element]:
    return {n: ET.fromstring(t) for n, t in files.items() if n.endswith(".dcd.xml") and "/" not in n}


def spd_of(root: ET.Element) -> dict[str, str]:
    return {f.get("id"): f.find("localfile").get("name") for f in root.iter("componentfile")}


def instantiations(root: ET.Element, spd: str) -> list[str]:
    files = spd_of(root)
    return [ci.get("id") for p in root.iter("componentplacement")
            if files.get(p.find("componentfileref").get("refid")) == spd for ci in p.findall("componentinstantiation")]


def entries(cpp: str, table: str) -> list[list[str | None]]:
    """The rows of a static table of PlatformDeployment.cpp as lists of strings (None for nullptr)."""
    start = cpp.find(f"{table}[] = {{")
    if start < 0:
        return []
    body = cpp[start:cpp.index("};", start)]
    rows = []
    for line in body.splitlines()[1:]:
        line = line.strip()
        if line.startswith("{"):
            rows.append([None if v == "nullptr" else (v.strip('"') if v.startswith('"') else v)
                         for v in re.findall(r'"(?:[^"\\]|\\.)*"|nullptr|true|false', line)])
    return rows


# ---------------------------------------------------------------------- DCD: deployondevice
def test_deployondevice_names_the_executable_device_of_the_same_dcd(case):
    ir, files = case["ir"], case["files"]
    fpga = {i["id"] for i in ir["instances"] if i["target_kind"] == "fpga"}
    seen = 0
    for name, root in dcds(files).items():
        executables = set(instantiations(root, EXEC_SPD))
        files_of = spd_of(root)
        for placement in root.iter("componentplacement"):
            spd = files_of[placement.find("componentfileref").get("refid")]
            on = placement.find("deployondevice")
            ids = [ci.get("id") for ci in placement.findall("componentinstantiation")]
            if spd in (BOARD_SPD, EXEC_SPD, FACTORY_SPD) or any(i in fpga for i in ids):
                # the platform component factory is part of the device manager's process (no device before it)
                assert on is None, f"{name}: {ids} must not have deployondevice"
                continue
            assert on is not None, f"{name}: platform component {ids} has no deployondevice"
            assert on.get("refid") in executables, f"{name}: deployondevice {on.get('refid')} is not placed in this DCD"
            # D-1 order: componentfileref, deployondevice, compositepartofdevice, devicepkgfile, componentinstantiation
            tags = [c.tag for c in placement]
            assert tags.index("componentfileref") < tags.index("deployondevice") < tags.index("componentinstantiation")
            seen += 1
    assert seen >= 1 or not any(i["kind"] == "device" and i["id"] not in fpga for i in ir["instances"])


def test_fpga_instance_is_part_of_the_board_not_deployed_on_a_cpu(case):
    ir, files = case["ir"], case["files"]
    fpga = {i["id"] for i in ir["instances"] if i["target_kind"] == "fpga"}
    for root in dcds(files).values():
        for placement in root.iter("componentplacement"):
            if any(ci.get("id") in fpga for ci in placement.findall("componentinstantiation")):
                assert placement.find("deployondevice") is None
                assert placement.find("compositepartofdevice") is not None


def test_dcds_with_deployondevice_are_valid_against_the_dtd(case):
    from test_fw_descriptors import load_dtd
    etree, dtd = load_dtd("deviceconfiguration.4.1.dtd")
    checked = 0
    for name, text in case["files"].items():
        if name.endswith(".dcd.xml") and "/" not in name:
            assert dtd.validate(etree.fromstring(text.encode("utf-8"))), \
                f"{name}: " + "; ".join(str(e) for e in dtd.error_log.filter_from_errors())
            checked += 1
    assert checked >= 1
    # Not vacuous: deployondevice after compositepartofdevice breaks the D-1 order.
    for name, text in case["files"].items():
        if name.endswith(".dcd.xml") and "/" not in name and "<deployondevice " in text:
            bad = re.sub(r'(<deployondevice refid="[^"]+"\s*/>)', r'<compositepartofdevice refid="x"/>\1', text, count=1)
            assert bad != text and not dtd.validate(etree.fromstring(bad.encode("utf-8")))


# ---------------------------------------------------------------------- DCD: filesystemnames
def test_filesystemnames_only_for_linux_domains(case):
    ir, files = case["ir"], case["files"]
    if "framework/src/Framework.cpp" not in files and not any("devicemgr_deployment_data=\"true\"" in t
                                                              for t in files.values()):
        pytest.skip("no framework facade for this deployment")
    domains = {d["id"]: d for d in ir["domains"]}
    for name, root in dcds(files).items():
        domain = next((d for d in domains if name.endswith(f"_{d}.dcd.xml")), None)
        assert domain is not None, name
        names = root.findall("filesystemnames/filesystemname")
        if domains[domain].get("os") == "linux":
            assert len(names) == 1, name
            fs = names[0]
            # the mount name is /<board>_<domain>, the DeviceManager's label; the device is this DCD's
            assert fs.get("mountname") == f"/{ir['board']['id']}_{domain}"
            assert fs.get("deviceid") in instantiations(root, EXEC_SPD), name
        else:
            assert names == [], f"{name}: no OS file system in a {domains[domain].get('os')} domain"


# ---------------------------------------------------------------------- PlatformDeployment tables
def test_tables_follow_the_dcds(case):
    ir, files = case["ir"], case["files"]
    cpp = files.get("framework/src/PlatformDeployment.cpp")
    if "framework/src/Framework.cpp" not in files:
        assert cpp is None
        pytest.skip("this deployment has no Linux process: no facade library")
    hpp = files["framework/include/wf_sca/PlatformDeployment.hpp"]
    cls = re.search(r"^class (\w+);$", hpp, re.M).group(1)
    assert f"{cls} &instance() noexcept;" in hpp
    assert any(f"class {cls} final" in t for n, t in files.items() if n.startswith("platform/") and n.endswith(".hpp"))
    assert '#include "wf_sca_platform.hpp"' not in hpp and '#include "wf_sca_platform.hpp"' in cpp
    devices = entries(cpp, "k_devices")
    placements = entries(cpp, "k_placements")
    roots = dcds(files)
    by_manager = {r.get("id"): (n, r) for n, r in roots.items()}
    board = [d for d in devices if d[5] == "true"]
    assert len(board) == 1 and board[0][1] == BOARD_SPD and board[0][3] is None
    assert devices[0] == board[0], "the board is started first: its reference is the children's parent"
    cpu = [d for d in ir["domains"] if d["kind"] != "fpga"]
    assert sorted(d[0] for d in devices if d[1] == EXEC_SPD) == sorted(f"{d['id']}_executable_device" for d in cpu)
    for ident, profile, manager, parent, descriptor, _aggregate, factory in devices:
        if manager is None:   # a CPU domain without a DCD: no factory creates it
            assert descriptor is None and parent == board[0][0] and factory is None
            assert all(ident not in instantiations(r, EXEC_SPD) for r in roots.values())
            continue
        name, root = by_manager[manager]
        assert descriptor == name and ident in instantiations(root, profile)
        ci = next(c for c in root.iter("componentinstantiation") if c.get("id") == ident)
        ref = ci.find("componentfactoryref")
        assert factory == (ref.get("refid") if ref is not None else None)
        if profile == EXEC_SPD:   # the board's child: created by the DCD's platform component factory (SCA438)
            assert parent == board[0][0] and factory == f"{manager_domain(ir, name)}_platform_component_factory"
        else:   # the board aggregate is started with its execute parameters (SCA442)
            assert factory is None
    for component, manager, on, parent in placements:
        name, root = by_manager[manager]
        placement = next(p for p in root.iter("componentplacement")
                         if component in [ci.get("id") for ci in p.findall("componentinstantiation")])
        found_on = placement.find("deployondevice")
        found_parent = placement.find("compositepartofdevice")
        assert on == (found_on.get("refid") if found_on is not None else None)
        assert parent == (found_parent.get("refid") if found_parent is not None else None)


def test_component_capacity_counts_the_platform_devices(case):
    files = case["files"]
    if "framework/src/Framework.cpp" not in files:
        pytest.skip("this deployment has no Linux process: no facade library")
    ir = case["ir"]
    text = "\n".join(t for n, t in files.items() if n.startswith("framework/") and n.endswith((".hpp", ".h")))
    found = re.search(r"WF_SCA_FW_MAX_COMPONENTS\D*(\d+)", text)
    assert found, "WF_SCA_FW_MAX_COMPONENTS is not defined"
    cpu = [d for d in ir["domains"] if d["kind"] != "fpga"]
    assert int(found.group(1)) >= len(cpu) + 1 + 1


def test_rows_of_a_dcd_without_platform_devices_or_unreadable():
    devices, placements = platform_deploy._dcd_rows("x.dcd.xml", "<not xml", "DCE:1")
    assert devices == [] and placements == []
    text = ('<deviceconfiguration id="DCE:1" name="x"><devicemanagersoftpkg><localfile name="a"/></devicemanagersoftpkg>'
            '<componentfiles><componentfile id="f" type="SPD"><localfile name="Comp.spd.xml"/></componentfile>'
            '</componentfiles><partitioning><componentplacement><componentfileref refid="f"/>'
            '<componentinstantiation id="c1"/></componentplacement></partitioning></deviceconfiguration>')
    devices, placements = platform_deploy._dcd_rows("x.dcd.xml", text, "DCE:1")
    assert devices == [] and placements == [{"component": "c1", "manager": "DCE:1", "on": None, "parent": None}]


# ---------------------------------------------------------------------- generated code
def test_platform_initialize_and_sca_main_use_exec_params(case):
    files = case["files"]
    board = case["ir"]["board"]["id"]
    cpp = next(t for n, t in files.items() if n.startswith("platform/") and n.endswith("_platform.cpp"))
    assert "wf_sca::applyExecParams(board_, board.properties())" in cpp, board
    assert "joinComposite(" not in re.sub(r"//[^\n]*", "", cpp)
    mains = [t for n, t in files.items() if n.startswith("framework/") and n.endswith("_sca_main.cpp")]
    for text in mains:
        assert "fw::platform::deployDevices(*manager, failed, status)" in text
        assert text.index("deployDevices") < text.index("manager->registerDevice(entry.identifier)")


def test_exec_params_failure_and_edge_cases(tmp_path):
    """exec_params_check.cpp against the generated PlatformDevice.cpp and ExecParams.cpp."""
    compiler = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("no C++ compiler")
    files = plan_files(SHOWCASE_MODEL if SHOWCASE_MODEL.is_file() else REF_MODEL, "host_linux")
    root = write_tree({n: t for n, t in files.items() if n.startswith("include/")
                       or n in ("src/PlatformDevice.cpp", "src/ExecParams.cpp")}, tmp_path / "sca")
    exe = tmp_path / "exec_params_check"
    cmd = [compiler, "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-O1",
           f"-I{root / 'include'}", str(root / "src" / "PlatformDevice.cpp"), str(root / "src" / "ExecParams.cpp"),
           str(HERE / "exec_params_check.cpp"), "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    failed = [line for line in proc.stdout.splitlines() if line.endswith(" FAILED")]
    assert proc.returncode == 0 and not failed, "\n".join(failed) or proc.stdout[-3000:]
    result = json.loads(proc.stdout.splitlines()[-1][len("EXEC_CHECK_RESULT "):])
    assert result["failed"] == 0 and result["checks"] >= 50


# ---------------------------------------------------------------------- SPD dependency (gap row 65)
def test_spds_say_why_there_is_no_softpkgref(case):
    """The static image has no file-load dependency: no softpkgref; each CPU implementation says why."""
    ir, files = case["ir"], case["files"]
    fpga_only = {c["id"] for c in ir["components"]
                 if all(i["target_kind"] == "fpga" for i in ir["instances"] if i["component"] == c["id"])}
    checked = 0
    for name, text in files.items():
        if not name.endswith(".spd.xml") or "/" in name:
            continue
        root = ET.fromstring(text)
        assert root.find(".//softpkgref") is None, name
        if root.get("name") in fpga_only:
            continue
        assert "No softpkgref dependency" in text and "static archives linked into the executable" in text, name
        for dep in root.iter("dependency"):
            assert dep.find("propertyref") is not None, f"{name}: a dependency is an allocation property here"
        checked += 1
    assert checked >= 1
