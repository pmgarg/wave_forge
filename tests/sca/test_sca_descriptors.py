"""SCA descriptors (SPD, SCD, PRF, SAD, DCD): well-formed, deterministic, complete,
cross-referenced, consistent with the connection table of the IR, and valid against a copy
of the SCA 4.1 DTDs when one is present.

The DTD check prefers the official DTD text (WF_SCA_OFFICIAL_DIR, or third_party/sca41-official/dtd
made by third_party/import_sca41_official.sh), then WF_SCA_DTD_DIR or the third-party copy in
third_party/sca41/dtd (see conftest.py); it skips when none is there. Passing it is not an
assessment: the output stays "draft, unverified against the official files".
"""
from __future__ import annotations

import copy
import uuid

import pytest

from wf.generators import sca

etree = pytest.importorskip("lxml.etree", reason="lxml is needed to parse the generated XML")

ROOT_OF_SUFFIX = {".spd.xml": "softpkg", ".scd.xml": "softwarecomponent", ".prf.xml": "properties",
                  ".sad.xml": "softwareassembly", ".dcd.xml": "deviceconfiguration"}
PUBLIC_KIND = {"softpkg": "SPD", "softwarecomponent": "SCD", "properties": "PRF", "softwareassembly": "SAD",
               "deviceconfiguration": "DCD"}
PRF_TYPES = {"u8": "octet", "u16": "ushort", "u32": "ulong", "u64": "ulong", "i8": "short", "i16": "short",
             "i32": "long", "i64": "long", "bool": "boolean", "f32": "float", "f64": "double", "string": "string"}
PRF_TYPES_OF_THE_DTD = {"boolean", "char", "double", "float", "short", "long", "objref", "octet", "string",
                        "ulong", "ushort"}
CF_BASE = ["IDL:CF/ComponentIdentifier:1.0", "IDL:CF/LifeCycle:1.0", "IDL:CF/ControllableInterface:1.0",
           "IDL:CF/PropertySet:1.0", "IDL:CF/TestableInterface:1.0", "IDL:CF/PortAccessor:1.0"]
CF_DEVICE = ["IDL:CF/DeviceAttributes:1.0", "IDL:CF/AdministratableInterface:1.0", "IDL:CF/CapacityManagement:1.0"]
MATCH_PROPERTY = "wf.instance"   # SCA-FINAL (S-06): no longer written anywhere
USERS_CAPACITY = "wf.users"       # SCA-FINAL (S-06): the runtime's built-in capacity (WF_USERS_CAPACITY_ID)
USERS_ALLOCATED = "wf.users.allocated"   # SCA-LAST: what is allocated of it, returned by query
CAPACITY_TYPES = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64")


def needs_users_capacity(comp: dict) -> bool:
    """SCA-FINAL (S-06): only a device without an integer allocation property declares wf.users."""
    return comp["kind"] == "device" and not any(
        "allocation" in (p.get("kinds") or []) and p["type"] in CAPACITY_TYPES for p in comp["properties"])
DRAFT = "draft, unverified against the official files"


