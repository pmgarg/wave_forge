"""WP-A: application component factories, SAD componentfactoryref, DEPLOYMENT_CHANNEL, COMPONENTS_ID,
the DomainInstallation notifications, the DCD devicemgr_deployment_data flag and the README / mapping
statements (SCA 4.1 3.1.3.1.1.1, 3.1.3.1.2.2, 3.1.3.2.2.4; SCA93, SCA389, SCA415, SCA574, SCA576).

The generation tests plan in memory; the build test runs the generated `sca_demo` of the showcase and
skips, with the reason, when the build tools or the runtime are missing.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from fw_support import (CASE_IDS, CASES, SHOWCASE_MODEL, build_demo, dtd_dir, load_ir, plan_files, run_demo,
                        steps)

FACTORY_SPD = "framework/ComponentFactory.spd.xml"


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    if not model.is_file():
        pytest.skip(f"{model.parent.name} does not exist")
    files = plan_files(model, deployment)
    return {"files": files, "ir": load_ir(model, deployment), "model": model, "deployment": deployment}


def sad_of(case):
    name = f"{case['ir']['model_id']}.sad.xml"
    if name not in case["files"]:
        pytest.skip("no application instance: no SAD")
    return name, ET.fromstring(case["files"][name])


def factory_processes(ir: dict) -> dict[str, list[str]]:
    """process -> application instances it hosts, for software processes (independent restatement)."""
    kinds = {p["id"]: p["kind"] for p in ir["processes"]}
    out: dict[str, list[str]] = {}
    for inst in ir["instances"]:
        if inst["kind"] == "application" and inst.get("target_kind") != "fpga" and kinds.get(inst["process"]) != "fpga":
            out.setdefault(inst["process"], []).append(inst["id"])
    return out


# --------------------------------------------------------------------------- the SAD

def test_sad_names_a_component_factory_for_every_application_instance(case):
    _name, sad = sad_of(case)
    files = {f.get("id"): f.find("localfile").get("name") for f in sad.iter("componentfile")}
    factories, refs = {}, {}
    for placement in sad.iter("componentplacement"):
        spd = files[placement.find("componentfileref").get("refid")]
        for ci in placement.findall("componentinstantiation"):
            if spd == FACTORY_SPD:
                factories[ci.get("id")] = ci.get("processcollocation")
                assert ci.find("componentfactoryref") is None, "a factory is not created by a factory"
            else:
                ref = ci.find("componentfactoryref")
                refs[ci.get("id")] = (ref.get("refid") if ref is not None else None, ci.get("processcollocation"))
                if ref is not None:
                    assert list(ci)[-1] is ref, "componentfactoryref is the last child (DTD order)"
    expected = factory_processes(case["ir"])
    assert sorted(factories.values()) == sorted(expected), "one factory per software process with applications"
    for process, instances in expected.items():
        (factory,) = [f for f, p in factories.items() if p == process]
        for inst in instances:
            assert refs[inst] == (factory, process), f"{inst} must name the factory of its process"
    assert FACTORY_SPD in case["files"]


def test_factory_placement_is_in_the_hostcollocation_of_its_components(case):
    _name, sad = sad_of(case)
    for group in sad.iter("hostcollocation"):
        ids = [ci.get("id") for ci in group.iter("componentinstantiation")]
        refs = {r.get("refid") for r in group.iter("componentfactoryref")}
        assert refs <= set(ids), f"{group.get('name')}: componentfactoryref to a factory outside the group"


def test_sad_with_component_factories_is_valid_against_the_official_dtd(case):
    etree = pytest.importorskip("lxml.etree")
    directory = dtd_dir()
    if directory is None or not (directory / "softwareassembly.4.1.dtd").is_file():
        pytest.skip("no copy of the SCA 4.1 DTD files on this machine")
    name, _sad = sad_of(case)
    import io
    dtd = etree.DTD(io.StringIO((directory / "softwareassembly.4.1.dtd").read_text(encoding="utf-8", errors="replace")))
    document = etree.fromstring(case["files"][name].encode("utf-8"))
    assert document.find(".//componentfactoryref") is not None
    assert dtd.validate(document), "; ".join(str(e) for e in dtd.error_log.filter_from_errors())


def test_dcd_says_devicemgr_deployment_data_with_the_facade(case):
    dcds = {rel: ET.fromstring(t) for rel, t in case["files"].items() if rel.endswith(".dcd.xml") and "/" not in rel}
    for rel, root in dcds.items():
        assert root.get("devicemgr_deployment_data") == "true", rel   # DeviceManager::deployedComponents


# --------------------------------------------------------------------------- the generated C++

def test_tables_carry_the_factories_of_the_sad_and_the_pdd_channel(case):
    files = case["files"]
    if "framework/src/framework_tables.cpp" not in files:
        pytest.skip("no Linux process: no facade library")
    tables = files["framework/src/framework_tables.cpp"]
    _name, sad = sad_of(case)
    for ref in {r.get("refid") for r in sad.iter("componentfactoryref")}:
        assert f'{{"{ref}", ' in tables, f"factory {ref} is not in the factory table"
    (pdd,) = [ET.fromstring(t) for rel, t in files.items() if rel.endswith(".pdd.xml")]
    channels = [c.get("name") for c in pdd.iter("channel")]
    assert channels and all(f'"{c}"' in tables for c in channels)
    assert "componentFactoryTables()" in tables
    cmake = files["framework/CMakeLists.txt"]
    assert "src/ComponentFactory.cpp" in cmake and "WF_SCA_FW_MAX_FACTORIES=" in cmake


def test_create_hooks_are_in_the_facade(case):
    files = case["files"]
    if "framework/src/Framework.cpp" not in files:
        pytest.skip("no Linux process: no facade library")
    cpp = files["framework/src/Framework.cpp"]
    for hook in ("createThroughFactory(", "releaseComponentFactories(", "deploymentChannelAccepted(",
                 "componentsInfo(", "notifyInstallation(true", "notifyInstallation(false"):
        assert hook in cpp, hook
    header = files["framework/include/wf_sca/ComponentFactory.hpp"]
    assert 'COMPONENTS_ID = "COMPONENTS"' in header and 'DEPLOYMENT_CHANNEL_ID = "DEPLOYMENT_CHANNEL"' in header
    assert "class ApplicationComponentFactory final" in header
    assert "public CF::LifeCycle" in header and "public CF::ComponentFactory" in header   # SCA413, SCA549
    assert "Properties specializedInfo" in files["framework/include/CF/CFFramework.hpp"]


# --------------------------------------------------------------------------- README and sca_mapping.md

def test_mapping_checklist_states_what_is_emitted(case):
    text = case["files"]["sca_mapping.md"]
    rows = [line for line in text.splitlines() if line.startswith("| ")]
    prf_test = [r for r in rows if "PRF: `test`" in r]
    assert prf_test and "Not supported" not in prf_test[0]
    aep = [r for r in rows if "Application Environment Profile" in r]
    assert aep and "A-CODE-10" in aep[0] and "Not supported" not in aep[0]
    resource = [r for r in rows if "`CF::ResourceComponent`" in r]
    assert resource and "not an SCA 4.1 type" in resource[0] and "| Supported |" not in resource[0]


def test_readme_has_the_uof_alignment_statement(case):
    text = case["files"]["README.md"]
    start = text.index("## Units of Functionality: alignment statement")
    section = text[start:text.index("\n## ", start + 3)]
    rows = [line for line in section.splitlines() if line.startswith("| ") and "---" not in line][1:]
    assert len(rows) >= 6
    for row in rows:
        statement = row.split("|")[2].strip()
        assert statement in ("SCA 4.1-aligned", "partly SCA 4.1-aligned"), row
    for word in ("compliant", "conformant", "conformance", "certified"):
        assert word not in section.lower(), word
    assert any("Deployment" in r and "component factories" in r for r in rows)
    assert any("Channel Extension" in r and "DEPLOYMENT_CHANNEL" in r for r in rows)


# --------------------------------------------------------------------------- sca_demo

WPA_STEPS = [
    r"DomainManager\.installApplication\([\w.]+\.sad\.xml\) -> OK",
    r"ApplicationFactory\.create\(DEPLOYMENT_CHANNEL=\[ch_not_in_this_platform\]\) -> CREATE_APPLICATION_REQUEST_ERROR: "
    r"nothing created",
    r"DEPLOYMENT_CHANNEL forms: string ch_\w+ accepted, empty sequence refused, absent -> ADD channel",
    r"ApplicationFactory\.create\(\w+\) -> OK",
    r"ApplicationFactory\.create: DEPLOYMENT_CHANNEL \[ch_not_in_this_platform, ch_\w+\] -> ch_\w+ used, "
    r"specializedInfo COMPONENTS lists [1-9]\d* component\(s\)",
    r"ApplicationComponentFactory\(\w+_component_factory\): createComponent handed out (\d+) of \1 component\(s\) "
    r"during create",
    # FIX-SCA S-13: the repeated request names the created component by its SCA77 identifier "<id>:<application>".
    r"ComponentFactory\(\w+\)\.createComponent\(\w+:\w+\) again -> CREATE_COMPONENT_FAILURE: the component exists",
    r"ComponentFactory\(\w+\)\.createComponent\(\w+\) -> CREATE_COMPONENT_FAILURE: not an application component it "
    r"deploys",
    r"ApplicationManager\.releaseObject -> OK",
    r"ComponentFactory\(\w+\)\.releaseObject: [1-9]\d* component\(s\) it created are released, 0 held",
    r"ComponentFactory\(\w+\)\.createComponent\(\w+\) after releaseObject -> CREATE_COMPONENT_FAILURE: not "
    r"initialised",
    r"DomainManager\.uninstallApplication\(DCE:[0-9a-f-]+\) -> OK",
    r"DomainInstallation notifications: 1 install, 1 uninstall",
]


@pytest.fixture(scope="module")
def showcase(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    files = plan_files(SHOWCASE_MODEL, "host_linux")
    assert "framework/demo/sca_demo_factories.inc" in files
    return build_demo(tmp_path_factory.mktemp("fw_factories"), SHOWCASE_MODEL, "host_linux", strict=True)


def test_demo_shows_the_factory_steps_in_order(showcase):
    code, lines, result = run_demo(showcase["exe"])
    found = steps(lines)
    # The whole run (status ok, exit code 0) is asserted by test_fw_demo.py; here the factory steps
    # must each be OK, in this order, and the heap guard must count nothing.
    assert result["heap_guard"] is True and result["heap_violations"] == 0, "\n".join(lines[-60:])
    position = 0
    for pattern in WPA_STEPS:
        while position < len(found) and not re.search(pattern, found[position][1]):
            position += 1
        assert position < len(found), f"no step matches {pattern!r}:\n" + "\n".join(t for _n, t, _ok in found)
        assert found[position][2], found[position]
        position += 1
    text = "\n".join(lines)
    # create() obtained every application component from its factory before initialising it.
    ir = load_ir(SHOWCASE_MODEL, "host_linux")
    for inst in (i["id"] for i in ir["instances"] if i["kind"] == "application"):
        # FIX-SCA S-13: the factory was given the SCA77 Component Identifier "<id>:<application name>".
        assert re.search(rf"created MANAGEABLE_APPLICATION_COMPONENT {inst}:\w+ \([\w.]+\.spd\.xml\): initialized", text), inst


def test_demo_failure_path_releases_through_the_factory(showcase):
    ir = load_ir(SHOWCASE_MODEL, "host_linux")
    order = [i for i in ir["start_order"] if any(x["id"] == i and x["kind"] == "application" for x in ir["instances"])]
    code, lines, result = run_demo(showcase["exe"], "--quiet", "--fail-initialize", order[-1])
    assert code == 1 and result["rollback"] == "verified", "\n".join(lines[-40:])
    titles = [t for _n, t, ok in steps(lines) if ok]
    assert any(t.startswith("ApplicationFactory.create(DEPLOYMENT_CHANNEL=[ch_not_in_this_platform])") for t in titles)
    assert any(t.startswith("DomainInstallation notifications: 1 install, 1 uninstall") for t in titles)
