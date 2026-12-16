"""SCA-REST: the platform component factory (gap row 28; SCA 4.1 3.1.3.5.2.5; SCA416, SCA527, SCA567,
SCA449, SCA438, SCA439; factoryparam: D-1.11.1.4.1.5.1, D-1.11.1.4.1.5.2.1).

Every CPU-domain DCD of a deployment with the facade's library places `<domain>_platform_component_factory`;
the executable device (the board's child device) and the devices and services of the facade's process
name it with componentfactoryref, and the facade's DeviceManager deploys them through it. A component's
factoryparam properties are its componentfactoryproperties, and the factory checks them.
Generation is checked for every example deployment; the steps of sca_demo on the reference waveform
and the showcase are checked in test_fw_demo.py; a copy of examples/cpp_pmr_demo with the SCA standard
(one service component) is built here for the SERVICE_NAME path, and a copy of the showcase whose
RadioDevice has factoryparam properties for the factoryparam path.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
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


def test_every_cpu_dcd_places_one_factory(case):
    ir, files = case["ir"], case["files"]
    view = View(ir)
    proc = platform_factory.facade_process(view)
    domains = platform_factory.factory_domains(view)
    assert (domains == []) == (proc is None)
    assert sorted(domains) == sorted(d for d in view.dcd_domains if view.domains[d]["kind"] != "fpga") or proc is None
    seen = 0
    for name, root in dcds(files).items():
        placements = factory_placements(root)
        domain = next(d["id"] for d in ir["domains"] if name.endswith(f"_{d['id']}.dcd.xml"))
        if domain not in domains:
            assert placements == [] and root.get("platformcomponentfactorydeployment") == "false", name
            assert root.find(".//componentfactoryref") is None, name
            continue
        seen += 1
        assert root.get("platformcomponentfactorydeployment") == "true"
        assert len(placements) == 1
        p = placements[0]
        ident = platform_factory.factory_id(domain)
        assert [c.get("id") for c in p.findall("componentinstantiation")] == [ident]
        assert p.find("deployondevice") is None, "part of the device manager's process: no deployondevice"
        expected = platform_factory.deployed_by_factory(view, domain)
        assert expected == [] or proc["domain"] == domain
        refs = {ci.get("id"): ci.find("componentfactoryref").get("refid")
                for ci in root.iter("componentinstantiation") if ci.find("componentfactoryref") is not None}
        # the board's child device of this DCD (SCA438) and the devices and services of the process
        assert refs == {f"{domain}_executable_device": ident, **{i["id"]: ident for i in expected}}
        # after the board aggregate, before everything it creates
        order = [ci.get("id") for ci in root.iter("componentinstantiation")]
        assert all(order.index(ident) < order.index(x) for x in refs)
        assert all(order.index(ident) > order.index(x) for x in order if x.endswith("_board_device"))
    assert seen == len(domains)


def test_board_aggregate_is_not_created_by_the_factory(case):
    for name, root in dcds(case["files"]).items():
        for ci in root.iter("componentinstantiation"):
            if ci.get("id").endswith("_board_device"):
                assert ci.find("componentfactoryref") is None, name


def test_componentfactoryref_is_in_dtd_order(case):
    for name, root in dcds(case["files"]).items():
        for ci in root.iter("componentinstantiation"):
            tags = [c.tag for c in ci]
            if "componentfactoryref" in tags:
                at = tags.index("componentfactoryref")
                assert all(t in ("usagename", "componentproperties") for t in tags[:at]), (name, tags)
                assert all(t == "coreaffinity" for t in tags[at + 1:]), (name, tags)
                # the example models declare no factoryparam property
                assert ci.find("componentfactoryref/componentfactoryproperties") is None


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
        assert int(count) == len(names) and on == ""   # no deployondevice
        assert f"{ident.removesuffix('_platform_component_factory')}_executable_device" in names
    # no component of the examples has a factoryparam property: no qualifier beyond DEVICE_ID / SERVICE_NAME
    # and Composite_DEVICE_IOR
    assert "nullptr, 0, nullptr, 0};" in cpp and "constexpr std::size_t kQualifierCapacity = 2;" in cpp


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
    # the board's child (the executable device) at deployPlatformDevices, the service at registerDevice
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory) created 2 of 2 component(s)")
               and t.endswith(": apu_executable_device, stats") for t in titles), titles
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory).createComponent(stats) refused")
               for t in titles)
    assert "- createComponent stats: ok (apu_platform_component_factory)" in [line.strip() for line in lines]
    assert result["heap_violations"] == 0


# --------------------------------------------------------------------------- factoryparam qualifiers
# RadioDevice of a copy of the showcase gets factoryparam properties: scalars with and without a range,
# a string, a boolean, a u64 whose value does not fit the descriptor type (not passed by the DCD, still
# checked by the factory) and a struct (stays as the process is built).
FACTORYPARAMS = [
    {"id": "band", "type": "u8", "default": 1, "access": "readwrite", "kinds": ["factoryparam", "query"],
     "range": {"min": 1, "max": 4}, "description": "Band the device is built for"},
    {"id": "profile", "type": "string", "max_length": 7, "default": "ISM", "access": "readwrite",
     "kinds": ["factoryparam", "query"], "description": "Profile name"},
    {"id": "trim", "type": "f32", "default": 0.5, "access": "readonly", "kinds": ["factoryparam"], "description": "Trim"},
    {"id": "agc", "type": "bool", "default": True, "access": "readonly", "kinds": ["factoryparam", "query"],
     "description": "Automatic gain control"},
    {"id": "span", "type": "u64", "default": 2 ** 40, "access": "readonly", "kinds": ["factoryparam"],
     "description": "Span"},
    {"id": "cal", "type": "struct", "access": "readonly", "kinds": ["factoryparam"], "description": "Calibration",
     "fields": [{"id": "gain", "type": "u8", "default": 3}]},
]
PASSED = [("band", "2"), ("profile", "ISM"), ("trim", "0.5"), ("agc", "true")]


def factoryparam_variant(root: Path) -> Path:
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    target = root / "showcase_factoryparam"
    if not target.exists():
        shutil.copytree(SHOWCASE_MODEL.parent, target)
        model = json.loads((target / "model.json").read_text(encoding="utf-8"))
        radio = next(c for c in model["components"] if c["id"] == "RadioDevice")
        radio["properties"] += FACTORYPARAMS
        inst = next(i for i in model["assembly"]["instances"] if i["id"] == "radio")
        inst.setdefault("properties", {})["band"] = 2   # the instance value, not the default
        (target / "model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
    return target / "model.json"


@pytest.fixture(scope="module")
def fp_files(tmp_path_factory):
    model = factoryparam_variant(tmp_path_factory.mktemp("pcf_fp_gen"))
    return {"ir": load_ir(model, "host_linux"), "files": plan_files(model, "host_linux")}


def radio_ci(files: dict[str, str]) -> ET.Element:
    root = next(r for r in dcds(files).values() if r.find(".//componentinstantiation[@id='radio']") is not None)
    return root.find(".//componentinstantiation[@id='radio']")


def test_factoryparams_are_the_componentfactoryproperties(fp_files):
    ci = radio_ci(fp_files["files"])
    ref = ci.find("componentfactoryref")
    assert ref is not None and ref.get("refid") == "apu_platform_component_factory"
    passed = [(s.get("refid"), s.get("value")) for s in ref.find("componentfactoryproperties").findall("simpleref")]
    assert passed == PASSED
    text = fp_files["files"]["host_sim_apu.dcd.xml"]
    assert "factoryparam span (u64) is not passed as a qualifier: the value does not fit the descriptor type" in text
    assert "factoryparam cal (struct) is not passed as a qualifier: a struct or sequence value" in text
    from test_fw_descriptors import load_dtd
    etree, dtd = load_dtd("deviceconfiguration.4.1.dtd")
    assert dtd.validate(etree.fromstring(text.encode("utf-8"))), "; ".join(str(e) for e in dtd.error_log)
    # not vacuous: componentfactoryproperties must hold at least one property reference
    empty = re.sub(r"<componentfactoryproperties>.*?</componentfactoryproperties>",
                   "<componentfactoryproperties></componentfactoryproperties>", text, flags=re.S)
    assert not dtd.validate(etree.fromstring(empty.encode("utf-8")))


def test_prf_declares_the_factoryparams(fp_files):
    prf = ET.fromstring(fp_files["files"]["RadioDevice.prf.xml"])
    kinds = {s.get("id"): [k.get("kindtype") for k in s.findall("kind")] for s in prf.iter("simple")}
    assert all("factoryparam" in kinds[p] for p in ("band", "profile", "trim", "agc", "span"))
    assert next(s for s in prf.iter("struct") if s.get("id") == "cal").find("configurationkind").get("kindtype") \
        == "factoryparam"


def test_factoryparam_tables(fp_files):
    cpp = fp_files["files"]["framework/src/PlatformComponentFactory.cpp"]
    params = re.findall(r'^    \{"radio", "(\w+)", (WF_T_\w+), (\d+)u, (nullptr|"[^"]*"), (nullptr|"[^"]*"), "([^"]*)"\},$',
                        cpp, re.M)
    assert params == [("band", "WF_T_U8", "0", '"1"', '"4"', "2"), ("profile", "WF_T_STRING", "7", "nullptr", "nullptr", "ISM"),
                      ("trim", "WF_T_F32", "0", "nullptr", "nullptr", "0.5"),
                      ("agc", "WF_T_BOOL", "0", "nullptr", "nullptr", "true"),
                      ("span", "WF_T_U64", "0", "nullptr", "nullptr", str(2 ** 40))]
    values = re.findall(r'^    \{"radio", "(\w+)", "([^"]*)", "(\w+)"\},$', cpp, re.M)
    assert values == [(p, v, "componentfactoryproperties") for p, v in PASSED]
    assert "constexpr std::size_t kQualifierCapacity = 6;" in cpp
    demo = fp_files["files"]["framework/demo/sca_demo_screst.inc"]
    assert demo.count('{"radio", ') == 5 and "constexpr std::size_t kProbeItems = 8;" in demo


def test_qualifier_values_follow_the_d1_precedence():
    """componentfactoryproperties, then componentproperties, then the PRF value; a factoryparam without a
    value is discarded; a property of another kind is never passed, wherever it is given."""
    prf = ('<properties>'
           '<simple id="a" type="ulong"><value>9</value><kind kindtype="factoryparam"/></simple>'
           '<simple id="b" type="ulong"><value>8</value><kind kindtype="factoryparam"/></simple>'
           '<simple id="c" type="ulong"><value>7</value><kind kindtype="factoryparam"/></simple>'
           '<simple id="d" type="ulong"><kind kindtype="factoryparam"/></simple>'
           '<simple id="e" type="ulong"><value>5</value><kind kindtype="configure"/></simple>'
           '<simple id="f" type="ulong"><value>4</value><kind kindtype="configure"/><kind kindtype="factoryparam"/></simple>'
           '</properties>')
    spd = '<softpkg><propertyfile type="PRF"><localfile name="X.prf.xml"/></propertyfile></softpkg>'
    ci = ET.fromstring('<componentinstantiation id="x"><componentproperties><simpleref refid="a" value="2"/>'
                       '<simpleref refid="b" value="3"/><simpleref refid="e" value="6"/></componentproperties>'
                       '<componentfactoryref refid="f1"><componentfactoryproperties><simpleref refid="a" value="1"/>'
                       '<simpleref refid="e" value="0"/></componentfactoryproperties></componentfactoryref>'
                       '</componentinstantiation>')
    by_path = {"gen/sca/X.spd.xml": spd, "gen/sca/X.prf.xml": prf}
    got = [(v["id"], v["value"], v["source"]) for v in platform_factory.qualifier_values(ci, "X.spd.xml", by_path)]
    assert got == [("a", "1", "componentfactoryproperties"), ("b", "3", "componentproperties"), ("c", "7", "PRF"),
                   ("f", "4", "PRF")]
    # no PRF, no SPD, an unreadable SPD: nothing is passed
    assert platform_factory.qualifier_values(ci, "X.spd.xml", {"gen/sca/X.spd.xml": "<softpkg/>"}) == []
    assert platform_factory.qualifier_values(ci, None, by_path) == []
    assert platform_factory.qualifier_values(ci, "X.spd.xml", {"gen/sca/X.spd.xml": "<not xml"}) == []


@pytest.mark.parametrize("prop, expected", [
    ({"type": "u8", "value": 2, "range": {"min": 1, "max": 4}},
     {"other": "3", "outside": "5", "unreadable": "x", "wrong": "DOUBLE", "own": "OCTET", "image": "2"}),
    ({"type": "u8", "value": 4, "range": {"min": 1, "max": 4}}, {"other": "3", "outside": "5"}),
    ({"type": "u8", "value": 255}, {"other": "254", "outside": None}),
    ({"type": "i16", "value": -5, "range": {"min": -5, "max": 32767}}, {"other": "-4", "outside": "-6"}),
    ({"type": "u16", "value": 7, "range": {"min": 7, "max": 7}}, {"other": None, "outside": "8"}),
    ({"type": "f64", "value": 1.5, "range": {"min": 0, "max": 2}},
     {"other": "0.5", "outside": "3.0", "wrong": "LONG", "own": "DOUBLE", "image": "1.5"}),
    ({"type": "f32", "value": -1.0}, {"other": "0.0", "outside": None, "own": "FLOAT"}),
    ({"type": "bool", "value": False}, {"other": "true", "unreadable": "maybe", "own": "BOOLEAN", "image": "false"}),
    ({"type": "string", "value": "AB", "max_length": 3},
     {"other": "ABx", "unreadable": "yyyy", "why": "longer than the property's max_length", "wrong": "ULONG"}),
    ({"type": "string", "value": "ABC", "max_length": 3}, {"other": "yBC"}),
    ({"type": "string", "value": "yes", "max_length": 3}, {"other": "zes"}),
    ({"type": "string", "value": "", "max_length": 0}, {"other": None, "unreadable": "y"}),
    ({"type": "u64", "value": 2 ** 64 - 1}, {"other": str(2 ** 64 - 2), "own": "ULONGLONG"}),
])
def test_param_probe_values(prop, expected):
    probe = platform_factory.param_probe("c", {"id": "p", **prop})
    assert {k: probe[k] for k in expected} == expected
    assert probe["component"] == "c" and probe["id"] == "p"


# The factoryparam path built and run: the demo's factoryparam steps pass, then the DCD's value of one
# factoryparam is changed (the table the DeviceManager passes) and registerDevice is refused for it.
@pytest.fixture(scope="module")
def factoryparam_demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("pcf_factoryparam")
    return build_demo(root, factoryparam_variant(root), "host_linux", strict=True)


def test_factoryparams_are_checked_by_the_factory(factoryparam_demo):
    code, lines, result = run_demo(factoryparam_demo["exe"])
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-60:])
    assert result["heap_violations"] == 0
    titles = [t for _n, t, ok in steps(lines) if ok]
    passed = ", ".join(f"{p}={v} (componentfactoryproperties)" for p, v in PASSED)
    assert f"factoryparam values the DeviceManager passed for radio: {passed}" in [line.strip() for line in lines]
    for prop, image, other, outside in (("band", "2", "3", "5"), ("profile", "ISM", "ISMx", "-"), ("trim", "0.5", "1.5", "-"),
                                        ("agc", "true", "false", "-"), ("span", str(2 ** 40), str(2 ** 40 + 1), "-")):
        assert (f"PlatformComponentFactory(apu_platform_component_factory).createComponent(radio) factoryparam "
                f"{prop}={image}: refused {other} (other value), {outside} (out of range), unreadable, other CF type, "
                f"undeclared; typed / DCD value: created already") in titles, prop
    assert any(t.startswith("PlatformComponentFactory(apu_platform_component_factory) created 2 of 2 component(s)")
               and t.endswith(": apu_executable_device, radio") for t in titles)
    trace = [line.strip() for line in lines]
    assert "- createComponent band: invalid (factoryparam: outside the property's range)" in trace
    assert "- createComponent profile: invalid (factoryparam: longer than the property's max_length)" in trace


def test_a_dcd_value_the_image_does_not_hold_is_refused(factoryparam_demo):
    """The DCD gives band=3 (edited in the table read from it), the image holds 2: the factory refuses
    createComponent and registerDevice(radio) fails with REGISTER_ERROR. Runs last on the fixture."""
    out = factoryparam_demo["out"]
    cpp = out / "gen" / "sca" / "framework" / "src" / "PlatformComponentFactory.cpp"
    text = cpp.read_text(encoding="utf-8")
    edited = text.replace('{"radio", "band", "2", "componentfactoryproperties"}', '{"radio", "band", "3", "componentfactoryproperties"}')
    assert edited != text
    try:
        cpp.write_text(edited, encoding="utf-8")
        proc = subprocess.run(["cmake", "--build", str(factoryparam_demo["build"]), "--target", "sca_demo", "-j", "2"],
                              capture_output=True, text=True, timeout=900)
        assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
        code, lines, result = run_demo(factoryparam_demo["exe"])
        assert code != 0 and result["status"] == "failed"
        failed = [t for _n, t, ok in steps(lines) if not ok]
        assert any(t.startswith("DeviceManager(host_sim_apu).registerDevice(radio) -> REGISTER_ERROR") for t in failed), failed
        assert "reason: createComponent band: factoryparam: not the value the static image was built with " \
               "(runtime status: invalid)" in [line.strip() for line in lines]
    finally:
        cpp.write_text(text, encoding="utf-8")
