"""WP-C: the board-level aggregate device, the executable devices, the DCD compositepartofdevice and
the DeviceComponent releaseObject behaviour (SCA237-SCA241, SCA266, SCA267, SCA292-SCA299, SCA313,
SCA458; D-1 Attachment 1 os_name, processor_name, supported_load_types).

Generation is checked for every example deployment; the demo steps on the reference waveform
(host_linux) and on the showcase build and run sca_demo.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

import pytest

from fw_support import CASES, CASE_IDS, REF_MODEL, SHOWCASE_MODEL, build_demo, dtd_dir, load_ir, plan_files, run_demo, \
    steps

OS_NAME = "DCE:80BF17F0-6C7F-11d4-A226-0050DA314CD6"
PROCESSOR_NAME = "DCE:9B445600-6C7F-11d4-A226-0050DA314CD6"
LOAD_TYPES = "DCE:15f831a0-371b-11e5-b974-0002a5d5c51b"


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"ir": load_ir(model, deployment), "files": plan_files(model, deployment)}


def _strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def test_idl_declares_the_aggregate_interfaces(case):
    idl = re.sub(r"\s+", " ", _strip_comments(case["files"]["idl/CF_device.idl"]))
    assert "typedef sequence<Object> ObjectSequence;" in idl
    assert ("interface AggregateDevice { readonly attribute CF::ObjectSequence devices; "
            "void addDevice(in Object associatedDevice, in string identifier) raises (CF::InvalidObjectReference); "
            "void removeDevice(in string identifier) raises (CF::InvalidObjectReference); };") in idl
    assert "interface AggregateDeviceAttributes { readonly attribute CF::AggregateDevice compositeDevice; };" in idl
    assert re.search(r"interface DeviceComponent : CF::AggregateDeviceAttributes,", idl)
    hpp = case["files"]["include/CF/CFDevice.hpp"]
    for text in ("class AggregateDevice {", "class AggregateDeviceAttributes {",
                 "virtual AggregateDevice *compositeDevice() const noexcept = 0;"):
        assert text in hpp


def test_platform_code_has_one_executable_device_per_cpu_domain(case):
    ir = case["ir"]
    board = ir["board"]["id"]
    hpp = case["files"][f"platform/{board}_platform.hpp"]
    cpp = case["files"][f"platform/{board}_platform.cpp"]
    cpu = [d for d in ir["domains"] if d["kind"] != "fpga"]
    assert f"EXECUTABLE_DEVICE_COUNT = {len(cpu)};" in hpp
    for dom in cpu:
        assert f'"{dom["id"]}_executable_device"' in cpp
    for pid in (OS_NAME, PROCESSOR_NAME, LOAD_TYPES):
        assert pid in cpp
    # SCA-REST: the children join the board through their execute parameters (SCA442, SCA458)
    assert "wf_sca::applyExecParams(*executables_[i], params.properties())" in cpp
    assert "EXEC_COMPOSITE_DEVICE_IOR" in cpp and "EXEC_DEVICE_ID" in cpp
    fpga = {i["component"] for i in ir["instances"] if i["target_kind"] == "fpga"}
    assert {n.split("/")[1][:-len("_fpga_device.hpp")] for n in case["files"]
            if n.startswith("platform/") and n.endswith("_fpga_device.hpp")} == fpga


def test_dcds_place_the_board_aggregate_and_the_executable_devices(case):
    ir = case["ir"]
    board_id = f"{ir['board']['id']}_board_device"
    dcds = {n: ET.fromstring(t) for n, t in case["files"].items() if n.endswith(".dcd.xml") and "/" not in n}
    assert dcds
    boards, parts = [], {}
    domains = {d["id"]: d for d in ir["domains"]}
    for name, root in dcds.items():
        files = {f.get("id"): f.find("localfile").get("name") for f in root.iter("componentfile")}
        for placement in root.iter("componentplacement"):
            spd = files[placement.find("componentfileref").get("refid")]
            inst = placement.find("componentinstantiation")
            part = placement.find("compositepartofdevice")
            if spd == "platform/BoardDevice.spd.xml":
                boards.append(inst.get("id"))
                assert part is None
            elif spd == "framework/ExecutableDevice.spd.xml":
                assert part is not None and part.get("refid") == board_id
                values = {r.get("refid"): r.get("value") for r in inst.iter("simpleref")}
                domain = domains[inst.get("id")[:-len("_executable_device")]]
                assert values[OS_NAME] and values[PROCESSOR_NAME] == (domain.get("arch") or "not_stated")
                parts[inst.get("id")] = name
            else:
                fpga = any(i["id"] == inst.get("id") and i["target_kind"] == "fpga" for i in ir["instances"])
                assert (part is not None and part.get("refid") == board_id) == fpga
    assert boards == [board_id], "the board aggregate is placed exactly once"
    assert len(parts) == len(dcds), "one executable device per CPU-domain DCD"


def test_platform_descriptors_validate_against_the_dtds(case):
    directory = dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory")
    etree = pytest.importorskip("lxml.etree")
    dtds = {"softpkg": "softpkg.4.1.dtd", "properties": "properties.4.1.dtd",
            "deviceconfiguration": "deviceconfiguration.4.1.dtd"}
    checked = 0
    for name, text in case["files"].items():
        if not (name.startswith("platform/") and name.endswith(".xml")) and not name.endswith(".dcd.xml"):
            continue
        root = etree.fromstring(text.encode())
        dtd = etree.DTD(io.StringIO((directory / dtds[root.tag]).read_text(encoding="utf-8", errors="replace")))
        assert dtd.validate(root), f"{name}: {[str(e) for e in dtd.error_log][:5]}"
        checked += 1
    assert checked >= 3


def test_executable_device_prf_and_spd(case):
    prf = ET.fromstring(case["files"]["platform/ExecutableDevice.prf.xml"])
    simple = {s.get("id"): s for s in prf.iter("simple")}
    assert simple[OS_NAME].get("name") == "os_name" and simple[PROCESSOR_NAME].get("name") == "processor_name"
    seq = [s for s in prf.iter("simplesequence") if s.get("id") == LOAD_TYPES]
    assert seq and seq[0].get("name") == "supported_load_types"
    for node in list(simple.values()) + seq:
        assert node.get("mode") == "readonly"
        assert node.find("kind").get("kindtype") == "allocation" and node.find("action").get("type") == "eq"
    spd = ET.fromstring(case["files"]["framework/ExecutableDevice.spd.xml"])
    assert spd.find("propertyfile/localfile").get("name") == "platform/ExecutableDevice.prf.xml"


def test_device_adapter_release_overrides_lifecycle(case):
    for name, text in case["files"].items():
        if name.startswith("components/") and "_Device final" in text:
            assert "CF::Status releaseObject() noexcept override { return releaseDevice(); }" in text
    device = case["files"]["src/Device.cpp"]
    for sca in ("SCA237", "SCA239", "SCA241"):
        assert sca in device


# --------------------------------------------------------------------------- the demo
@pytest.fixture(scope="module", params=[("ref", REF_MODEL, "host_linux"), ("showcase", SHOWCASE_MODEL, "host_linux")],
                ids=["ref", "showcase"])
def demo(request, tmp_path_factory):
    _label, model, deployment = request.param
    built = build_demo(tmp_path_factory.mktemp(f"wpc_{request.param[0]}"), model, deployment)
    code, lines, result = run_demo(built["exe"], "--quiet")
    return {"code": code, "lines": lines, "result": result, "steps": steps(lines)}


def test_demo_aggregate_and_release_steps(demo):
    assert demo["code"] == 0 and demo["result"]["status"] == "ok", "\n".join(demo["lines"][-40:])
    assert demo["result"]["heap_violations"] == 0
    titles = [title for _n, title, ok in demo["steps"] if ok]
    expect = [r"AggregateDevice\(\w+_board_device\)\.devices -> 2: apu_executable_device, rpu_executable_device",
              r"ExecutableDevice\(apu_executable_device\)\.query -> OK: os_name Linux, processor_name host",
              r"ExecutableDevice\(apu_executable_device\)\.load / execute -> LOAD_FAIL / EXECUTE_FAIL \(CF_ENOTSUP\)",
              r"DeviceComponent\(\w+\)\.releaseObject -> OK: adminState UNLOCKED -> LOCKED, unregistered from "
              r"DeviceManager",
              r"AggregateDevice\(\w+_board_device\)\.releaseObject -> OK: 2 child device\(s\) released and removed, "
              r"all LOCKED",
              # WP-B hook: LOCKED and DISABLED of the board and its two children, the board's last.
              r"IDM_Channel: 6 StateChangeEventType\(s\) from the platform devices, the last \w+_board_device "
              r"OPERATIONAL_STATE_EVENT -> DISABLED"]
    for pattern in expect:
        assert any(re.match(pattern, t) for t in titles), f"no step matches {pattern!r}:\n" + "\n".join(titles)
