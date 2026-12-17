"""WP-D: deployment data in the domain profile (review 06, rows 63-65, 67, 71, 74, 84; S-06).

SPD code stacksize / priority and the implementation dependency propertyrefs, SPD usesdevice with
the device's own allocation properties, SAD coreaffinity and deploymentdependencies, the SCD
componenttype vocabulary, one DCD for every CPU domain. Every descriptor written here is validated
against the SCA 4.1 DTDs (official when present, see conftest.dtd_source).
"""
from __future__ import annotations

import io

import pytest

etree = pytest.importorskip("lxml.etree")

OS_NAME_ID = "DCE:80BF17F0-6C7F-11d4-A226-0050DA314CD6"          # D-1 Attachment 1, D-1.6
PROCESSOR_NAME_ID = "DCE:9B445600-6C7F-11d4-A226-0050DA314CD6"   # D-1 Attachment 1, D-1.7
COMPONENT_TYPES = {"application": "MANAGEABLE_APPLICATION_COMPONENT", "device": "DEVICE_COMPONENT",
                   "service": "MANAGEABLE_SERVICE_COMPONENT"}   # CF::ComponentEnumType names, D-1.9.1.2


def parse(text: str):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return etree.fromstring(text.encode("utf-8"), parser)


def validate(files: dict[str, str], helpers) -> int:
    directory = helpers.dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory")
    checked = 0
    for name, text in files.items():
        if not name.endswith(".xml") or "/" in name:
            continue
        root = parse(text)
        dtd_name = helpers.DTD_OF_ROOT.get(root.tag)
        if dtd_name is None or not (directory / dtd_name).is_file():
            continue
        dtd = etree.DTD(io.StringIO(helpers.dtd_text(directory / dtd_name)))
        assert dtd.validate(root), f"{name}: {[str(e) for e in dtd.error_log][:5]}"
        checked += 1
    return checked


def instance(ir: dict, ident: str) -> dict:
    return next(i for i in ir["instances"] if i["id"] == ident)


def sad_instantiation(files: dict[str, str], ir: dict, ident: str):
    root = parse(files[f"{ir['model_id']}.sad.xml"])
    return next(ci for ci in root.iter("componentinstantiation") if ci.get("id") == ident)


# ------------------------------------------------------------------------- SPD (rows 63-65)
def test_spd_code_has_stacksize_and_priority_of_the_model_contexts(any_ir, any_files):
    for comp in any_ir["components"]:
        root = parse(any_files[f"{comp['id']}.spd.xml"])
        for impl in root.findall("implementation"):
            code = impl.find("code")
            used_by = impl.findtext("description").split("used by instance(s) ")[1].split(".")[0].split(", ")
            ctx_owner = instance(any_ir, used_by[0])
            if ctx_owner["target_kind"] == "fpga" or not ctx_owner.get("contexts"):
                assert code.find("stacksize") is None and code.find("priority") is None
                continue
            contexts = ctx_owner["contexts"]
            assert int(code.findtext("stacksize")) == max(c["stack_bytes"] for c in contexts)
            assert int(code.findtext("priority")) == max(c["priority"] for c in contexts)


def test_single_context_values_are_written_exactly(helpers):
    ir = helpers.load_ir("host_linux", helpers.SHOWCASE_MODEL)
    files = helpers.plan_files(ir)
    code = parse(files["Modem.spd.xml"]).find("implementation/code")
    ctx = instance(ir, "modem")["contexts"]
    assert len(ctx) == 1
    assert (code.findtext("stacksize"), code.findtext("priority")) == (str(ctx[0]["stack_bytes"]), str(ctx[0]["priority"]))
    # localfile, entrypoint?, stacksize?, priority? in that order (D-1.6.1.6.3)
    assert [c.tag for c in code if isinstance(c.tag, str)] == ["localfile", "entrypoint", "stacksize", "priority"]


def test_spd_dependency_names_the_d1_attachment_allocation_properties(helpers):
    ir = helpers.load_ir("zcu102")
    files = helpers.plan_files(ir)
    domains = {d["id"]: d for d in ir["domains"]}
    for name in ("AppSource.spd.xml", "MacScheduler.spd.xml"):
        root = parse(files[name])
        for impl in root.findall("implementation"):
            deps = {r.get("refid"): r.get("value") for r in impl.findall("dependency/propertyref")}
            os_el = impl.find("os")
            assert deps.get(OS_NAME_ID) == (os_el.get("name") if os_el is not None else None)
            proc = impl.find("processor")
            assert deps.get(PROCESSOR_NAME_ID) == (proc.get("name") if proc is not None else None)
            for dep in impl.findall("dependency"):
                assert dep.get("type").startswith("allocation ")
    assert domains["apu"]["arch"] != "host"
    validate(files, helpers)


def test_usesdevice_names_the_devices_allocation_property_not_wf_instance(helpers):
    """S-06 where possible: the radio has tx_channels, so usesdevice asks for it."""
    ir = helpers.load_ir("host_linux", helpers.SHOWCASE_MODEL)
    files = helpers.plan_files(ir)
    for comp in ("Modem", "Controller"):
        (uses,) = parse(files[f"{comp}.spd.xml"]).findall("usesdevice")
        assert uses.get("id") == "uses.radio" and uses.get("type") == "RadioDevice"
        assert [(r.get("refid"), r.get("value")) for r in uses.findall("propertyref")] == [("tx_channels", "1")]
    prf = parse(files["RadioDevice.prf.xml"])
    tx = next(s for s in prf.findall("simple") if s.get("id") == "tx_channels")
    assert tx.find("kind").get("kindtype") == "allocation" and tx.find("action").get("type") == "external"
    assert "wf.instance" not in files["RadioDevice.prf.xml"] and "wf.instance" not in files["host_sim_apu.dcd.xml"]
    validate(files, helpers)


