"""SCA descriptors (SPD, SCD, PRF, SAD, DCD): well-formed, deterministic, complete, cross-referenced.

None of this is validation against the official SCA 4.1 DTDs. That check runs only when
WF_SCA_DTD_DIR points at them (test_official_dtd_validation) and skips otherwise.
"""
from __future__ import annotations

import copy
import os
import uuid
from pathlib import Path

import pytest

from wf.generators import sca

etree = pytest.importorskip("lxml.etree", reason="lxml is needed to parse the generated XML")

FIXTURES = Path(__file__).parent / "fixtures"
ROOT_OF_SUFFIX = {".spd.xml": "softpkg", ".scd.xml": "softwarecomponent", ".prf.xml": "properties",
                  ".sad.xml": "softwareassembly", ".dcd.xml": "deviceconfiguration"}
SCA_TYPES = {"u8": "octet", "u16": "ushort", "u32": "ulong", "u64": "ulonglong", "i8": "short", "i16": "short",
             "i32": "long", "i64": "longlong", "bool": "boolean", "f32": "float", "f64": "double"}
CF_SUPPORTED = ["IDL:CF/ComponentIdentifier:1.0", "IDL:CF/LifeCycle:1.0", "IDL:CF/ControllableInterface:1.0",
                "IDL:CF/PropertySet:1.0", "IDL:CF/TestableInterface:1.0"]


