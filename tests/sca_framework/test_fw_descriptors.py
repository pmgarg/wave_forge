"""The draft DPD, DMD, PDD and ADD (and the two manager SPDs): well-formed XML, the draft label,
the structure of the SCA 4.1 DTDs, and identifiers that resolve across all descriptors.

The structure is checked twice: against a description of the DTD content models written into
this file (always), and against the DTD files themselves when a copy is on this machine
(`fw_support.dtd_dir`; skipped otherwise - the files are not part of WaveForge).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from fw_support import CASE_IDS, CASES, DRAFT_LABEL, by_suffix, dtd_dir, facade_files, load_ir, plan_files

SUFFIX_ROOT = {".dpd.xml": "devicepkg", ".dmd.xml": "domainmanagerconfiguration", ".pdd.xml": "deploymentplatform",
               ".add.xml": "deploymentprecedence", ".spd.xml": "softpkg"}
SUFFIX_DTD = {".dpd.xml": "devicepkg.4.1.dtd", ".dmd.xml": "domainmanagerconfiguration.4.1.dtd",
              ".pdd.xml": "platformdeployment.4.1.dtd", ".add.xml": "applicationdeployment.4.1.dtd",
              ".spd.xml": "softpkg.4.1.dtd", ".sad.xml": "softwareassembly.4.1.dtd",
              ".dcd.xml": "deviceconfiguration.4.1.dtd", ".scd.xml": "softwarecomponent.4.1.dtd",
              ".prf.xml": "properties.4.1.dtd"}

# Content models of the elements the facade writes: (children in order, each with ?, *, + or 1).
MODELS = {
    "devicepkg": [("title", "?"), ("author", "+"), ("description", "?"), ("hwdeviceregistration", "1")],
    "hwdeviceregistration": [("propertyfile", "?"), ("description", "1"), ("manufacturer", "1"), ("modelnumber", "1"),
                             ("deviceclass", "1"), ("childhwdevice", "*")],
    "deviceclass": [("class", "+")],
    "domainmanagerconfiguration": [("description", "?"), ("domainmanagersoftpkg", "1"), ("deploymentlayout", "?"),
                                   ("services", "?")],
    "domainmanagersoftpkg": [("localfile", "1")],
    "deploymentlayout": [("localfile", "1")],
    "deploymentplatform": [("description", "?"), ("channel", "+")],
    "channel": [("devicelist", "?"), ("servicelist", "?")],
    "devicelist": [("deviceref", "+")],
    "servicelist": [("serviceref", "+")],
    "deploymentprecedence": [("description", "?"), ("deploymentoption", "+")],
    "deploymentoption": [("description", "?"), ("channelref", "+")],
}
REQUIRED_ATTRIBUTES = {
    "devicepkg": {"id", "name"}, "hwdeviceregistration": {"id", "name"},
    "domainmanagerconfiguration": {"id", "name"}, "localfile": {"name"}, "channel": {"name"},
    "deviceref": {"refid"}, "serviceref": {"servicename"}, "deploymentoption": {"deployedname"},
    "channelref": {"refname"},
}
DMD_ATTRIBUTES = {"accardinality": {"single", "multiple"}, "oe_profile": {"lightweight", "medium", "full"}}
DMD_BOOLEANS = ("app_backwards_compatible", "app_deployment_data", "app_installable", "app_releasable",
                "corba_provider", "channel_extension", "event_channel", "log_producer", "nested_deployment")


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    files = plan_files(model, deployment)
    return {"ir": load_ir(model, deployment), "files": files,
            "xml": {rel: ET.fromstring(text) for rel, text in files.items() if rel.endswith(".xml")}}


def mine_xml(case) -> dict[str, str]:
    return by_suffix(facade_files(case["files"]), ".xml")


def root_name(rel: str) -> str:
    return next(root for suffix, root in SUFFIX_ROOT.items() if rel.endswith(suffix))


def check_model(rel: str, element: ET.Element) -> None:
    for attribute in REQUIRED_ATTRIBUTES.get(element.tag, ()):
        assert element.get(attribute), f"{rel}: <{element.tag}> without {attribute}"
    model = MODELS.get(element.tag)
    children = [child.tag for child in element]
    if model is not None:
        position = 0
        for name, count in model:
            found = 0
            while position < len(children) and children[position] == name:
                position += 1
                found += 1
            if count in "1+":
                assert found >= 1, f"{rel}: <{element.tag}> needs <{name}> here (children: {children})"
            if count in "1?":
                assert found <= 1, f"{rel}: <{element.tag}> has {found} <{name}>"
        assert position == len(children), f"{rel}: <{element.tag}> has unexpected <{children[position]}> (children: {children})"
    for child in element:
        check_model(rel, child)


# --------------------------------------------------------------------------- form

def test_well_formed_with_the_expected_root(case):
    mine = mine_xml(case)
    assert {rel for rel in mine if "/" not in rel} and {"framework/DomainManager.spd.xml",
                                                        "framework/DeviceManager.spd.xml"} <= set(mine)
    for rel, text in mine.items():
        lines = text.splitlines()
        assert lines[0] == '<?xml version="1.0" encoding="UTF-8" standalone="no"?>', rel
        root = ET.fromstring(text)
        assert root.tag == root_name(rel), f"{rel}: root <{root.tag}>"
        # The DOCTYPE names the DTD file of this kind of descriptor, as the adapter layer's files do.
        dtd = next(name for suffix, name in SUFFIX_DTD.items() if rel.endswith(suffix))
        assert text.count("<!DOCTYPE") == 1, rel
        assert lines[1] == f'<!DOCTYPE {root.tag} SYSTEM "{dtd}">', f"{rel}: {lines[1]}"


def test_every_descriptor_carries_the_draft_label(case):
    for rel, text in mine_xml(case).items():
        comments = re.findall(r"<!--(.*?)-->", text, re.S)
        head = text[:text.index("<" + root_name(rel))]
        assert DRAFT_LABEL in head, f"{rel}: the draft label must stand before the root element"
        assert any(DRAFT_LABEL in comment for comment in comments), f"{rel}: the draft label must be an XML comment"
        assert "SCA 4.1-aligned" in head


def test_structure_follows_the_content_models(case):
    for rel, text in mine_xml(case).items():
        if rel.endswith(".spd.xml"):
            continue
        check_model(rel, ET.fromstring(text))


def test_content_model_check_is_not_vacuous():
    bad = ET.fromstring('<deploymentplatform><channel name="a"><servicelist><serviceref servicename="s"/></servicelist>'
                        '<devicelist><deviceref refid="x"/></devicelist></channel></deploymentplatform>')
    with pytest.raises(AssertionError):
        check_model("bad.pdd.xml", bad)
    with pytest.raises(AssertionError):
        check_model("bad.add.xml", ET.fromstring("<deploymentprecedence><deploymentoption/></deploymentprecedence>"))


def test_dmd_attributes(case):
    (rel, text), = by_suffix(mine_xml(case), ".dmd.xml").items()
    root = ET.fromstring(text)
    for attribute, allowed in DMD_ATTRIBUTES.items():
        assert root.get(attribute) in allowed, f"{rel}: {attribute}={root.get(attribute)!r}"
    for attribute in DMD_BOOLEANS:
        assert root.get(attribute) in ("true", "false"), f"{rel}: {attribute}={root.get(attribute)!r}"
    # What the static facade does not offer is not claimed.
    assert root.get("corba_provider") == "false" and root.get("nested_deployment") == "false"
    # WP-B: the facade code has the static IDM_Channel / ODM_Channel and writes log records.
    has_code = "framework/src/Events.cpp" in case["files"]
    assert root.get("event_channel") == root.get("log_producer") == ("true" if has_code else "false")
    assert root.find("services") is None
    # WP-D (row 76): only the compiled-in profile can be installed, so no Application Installable UoF;
    # channel_extension follows whether create() handles DEPLOYMENT_CHANNEL.
    assert root.get("app_installable") == "false"
    if root.get("channel_extension") == "true":
        assert "DEPLOYMENT_CHANNEL" in case["files"].get("framework/src/Framework.cpp", "DEPLOYMENT_CHANNEL")


def test_manager_packages_claim_nothing(case):
    for rel, text in by_suffix(mine_xml(case), ".spd.xml").items():
        root = ET.fromstring(text)
        assert root.get("type") == "sca_non_compliant", rel
        assert root.get("id", "").startswith("DCE:") and root.get("name"), rel
        implementations = root.findall("implementation")
        assert implementations, rel
        for implementation in implementations:
            assert implementation.get("aepcompliance") == "aep_non_compliant", rel
            assert implementation.find("code/localfile") is not None, rel


# --------------------------------------------------------------------------- identifiers

def test_identifiers_are_unique_and_stable(case):
    ids: dict[str, str] = {}
    for rel, text in mine_xml(case).items():
        for element in ET.fromstring(text).iter():
            identifier = element.get("id")
            if identifier is None:
                continue
            assert re.fullmatch(r"DCE:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", identifier), f"{rel}: id {identifier!r}"
            assert identifier not in ids, f"{rel}: id {identifier} is also in {ids[identifier]}"
            ids[identifier] = rel
    # No identifier of the facade's descriptors collides with one of the adapter layer's.
    for rel, root in case["xml"].items():
        if rel in mine_xml(case):
            continue
        for element in root.iter():
            assert element.get("id") not in ids, f"id {element.get('id')} is in {rel} and in {ids.get(element.get('id'))}"


def test_local_files_exist(case):
    files = case["files"]
    for rel, text in mine_xml(case).items():
        base = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
        for element in ET.fromstring(text).iter("localfile"):
            name = element.get("name")
            if rel.endswith(".spd.xml") and name == "platform/ExecutableDevice.prf.xml":
                assert name in files, f"{rel}: propertyfile {name} is not generated"   # WP-C, relative to gen/sca
                continue
            if rel.endswith(".spd.xml"):
                # The code of a manager package is a program of this deployment: the demo, or the
                # generated process the facade library is built for.
                programs = {"sca_demo"} | {f"wf_{p['id']}" for p in case["ir"]["processes"]}
                assert name in programs, f"{rel}: localfile {name}"
                continue
            assert base + name in files, f"{rel}: localfile {name} is not generated"


def test_dmd_points_at_the_manager_package_and_the_pdd(case):
    (rel, text), = by_suffix(mine_xml(case), ".dmd.xml").items()
    root = ET.fromstring(text)
    assert root.find("domainmanagersoftpkg/localfile").get("name") == "framework/DomainManager.spd.xml"
    (pdd,) = by_suffix(mine_xml(case), ".pdd.xml")
    assert root.find("deploymentlayout/localfile").get("name") == pdd
    assert root.get("name") == f"{case['ir']['model_id']}_{case['ir']['deployment']}"


def test_pdd_references_resolve_in_the_device_configurations(case):
    (rel, text), = by_suffix(mine_xml(case), ".pdd.xml").items()
    root = ET.fromstring(text)
    dcd_ids, dcd_names = set(), set()
    for name, dcd in case["xml"].items():
        if name.endswith(".dcd.xml"):
            for inst in dcd.iter("componentinstantiation"):
                dcd_ids.add(inst.get("id"))
                usage = inst.findtext("usagename")
                if usage:
                    dcd_names.add(usage)
    channels = [c.get("name") for c in root.findall("channel")]
    assert len(channels) == len(set(channels)) >= 1
    refs = [r.get("refid") for r in root.iter("deviceref")]
    assert len(refs) == len(set(refs))
    for ref in refs:
        assert ref in dcd_ids, f"{rel}: deviceref {ref} is no componentinstantiation of a DCD"
    for ref in root.iter("serviceref"):
        assert ref.get("servicename") in dcd_names, f"{rel}: serviceref {ref.get('servicename')} is in no DCD"
    # Every platform component of every DCD of this deployment is on the channel, by id or by name.
    listed = set(refs)
    names = {r.get("servicename") for r in root.iter("serviceref")}
    for name, dcd in case["xml"].items():
        if name.endswith(".dcd.xml"):
            for inst in dcd.iter("componentinstantiation"):
                if inst.get("id").endswith("_platform_component_factory"):
                    continue   # SCA-REST: a platform component factory is no device or service of a channel
                assert inst.get("id") in listed or inst.findtext("usagename") in names, \
                    f"{rel}: {inst.findtext('usagename')} of {name} is on no channel"


def test_pdd_devices_are_the_models_platform_instances(case):
    (rel, text), = by_suffix(mine_xml(case), ".pdd.xml").items()
    on_channel = len(list(ET.fromstring(text).iter("deviceref"))) + len(list(ET.fromstring(text).iter("serviceref")))
    in_dcds = sum(len([i for i in dcd.iter("componentinstantiation")   # SCA-REST: without the factory
                       if not i.get("id").endswith("_platform_component_factory")])
                  for name, dcd in case["xml"].items() if name.endswith(".dcd.xml"))
    assert on_channel == in_dcds


def test_add_references_resolve(case):
    adds = by_suffix(mine_xml(case), ".add.xml")
    sads = {rel: root for rel, root in case["xml"].items() if rel.endswith(".sad.xml")}
    assert len(adds) == len(sads), "one ADD per software assembly"
    if not adds:
        return
    (rel, text), = adds.items()
    root = ET.fromstring(text)
    (pdd_text,) = by_suffix(mine_xml(case), ".pdd.xml").values()
    channels = {c.get("name") for c in ET.fromstring(pdd_text).findall("channel")}
    (sad,) = sads.values()
    options = root.findall("deploymentoption")
    assert [o.get("deployedname") for o in options] == [sad.get("name")]
    for ref in root.iter("channelref"):
        assert ref.get("refname") in channels, f"{rel}: channelref {ref.get('refname')} is no channel of the PDD"


def test_links_from_the_adapter_layers_descriptors_resolve(case):
    """SAD -> ADD, DCD -> device manager package, DPD and domain manager: every name exists."""
    files, mine = case["files"], mine_xml(case)
    (dmd_text,) = by_suffix(mine, ".dmd.xml").values()
    domain_name = ET.fromstring(dmd_text).get("name")
    for rel, root in case["xml"].items():
        if rel in mine:
            continue
        for path in ("deploymentprefs/localfile", "devicemanagersoftpkg/localfile"):
            for element in root.findall(path):
                name = element.get("name")
                if name.startswith("EXTERNAL_"):
                    continue      # the adapter layer's placeholder for a core framework that is not generated
                assert name in files, f"{rel}: {path} names {name}, which is not generated"
                assert name in mine, f"{rel}: {path} names {name}, which is not a file of the facade"
        for element in root.iter("devicepkgfile"):
            name = element.find("localfile").get("name")
            assert name in by_suffix(mine, ".dpd.xml"), f"{rel}: devicepkgfile names {name}"
        if rel.endswith(".dcd.xml"):
            manager = root.find("domainmanager")
            if manager is not None and manager.get("name") is not None:
                assert manager.get("name") == domain_name, f"{rel}: domainmanager {manager.get('name')}"


def test_dpd_describes_the_board(case):
    ir = case["ir"]
    (rel, text), = by_suffix(mine_xml(case), ".dpd.xml").items()
    root = ET.fromstring(text)
    assert root.get("name") == ir["board"]["id"]
    top = root.find("hwdeviceregistration")
    children = [c.find("hwdeviceregistration") for c in top.findall("childhwdevice")]
    assert all(c is not None for c in children)
    assert {c.get("name") for c in children} == {d["id"] for d in ir["domains"]}, \
        "one child hardware device per execution domain"
    for c in children:
        assert c.findtext("deviceclass/class") in ("processor", "fpga")
    # A DCD of this deployment is named in the description of its domain.
    for name in by_suffix(case["files"], ".dcd.xml"):
        assert name in text, f"{rel} does not name {name}"


def test_tables_and_descriptors_carry_the_same_identifiers(case):
    """The C++ tables are the compiled-in form of the descriptors: same ids, same file names."""
    files = case["files"]
    if "framework/src/framework_tables.cpp" not in files:
        return
    tables = files["framework/src/framework_tables.cpp"]
    (dmd_rel, dmd_text), = by_suffix(mine_xml(case), ".dmd.xml").items()
    assert f'"{ET.fromstring(dmd_text).get("id")}"' in tables and f'"{dmd_rel}"' in tables
    for rel, root in case["xml"].items():
        if rel.endswith(".dcd.xml"):
            assert f'"{root.get("id")}"' in tables and f'"{rel}"' in tables, f"{rel} is not in the tables"
            for inst in root.iter("componentinstantiation"):
                board = case["ir"]["board"]["id"]
                if inst.get("id") == f"{board}_board_device" or inst.get("id").endswith("_executable_device"):
                    # WP-C: the board aggregate and the executable devices are wf_sca::BoardDevice and
                    # wf_sca::ExecutableDevice of gen/sca/platform (<board>_Platform).
                    platform = files[f"platform/{board}_platform.hpp"] + files[f"platform/{board}_platform.cpp"]
                    assert f'"{inst.get("id")}"' in platform
                    continue
                if inst.get("id").endswith("_platform_component_factory"):   # SCA-REST: its own table
                    assert f'"{inst.get("id")}"' in files["framework/src/PlatformComponentFactory.cpp"]
                    continue
                assert f'"{inst.get("id")}"' in tables, f"{rel}: {inst.findtext('usagename')} is not in the tables"
        if rel.endswith(".sad.xml"):
            assert f'"{rel}"' in tables
            for inst in root.iter("componentinstantiation"):
                assert f'"{inst.get("id")}"' in tables, f"{rel}: {inst.findtext('usagename')} is not in the tables"


# --------------------------------------------------------------------------- the DTD files

def clean_dtd(text: str) -> str:
    """Drop page-footer lines that a copy made from the PDF may carry between declarations."""
    keep = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"\S+\.dtd\s+UNCLASSIFIED\b.*", stripped) or stripped == "UNCLASSIFIED":
            continue
        if stripped.startswith("Distribution Statement A - Approved for public release") and "<!--" not in line \
                and "-->" not in line and not stripped.startswith("<"):
            continue
        keep.append(line)
    return "\n".join(keep) + "\n"


def load_dtd(name: str):
    etree = pytest.importorskip("lxml.etree")
    directory = dtd_dir()
    if directory is None:
        pytest.skip("no copy of the SCA 4.1 DTD files on this machine (set WF_SCA_DTD_DIR)")
    path = directory / name
    if not path.is_file():
        pytest.skip(f"{name} is not in {directory}")
    text = path.read_text(encoding="utf-8", errors="replace")
    import io
    try:
        return etree, etree.DTD(io.StringIO(text))
    except etree.DTDParseError:
        return etree, etree.DTD(io.StringIO(clean_dtd(text)))


def test_valid_against_the_sca_4_1_dtd_files(case):
    checked = 0
    for rel, text in mine_xml(case).items():
        suffix = next(s for s in SUFFIX_DTD if rel.endswith(s))
        etree, dtd = load_dtd(SUFFIX_DTD[suffix])
        document = etree.fromstring(text.encode("utf-8"))
        assert dtd.validate(document), f"{rel}: " + "; ".join(str(e) for e in dtd.error_log.filter_from_errors())
        checked += 1
    assert checked >= 5


def test_dtd_validation_is_not_vacuous():
    etree, dtd = load_dtd("platformdeployment.4.1.dtd")
    assert not dtd.validate(etree.fromstring(b"<deploymentplatform><channel/></deploymentplatform>"))
    assert dtd.validate(etree.fromstring(
        b'<deploymentplatform><channel name="a"><devicelist><deviceref refid="x"/></devicelist></channel>'
        b"</deploymentplatform>"))