def parse(text: str):
    """Parse with entity resolution, DTD loading and network access all disabled."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False,
                             huge_tree=False)
    return etree.fromstring(text.encode("utf-8"), parser)


def xml_files(files: dict[str, str]) -> dict[str, object]:
    return {name: parse(text) for name, text in files.items()
            if any(name.endswith(s) for s in ROOT_OF_SUFFIX) and "/" not in name}


def suffix_of(name: str) -> str:
    return next(s for s in ROOT_OF_SUFFIX if name.endswith(s))


def fmt(ptype: str, value) -> str:
    if ptype == "bool":
        return "true" if value else "false"
    if ptype in ("f32", "f64"):
        return repr(float(value))
    return str(value)


def kinds_of(prop: dict) -> list[str]:
    return prop.get("kinds") or (["configure", "query"] if prop["access"] == "readwrite" else ["query"])


def placements(files: dict[str, str]) -> dict[str, tuple[str, object]]:
    """instance id -> (descriptor file, componentplacement element), asserting each appears once."""
    found: dict[str, tuple[str, object]] = {}
    for name, root in xml_files(files).items():
        if not name.endswith((".sad.xml", ".dcd.xml")):
            continue
        facade = facade_placements(root)
        for placement in root.iter("componentplacement"):
            insts = placement.findall("componentinstantiation")
            assert len(insts) == 1
            ident = insts[0].get("id")
            if ident in facade:
                continue   # a static platform object of the framework facade, not a model instance
            assert ident not in found, f"instance {ident} is placed more than once"
            found[ident] = (name, placement)
    return found


def facade_placements(root) -> set[str]:
    """componentinstantiation ids whose component file is one of the framework facade's own SPDs
    (framework/*.spd.xml, e.g. the application component factory of WP-A)."""
    files = {f.get("id"): f.find("localfile").get("name") for f in root.iter("componentfile")}
    out = set()
    for placement in root.iter("componentplacement"):
        ref = placement.find("componentfileref")
        # WP-C: platform/*.spd.xml (the board-level aggregate device) is a static platform object too.
        if ref is not None and str(files.get(ref.get("refid"), "")).startswith(("framework/", "platform/")):
            out |= {ci.get("id") for ci in placement.findall("componentinstantiation")}
    return out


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


def model_ports(comp: dict) -> dict[str, tuple[str, str]]:
    """Ports as written in the model: id -> (direction, interface). Independent of the backend:
    a lowered port group is one port; the side that receives requests provides it."""
    out: dict[str, tuple[str, str]] = {}
    for port in comp["ports"]:
        low = port.get("lowered_from")
        if not low:
            out[port["id"]] = (port["direction"], port["interface"])
        elif low["port"] not in out or low["role"] == "request":
            if low["role"] == "request":
                out[low["port"]] = (port["direction"], low["interface"])
            else:
                out.setdefault(low["port"], ("uses" if port["direction"] == "provides" else "provides",
                                             low["interface"]))
    return out


def model_connections(ir: dict) -> dict[str, dict]:
    """Connections as written in the model: id -> {uses: (instance, port), provides: (...), runtime: [...]}."""
    comps = {c["id"]: c for c in ir["components"]}
    insts = {i["id"]: i for i in ir["instances"]}

    def source_port(end: dict) -> str:
        port = next(p for p in comps[insts[end["instance"]]["component"]]["ports"] if p["id"] == end["port"])
        low = port.get("lowered_from")
        return low["port"] if low else port["id"]

    out: dict[str, dict] = {}
    for conn in ir["connections"]:
        low = conn.get("lowered_from")
        key = low["connection"] if low else conn["id"]
        entry = out.setdefault(key, {"runtime": []})
        entry["runtime"].append(conn["id"])
        if not low or low["role"] == "request":
            entry["uses"] = (conn["from"]["instance"], source_port(conn["from"]))
            entry["provides"] = (conn["to"]["instance"], source_port(conn["to"]))
    return out


def validate_against_dtds(files: dict[str, str], helpers) -> int:
    directory = helpers.dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory: run third_party/fetch_sca41_reference.sh, or set WF_SCA_DTD_DIR")
    checked = 0
    for name, root in xml_files(files).items():
        dtd_file = directory / helpers.DTD_OF_ROOT[root.tag]
        if not dtd_file.is_file():
            continue
        import io
        dtd = etree.DTD(io.StringIO(helpers.dtd_text(dtd_file)))
        assert dtd.validate(root), f"{name}: {[str(e) for e in dtd.error_log][:5]}"
        checked += 1
    return checked


# ------------------------------------------------------------------ basics
def test_every_xml_file_is_well_formed_with_root_doctype_and_draft_label(any_files):
    docs = xml_files(any_files)
    assert docs
    for name, root in docs.items():
        text = any_files[name]
        assert root.tag == ROOT_OF_SUFFIX[suffix_of(name)], name
        lines = text.splitlines()
        # SCA 4.1 Appendix D-1 D-1.1 (SCA502): XML declaration, then a DOCTYPE naming the DTD file.
        assert lines[0] == '<?xml version="1.0" encoding="UTF-8" standalone="no"?>'
        assert lines[1] == f'<!DOCTYPE {root.tag} SYSTEM "{root.tag}.4.1.dtd">', name
        assert text.count("<!DOCTYPE") == 1 and "<!ENTITY" not in text and "[" not in lines[1]
        assert DRAFT in text and "SCA 4.1-aligned" in text


def test_descriptors_validate_against_the_sca_4_1_dtd_copy(any_files, helpers):
    assert validate_against_dtds(any_files, helpers) == len(xml_files(any_files))


def test_expected_descriptor_files(any_ir, any_files):
    xml = sorted(xml_files(any_files))
    expected = []
    for comp in any_ir["components"]:
        expected += [f"{comp['id']}.spd.xml", f"{comp['id']}.scd.xml"]
        if comp["properties"] or comp["kind"] in ("device", "service"):
            expected.append(f"{comp['id']}.prf.xml")
    if any(i["kind"] == "application" for i in any_ir["instances"]):
        expected.append(f"{any_ir['model_id']}.sad.xml")
    # A DCD for every CPU domain that hosts a component, also one with application components only (WP-D, row 74).
    for inst in any_ir["instances"]:
        expected.append(f"{any_ir['board']['id']}_{host_domain(any_ir, inst)}.dcd.xml")
    assert xml == sorted(set(expected))


def test_output_is_deterministic_and_sorted(any_ir, helpers):
    first = helpers.plan_all_files(copy.deepcopy(any_ir))
    second = helpers.plan_all_files(copy.deepcopy(any_ir))
    assert first == second
    paths = [a.path for a in sca.plan(copy.deepcopy(any_ir))]
    assert len(paths) == len(set(paths))


def test_package_ids_are_uuid5_of_model_elements_and_independent_of_the_deployment(helpers):
    ns = uuid.uuid5(uuid.NAMESPACE_URL, "urn:waveforge:sca:0.2")
    per_deployment = []
    for dep in helpers.DEPLOYMENTS:
        ir = helpers.load_ir(dep)
        files = helpers.plan_files(ir)
        for comp in ir["components"]:
            root = parse(files[f"{comp['id']}.spd.xml"])
            assert root.get("id") == "DCE:" + str(uuid.uuid5(ns, f"{ir['model_id']}/component/{comp['id']}"))
        per_deployment.append({n: parse(t).get("id") for n, t in files.items() if n.endswith(".spd.xml")})
    assert all(p == per_deployment[0] for p in per_deployment)


# ------------------------------------------------------------------ SPD / SCD / PRF
def test_spd_references_resolve_and_carry_the_honest_attributes(any_ir, any_files):
    devices_used = {}
    for name, entry in model_connections(any_ir).items():
        insts = {i["id"]: i for i in any_ir["instances"]}
        for mine, other in (("uses", "provides"), ("provides", "uses")):
            a, b = insts[entry[mine][0]], insts[entry[other][0]]
            if a["kind"] == "application" and b["kind"] == "device":
                devices_used.setdefault(a["component"], set()).add(b["id"])
    for comp in any_ir["components"]:
        root = parse(any_files[f"{comp['id']}.spd.xml"])
        assert root.get("name") == comp["id"]
        assert root.get("type") == "sca_non_compliant", "not assessed: the negative value is the honest one"
        assert root.findtext("title") == comp["id"]
        assert root.find("author/name") is not None and root.findtext("author/name").strip()
        assert root.find("descriptor/localfile").get("name") == f"{comp['id']}.scd.xml"
        assert f"{comp['id']}.scd.xml" in any_files
        prf = root.find("propertyfile/localfile")
        assert (prf is not None) == (f"{comp['id']}.prf.xml" in any_files)
        if prf is not None:
            assert prf.get("name") == f"{comp['id']}.prf.xml"
        impls = root.findall("implementation")
        assert impls and len({i.get("id") for i in impls}) == len(impls)
        for impl in impls:
            assert impl.get("aepcompliance") == "aep_non_compliant"
            assert impl.find("code").get("type") == "Executable"
            assert impl.find("code/localfile").get("name").startswith(("wf_", "UNRESOLVED_"))
            assert impl.findtext("code/entrypoint") == "wf_main"
            assert impl.find("os") is not None or impl.find("processor") is not None
        used = {u.get("id"): u for u in root.findall("usesdevice")}
        assert set(used) == {f"uses.{d}" for d in devices_used.get(comp["id"], set())}
        for dev_id, node in used.items():
            dev_comp = next(i["component"] for i in any_ir["instances"] if f"uses.{i['id']}" == dev_id)
            assert node.get("type") == dev_comp
            prf_root = parse(any_files[f"{dev_comp}.prf.xml"])
            prf_ids = {s.get("id"): s for s in prf_root.findall("simple")}
            # WP-D (S-06): a real allocation property of the device where it has one, else (SCA-FINAL) the
            # runtime's built-in users capacity, one unit per instance.
            capacity = [p["id"] for p in next(c for c in any_ir["components"] if c["id"] == dev_comp)["properties"]
                        if "allocation" in (p.get("kinds") or []) and p["type"] in ("u8", "u16", "u32", "u64",
                                                                                   "i8", "i16", "i32", "i64")]
            refs = node.findall("propertyref")
            if capacity:
                assert [r.get("refid") for r in refs] == capacity
                assert all(int(r.get("value")) >= 1 for r in refs)
                assert MATCH_PROPERTY not in prf_ids and USERS_CAPACITY not in prf_ids
            else:
                (ref,) = refs
                assert ref.get("refid") == USERS_CAPACITY and ref.get("value") == "1"
            for r in refs:
                assert prf_ids[r.get("refid")].find("kind").get("kindtype") == "allocation"
                assert prf_ids[r.get("refid")].find("action").get("type") == "external"


def test_spd_takes_optional_version_and_author_from_the_model(helpers):
    ir = helpers.load_ir("host_linux")
    plain = parse(helpers.plan_files(copy.deepcopy(ir))["AppSource.spd.xml"])
    assert "does not record an author" in plain.findtext("author/name")
    ir["model_author"] = "Radio Team"
    next(c for c in ir["components"] if c["id"] == "AppSource").update(version="2.3.1", author="A. Writer")
    files = helpers.plan_files(ir)
    app, mac = parse(files["AppSource.spd.xml"]), parse(files["MacScheduler.spd.xml"])
    assert app.get("version") == "2.3.1" and app.findtext("author/name") == "A. Writer"
    assert mac.findtext("author/name") == "Radio Team"
    validate_against_dtds(files, helpers)


def test_scd_lists_type_every_supported_interface_and_every_port_once(any_ir, any_files):
    insts = any_ir["instances"]
    for comp in any_ir["components"]:
        root = parse(any_files[f"{comp['id']}.scd.xml"])
        assert root.find("corbaversion") is None
        # CF::ComponentEnumType names, SCA 4.1 Appendix D-1 D-1.9.1.2.
        assert root.findtext("componenttype") == {"application": "MANAGEABLE_APPLICATION_COMPONENT",
                                                  "device": "DEVICE_COMPONENT",
                                                  "service": "MANAGEABLE_SERVICE_COMPONENT"}[comp["kind"]]
        sub = "Devices" if comp["kind"] == "device" else "Components"
        assert root.find("componentrepid").get("repid") == f"IDL:{any_ir['model_id']}/{sub}/{comp['id']}:1.0"
        supported = [s.get("repid") for s in root.findall("componentfeatures/supportsinterface")]
        assert supported == CF_BASE + (CF_DEVICE if comp["kind"] == "device" else [])
        assert "IDL:CF/LoadableInterface:1.0" not in supported and "IDL:CF/ExecutableInterface:1.0" not in supported
        declared = {i.get("repid") for i in root.findall("interfaces/interface")}
        assert set(supported) <= declared and root.find("componentrepid").get("repid") in declared

        ports = root.find("componentfeatures/ports")
        seen = {}
        for node in ports:
            if not isinstance(node.tag, str):
                continue
            name = node.get("providesname") if node.tag == "provides" else node.get("usesname")
            assert name not in seen
            seen[name] = (node.tag, node.get("repid"))
            assert int(node.get("maxconnections")) >= 1
            assert node.get("repid") in declared
            for ptype in node.findall("porttype"):
                assert ptype.get("type") in ("data", "control", "responses", "test")
        expected = model_ports(comp)
        assert set(seen) == set(expected)
        for name, (direction, interface) in expected.items():
            assert seen[name][0] == direction
            assert seen[name][1].startswith(f"IDL:{any_ir['model_id']}/") and f"/{interface}" in seen[name][1]
        # maxconnections is the largest number of model connections on that port of one instance
        conns = model_connections(any_ir)
        for node in ports:
            if not isinstance(node.tag, str):
                continue
            name = node.get("providesname") if node.tag == "provides" else node.get("usesname")
            counts = [sum(1 for c in conns.values() for end in (c["uses"], c["provides"])
                          if end == (i["id"], name)) for i in insts if i["component"] == comp["id"]]
            assert int(node.get("maxconnections")) == max([1] + counts)


def check_simple(node, ptype: str, mode: str, value) -> None:
    assert node.get("type") == PRF_TYPES[ptype] and node.get("type") in PRF_TYPES_OF_THE_DTD
    assert node.get("mode") == mode
    if value is not None:
        assert node.findtext("value") == fmt(ptype, value)


def test_prf_has_each_property_once_with_type_mode_kinds_and_default(any_ir, any_files):
    for comp in any_ir["components"]:
        name = f"{comp['id']}.prf.xml"
        if name not in any_files:
            assert not comp["properties"]
            continue
        root = parse(any_files[name])
        top = [n for n in root if isinstance(n.tag, str) and n.tag not in ("description", "test")]
        ids = [n.get("id") for n in top]
        # WP-B (SCA420): every component that runs as software (the ones with built-in tests) has
        # PRODUCER_LOG_LEVEL, a ushort sequence of kind configure with the default levels 1..9.
        log_level = [n for n in top if n.get("id") == "PRODUCER_LOG_LEVEL"]
        assert len(log_level) == (1 if root.find("test") is not None else 0)
        for node in log_level:
            assert node.tag == "simplesequence" and node.get("type") == "ushort" and node.get("mode") == "readwrite"
            assert [v.text for v in node.findall("values/value")] == [str(n) for n in range(1, 10)]
            assert [k.get("kindtype") for k in node.findall("kind")] == ["configure"]
        top = [n for n in top if n.get("id") != "PRODUCER_LOG_LEVEL"]
        ids = [n.get("id") for n in top]
        expected = [p["id"] for p in comp["properties"]]
        if needs_users_capacity(comp):
            expected += [USERS_CAPACITY, USERS_ALLOCATED]   # SCA-LAST: and what is allocated of it
        assert MATCH_PROPERTY not in ids
        assert ids == expected
        for prop, node in zip(comp["properties"], top):
            kinds = kinds_of(prop)
            if prop["type"] == "struct":
                assert node.tag == "struct" and node.get("mode") == prop["access"]
                members = node.findall("simple")
                assert [m.get("id") for m in members] == [f"{prop['id']}.{f['id']}" for f in prop["fields"]]
                for field, member in zip(prop["fields"], members):
                    check_simple(member, field["type"], prop["access"], (prop.get("default") or {}).get(field["id"]))
                assert node.find("configurationkind").get("kindtype") in ("configure", "factoryparam")
                continue
            if prop["type"] == "sequence":
                assert node.tag == "simplesequence" and node.get("type") == PRF_TYPES[prop["elem"]]
                assert node.get("mode") == prop["access"]
                values = [v.text for v in node.findall("values/value")]
                assert values == [fmt(prop["elem"], v) for v in (prop.get("default") or [])]
                assert f"at most {prop['max_count']} elements" in node.findtext("description")
            else:
                assert node.tag == "simple"
                check_simple(node, prop["type"], prop["access"], prop.get("default"))
            written = [k.get("kindtype") for k in node.findall("kind")]
            wanted = [k for k in ("allocation", "configure", "test", "execparam", "factoryparam") if k in kinds]
            assert written == (wanted or ["configure"])
            if not wanted:
                assert node.get("mode") == "readonly", "query only is written as a read-only configure property"
            action = node.find("action")
            assert (action is not None) == ("allocation" in kinds)
            if action is not None:
                assert action.get("type") == "external"
            assert node.findtext("units") == prop.get("units")
            rng = node.find("range")
            if prop.get("range"):
                for bound in ("min", "max"):
                    if bound in prop["range"]:
                        ptype = prop["elem"] if prop["type"] == "sequence" else prop["type"]
                        assert rng.get(bound) == fmt(ptype, prop["range"][bound])
                assert rng.get("min") is not None and rng.get("max") is not None
            if prop["type"] == "i8":
                assert rng is not None and int(rng.get("min")) >= -128 and int(rng.get("max")) <= 127


def test_showcase_prf_has_the_new_property_kinds(showcase_files):
    radio = parse(showcase_files["RadioDevice.prf.xml"])
    modem = parse(showcase_files["Modem.prf.xml"])
    tx = next(s for s in radio.findall("simple") if s.get("id") == "tx_channels")
    assert [k.get("kindtype") for k in tx.findall("kind")] == ["allocation"]
    assert tx.find("action").get("type") == "external" and tx.get("mode") == "readonly"
    channel = next(s for s in radio.findall("struct") if s.get("id") == "channel")
    assert {m.get("id"): m.get("type") for m in channel.findall("simple")} == {
        "channel.center_khz": "ulong", "channel.bandwidth_khz": "ulong", "channel.gain_db": "float",
        "channel.label": "string"}
    power = next(s for s in radio.findall("simple") if s.get("id") == "tx_power_dbm")
    assert power.findtext("units") == "dBm" and power.get("type") == "short"
    assert (power.find("range").get("min"), power.find("range").get("max")) == ("-20", "30")
    # WP-D (S-06): the radio has a real allocation property (tx_channels), so no wf.instance.
    assert not [s for s in radio.findall("simple") if s.get("id") == MATCH_PROPERTY]
    name = next(s for s in modem.findall("simple") if s.get("id") == "waveform_name")
    assert name.get("type") == "string" and "At most 31 characters" in name.findtext("description")
    hops = next(s for s in modem.findall("simplesequence") if s.get("id") == "hop_set")
    assert hops.get("type") == "ulong" and hops.findtext("units") == "kHz"
    assert (hops.find("range").get("min"), hops.find("range").get("max")) == ("400000", "470000")
    assert len(hops.findall("values/value")) >= 1
    assert not list(modem.iter("structsequence"))


# ------------------------------------------------------------------ SAD / DCD
def test_every_instance_is_placed_exactly_once_in_the_right_descriptor(any_ir, any_files):
    placed = placements(any_files)
    assert sorted(placed) == sorted(i["id"] for i in any_ir["instances"])
    for inst in any_ir["instances"]:
        name, placement = placed[inst["id"]]
        if inst["kind"] == "application":
            assert name == f"{any_ir['model_id']}.sad.xml"
        else:
            assert name == f"{any_ir['board']['id']}_{host_domain(any_ir, inst)}.dcd.xml"
        root = xml_files(any_files)[name]
        ref = placement.find("componentfileref").get("refid")
        files = {f.get("id"): f.find("localfile").get("name") for f in root.iter("componentfile")}
        assert files[ref] == f"{inst['component']}.spd.xml" and files[ref] in any_files
        ci = placement.find("componentinstantiation")
        assert ci.get("id") == inst["id"], "the instantiation id is the identifier the runtime reports"
        if inst["target_kind"] != "fpga":
            assert ci.get("processcollocation") == inst["process"]
        if name.endswith(".dcd.xml"):
            assert ci.findtext("usagename") == inst["id"]
            # SCA-FINAL (S-06): no per-instance matching property; the users capacity has no DCD value
            assert not [r for r in ci.iter("simpleref") if r.get("refid") in (MATCH_PROPERTY, USERS_CAPACITY)]
        else:
            assert ci.find("usagename") is None


def test_instance_property_overrides_match_the_ir(any_ir, any_files):
    placed = placements(any_files)
    comps = {c["id"]: c for c in any_ir["components"]}
    for inst in any_ir["instances"]:
        defaults = {p["id"]: p.get("default") for p in comps[inst["component"]]["properties"]}
        props = placed[inst["id"]][1].find("componentinstantiation/componentproperties")
        written: dict[str, object] = {}
        if props is not None:
            for node in props:
                if not isinstance(node.tag, str) or node.get("refid") == MATCH_PROPERTY:
                    continue
                if node.tag == "simpleref":
                    written[node.get("refid")] = node.get("value")
                elif node.tag == "simplesequenceref":
                    written[node.get("refid")] = [v.text for v in node.findall("values/value")]
                elif node.tag == "structref":
                    written[node.get("refid")] = {r.get("refid"): r.get("value") for r in node.findall("simpleref")}
        expected: dict[str, object] = {}
        for prop in inst["properties"]:
            if prop["access"] != "readwrite" or prop["value"] == defaults.get(prop["id"]):
                continue
            if prop["type"] == "struct":
                expected[prop["id"]] = {f"{prop['id']}.{f['id']}": fmt(f["type"], prop["value"][f["id"]])
                                        for f in prop["fields"]}
            elif prop["type"] == "sequence":
                if prop["value"]:
                    expected[prop["id"]] = [fmt(prop["elem"], v) for v in prop["value"]]
            else:
                expected[prop["id"]] = fmt(prop["type"], prop["value"])
        assert written == expected, inst["id"]


def test_connections_are_consistent_with_the_connection_table(any_ir, any_files):
    """Every connection of the model appears once, under its model id, with the ends of the IR;
    a lowered request/reply connection is one connectinterface, not one per runtime connection."""
    docs = xml_files(any_files)
    placed = placements(any_files)
    insts = {i["id"]: i for i in any_ir["instances"]}
    expected = model_connections(any_ir)
    runtime_ids = {c["id"] for c in any_ir["connections"]}
    assert sorted(r for e in expected.values() for r in e["runtime"]) == sorted(runtime_ids)
    seen = {}
    for name, root in docs.items():
        for ci in root.iter("connectinterface"):
            assert ci.get("id") not in seen, ci.get("id")
            seen[ci.get("id")] = (name, ci)
    assert set(seen) == set(expected)
    for conn_id, entry in expected.items():
        name, ci = seen[conn_id]
        (uses_inst, uses_port), (prov_inst, prov_port) = entry["uses"], entry["provides"]
        kinds = (insts[uses_inst]["kind"], insts[prov_inst]["kind"])
        if "application" in kinds:
            assert name.endswith(".sad.xml")
        else:
            assert name == placed[uses_inst][0], "platform-to-platform: in the DCD of the uses side"
        assert ci.findtext("usesport/identifier") == uses_port
        assert ci.findtext("providesport/identifier") == prov_port
        for tag, inst_id, other in (("usesport", uses_inst, prov_inst), ("providesport", prov_inst, uses_inst)):
            end = ci.find(tag)
            if placed[inst_id][0] == name:
                assert end.find("componentinstantiationref").get("refid") == inst_id
            elif insts[inst_id]["kind"] == "device" and name.endswith(".sad.xml"):
                ref = end.find("deviceusedbythiscomponentref")
                assert ref.get("refid") == other and ref.get("usesrefid") == f"uses.{inst_id}"
                spd = parse(any_files[f"{insts[other]['component']}.spd.xml"])
                assert any(u.get("id") == ref.get("usesrefid") for u in spd.findall("usesdevice"))
            else:
                finder = end.find("domainfinder")
                assert finder.get("type") == "servicename" and finder.get("name") == inst_id
        if len(entry["runtime"]) > 1 or entry["runtime"] != [conn_id]:
            comment = ci.getprevious()
            assert all(r in comment.text for r in entry["runtime"]), "the runtime connections are named"
    # the port named at each end exists in the SCD of that component, with the right direction
    for conn_id, entry in expected.items():
        for role, tag in (("uses", "uses"), ("provides", "provides")):
            inst_id, port = entry[role]
            scd = parse(any_files[f"{insts[inst_id]['component']}.scd.xml"])
            names = [n.get(f"{tag}name") for n in scd.iter(tag)]
            assert port in names, f"{conn_id}: {inst_id}.{port} is not a {tag} port in the SCD"


def test_assembly_controller_and_collocation(any_ir, any_files):
    sad_name = f"{any_ir['model_id']}.sad.xml"
    if sad_name not in any_files:
        pytest.skip("no application instance")
    sad = parse(any_files[sad_name])
    assert sad.get("name") and sad.get("sca_version") == "V4.1" and sad.get("id") is None
    apps = [i for i in any_ir["instances"] if i["kind"] == "application"]
    first = next(i for i in any_ir["start_order"] if i in {a["id"] for a in apps})
    assert sad.find("assemblycontroller/componentinstantiationref").get("refid") == first
    groups = {}
    facade = facade_placements(sad)
    for group in sad.iter("hostcollocation"):
        members = [ci.get("id") for ci in group.iter("componentinstantiation") if ci.get("id") not in facade]
        groups[group.get("name")] = members
        assert group.get("id").startswith("DCE:")
    expected = {}
    for inst in apps:
        expected.setdefault(f"{any_ir['board']['id']}_{host_domain(any_ir, inst)}", []).append(inst["id"])
    assert {k: sorted(v) for k, v in groups.items()} == {k: sorted(v) for k, v in expected.items()}


def test_dcd_and_sad_name_the_files_of_the_framework_facade(any_ir, helpers):
    """The device manager package, the device package and the deployment preferences that the
    descriptors name are files of the same output (they come from the framework generator)."""
    everything = helpers.plan_all_files(copy.deepcopy(any_ir))
    docs = xml_files(helpers.plan_files(copy.deepcopy(any_ir)))
    dcds = [root for name, root in docs.items() if name.endswith(".dcd.xml")]
    for root in dcds:
        manager = root.find("devicemanagersoftpkg/localfile").get("name")
        assert manager == "framework/DeviceManager.spd.xml" and manager in everything
        assert "EXTERNAL" not in manager
        # SCA-REST: "true" exactly when the DCD places the facade's platform component factory
        factory = any(f.find("localfile") is not None and f.find("localfile").get("name")
                      == "framework/PlatformComponentFactory.spd.xml" for f in root.iter("componentfile"))
        assert root.get("corba_provider") == "false"
        assert root.get("platformcomponentfactorydeployment") == ("true" if factory else "false")
        for pkg in root.iter("devicepkgfile"):
            assert pkg.get("type") == "DPD" and pkg.find("localfile").get("name") in everything
        domain = root.find("domainmanager")
        assert domain.get("name") == f"{any_ir['model_id']}_{any_ir['deployment']}"
        dmd = everything.get(f"{any_ir['model_id']}.dmd.xml")
        assert dmd is not None and domain.get("name") in dmd, "the DMD names the same domain"
    for name, root in docs.items():
        if name.endswith(".sad.xml"):
            prefs = root.find("deploymentprefs/localfile")
            assert prefs is not None and prefs.get("name") in everything


# ------------------------------------------------------------------ other shapes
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
    base = len(comp["properties"])
    for n, (pid, ptype, default) in enumerate(extra):
        comp["properties"].append({"id": pid, "type": ptype, "default": default, "access": "readwrite",
                                   "index": base + n, "kinds": ["configure", "query"], "storage_bytes": 8})
    inst = next(i for i in ir["instances"] if i["id"] == "phy")
    for n, (pid, ptype, default) in enumerate(extra):
        value = False if ptype == "bool" else default
        inst["properties"].append({"id": pid, "index": base + n, "type": ptype, "c_type": "x", "access": "readwrite",
                                   "value": value, "description": "", "kinds": ["configure", "query"],
                                   "storage_bytes": 8})
    next(c for c in ir["components"] if c["id"] == "AppSource")["properties"] = []
    next(i for i in ir["instances"] if i["id"] == "app")["properties"] = []
    return ir


def test_platform_to_platform_connections_and_other_shapes(helpers):
    ir = _mutated_ir(helpers)
    files = helpers.plan_files(ir)
    docs = xml_files(files)
    # An application component without properties still has a PRF: it declares the built-in tests (S-09).
    app_prf = parse(files["AppSource.prf.xml"])
    assert [t.get("id") for t in app_prf.findall("test")] == ["0", "1"] and app_prf.find("simple") is None
    assert parse(files["AppSource.spd.xml"]).find("propertyfile/localfile").get("name") == "AppSource.prf.xml"
    assert parse(files["MacScheduler.scd.xml"]).findtext("componenttype") == "MANAGEABLE_SERVICE_COMPONENT"
    assert "MacScheduler.prf.xml" in files

    placed = placements(files)
    assert placed["app"][0] == "RefWaveform.sad.xml"
    assert placed["mac"][0] == "host_sim_rpu.dcd.xml"
    assert placed["phy"][0] == "host_sim_apu.dcd.xml"
    where = {ci.get("id"): name for name, root in docs.items() for ci in root.iter("connectinterface")}
    assert where == {"c_app_mac": "RefWaveform.sad.xml", "c_mac_app": "RefWaveform.sad.xml",
                     "c_mac_phy": "host_sim_rpu.dcd.xml", "c_phy_mac": "host_sim_apu.dcd.xml"}
    rpu = docs["host_sim_rpu.dcd.xml"]
    ci = next(c for c in rpu.iter("connectinterface") if c.get("id") == "c_mac_phy")
    assert ci.find("usesport/componentinstantiationref").get("refid") == "mac"
    finder = ci.find("providesport/domainfinder")
    assert finder.get("type") == "servicename" and finder.get("name") == "phy"
    sad = docs["RefWaveform.sad.xml"]
    assert sad.find("assemblycontroller/componentinstantiationref").get("refid") == "app"
    # app (application) talks to mac (a service): found by name, not through a usesdevice
    ci = next(c for c in sad.iter("connectinterface") if c.get("id") == "c_app_mac")
    assert ci.find("providesport/domainfinder").get("name") == "mac"
    assert parse(files["AppSource.spd.xml"]).find("usesdevice") is None

    prf = parse(files["PhyLoopback.prf.xml"])
    by_id = {s.get("id"): s for s in prf.findall("simple")}
    assert {k: v.get("type") for k, v in by_id.items() if k.startswith("p_")} == {
        "p_i8": "short", "p_bool": "boolean", "p_f32": "float", "p_u64": "ulong", "p_i64": "long",
        "p_u8": "octet", "p_i16": "short", "p_i32": "long", "p_f64": "double"}
    assert "64-bit in the model" in by_id["p_u64"].findtext("description")
    assert by_id["p_i8"].find("range").get("min") == "-128" and by_id["p_i8"].find("range").get("max") == "127"
    assert by_id["p_i8"].findtext("value") == "-5"
    assert by_id["p_bool"].findtext("value") == "true"
    assert by_id["p_f32"].findtext("value") == "1.5"
    assert by_id["p_f64"].findtext("value") == "2.0"
    # S-02: 2**40 does not fit ulong, the type a u64 is declared with: it is not written as a value.
    assert by_id["p_u64"].find("value") is None and by_id["p_i64"].find("value") is None
    assert "does not fit ulong" in by_id["p_u64"].findtext("description")
    overrides = {r.get("refid"): r.get("value") for r in placed["phy"][1].iter("simpleref")}
    assert overrides == {"p_bool": "false"}   # SCA-FINAL (S-06): no wf.instance
    assert by_id["wf.users"].get("type") == "ulong" and by_id["wf.users"].find("value") is None
    description = parse(files["PhyLoopback.spd.xml"]).findtext("description")
    assert description.startswith('Loop <back> & "quote" -- double dash  control.')
    validate_against_dtds(files, helpers)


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
    validate_against_dtds(files, helpers)


# --------------------------------------------------------------------------- S-02: 64-bit properties

def _u64_ir(helpers, default_u64, default_i64, override_u64, rng=None):
    ir = helpers.load_ir("host_split")
    comp = next(c for c in ir["components"] if c["id"] == "PhyLoopback")
    inst = next(i for i in ir["instances"] if i["id"] == "phy")
    base = len(comp["properties"])
    for n, (pid, ptype, default) in enumerate((("w_u64", "u64", default_u64), ("w_i64", "i64", default_i64))):
        prop = {"id": pid, "type": ptype, "default": default, "access": "readwrite", "index": base + n,
                "kinds": ["configure", "query"], "storage_bytes": 8}
        if rng and ptype == "u64":
            prop["range"] = rng
        comp["properties"].append(prop)
        value = override_u64 if ptype == "u64" else default
        inst["properties"].append({"id": pid, "index": base + n, "type": ptype, "c_type": "x", "access": "readwrite",
                                   "value": value, "description": "", "kinds": ["configure", "query"],
                                   "storage_bytes": 8})
    return ir


def _phy_override(files, prop_id):
    _, inst = placements(files)["phy"]
    return {r.get("refid"): r.get("value") for r in inst.iter("simpleref")}.get(prop_id)


def test_u64_and_i64_values_outside_32_bits_are_never_written_into_a_descriptor(helpers):
    """Review 05 S-02: the reviewer's all-types model wrote <simple type="ulong"><value>81985529216486895</value>.
    SCA 4.1 has no 64-bit simple type (properties.4.1.dtd), so u64 / i64 stay ulong / long, and a value that does
    not fit is left out of the PRF, the range and the SAD / DCD override, with the reason in the descriptor."""
    ir = _u64_ir(helpers, 81985529216486895, -1234567890123456789, 2**33, rng={"min": 0, "max": 2**40})
    files = helpers.plan_files(ir)
    prf = parse(files["PhyLoopback.prf.xml"])
    by_id = {s.get("id"): s for s in prf.findall("simple")}
    assert by_id["w_u64"].get("type") == "ulong" and by_id["w_i64"].get("type") == "long"
    for pid in ("w_u64", "w_i64"):
        assert by_id[pid].find("value") is None, pid
        assert "does not fit" in by_id[pid].findtext("description")
    rng = by_id["w_u64"].find("range")
    assert (rng.get("min"), rng.get("max")) == ("0", "4294967295"), "a bound outside ulong is the type's own"
    text = files["PhyLoopback.prf.xml"]
    assert "81985529216486895" in text and "<value>81985529216486895</value>" not in text
    assert _phy_override(files, "w_u64") is None, "an override outside 32 bits is not written"
    assert any("w_u64 = 8589934592 does not fit" in name for name in [files[f] for f in files if f.endswith(".xml")])
    for name, body in files.items():
        if name.endswith(".xml"):
            for root in [parse(body)]:
                for node in root.iter():
                    if node.tag in ("simple", "simplesequence") and node.get("type") in ("ulong", "long"):
                        for v in [node.findtext("value")] + [x.text for x in node.iter("value")]:
                            if v is not None:
                                assert -(2**31) <= int(v) < 2**32, (name, node.get("id"), v)
    validate_against_dtds(files, helpers)


def test_u64_and_i64_values_inside_32_bits_are_still_written(helpers):
    ir = _u64_ir(helpers, 4000000000, -2000000000, 7)
    files = helpers.plan_files(ir)
    by_id = {s.get("id"): s for s in parse(files["PhyLoopback.prf.xml"]).findall("simple")}
    assert by_id["w_u64"].findtext("value") == "4000000000"
    assert by_id["w_i64"].findtext("value") == "-2000000000"
    assert "64-bit in the model (u64)" in by_id["w_u64"].findtext("description")
    assert _phy_override(files, "w_u64") == "7"
    validate_against_dtds(files, helpers)


def test_u64_cpp_adapters_accept_the_32_bit_prf_type_on_configure(helpers):
    """The PRF says ulong / long, the C++ adapters carry 64 bits: both adapters accept the declared type."""
    from wf.generators.sca import cpp_runtime_text
    from wf.paths import repo_root
    assert "desc->type == WF_T_U64 && entry.type == CF::PropertyType::ULONG" in cpp_runtime_text.RESOURCE_CPP
    assert "desc->type == WF_T_I64 && entry.type == CF::PropertyType::LONG" in cpp_runtime_text.RESOURCE_CPP
    servant = (repo_root() / "host" / "wf" / "generators" / "sca_corba" / "templates" / "servants.cpp.tmpl").read_text()
    u64 = servant[servant.index("case WF_T_U64: {"):servant.index("case WF_T_I8: {")]
    assert "CORBA::ULong narrow" in u64 and "any >>= narrow" in u64
    i64 = servant[servant.index("case WF_T_I64: {"):servant.index("case WF_T_BOOL: {")]
    assert "CORBA::Long narrow" in i64 and "any >>= narrow" in i64


# ------------------------------------------------------------------ unit of functionality (review 05 S-05)
def test_corba_provider_follows_the_backends_of_the_generate_run(any_ir, helpers):
    """corba_provider is derived from what this generate run produces: true in the DMD, and in
    the DCD of each CPU domain that gen/sca_corba serves, only when the sca_corba backend runs."""
    import io

    from wf.generators import sca_corba

    served = set(sca_corba.served_domains(copy.deepcopy(any_ir)))
    corba_plan = sca_corba.Plan(copy.deepcopy(any_ir))
    assert bool(served) == bool(corba_plan.servers), "served_domains repeats the server conditions of sca_corba"
    with_corba = {a.path[len("gen/sca/"):]: a.content
                  for a in sca.plan(copy.deepcopy(any_ir), backends=("native", "sca", "sca_corba"))}
    without = {a.path[len("gen/sca/"):]: a.content for a in sca.plan(copy.deepcopy(any_ir), backends=("native", "sca"))}
    assert without == {a.path[len("gen/sca/"):]: a.content for a in sca.plan(copy.deepcopy(any_ir))}
    dcds = 0
    for files, corba in ((with_corba, True), (without, False)):
        for name, text in files.items():
            if name.endswith(".dcd.xml") and "/" not in name:
                root = parse(text)
                domain = root.get("name")[len(any_ir["board"]["id"]) + 1:]
                assert root.get("corba_provider") == ("true" if corba and domain in served else "false"), name
                dcds += 1
            elif name.endswith(".dmd.xml"):
                root = parse(text)
                assert root.get("corba_provider") == ("true" if corba and served else "false"), name
                directory = helpers.dtd_dir()
                if directory is not None:
                    dtd = etree.DTD(io.StringIO(helpers.dtd_text(directory / "domainmanagerconfiguration.4.1.dtd")))
                    assert dtd.validate(root), f"{name}: {[str(e) for e in dtd.error_log][:5]}"
        validate_against_dtds({n: t for n, t in files.items() if n in helpers.plan_files(copy.deepcopy(any_ir))}, helpers)
    if served:
        assert '<domainmanagerconfiguration' not in "".join(with_corba.values()) or \
            'corba_provider="true"' in "".join(with_corba.values()), "a served domain is visible in the descriptors"


# ------------------------------------------------------------------ built-in tests (review 05 S-09)
def test_prf_declares_the_built_in_tests_of_each_software_component(any_ir, any_files, helpers):
    """Every component with a software instance declares the tests op_run_test implements (0 presence,
    1 self check) as PRF `test` elements; FPGA-only components declare none. DTD-valid."""
    for comp in any_ir["components"]:
        software = any(i["target_kind"] != "fpga" for i in any_ir["instances"] if i["component"] == comp["id"])
        name = f"{comp['id']}.prf.xml"
        tests = parse(any_files[name]).findall("test") if name in any_files else []
        if not software:
            assert tests == [], name
            continue
        # FIX-SCA S-09: then the tests the model declares (component `tests`), in model order
        declared = [(str(t["id"]), t["label"]) for t in comp.get("tests") or []]
        assert [(t.get("id"), t.get("label")) for t in tests] == [("0", "presence"), ("1", "self_check")] + declared, name
        for t in tests[:2]:
            assert t.findtext("description")
            assert [s.get("id") for s in t.findall("resultvalue/simple")] == [f"wf.test{t.get('id')}.status"]
    validate_against_dtds(any_files, helpers)
