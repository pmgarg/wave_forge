"""SCA-REST: the platform component factory (gap row 28; SCA 4.1 3.1.3.5.2.5; SCA416, SCA527, SCA567,
SCA449, SCA438, SCA439).

The DCD of the facade's CPU domain places `<domain>_platform_component_factory`, its devices and
services name it with componentfactoryref, and the facade's DeviceManager deploys them through it.
Generation is checked for every example deployment; the steps of sca_demo on the reference waveform
and the showcase are checked in test_fw_demo.py; a copy of examples/cpp_pmr_demo with the SCA standard
(one service component) is built here for the SERVICE_NAME path.
"""
from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from fw_support import CASES, CASE_IDS, REPO, SHOWCASE_MODEL, build_demo, load_ir, plan_files, run_demo, steps
from wf.generators.sca.common import View
from wf.generators.sca.framework import platform_factory
from wf.generators.sca.framework.model import FwView

FACTORY_SPD = "framework/PlatformComponentFactory.spd.xml"
PMR = REPO / "examples" / "cpp_pmr_demo"


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"ir": load_ir(model, deployment), "files": plan_files(model, deployment)}


def dcds(files: dict[str, str]) -> dict[str, ET.Element]:
    return {n: ET.fromstring(t) for n, t in files.items() if n.endswith(".dcd.xml") and "/" not in n}


def factory_placements(root: ET.Element) -> list[ET.Element]:
    files = {f.get("id"): f.find("localfile").get("name") for f in root.iter("componentfile")}
    return [p for p in root.iter("componentplacement") if files.get(p.find("componentfileref").get("refid")) == FACTORY_SPD]


def test_dcd_places_one_factory_in_the_facade_domain(case):
    ir, files = case["ir"], case["files"]
    view = View(ir)
    proc = platform_factory.facade_process(view)
    for name, root in dcds(files).items():
        placements = factory_placements(root)
        domain = next(d["id"] for d in ir["domains"] if name.endswith(f"_{d['id']}.dcd.xml"))
        expected = platform_factory.deployed_by_factory(view, domain)
        if not expected:
            assert placements == [] and root.get("platformcomponentfactorydeployment") == "false", name
            assert root.find(".//componentfactoryref") is None, name
            continue
        assert proc is not None and proc["domain"] == domain
        assert root.get("platformcomponentfactorydeployment") == "true"
        assert len(placements) == 1
        p = placements[0]
        ident = platform_factory.factory_id(domain)
        assert [c.get("id") for c in p.findall("componentinstantiation")] == [ident]
        assert p.find("deployondevice").get("refid") == f"{domain}_executable_device"
        refs = {ci.get("id"): ci.find("componentfactoryref").get("refid")
                for ci in root.iter("componentinstantiation") if ci.find("componentfactoryref") is not None}
        assert refs == {i["id"]: ident for i in expected}
        # the factory comes after the platform devices and before the components it creates
        order = [ci.get("id") for ci in root.iter("componentinstantiation")]
        assert all(order.index(ident) < order.index(i["id"]) for i in expected)
        assert all(order.index(ident) > order.index(x) for x in order if x.endswith(("_board_device",
                                                                                        "_executable_device")))


def test_componentfactoryref_is_in_dtd_order(case):
    for name, root in dcds(case["files"]).items():
        for ci in root.iter("componentinstantiation"):
            tags = [c.tag for c in ci]
            if "componentfactoryref" in tags:
                at = tags.index("componentfactoryref")
                assert all(t in ("usagename", "componentproperties") for t in tags[:at]), (name, tags)
                assert all(t == "coreaffinity" for t in tags[at + 1:]), (name, tags)


def test_dcds_and_factory_spd_are_valid_against_the_dtds(case):
    from test_fw_descriptors import load_dtd
    etree, dtd = load_dtd("deviceconfiguration.4.1.dtd")
    for name, text in case["files"].items():
        if name.endswith(".dcd.xml") and "/" not in name:
            assert dtd.validate(etree.fromstring(text.encode("utf-8"))), \
                f"{name}: " + "; ".join(str(e) for e in dtd.error_log.filter_from_errors())
            if "<componentfactoryref " in text:   # not vacuous: two componentfactoryref in one instantiation
                bad = re.sub(r'(<componentfactoryref refid="[^"]+"/>)', r"\1\1", text, count=1)
                assert not dtd.validate(etree.fromstring(bad.encode("utf-8")))
    etree, spd = load_dtd("softpkg.4.1.dtd")
    text = case["files"][FACTORY_SPD]
    assert spd.validate(etree.fromstring(text.encode("utf-8"))), "; ".join(str(e) for e in spd.error_log)
    assert "pcf::PlatformComponentFactory" in text