def test_a_device_without_a_capacity_is_named_by_the_built_in_users_capacity(helpers):
    """SCA-FINAL (S-06): PhyLoopback has no integer allocation property; usesdevice names the runtime's
    built-in capacity wf.users (WF_USERS_CAPACITY_ID), and wf.instance is written nowhere."""
    ir = helpers.load_ir("host_linux", helpers.REF_MODEL)
    files = helpers.plan_files(ir)
    (uses,) = parse(files["MacScheduler.spd.xml"]).findall("usesdevice")
    assert uses.get("id") == "uses.phy" and uses.get("type") == "PhyLoopback"
    assert [(r.get("refid"), r.get("value")) for r in uses.findall("propertyref")] == [("wf.users", "1")]
    prf = parse(files["PhyLoopback.prf.xml"])
    users = next(s for s in prf.findall("simple") if s.get("id") == "wf.users")
    assert users.get("type") == "ulong" and users.get("mode") == "readonly" and users.find("value") is None
    assert users.find("kind").get("kindtype") == "allocation" and users.find("action").get("type") == "external"
    # SCA-LAST: query returns the total (kind configure, readonly: query only, D-1.8.1.1.6) and, in
    # wf.users.allocated, what is allocated of it now
    assert [k.get("kindtype") for k in users.findall("kind")] == ["allocation", "configure"]
    allocated = next(s for s in prf.findall("simple") if s.get("id") == "wf.users.allocated")
    assert allocated.get("type") == "ulong" and allocated.get("mode") == "readonly"
    assert [k.get("kindtype") for k in allocated.findall("kind")] == ["configure"] and allocated.find("action") is None
    assert not [name for name, text in files.items() if "wf.instance" in text]
    dcd = parse(files["host_sim_apu.dcd.xml"])
    assert dcd.find("domainmanager").get("type") == "resolve_initial_reference"   # SCA-FINAL (S-06)
    validate(files, helpers)


# ------------------------------------------------------------------------- SCD (row 67)
def test_scd_componenttype_vocabulary(any_ir, any_files):
    for comp in any_ir["components"]:
        root = parse(any_files[f"{comp['id']}.scd.xml"])
        assert root.findtext("componenttype") == COMPONENT_TYPES[comp["kind"]]


# ------------------------------------------------------------------------- SAD (rows 71, 84)
def test_sad_deploymentdependencies_equal_the_usesdevice_amounts(helpers):
    ir = helpers.load_ir("host_linux", helpers.SHOWCASE_MODEL)
    files = helpers.plan_files(ir)
    for ident in ("modem", "ctl"):
        ci = sad_instantiation(files, ir, ident)
        refs = [(r.get("refid"), r.get("value")) for r in ci.findall("deploymentdependencies/propertyref")]
        assert refs == [("tx_channels", "1")]
        children = [c.tag for c in ci if isinstance(c.tag, str)]
        assert children.index("deploymentdependencies") > (children.index("componentproperties")
                                                           if "componentproperties" in children else -1)
    validate(files, helpers)


def test_sad_coreaffinity_is_the_union_of_the_context_affinities(helpers):
    ir = helpers.load_ir("host_linux")
    app = instance(ir, "app")
    app["contexts"][0]["affinity"] = [2, 0]
    app["contexts"][1]["affinity"] = [1, 2]
    phy = instance(ir, "phy")
    phy["contexts"][0]["affinity"] = [3]
    files = helpers.plan_files(ir)
    ci = sad_instantiation(files, ir, "app")
    assert [c.text for c in ci.findall("coreaffinity")] == ["0", "1", "2"]
    assert sad_instantiation(files, ir, "mac").find("coreaffinity") is None
    dcd = parse(files["host_sim_apu.dcd.xml"])
    phy_ci = next(c for c in dcd.iter("componentinstantiation") if c.get("id") == "phy")
    assert [c.text for c in phy_ci.findall("coreaffinity")] == ["3"]
    assert validate(files, helpers) >= 5


def test_no_coreaffinity_when_nothing_is_pinned(files):
    assert "<coreaffinity>" not in "".join(text for name, text in files.items() if name.endswith(".xml"))


# ------------------------------------------------------------------------- DCD (row 74)
def test_zcu102_has_a_dcd_for_the_application_only_apu_domain(helpers):
    ir = helpers.load_ir("zcu102")
    files = helpers.plan_files(ir)
    assert "zcu102_apu.dcd.xml" in files and "zcu102_rpu.dcd.xml" in files
    assert not [n for n in files if n.endswith("_pl.dcd.xml")], "an FPGA domain has no device manager"
    root = parse(files["zcu102_apu.dcd.xml"])
    assert root.get("name") == "zcu102_apu"
    validate(files, helpers)


def test_every_cpu_domain_with_a_component_has_a_dcd(any_ir, any_files):
    kinds = {d["id"]: d["kind"] for d in any_ir["domains"]}
    hosted = {i["domain"] for i in any_ir["instances"] if i["target_kind"] != "fpga"}
    for dom in hosted:
        assert kinds[dom] != "fpga"
        assert f"{any_ir['board']['id']}_{dom}.dcd.xml" in any_files, dom


def test_every_descriptor_validates(any_files, helpers):
    assert validate(any_files, helpers) >= 5