def parse(text: str):
    """Parse with entity resolution, DTD loading and network access all disabled."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False,
                             huge_tree=False)
    return etree.fromstring(text.encode("utf-8"), parser)


def xml_files(files: dict[str, str]) -> dict[str, object]:
    return {name: parse(text) for name, text in files.items() if name.endswith(".xml")}


def suffix_of(name: str) -> str:
    return next(s for s in ROOT_OF_SUFFIX if name.endswith(s))


def fmt(ptype: str, value) -> str:
    if ptype == "bool":
        return "true" if value else "false"
    if ptype in ("f32", "f64"):
        return repr(float(value))
    return str(value)


def placements(files: dict[str, str]) -> dict[str, tuple[str, object]]:
    """usagename -> (descriptor file, componentplacement element), asserting each appears once."""
    found: dict[str, tuple[str, object]] = {}
    for name, root in xml_files(files).items():
        if not name.endswith((".sad.xml", ".dcd.xml")):
            continue
        for placement in root.iter("componentplacement"):
            insts = placement.findall("componentinstantiation")
            assert len(insts) == 1
            usage = insts[0].findtext("usagename")
            assert usage not in found, f"instance {usage} is placed more than once"
            found[usage] = (name, placement)
    return found


def host_domain(ir: dict, inst: dict) -> str:
    """Independent restatement of the proxy rule documented in platform.md."""
    kinds = {d["id"]: d["kind"] for d in ir["domains"]}
    if inst["target_kind"] != "fpga":
        return inst["domain"]
    peers = set()
    for conn in ir["connections"]:
        for mine, other in (("from", "to"), ("to", "from")):
            if conn[mine]["instance"] == inst["id"] and kinds[conn[other]["domain"]] != "fpga":
                peers.add(conn[other]["domain"])
    cpu = [d["id"] for d in ir["domains"] if d["kind"] != "fpga"]
    return next((d for d in cpu if d in peers), cpu[0])


# ------------------------------------------------------------------ basics
def test_every_xml_file_is_well_formed_with_the_expected_root(files):
    docs = xml_files(files)
    assert docs
    for name, root in docs.items():
        assert root.tag == ROOT_OF_SUFFIX[suffix_of(name)], name
        assert "<!DOCTYPE" not in files[name], "no DOCTYPE until the official DTDs have been used"
        assert "<!ENTITY" not in files[name]
        assert files[name].startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
        assert "NOT been validated against the official SCA 4.1 DTDs" in files[name]


def test_expected_descriptor_files(ir, files):
    xml = sorted(n for n in files if n.endswith(".xml"))
    expected = []
    for comp in ir["components"]:
        expected += [f"{comp['id']}.spd.xml", f"{comp['id']}.scd.xml"]
        if comp["properties"]:
            expected.append(f"{comp['id']}.prf.xml")
    expected.append(f"{ir['model_id']}.sad.xml")
    for inst in ir["instances"]:
        if inst["kind"] != "application":
            expected.append(f"{ir['board']['id']}_{host_domain(ir, inst)}.dcd.xml")
    assert xml == sorted(set(expected))


def test_output_and_identifiers_are_deterministic(deployment, helpers):
    first = helpers.plan_files(helpers.load_ir(deployment))
    second = helpers.plan_files(copy.deepcopy(helpers.load_ir(deployment)))
    assert first == second
    paths = [a.path for a in sca.plan(helpers.load_ir(deployment))]
    assert paths == sorted(paths)


def test_identifiers_are_uuid5_of_model_elements(ir, files):
    ns = uuid.uuid5(uuid.NAMESPACE_URL, "urn:waveforge:sca:0.2")
    for comp in ir["components"]:
        root = parse(files[f"{comp['id']}.spd.xml"])
        expected = "DCE:" + str(uuid.uuid5(ns, f"{ir['model_id']}/component/{comp['id']}"))
        assert root.get("id") == expected
    ids = []
    for name, root in xml_files(files).items():
        for el in root.iter():
            if isinstance(el.tag, str) and el.get("id") and el.tag in (
                    "softpkg", "implementation", "softwareassembly", "deviceconfiguration",
                    "componentinstantiation", "hostcollocation"):
                assert el.get("id").startswith("DCE:")
                uuid.UUID(el.get("id")[4:])
                ids.append((name, el.get("id")))
    assert len(ids) == len(set(ids))


def test_component_ids_do_not_depend_on_the_deployment(helpers):
    per_deployment = []
    for dep in helpers.DEPLOYMENTS:
        files = helpers.plan_files(helpers.load_ir(dep))
        per_deployment.append({n: parse(t).get("id") for n, t in files.items() if n.endswith(".spd.xml")})
    assert all(p == per_deployment[0] for p in per_deployment)


# ------------------------------------------------------------------ SPD / SCD / PRF
def test_spd_describes_each_component_once_and_its_references_resolve(ir, files):
    procs_of = {}
    for inst in ir["instances"]:
        procs_of.setdefault(inst["component"], []).append(inst)
    for comp in ir["components"]:
        root = parse(files[f"{comp['id']}.spd.xml"])
        assert root.get("name") == comp["id"]
        assert root.get("type") == "sca_non_compliant"
        assert root.findtext("title") == comp["id"]
        assert root.find("author") is not None
        scd = root.find("descriptor/localfile").get("name")
        assert scd == f"{comp['id']}.scd.xml" and scd in files
        prf = root.find("propertyfile/localfile")
        if comp["properties"]:
            assert root.find("propertyfile").get("type") == "PRF"
            assert prf.get("name") == f"{comp['id']}.prf.xml" and prf.get("name") in files
        else:
            assert prf is None
        impls = root.findall("implementation")
        expected = {(i["implementation"], host_domain(ir, i)) for i in procs_of[comp["id"]]}
        assert len(impls) == len(expected)
        domains = {d["id"]: d for d in ir["domains"]}
        for impl in impls:
            assert impl.get("aepcompliance") == "aep_non_compliant"
            code = impl.find("code")
            assert code.get("type") == "Executable"
            exe = code.find("localfile").get("name")
            assert exe.startswith("wf_") and exe[3:] in {p["id"] for p in ir["processes"]}
            dom = domains[next(p["domain"] for p in ir["processes"] if p["id"] == exe[3:])]
            assert dom["kind"] != "fpga", "code always names a CPU-side executable"
            assert code.findtext("entrypoint") == ("wf_main" if dom["kind"] == "rtos" else exe)
            assert impl.find("os") is not None or impl.find("processor") is not None
            if dom["os"] == "linux":
                assert impl.find("os").get("name") == "Linux"
            if dom["os"] == "freertos":
                assert impl.find("os").get("name") == "FreeRTOS"
            if dom["arch"] != "host":
                assert impl.find("processor").get("name") == dom["arch"]
            if dom.get("toolchain", {}).get("cc"):
                assert impl.find("compiler").get("name") == dom["toolchain"]["cc"]


def test_zcu102_implementations_name_the_cross_toolchains(helpers):
    files = helpers.plan_files(helpers.load_ir("zcu102"))
    app = parse(files["AppSource.spd.xml"]).find("implementation")
    assert app.find("processor").get("name") == "aarch64"
    assert app.find("compiler").get("name") == "aarch64-linux-gnu-gcc"
    mac = parse(files["MacScheduler.spd.xml"]).find("implementation")
    assert mac.find("processor").get("name") == "armv7-r"
    assert mac.find("os").get("name") == "FreeRTOS"
    phy = parse(files["PhyLoopback.spd.xml"]).find("implementation")
    assert "FPGA logic" in phy.findtext("description")
    assert "not claimed as an independent SCA component" in phy.findtext("description")
    assert phy.find("code/localfile").get("name") == "wf_rpu_main"


def test_scd_lists_type_interfaces_and_every_port_once(ir, files):
    component_type = {"application": "resource", "device": "device", "service": "service"}
    ifaces = {i["id"]: i for i in ir["interfaces"]}
    for comp in ir["components"]:
        root = parse(files[f"{comp['id']}.scd.xml"])
        assert root.findtext("componenttype") == component_type[comp["kind"]]
        assert root.find("componentrepid").get("repid") == f"IDL:{ir['model_id']}/Components/{comp['id']}:1.0"
        supported = [s.get("repid") for s in root.findall("componentfeatures/supportsinterface")]
        assert supported == CF_SUPPORTED
        ports = root.find("componentfeatures/ports")
        seen = [(p.tag, p.get(f"{p.tag}name"), p.get("repid")) for p in ports if isinstance(p.tag, str)]
        expected = []
        for port in comp["ports"]:
            major, minor, _patch = ifaces[port["interface"]]["version"].split(".")
            expected.append((port["direction"], port["id"],
                             f"IDL:{ir['model_id']}/{port['interface']}:{major}.{minor}"))
        assert seen == expected
        declared = {i.get("repid") for i in root.findall("interfaces/interface")}
        assert {r for _, _, r in expected} <= declared
        assert set(CF_SUPPORTED) <= declared
        own = root.find(f"interfaces/interface[@name='{comp['id']}']")
        assert [i.get("repid") for i in own.findall("inheritsinterface")] == CF_SUPPORTED


def test_prf_has_each_property_once_with_type_mode_and_default(ir, files):
    for comp in ir["components"]:
        root = parse(files[f"{comp['id']}.prf.xml"])
        simples = root.findall("simple")
        assert [s.get("id") for s in simples] == [p["id"] for p in comp["properties"]]
        for simple, prop in zip(simples, comp["properties"]):
            assert simple.get("name") == prop["id"]
            assert simple.get("type") == SCA_TYPES[prop["type"]]
            assert simple.get("mode") == prop["access"]
            assert simple.findtext("value") == fmt(prop["type"], prop["default"])
            assert [k.get("kindtype") for k in simple.findall("kind")] == ["configure"]
            if prop.get("description"):
                assert prop["description"] in simple.findtext("description")
            if prop["access"] == "readonly":
                assert "query only" in simple.findtext("description")


# ------------------------------------------------------------------ SAD / DCD
def test_every_instance_is_placed_exactly_once_in_the_right_descriptor(ir, files):
    placed = placements(files)
    assert sorted(placed) == sorted(i["id"] for i in ir["instances"])
    docs = xml_files(files)
    for inst in ir["instances"]:
        name, placement = placed[inst["id"]]
        if inst["kind"] == "application":
            assert name == f"{ir['model_id']}.sad.xml"
        else:
            assert name == f"{ir['board']['id']}_{host_domain(ir, inst)}.dcd.xml"
        # componentfileref -> componentfile -> generated SPD of the instance's component
        root = docs[name]
        refid = placement.find("componentfileref").get("refid")
        cfiles = [c for c in root.iter("componentfile") if c.get("id") == refid]
        assert len(cfiles) == 1 and cfiles[0].get("type") == "SPD"
        spd_name = cfiles[0].find("localfile").get("name")
        assert spd_name in files
        assert parse(files[spd_name]).get("name") == inst["component"]


def test_every_componentfile_is_used_and_resolves(files):
    for name, root in xml_files(files).items():
        if not name.endswith((".sad.xml", ".dcd.xml")):
            continue
        ids = [c.get("id") for c in root.iter("componentfile")]
        assert len(ids) == len(set(ids))
        refs = {r.get("refid") for r in root.iter("componentfileref")}
        assert refs == set(ids)
        for cfile in root.iter("componentfile"):
            assert cfile.find("localfile").get("name") in files


def test_instance_property_overrides_match_the_ir(ir, files):
    placed = placements(files)
    components = {c["id"]: c for c in ir["components"]}
    for inst in ir["instances"]:
        _name, placement = placed[inst["id"]]
        refs = {r.get("refid"): r.get("value") for r in placement.iter("simpleref")}
        assert len(refs) == len(list(placement.iter("simpleref")))
        prf = parse(files[f"{inst['component']}.prf.xml"])
        defaults = {s.get("id"): s.findtext("value") for s in prf.findall("simple")}
        model_defaults = {p["id"]: p["default"] for p in components[inst["component"]]["properties"]}
        for prop in inst["properties"]:
            overridden = prop["access"] == "readwrite" and prop["value"] != model_defaults[prop["id"]]
            assert (prop["id"] in refs) == overridden
            effective = refs.get(prop["id"], defaults[prop["id"]])
            assert effective == fmt(prop["type"], prop["value"])
    if ir["deployment"] == "host_split":
        assert {r.get("refid"): r.get("value") for r in placed["app"][1].iter("simpleref")} == {"total_pdus": "2000"}
        assert {r.get("refid"): r.get("value") for r in placed["mac"][1].iter("simpleref")} == {"slot_budget": "8"}
        assert not list(placed["phy"][1].iter("simpleref"))


def _end_instance(root, port_el, model_id: str) -> str:
    ref = port_el.find("componentinstantiationref")
    if ref is not None:
        match = [c for c in root.iter("componentinstantiation") if c.get("id") == ref.get("refid")]
        assert len(match) == 1, "componentinstantiationref must resolve inside the same descriptor"
        return match[0].findtext("usagename")
    name = port_el.find("findby/namingservice").get("name")
    assert name.startswith(model_id + "/")
    return name[len(model_id) + 1:]


def test_every_connection_appears_once_with_the_right_ends(ir, files):
    placed = placements(files)
    seen = {}
    for name, root in xml_files(files).items():
        if not name.endswith((".sad.xml", ".dcd.xml")):
            continue
        for ci in root.iter("connectinterface"):
            assert ci.get("id") not in seen
            uses, provides = ci.find("usesport"), ci.find("providesport")
            seen[ci.get("id")] = (name,
                                  _end_instance(root, uses, ir["model_id"]), uses.findtext("usesidentifier"),
                                  _end_instance(root, provides, ir["model_id"]), provides.findtext("providesidentifier"),
                                  uses.find("findby") is not None, provides.find("findby") is not None)
    assert sorted(seen) == sorted(c["id"] for c in ir["connections"])
    kinds = {i["id"]: i["kind"] for i in ir["instances"]}
    for conn in ir["connections"]:
        name, f_inst, f_port, t_inst, t_port, f_findby, t_findby = seen[conn["id"]]
        assert (f_inst, f_port) == (conn["from"]["instance"], conn["from"]["port"])
        assert (t_inst, t_port) == (conn["to"]["instance"], conn["to"]["port"])
        # the reference model has an application at one end of every connection
        assert name == f"{ir['model_id']}.sad.xml"
        # a platform component is looked up by name and is placed by a DCD
        assert f_findby == (kinds[f_inst] != "application")
        assert t_findby == (kinds[t_inst] != "application")
        for inst, by_name in ((f_inst, f_findby), (t_inst, t_findby)):
            assert placed[inst][0].endswith(".dcd.xml") == by_name


def test_assembly_controller_is_the_first_application_in_start_order(ir, files):
    root = parse(files[f"{ir['model_id']}.sad.xml"])
    kinds = {i["id"]: i["kind"] for i in ir["instances"]}
    expected = next(i for i in ir["start_order"] if kinds[i] == "application")
    ref = root.find("assemblycontroller/componentinstantiationref").get("refid")
    match = [c for c in root.iter("componentinstantiation") if c.get("id") == ref]
    assert len(match) == 1 and match[0].findtext("usagename") == expected
    assert expected == "app"
    assert root.get("name") == ir["model_id"]
    for inst_el in root.iter("componentinstantiation"):
        assert inst_el.find("findcomponent/namingservice").get("name") == inst_el.findtext("usagename")


def test_sad_groups_application_instances_by_cpu_domain(ir, files):
    root = parse(files[f"{ir['model_id']}.sad.xml"])
    groups = {g.get("name"): [c.findtext("usagename") for c in g.iter("componentinstantiation")]
              for g in root.iter("hostcollocation")}
    expected: dict[str, list[str]] = {}
    for inst in ir["instances"]:
        if inst["kind"] == "application":
            expected.setdefault(f"{ir['board']['id']}_{host_domain(ir, inst)}", []).append(inst["id"])
    assert groups == expected


@pytest.mark.parametrize("dep,dcd,placed_as", [
    ("host_linux", "host_sim_apu.dcd.xml", "software"),
    ("host_split", "host_sim_apu.dcd.xml", "software"),
    ("host_full", "host_sim_rpu.dcd.xml", "fpga"),
    ("zcu102", "zcu102_rpu.dcd.xml", "fpga"),
])
def test_dcd_holds_the_device_on_its_cpu_domain(helpers, dep, dcd, placed_as):
    files = helpers.plan_files(helpers.load_ir(dep))
    assert [n for n in files if n.endswith(".dcd.xml")] == [dcd]
    root = parse(files[dcd])
    assert [c.findtext("usagename") for c in root.iter("componentinstantiation")] == ["phy"]
    # the device manager and domain manager are external placeholders, clearly marked, never generated
    manager = root.find("devicemanagersoftpkg/localfile").get("name")
    assert manager.startswith("EXTERNAL_") and manager not in files
    assert root.find("domainmanager/namingservice").get("name").startswith("EXTERNAL_")
    assert ("represented here by its CPU-side proxy" in files[dcd]) == (placed_as == "fpga")
    assert "Looked up by application connections under the name RefWaveform/phy" in files[dcd]


# ------------------------------------------------------------------ shapes beyond the reference model
def _mutated_ir(helpers) -> dict:
    """host_split with: mac turned into a service, a device-to-service link, awkward text and
    one property of every remaining scalar type."""
    ir = helpers.load_ir("host_split")
    for coll in (ir["components"], ir["instances"]):
        for item in coll:
            if item.get("component", item["id"]) == "MacScheduler":
                item["kind"] = "service"
    ir["start_order"] = ["phy", "mac", "app"]
    comp = next(c for c in ir["components"] if c["id"] == "PhyLoopback")
    comp["description"] = 'Loop <back> & "quote" -- double dash \x01 control'
    extra = [("p_i8", "i8", -5), ("p_bool", "bool", True), ("p_f32", "f32", 1.5), ("p_u64", "u64", 2**40),
             ("p_i64", "i64", -(2**40)), ("p_u8", "u8", 7), ("p_i16", "i16", -3), ("p_i32", "i32", -70000),
             ("p_f64", "f64", 2)]
    for n, (pid, ptype, default) in enumerate(extra):
        comp["properties"].append({"id": pid, "type": ptype, "default": default, "access": "readwrite",
                                   "index": 2 + n})
    inst = next(i for i in ir["instances"] if i["id"] == "phy")
    for n, (pid, ptype, default) in enumerate(extra):
        value = False if ptype == "bool" else default
        inst["properties"].append({"id": pid, "index": 2 + n, "type": ptype, "c_type": "x", "access": "readwrite",
                                   "value": value, "description": ""})
    next(c for c in ir["components"] if c["id"] == "AppSource")["properties"] = []
    next(i for i in ir["instances"] if i["id"] == "app")["properties"] = []
    return ir


def test_platform_to_platform_connections_and_other_shapes(helpers):
    ir = _mutated_ir(helpers)
    files = helpers.plan_files(ir)
    docs = xml_files(files)
    assert "AppSource.prf.xml" not in files, "a component without properties has no PRF"
    assert parse(files["AppSource.spd.xml"]).find("propertyfile") is None
    assert parse(files["MacScheduler.scd.xml"]).findtext("componenttype") == "service"

    # mac (service, rpu) and phy (device, apu) are platform components in two DCDs
    placed = placements(files)
    assert placed["app"][0] == "RefWaveform.sad.xml"
    assert placed["mac"][0] == "host_sim_rpu.dcd.xml"
    assert placed["phy"][0] == "host_sim_apu.dcd.xml"

    where = {}
    for name, root in docs.items():
        for ci in root.iter("connectinterface"):
            assert ci.get("id") not in where
            where[ci.get("id")] = name
    # each connection once; those with an application end in the SAD, the others in the DCD of the uses side
    assert where == {"c_app_mac": "RefWaveform.sad.xml", "c_mac_app": "RefWaveform.sad.xml",
                     "c_mac_phy": "host_sim_rpu.dcd.xml", "c_phy_mac": "host_sim_apu.dcd.xml"}
    rpu = docs["host_sim_rpu.dcd.xml"]
    ci = next(c for c in rpu.iter("connectinterface") if c.get("id") == "c_mac_phy")
    assert ci.find("usesport/componentinstantiationref") is not None
    assert ci.find("providesport/findby/namingservice").get("name") == "RefWaveform/phy"
    # the assembly controller is still the only application
    sad = docs["RefWaveform.sad.xml"]
    ref = sad.find("assemblycontroller/componentinstantiationref").get("refid")
    assert next(c for c in sad.iter("componentinstantiation") if c.get("id") == ref).findtext("usagename") == "app"

    # every scalar type, escaped text, values and overrides
    prf = parse(files["PhyLoopback.prf.xml"])
    by_id = {s.get("id"): s for s in prf.findall("simple")}
    assert {k: v.get("type") for k, v in by_id.items() if k.startswith("p_")} == {
        "p_i8": "short", "p_bool": "boolean", "p_f32": "float", "p_u64": "ulonglong", "p_i64": "longlong",
        "p_u8": "octet", "p_i16": "short", "p_i32": "long", "p_f64": "double"}
    assert by_id["p_i8"].find("range").get("min") == "-128" and by_id["p_i8"].find("range").get("max") == "127"
    assert by_id["p_i8"].findtext("value") == "-5"
    assert by_id["p_bool"].findtext("value") == "true"
    assert by_id["p_f32"].findtext("value") == "1.5"
    assert by_id["p_f64"].findtext("value") == "2.0"
    assert by_id["p_u64"].findtext("value") == str(2**40)
    overrides = {r.get("refid"): r.get("value") for r in placed["phy"][1].iter("simpleref")}
    assert overrides == {"p_bool": "false"}
    description = parse(files["PhyLoopback.spd.xml"]).findtext("description")
    assert description.startswith('Loop <back> & "quote" -- double dash  control.')
    _validate_all_against(files, FIXTURES / "unofficial_structure_dtd")


def test_no_sad_without_an_application_instance(helpers):
    ir = helpers.load_ir("host_linux")
    for coll in (ir["components"], ir["instances"]):
        for item in coll:
            item["kind"] = "device"
    files = helpers.plan_files(ir)
    assert not [n for n in files if n.endswith(".sad.xml")]
    assert [n for n in files if n.endswith(".dcd.xml")] == ["host_sim_apu.dcd.xml"]
    root = parse(files["host_sim_apu.dcd.xml"])
    assert len(list(root.iter("connectinterface"))) == len(ir["connections"])
    assert sorted(placements(files)) == ["app", "mac", "phy"]
    assert "no SAD is written" in files["sca_mapping.md"]
    _validate_all_against(files, FIXTURES / "unofficial_structure_dtd")


# ------------------------------------------------------------------ DTD checks
def _find_dtd(directory: Path, root_tag: str) -> Path | None:
    matches = sorted(p for p in directory.rglob("*.dtd") if root_tag in p.stem.lower().replace("_", ""))
    return matches[0] if matches else None


def _validate_all_against(files: dict[str, str], directory: Path) -> None:
    errors = []
    for name, root in xml_files(files).items():
        dtd_path = _find_dtd(directory, root.tag)
        assert dtd_path is not None, f"no DTD for <{root.tag}> in {directory}"
        with dtd_path.open("rb") as handle:
            dtd = etree.DTD(handle)
        if not dtd.validate(root):
            errors.append(f"{name} against {dtd_path.name}: " + "; ".join(str(e) for e in dtd.error_log))
    assert not errors, "\n".join(errors)


def test_structure_matches_the_unofficial_reconstruction(files):
    """Regression check against DTDs reconstructed from memory (tests/sca/fixtures). NOT official:
    it catches accidental changes of element order, required attributes and ID/IDREF links only."""
    _validate_all_against(files, FIXTURES / "unofficial_structure_dtd")


def test_official_dtd_validation(files):
    directory = os.environ.get("WF_SCA_DTD_DIR")
    if not directory or not Path(directory).is_dir() or not list(Path(directory).rglob("*.dtd")):
        pytest.skip("official SCA 4.1 DTDs not available")
    _validate_all_against(files, Path(directory))