def test_factory_table_follows_the_dcds(case):
    files = case["files"]
    cpp = files.get("framework/src/PlatformComponentFactory.cpp")
    if "framework/src/Framework.cpp" not in files:
        assert cpp is None
        pytest.skip("this deployment has no Linux process: no facade library")
    by_manager = {r.get("id"): (n, r) for n, r in dcds(files).items()}
    rows = re.findall(r'^    \{"(\w+)", "([^"]+)", "([^"]+)", (?:"(\w+)"|nullptr), k_components_(\d+), (\d+)\},$', cpp, re.M)
    expected = [(n, r) for n, r in dcds(files).items() if factory_placements(r)]
    assert len(rows) == len(expected)
    for ident, manager, descriptor, on, index, count in rows:
        name, root = by_manager[manager]
        assert descriptor == name
        listed = re.search(rf"k_components_{index}\[\] = \{{([^}}]*)\}};", cpp).group(1)
        names = re.findall(r'"(\w+)"', listed)
        assert names == [ci.get("id") for ci in root.iter("componentinstantiation")
                         if ci.find("componentfactoryref") is not None
                         and ci.find("componentfactoryref").get("refid") == ident]
        assert int(count) == len(names) and on.endswith("_executable_device")


def test_capacity_counts_the_factories(case):
    files = case["files"]
    if "framework/src/Framework.cpp" not in files:
        pytest.skip("this deployment has no Linux process: no facade library")
    fw = FwView(View(case["ir"]))
    text = "\n".join(t for n, t in files.items() if n.startswith("framework/") and n.endswith((".hpp", ".h")))
    found = int(re.search(r"WF_SCA_FW_MAX_COMPONENTS\D*(\d+)", text).group(1))
    assert found >= max(1, len(fw.components)) + len(fw.device_managers) + 1


def test_facade_process_matches_fwview(case):
    view = View(case["ir"])
    fw = FwView(view)
    proc = platform_factory.facade_process(view)
    assert (proc["id"] if proc else None) == fw.process_id


def test_dcd_without_factory_rows_and_unreadable_dcd():
    class Fw:
        device_managers = [{"identifier": "DCE:1", "profile": "a.dcd.xml"}, {"identifier": "DCE:2", "profile": "b.dcd.xml"}]
    by_path = {"gen/sca/a.dcd.xml": "<not xml", "gen/sca/b.dcd.xml": '<deviceconfiguration id="DCE:2" name="b"/>'}
    assert platform_factory.rows(Fw(), by_path) == []


# --------------------------------------------------------------------------- service component (SCA439)
def pmr_variant(root: Path) -> Path:
    if not (PMR / "model.json").is_file() or not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/cpp_pmr_demo or examples/sca_showcase does not exist")
    target = root / "pmr_sca"
    shutil.copytree(PMR, target)
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    model["standard"] = json.loads(SHOWCASE_MODEL.read_text(encoding="utf-8"))["standard"]
    (target / "model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
    return target / "model.json"


@pytest.fixture(scope="module")
def service_demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("pcf_service")
    return build_demo(root, pmr_variant(root), "host_linux", strict=True)


def test_service_is_created_with_service_name(service_demo):
    code, lines, result = run_demo(service_demo["exe"])
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-60:])
    titles = [t for _n, t, ok in steps(lines) if ok]
    assert any(re.match(r"DeviceManager\(\w+\) deploys PlatformComponentFactory apu_platform_component_factory with "
                        r"COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR -> identifier apu_platform_component_factory, "
                        r"registered as PLATFORM_COMPONENT_FACTORY_COMPONENT$", t) for t in titles), titles
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory).createComponent during "
                            "registerDevice: 1 of 1 component(s)") and t.endswith(": stats") for t in titles)
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory).createComponent(stats) refused")
               for t in titles)
    assert "- createComponent stats: ok (apu_platform_component_factory)" in [line.strip() for line in lines]
    assert result["heap_violations"] == 0
