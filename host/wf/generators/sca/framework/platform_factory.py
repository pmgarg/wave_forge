"""SCA-REST: the platform component factory (gap row 28; SCA 4.1 3.1.3.5.2.5; SCA416, SCA527, SCA567,
SCA449, SCA438, SCA439; factoryparam qualifiers D-1.11.1.4.1.5.1 and D-1.11.1.4.1.5.2.1).

Every CPU-domain DCD of a deployment whose facade is generated places one PlatformComponentFactoryComponent
(`<domain>_platform_component_factory`, framework/PlatformComponentFactory.spd.xml) right after the board
aggregate, and says platformcomponentfactorydeployment="true". `componentfactoryref` names it in the
componentinstantiation of
  - the board's child device that the DCD places (the executable device of the domain, compositepartofdevice
    the board aggregate): the aggregate is built through the factory (SCA438: DEVICE_ID and
    Composite_DEVICE_IOR);
  - each device and service of the facade's process in that DCD (SCA438 DEVICE_ID, SCA439 SERVICE_NAME).
A component's factoryparam properties (model kind "factoryparam", scalar or string; SCA-LAST: a struct of
them as structref, a sequence of one of them as simplesequenceref) are written as componentfactoryproperties
of its componentfactoryref, with the value the instance is built with. The model has no sequence of structs,
so no structsequenceref is written.

Generated code (read back from the DCDs and the PRFs, like PlatformDeployment):

  framework/include/wf_sca/PlatformComponentFactory.hpp
  framework/src/PlatformComponentFactory.cpp

The DeviceManager deploys the factory with the execute parameters COMPONENT_IDENTIFIER and
COMPONENT_REGISTRY_IOR (SCA449) when it first needs it: the factory takes its identifier from the first
and registers with the manager the second names (type PLATFORM_COMPONENT_FACTORY_COMPONENT). Then the
manager calls createComponent with the qualifiers of SCA438 / SCA439 plus the factoryparam values the DCD
gives (componentfactoryproperties, then componentproperties, then the PRF value). The factory deploys
device and service components only (SCA416), checks every qualifier against the component's declared
factoryparam properties (type, range, max_length, and the value the static image holds) and refuses
unknown ones. A child platform device is started by the factory (identifier, initialize, joins the
aggregate the Composite_DEVICE_IOR names, SCA458); a model component is linked into the process, so
createComponent hands out its object once. The manager then registers the component. releaseObject of
the factory releases what it created that is still registered, then unregisters the factory.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

FACTORY_SPD = "framework/PlatformComponentFactory.spd.xml"
FILE_ID = "spd.wf.PlatformComponentFactory"
# Model types a factoryparam qualifier can carry (CF::DataType of a simple value). SCA-LAST: a struct of
# them (structref, CF::DataType STRUCT) and a sequence of one of them (simplesequenceref, SEQUENCE) are
# passed too; the model has no sequence of structs, so a structsequenceref is never written.
PARAM_TYPES = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "bool", "f32", "f64", "string")
WF_TYPES = {"u8": "WF_T_U8", "u16": "WF_T_U16", "u32": "WF_T_U32", "u64": "WF_T_U64", "i8": "WF_T_I8",
            "i16": "WF_T_I16", "i32": "WF_T_I32", "i64": "WF_T_I64", "bool": "WF_T_BOOL", "f32": "WF_T_F32",
            "f64": "WF_T_F64", "string": "WF_T_STRING", "struct": "WF_T_STRUCT", "sequence": "WF_T_SEQUENCE"}
TYPE_LIMITS = {"u8": (0, 2 ** 8 - 1), "u16": (0, 2 ** 16 - 1), "u32": (0, 2 ** 32 - 1), "u64": (0, 2 ** 64 - 1),
               "i8": (-2 ** 7, 2 ** 7 - 1), "i16": (-2 ** 15, 2 ** 15 - 1), "i32": (-2 ** 31, 2 ** 31 - 1),
               "i64": (-2 ** 63, 2 ** 63 - 1)}


def factory_id(domain: str) -> str:
    return f"{domain}_platform_component_factory"


def factory_domains(view) -> list[str]:
    """CPU domains whose DCD places a platform component factory: every DCD domain when the facade's
    library is generated (each such DCD places the executable device, a child of the board aggregate)."""
    if facade_process(view) is None:
        return []
    return [d for d in view.dcd_domains if view.domains[d]["kind"] != "fpga"]


def kept_reason(p: dict) -> str | None:
    """Why a factoryparam property is not passed as a qualifier, or None when it is (SCA-LAST: struct and
    sequence values too)."""
    from wf.generators.sca.common import prf_fits, property_kinds
    if p["type"] == "struct":
        if "configure" in property_kinds(p):
            return ("a struct of kind configure and factoryparam: the properties descriptor gives a struct one "
                    "configurationkind, configure")
        if any(f["type"] not in PARAM_TYPES or not prf_fits(f["type"], p["value"][f["id"]]) for f in p["fields"]):
            return "a member value does not fit the descriptor type"
        return None
    if p["type"] == "sequence":
        if p["elem"] not in PARAM_TYPES:
            return "the element type cannot be a qualifier"
        if not p["value"]:
            return "an empty sequence, which simplesequenceref cannot express"
        if not all(prf_fits(p["elem"], v) for v in p["value"]):
            return "an element does not fit the descriptor type"
        return None
    if p["type"] not in PARAM_TYPES:
        return "the type cannot be a qualifier"
    return None if prf_fits(p["type"], p["value"]) else "the value does not fit the descriptor type"


def factoryparams(inst: dict) -> tuple[list[dict], list[dict]]:
    """The factoryparam properties of an instance: (passed as qualifiers, kept in the image)."""
    from wf.generators.sca.common import property_kinds
    params = [p for p in inst.get("properties", []) if "factoryparam" in property_kinds(p)]
    passed = [p for p in params if kept_reason(p) is None]
    return passed, [p for p in params if p not in passed]


def facade_process(view) -> dict | None:
    """The Linux process the facade's tables are generated for (as FwView.process)."""
    linux = [p for p in view.ir["processes"] if p["kind"] == "linux"]
    kinds = {i["id"]: i["kind"] for i in view.ir["instances"]}
    if not linux:
        return None
    return max(linux, key=lambda p: sum(1 for i in p["instances"] if kinds.get(i) == "application"))


def deployed_by_factory(view, domain: str) -> list[dict]:
    """Device and service instances of the facade's process placed in the DCD of `domain`."""
    proc = facade_process(view)
    if proc is None or proc["domain"] != domain:
        return []
    return [i for i in view.ir["instances"] if view.placed_in.get(i["id"]) == domain
            and i["kind"] in ("device", "service") and not view.is_fpga(i) and i["process"] == proc["id"]]


def componentfactoryref_hook(view, ci, inst: dict) -> None:
    """componentfactoryref of a device or service the factory deploys, with its factoryparam values as
    componentfactoryproperties (called by descriptors._placement after componentproperties: the DTD
    order is usagename, componentproperties, componentfactoryref, coreaffinity)."""
    from wf.generators.sca.common import format_value
    domain = view.placed_in.get(inst["id"])
    if domain in (None, "sad") or inst not in deployed_by_factory(view, domain):
        return
    passed, kept = factoryparams(inst)
    ci.comment(f"Deployed through the platform component factory {factory_id(domain)} (SCA438/SCA439): "
               "createComponent hands out this component, which is linked into the process."
               + (" componentfactoryproperties: its factoryparam properties, with the values the process is "
                  "built with; the factory refuses other values." if passed else ""))
    ref = ci.add("componentfactoryref", [("refid", factory_id(domain))])
    for p in kept:
        ref.comment(f"factoryparam {p['id']} ({p['type']}) is not passed as a qualifier: {kept_reason(p)}; "
                    "it stays as the process is built.")
    if passed:
        props = ref.add("componentfactoryproperties")
        for p in passed:
            if p["type"] == "struct":   # SCA-LAST: every member, ids "<property>.<member>" as in the PRF
                node = props.add("structref", [("refid", p["id"])])
                for f in p["fields"]:
                    node.add("simpleref", [("refid", f"{p['id']}.{f['id']}"),
                                           ("value", format_value(f["type"], p["value"][f["id"]]))])
            elif p["type"] == "sequence":   # SCA-LAST
                values = props.add("simplesequenceref", [("refid", p["id"])]).add("values")
                for v in p["value"]:
                    values.add("value", text=format_value(p["elem"], v))
            else:
                props.add("simpleref", [("refid", p["id"]), ("value", format_value(p["type"], p["value"]))])


def _placement_of(part, file_id: str):
    from wf.generators.sca.xmlw import Element
    for n, child in enumerate(part.children):
        if isinstance(child, Element) and child.tag == "componentplacement":
            ref = next((c for c in child.children if isinstance(c, Element) and c.tag == "componentfileref"), None)
            if ref is not None and dict(ref.attrs).get("refid") == file_id:
                return n, child
    return None, None


def dcd_hook(view, domain: str, root) -> None:
    """The factory's componentfile and componentplacement right after the board aggregate (or first),
    the componentfactoryref of the executable device (the board's child device of this DCD), and
    platformcomponentfactorydeployment="true" (called by descriptors.dcd after platform_devices.dcd_hook)."""
    from wf.generators.sca.xmlw import Element
    if domain not in factory_domains(view):
        return
    files = next((c for c in root.children if isinstance(c, Element) and c.tag == "componentfiles"), None)
    part = next((c for c in root.children if isinstance(c, Element) and c.tag == "partitioning"), None)
    _at, exe = _placement_of(part, "spd.wf.ExecutableDevice") if part is not None else (None, None)
    if files is None or exe is None:
        return   # no child device of the board in this DCD
    root.attrs = [(k, "true" if k == "platformcomponentfactorydeployment" else v) for k, v in root.attrs]
    files.add("componentfile", [("id", FILE_ID), ("type", "SPD")]).add("localfile", [("name", FACTORY_SPD)])
    node = Element("componentplacement")
    node.add("componentfileref", [("refid", FILE_ID)])
    node.comment("PlatformComponentFactoryComponent of this device manager (SCA 4.1 3.1.3.5.2.5): part of the "
                 "device manager's own process, so no deployondevice; the device manager starts it with "
                 "COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449), then asks it for every component "
                 "whose componentinstantiation has a componentfactoryref to it: the board's child device "
                 "(DEVICE_ID, Composite_DEVICE_IOR) and the devices and services of the process (SCA438, SCA439).")
    ci = node.add("componentinstantiation", [("id", factory_id(domain))])
    ci.add("usagename", text=factory_id(domain))
    board_at, _board = _placement_of(part, "spd.wf.BoardDevice")
    part.children.insert(0 if board_at is None else board_at + 1, node)
    for ci in (c for c in exe.children if isinstance(c, Element) and c.tag == "componentinstantiation"):
        ci.comment(f"Created by {factory_id(domain)} (SCA438): DEVICE_ID and Composite_DEVICE_IOR, the "
                   "reference of the board aggregate of compositepartofdevice, which it joins (SCA458).")
        ci.add("componentfactoryref", [("refid", factory_id(domain))])


# ------------------------------------------------------------------------------- tables
def _parse(text: str):
    try:
        return ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return None


def _localfile(node) -> str | None:
    local = node.find("localfile") if node is not None else None
    return local.get("name") if local is not None else None


def prf_factoryparams(spd_name: str | None, by_path: dict[str, str]) -> dict[str, tuple[str, object]]:
    """The properties of kind factoryparam that the PRF of an SPD declares: id -> (kind, value), value
    None when the PRF gives none. kind "simple": the value's text; SCA-LAST: "struct" (configurationkind
    factoryparam): the list of (member id, text), when every member has a value; "sequence"
    (simplesequence): the list of its texts."""
    spd = _parse(by_path.get(f"gen/sca/{spd_name}", "")) if spd_name else None
    prf = _parse(by_path.get(f"gen/sca/{_localfile(spd.find('propertyfile'))}", "")) if spd is not None else None
    if prf is None:
        return {}
    out: dict[str, tuple[str, object]] = {}
    for node in prf:
        factoryparam = any(k.get("kindtype") == "factoryparam" for k in node.findall("kind"))
        if node.tag == "simple" and factoryparam:
            out[node.get("id")] = ("simple", node.findtext("value"))
        elif node.tag == "simplesequence" and factoryparam:
            out[node.get("id")] = ("sequence", [v.text or "" for v in node.findall("values/value")] or None)
        elif node.tag == "struct" and node.find("configurationkind") is not None \
                and node.find("configurationkind").get("kindtype") == "factoryparam":
            members = [(m.get("id"), m.findtext("value")) for m in node.findall("simple")]
            out[node.get("id")] = ("struct", members if all(v is not None for _i, v in members) else None)
    return out


def _given(node, pid: str, kind: str):
    """The value `node` (componentfactoryproperties or componentproperties) gives property `pid` of
    `kind` (a text, a list of (member, text), a list of texts), or None."""
    if node is None:
        return None
    if kind == "struct":
        ref = node.find(f"structref[@refid='{pid}']")
        return [(m.get("refid"), m.get("value")) for m in ref.findall("simpleref")] if ref is not None else None
    if kind == "sequence":
        ref = node.find(f"simplesequenceref[@refid='{pid}']")
        return [v.text or "" for v in ref.findall("values/value")] if ref is not None else None
    ref = node.find(f"simpleref[@refid='{pid}']")
    return ref.get("value") if ref is not None else None


def qualifier_values(ci, spd_name: str | None, by_path: dict[str, str]) -> list[dict]:
    """The factoryparam values the device manager passes for one componentinstantiation (SCA438 3.,
    SCA439 2.): the PRF's factoryparam properties, each from the first of componentfactoryref /
    componentfactoryproperties, componentproperties and the PRF value (D-1.11.1.4.1.5.1); a property
    with no value is discarded. "kind": simple, struct or sequence (SCA-LAST)."""
    declared = prf_factoryparams(spd_name, by_path)
    sources = [("componentfactoryproperties", ci.find("componentfactoryref/componentfactoryproperties")),
               ("componentproperties", ci.find("componentproperties"))]
    out = []
    for pid, (kind, prf_value) in declared.items():
        value, source = None, None
        for name, node in sources:
            given = _given(node, pid, kind)
            if given is not None:
                value, source = given, name
                break
        if value is None and prf_value is not None:
            value, source = prf_value, "PRF"
        if value is not None:
            out.append({"component": ci.get("id"), "id": pid, "value": value, "source": source, "kind": kind})
    return out


def rows(fw, by_path: dict[str, str]) -> list[dict]:
    """The factories of the generated DCDs, each with the components whose componentfactoryref names it
    and the factoryparam values the DCD gives them."""
    out = []
    for m in fw.device_managers:
        root = _parse(by_path.get("gen/sca/" + m["profile"], ""))
        if root is None:
            continue
        files = {f.get("id"): _localfile(f) for f in root.iter("componentfile")}
        found = {}
        for placement in root.iter("componentplacement"):
            ref = placement.find("componentfileref")
            if ref is None or files.get(ref.get("refid")) != FACTORY_SPD:
                continue
            on = placement.find("deployondevice")
            for ci in placement.findall("componentinstantiation"):
                found[ci.get("id")] = {"identifier": ci.get("id"), "manager": m["identifier"], "descriptor": m["profile"],
                                       "on": on.get("refid") if on is not None else None, "components": [],
                                       "values": []}
        for placement in root.iter("componentplacement"):
            ref = placement.find("componentfileref")
            spd = files.get(ref.get("refid")) if ref is not None else None
            for ci in placement.findall("componentinstantiation"):
                factory = ci.find("componentfactoryref")
                if factory is not None and factory.get("refid") in found:
                    found[factory.get("refid")]["components"].append(ci.get("id"))
                    found[factory.get("refid")]["values"] += qualifier_values(ci, spd, by_path)
        out += list(found.values())
    return out


def _param_row(component: str, pid: str, ptype: str, value, max_length: int, rng: dict | None) -> dict:
    from wf.generators.sca.common import format_value
    lo, hi = (rng or {}).get("min"), (rng or {}).get("max")
    return {"component": component, "id": pid, "type": ptype,
            "max_length": max_length if ptype == "string" else 0,
            "min": None if lo is None or ptype in ("string", "bool") else format_value(ptype, lo),
            "max": None if hi is None or ptype in ("string", "bool") else format_value(ptype, hi),
            "value": format_value(ptype, value)}


def declared_params(fw, factories: list[dict]) -> list[dict]:
    """The factoryparam properties of the model components the factories create, with the value the
    process is built with: what createComponent checks a qualifier against. Scalar or string; SCA-LAST:
    a struct of them ("parts": one row per member, id "<property>.<member>") and a sequence of one of
    them ("parts": one row per element of the value, "max_count")."""
    from wf.generators.sca.common import property_kinds
    created = {c for f in factories for c in f["components"]}
    out = []
    for inst in fw.view.ir["instances"]:
        if inst["id"] not in created:
            continue
        for p in inst.get("properties", []):
            if "factoryparam" not in property_kinds(p):
                continue
            if p["type"] == "struct" and all(f["type"] in PARAM_TYPES for f in p["fields"]):
                parts = [_param_row(inst["id"], f"{p['id']}.{f['id']}", f["type"], p["value"][f["id"]],
                                    f.get("max_length", 0), f.get("range")) for f in p["fields"]]
                out.append({"component": inst["id"], "id": p["id"], "type": "struct", "max_length": 0,
                            "min": None, "max": None, "value": None, "parts": parts})
            elif p["type"] == "sequence" and p["elem"] in PARAM_TYPES:
                parts = [_param_row(inst["id"], p["id"], p["elem"], v, p.get("max_length", 0), p.get("range"))
                         for v in p["value"]]
                out.append({"component": inst["id"], "id": p["id"], "type": "sequence",
                            "max_length": p["max_count"], "min": None, "max": None, "value": None, "parts": parts})
            elif p["type"] in PARAM_TYPES:
                out.append(_param_row(inst["id"], p["id"], p["type"], p["value"], p.get("max_length", 0),
                                      p.get("range")))
    return out


def capacity(fw) -> int:
    """Factories that can register at most: one per DCD."""
    return len(fw.device_managers)


HEADER = r"""// wf_sca/PlatformComponentFactory.hpp - the platform component factories of the DCDs
// (SCA 4.1 3.1.3.5.2.5 PlatformComponentFactoryComponent; SCA416, SCA527, SCA567, SCA449, SCA438, SCA439).
//
// Generated by WaveForge @TOOL@ (SCA backend, framework facade). Do not edit.
//
// SCA 4.1-aligned, not assessed. A DeviceManager deploys the factory its DCD places with the execute
// parameters COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449); the factory registers with that
// manager. For every componentinstantiation with a componentfactoryref to it, the manager calls
// createComponent with DEVICE_ID and, for the child of another device, Composite_DEVICE_IOR (SCA438),
// or SERVICE_NAME (SCA439), plus the componentinstantiation's factoryparam values. The factory deploys
// only device and service components (SCA416) and checks every factoryparam qualifier against the
// component's declared factoryparam properties. A child platform device (the executable device of a
// CPU domain) is started by the factory: identifier, initialize, and it joins the aggregate device the
// Composite_DEVICE_IOR names (SCA458). A model component is linked into the process, so createComponent
// hands out its object once. Static storage, no heap, no exceptions.
#ifndef WF_SCA_PLATFORM_COMPONENT_FACTORY_HPP
#define WF_SCA_PLATFORM_COMPONENT_FACTORY_HPP

#include <cstddef>
#include <cstdint>

#include "CF/CFFramework.hpp"
#include "wf/wf.h"
#include "wf_sca/Framework.hpp"

namespace wf_sca {
namespace framework {
namespace pcf {

constexpr const char *EXEC_COMPONENT_IDENTIFIER = "COMPONENT_IDENTIFIER";   // SCA449
constexpr const char *EXEC_COMPONENT_REGISTRY_IOR = "COMPONENT_REGISTRY_IOR";
constexpr const char *QUALIFIER_DEVICE_ID = "DEVICE_ID";                     // SCA438 1.
constexpr const char *QUALIFIER_COMPOSITE_DEVICE_IOR = "Composite_DEVICE_IOR";   // SCA438 2.
constexpr const char *QUALIFIER_COMPOSITE_DEVICE_IOR_ALT = "COMPOSITE_DEVICE_IOR";
constexpr const char *QUALIFIER_SERVICE_NAME = "SERVICE_NAME";               // SCA439 1.

// One factory of a DCD and the components whose componentfactoryref names it.
struct FactoryEntry {
    const char *identifier;        // componentinstantiation id
    const char *deviceManager;     // identifier of the DCD's device manager
    const char *descriptor;        // the DCD file
    const char *deployedOn;        // deployondevice refid, or null (part of the device manager's process)
    const char *const *components;
    std::size_t componentCount;
};

// A factoryparam property (kindtype "factoryparam") of a component a factory creates: what
// createComponent checks a qualifier of that id against. Read from the model the process is built
// from; `value` is the value the static image holds.
struct FactoryParam {
    const char *component;     // componentinstantiation id
    const char *id;            // property id
    wf_prop_type type;         // a scalar type or WF_T_STRING; SCA-LAST: WF_T_STRUCT, WF_T_SEQUENCE
    std::uint32_t maxLength;   // WF_T_STRING: characters at most; WF_T_SEQUENCE: elements at most
    const char *min;           // the property's range as text, or null
    const char *max;
    const char *value;         // null for WF_T_STRUCT and WF_T_SEQUENCE: their parts hold the value
};

// SCA-LAST: a member of a struct factoryparam property (id "<property>.<member>", as in the PRF) or an
// element of a sequence factoryparam property (id the property's, in order), with the image's value.
struct FactoryParamPart {
    const char *param;         // the struct or sequence property id
    FactoryParam part;
};

// A factoryparam value of the DCD for one componentinstantiation, which the device manager passes as
// a STRING qualifier (SCA438 3., SCA439 2.). `source`: componentfactoryproperties, componentproperties
// or PRF (the precedence of D-1.11.1.4.1.5.1). SCA-LAST: `value` null: a struct (structref) or sequence
// (simplesequenceref) value, passed as a STRUCT or SEQUENCE qualifier whose `data` is a CF::Properties
// (`bytes` its size) of STRING items: the members, ids "<property>.<member>", or the elements in order.
struct QualifierValue {
    const char *component;
    const char *id;
    const char *value;
    const char *source;
};

// SCA-LAST: a member (`member` its id) or an element (`member` null) of a struct or sequence value.
struct QualifierPart {
    const char *component;
    const char *id;
    const char *member;
    const char *value;
};

struct Tables {
    const FactoryEntry *factories;
    std::size_t count;
    const FactoryParam *params;
    std::size_t paramCount;
    const QualifierValue *values;
    std::size_t valueCount;
    const FactoryParamPart *parts;        // SCA-LAST
    std::size_t partCount;
    const QualifierPart *valueParts;      // SCA-LAST
    std::size_t valuePartCount;
};

const Tables &tables() noexcept;
const FactoryEntry *findEntry(const char *identifier) noexcept;
// The entry of the factory whose componentfactoryref the DCD gives `component`, or null.
const FactoryEntry *entryOf(const char *component) noexcept;
// The factoryparam property `id` of `component`, or null.
const FactoryParam *findParam(const char *component, const char *id) noexcept;

class PlatformComponentFactory final : public CF::ComponentIdentifier,
                                       public CF::LifeCycle,
                                       public CF::ComponentFactory {
public:
    static constexpr std::size_t IDENTIFIER_BYTES = 64;

    PlatformComponentFactory() noexcept;
    PlatformComponentFactory(const PlatformComponentFactory &) = delete;
    PlatformComponentFactory &operator=(const PlatformComponentFactory &) = delete;

    // The start-up of the factory with its execute parameters (SCA449), in this order:
    // COMPONENT_IDENTIFIER sets identifier; LifeCycle::initialize; COMPONENT_REGISTRY_IOR, when given,
    // names the manager it registers with (type PLATFORM_COMPONENT_FACTORY_COMPONENT).
    // OK; EXECUTE_FAIL when COMPONENT_IDENTIFIER is missing, no string, empty or too long, or the factory
    // was started or released already; INVALID_OBJECT_REFERENCE when the registry does not resolve;
    // INVALID_STATE when the manager refuses the registration (the factory is released again).
    CF::Status execute(const FactoryEntry &entry, Node &node, const CF::Properties &parameters) noexcept;

    // CF::ComponentIdentifier: from COMPONENT_IDENTIFIER; "" before execute.
    const char *identifier() const noexcept override { return identifier_; }
    // CF::LifeCycle. initialize: accepts createComponent from now on (execute calls it).
    // releaseObject: unregisters (and so releases) every component it created that is still
    // registered, in reverse order, then unregisters itself; createComponent is refused afterwards.
    CF::Status initialize() noexcept override;
    CF::Status releaseObject() noexcept override;
    bool initialized() const noexcept { return initialized_; }
    bool released() const noexcept { return released_; }

    // CF::ComponentFactory. CREATE_COMPONENT_FAILURE when: not initialised; `componentId` is an
    // application component (SCA416) or not one this factory's componentfactoryrefs name; a
    // qualifier has no id or is given twice; a qualifier is missing (DEVICE_ID for a device,
    // SERVICE_NAME "<usagename>\<type>" for a service), does not match or is no string; a device
    // qualifier is given for a service or SERVICE_NAME for a device; Composite_DEVICE_IOR is given
    // for a device without compositepartofdevice, missing for one with it, or does not name the
    // aggregate device of its compositepartofdevice; another qualifier is not a factoryparam property
    // of the component, or its value has another type, is not a value of the property's type, is
    // outside its range or max_length, or is not the value the static image holds; SCA-LAST (SCA226):
    // STACK_SIZE or PRIORITY is no ULONG, outside the model's limits or given twice, or cannot be
    // honoured (the component's threads run, it has no execution context here, a static stack is
    // too small); the component was created already; a child platform device does not start (it is
    // released again). STACK_SIZE / PRIORITY are set on the component's execution contexts before
    // their threads start (wf_sca/ExecOptions.hpp).
    // `component` receives the component's identifier, profile, type and object.
    CF::FrameworkStatus createComponent(const char *componentId, const CF::Properties &qualifiers,
                                        CF::ComponentType &component) noexcept override;

    CF::ComponentSequence createdComponents() const noexcept { return {created_.items, created_.length}; }
    // The device manager could not deploy a component this factory created (initialize, configure
    // or registration failed and it released the component): it may be created again. false: not created.
    bool discard(const char *componentId) noexcept;
    const FactoryEntry *entry() const noexcept { return entry_; }
    DeviceManager *manager() const noexcept { return manager_; }
    CF::ComponentType componentType() noexcept;   // type PLATFORM_COMPONENT_FACTORY_COMPONENT
    const ErrorInfo &lastError() const noexcept { return error_; }

private:
    CF::FrameworkStatus refuse(const char *subject, const char *message) noexcept;

    const FactoryEntry *entry_;
    Node *node_;
    DeviceManager *manager_;
    bool initialized_;
    bool released_;
    char identifier_[IDENTIFIER_BYTES];
    FixedTable<CF::ComponentType, WF_SCA_FW_MAX_COMPONENTS> created_;
    ErrorInfo error_;
};

// The factory object of an entry (static storage), or null.
PlatformComponentFactory *factory(const char *identifier) noexcept;

// DeviceManager hooks.
// Deploys the factory of `entry` for `manager` unless it runs: builds COMPONENT_IDENTIFIER and
// COMPONENT_REGISTRY_IOR and calls execute. `status` is what execute returned.
CF::FrameworkStatus deploy(DeviceManager &manager, Node &node, const FactoryEntry &entry, CF::Status &status) noexcept;
// The execute parameters the factory was started with; null before.
const CF::Properties *execParams(const char *identifier) noexcept;
// The qualifiers of SCA438 / SCA439 for a model device or service: DEVICE_ID (and Composite_DEVICE_IOR
// when the DCD makes it part of a started aggregate device) or SERVICE_NAME, then the DCD's factoryparam
// values, then (SCA-LAST, SCA226) STACK_SIZE and PRIORITY with its SPD's code stacksize and priority
// (static storage, valid until the next call of qualifiers or childQualifiers).
CF::Properties qualifiers(const ComponentEntry &component) noexcept;
// The qualifiers of SCA438 for a child platform device: DEVICE_ID, Composite_DEVICE_IOR (`composite`,
// copied; null: not given) and the DCD's factoryparam values.
CF::Properties childQualifiers(const char *identifier, const char *composite) noexcept;
bool belongsTo(const char *deviceManager, const char *identifier) noexcept;
// After the manager removed the registration of a factory: release it if it is not released yet.
bool releaseUnregistered(const char *identifier) noexcept;

}  // namespace pcf
}  // namespace framework
}  // namespace wf_sca

#endif
"""

SOURCE = r"""
namespace {

constexpr std::size_t kSlots = sizeof k_factories / sizeof k_factories[0];

alignas(pcf::PlatformComponentFactory) unsigned char g_storage[kSlots][sizeof(pcf::PlatformComponentFactory)];
pcf::PlatformComponentFactory *g_factory[kSlots] = {};
wf_sca::ExecParams g_params[kSlots];
bool g_started[kSlots] = {};

// qualifiers() / childQualifiers() storage: DEVICE_ID or SERVICE_NAME, Composite_DEVICE_IOR, and the
// most factoryparam values one componentinstantiation has (kQualifierCapacity, from the generator)
CF::DataType g_qualifier_items[kQualifierCapacity];
char g_service_name[2 * pcf::PlatformComponentFactory::IDENTIFIER_BYTES + 2];   // "<usagename>\\<type>"
char g_composite[wf_sca::ObjectReferences::REFERENCE_BYTES];

bool same(const char *a, const char *b) noexcept {
    return a != nullptr && b != nullptr && std::strcmp(a, b) == 0;
}

void putString(CF::Properties &p, const char *id, const char *value) noexcept {
    if (p.length < p.capacity && id != nullptr && value != nullptr) {
        CF::DataType &item = p.items[p.length++];
        item = CF::DataType{};
        item.id = id;
        item.type = CF::PropertyType::STRING;
        item.data = const_cast<char *>(value);
        item.bytes = std::strlen(value) + 1;
    }
}

// SCA-LAST: storage of the struct and sequence values of one qualifiers() / childQualifiers() call
CF::Properties g_composites[kCompositeCapacity];
CF::DataType g_composite_items[kCompositeItemCapacity];

// A struct or sequence value of the DCD: a STRUCT or SEQUENCE qualifier over a CF::Properties of its
// members (ids "<property>.<member>") or elements, as STRING items.
void putComposite(CF::Properties &p, const pcf::QualifierValue &v, std::size_t &composites,
                  std::size_t &items) noexcept {
    if (p.length >= p.capacity) {
        return;
    }
    std::size_t needed = 0;
    for (std::size_t k = 0; k < k_tables.valuePartCount; k++) {
        needed += same(k_tables.valueParts[k].component, v.component) && same(k_tables.valueParts[k].id, v.id) ? 1u : 0u;
    }
    if (composites >= kCompositeCapacity || items + needed > kCompositeItemCapacity) {
        // no room (the tables were changed after generation): a value without data, which the factory
        // refuses, rather than a part of the DCD's value
        CF::DataType &item = p.items[p.length++];
        item = CF::DataType{};
        item.id = v.id;
        item.type = CF::PropertyType::SEQUENCE;
        return;
    }
    CF::Properties &value = g_composites[composites];
    value = {g_composite_items + items, 0, 0};
    bool member = false;
    for (std::size_t k = 0; k < k_tables.valuePartCount; k++) {
        const pcf::QualifierPart &part = k_tables.valueParts[k];
        if (!same(part.component, v.component) || !same(part.id, v.id)) {
            continue;
        }
        CF::DataType &item = value.items[value.length++];
        item = CF::DataType{};
        item.id = part.member != nullptr ? part.member : part.id;
        item.type = CF::PropertyType::STRING;
        item.data = const_cast<char *>(part.value);
        item.bytes = std::strlen(part.value) + 1;
        member = part.member != nullptr;
    }
    value.capacity = value.length;
    items += value.length;
    composites++;
    CF::DataType &item = p.items[p.length++];
    item = CF::DataType{};
    item.id = v.id;
    item.type = member ? CF::PropertyType::STRUCT : CF::PropertyType::SEQUENCE;
    item.data = &value;
    item.bytes = sizeof value;
}

// SCA438 3. / SCA439 2.: the factoryparam values the DCD gives `component`.
void putFactoryParams(CF::Properties &p, const char *component) noexcept {
    std::size_t composites = 0;
    std::size_t items = 0;
    for (std::size_t i = 0; i < k_tables.valueCount; i++) {
        if (same(k_tables.values[i].component, component)) {
            if (k_tables.values[i].value == nullptr) {   // SCA-LAST: a structref or simplesequenceref
                putComposite(p, k_tables.values[i], composites, items);
            } else {
                putString(p, k_tables.values[i].id, k_tables.values[i].value);
            }
        }
    }
}

// ---- factoryparam values: one parsed value of a scalar property type
struct Number {
    std::uint64_t u;
    std::int64_t s;
    double f;
    bool b;
};

bool isUnsigned(wf_prop_type t) noexcept {
    return t == WF_T_U8 || t == WF_T_U16 || t == WF_T_U32 || t == WF_T_U64;
}

bool isSigned(wf_prop_type t) noexcept {
    return t == WF_T_I8 || t == WF_T_I16 || t == WF_T_I32 || t == WF_T_I64;
}

bool isFloat(wf_prop_type t) noexcept {
    return t == WF_T_F32 || t == WF_T_F64;
}

CF::PropertyType cfTypeOf(wf_prop_type t) noexcept {
    switch (t) {
    case WF_T_U8: return CF::PropertyType::OCTET;
    case WF_T_U16: return CF::PropertyType::USHORT;
    case WF_T_U32: return CF::PropertyType::ULONG;
    case WF_T_U64: return CF::PropertyType::ULONGLONG;
    case WF_T_I8: return CF::PropertyType::INT8;
    case WF_T_I16: return CF::PropertyType::SHORT;
    case WF_T_I32: return CF::PropertyType::LONG;
    case WF_T_I64: return CF::PropertyType::LONGLONG;
    case WF_T_BOOL: return CF::PropertyType::BOOLEAN;
    case WF_T_F32: return CF::PropertyType::FLOAT;
    case WF_T_F64: return CF::PropertyType::DOUBLE;
    default: return CF::PropertyType::STRING;
    }
}

// The text of a value of type `t`, in full: decimal integers within the limits of the type, true or
// false, a finite floating-point number (an f32 within its limits). false: anything else.
bool parseText(wf_prop_type t, const char *text, Number &out) noexcept {
    out = Number{};
    if (text == nullptr || text[0] == '\0') {
        return false;
    }
    char *end = nullptr;
    errno = 0;
    if (isUnsigned(t)) {
        if (text[0] < '0' || text[0] > '9') {
            return false;   // no sign, no blank: strtoull would accept and wrap "-1"
        }
        const unsigned long long v = std::strtoull(text, &end, 10);
        const std::uint64_t limit = t == WF_T_U8 ? 0xFFu : t == WF_T_U16 ? 0xFFFFu : t == WF_T_U32 ? 0xFFFFFFFFu : UINT64_MAX;
        if (errno != 0 || *end != '\0' || v > limit) {
            return false;
        }
        out.u = v;
        return true;
    }
    if (isSigned(t)) {
        if ((text[0] < '0' || text[0] > '9') && !(text[0] == '-' && text[1] >= '0' && text[1] <= '9')) {
            return false;
        }
        const long long v = std::strtoll(text, &end, 10);
        const std::int64_t hi = t == WF_T_I8 ? INT8_MAX : t == WF_T_I16 ? INT16_MAX : t == WF_T_I32 ? INT32_MAX : INT64_MAX;
        const std::int64_t lo = t == WF_T_I8 ? INT8_MIN : t == WF_T_I16 ? INT16_MIN : t == WF_T_I32 ? INT32_MIN : INT64_MIN;
        if (errno != 0 || *end != '\0' || v > hi || v < lo) {
            return false;
        }
        out.s = v;
        return true;
    }
    if (t == WF_T_BOOL) {
        out.b = same(text, "true");
        return out.b || same(text, "false");
    }
    if (isFloat(t)) {
        if (text[0] == ' ' || text[0] == '\t') {
            return false;
        }
        const double v = std::strtod(text, &end);
        if (errno != 0 || *end != '\0' || !std::isfinite(v) || (t == WF_T_F32 && std::fabs(v) > FLT_MAX)) {
            return false;
        }
        out.f = t == WF_T_F32 ? static_cast<double>(static_cast<float>(v)) : v;
        return true;
    }
    return false;
}

// A typed value of the CF type of `t` (cfTypeOf), or (SCA-LAST) of the simple type the PRF declares
// it with, as a DeviceManager converts a DCD value: ulong for u64, long for i64, short for i8.
bool fromValue(wf_prop_type t, const CF::DataType &item, Number &out) noexcept {
    out = Number{};
    if (t == WF_T_U64 && item.type == CF::PropertyType::ULONG) {
        out.u = item.value.ulong_value;
        return true;
    }
    if (t == WF_T_I64 && item.type == CF::PropertyType::LONG) {
        out.s = item.value.long_value;
        return true;
    }
    if (t == WF_T_I8 && item.type == CF::PropertyType::SHORT) {
        out.s = item.value.short_value;
        return out.s >= INT8_MIN && out.s <= INT8_MAX;
    }
    if (item.type != cfTypeOf(t)) {
        return false;
    }
    switch (t) {
    case WF_T_U8: out.u = item.value.octet_value; return true;
    case WF_T_U16: out.u = item.value.ushort_value; return true;
    case WF_T_U32: out.u = item.value.ulong_value; return true;
    case WF_T_U64: out.u = item.value.ulonglong_value; return true;
    case WF_T_I8: out.s = item.value.int8_value; return true;
    case WF_T_I16: out.s = item.value.short_value; return true;
    case WF_T_I32: out.s = item.value.long_value; return true;
    case WF_T_I64: out.s = item.value.longlong_value; return true;
    case WF_T_BOOL: out.b = item.value.boolean_value; return true;
    case WF_T_F32: out.f = static_cast<double>(item.value.float_value); return std::isfinite(out.f);
    case WF_T_F64: out.f = item.value.double_value; return std::isfinite(out.f);
    default: return false;
    }
}

// -1, 0, 1 as a is below, equal to or above b.
int compare(wf_prop_type t, const Number &a, const Number &b) noexcept {
    if (isUnsigned(t)) {
        return a.u < b.u ? -1 : a.u > b.u ? 1 : 0;
    }
    if (isSigned(t)) {
        return a.s < b.s ? -1 : a.s > b.s ? 1 : 0;
    }
    if (isFloat(t)) {
        return a.f < b.f ? -1 : a.f > b.f ? 1 : 0;
    }
    return a.b == b.b ? 0 : 1;
}

const char *checkComposite(const pcf::FactoryParam &param, const CF::DataType &item) noexcept;

// Why a factoryparam qualifier is refused, or null when it may create the component.
const char *checkParam(const pcf::FactoryParam &param, const CF::DataType &item) noexcept {
    if (param.type == WF_T_STRUCT || param.type == WF_T_SEQUENCE) {   // SCA-LAST
        return checkComposite(param, item);
    }
    if (param.type == WF_T_STRING) {
        if (item.type != CF::PropertyType::STRING || item.data == nullptr) {
            return "factoryparam: the value has another type than the property";
        }
        const char *text = static_cast<const char *>(item.data);
        if (std::strlen(text) > param.maxLength) {
            return "factoryparam: longer than the property's max_length";
        }
        return same(text, param.value) ? nullptr : "factoryparam: not the value the static image was built with";
    }
    Number given = {};
    if (item.type == CF::PropertyType::STRING) {
        if (item.data == nullptr || !parseText(param.type, static_cast<const char *>(item.data), given)) {
            return "factoryparam: not a value of the property's type";
        }
    } else if (!fromValue(param.type, item, given)) {
        return "factoryparam: the value has another type than the property";
    }
    Number bound = {};
    if ((param.min != nullptr && parseText(param.type, param.min, bound) && compare(param.type, given, bound) < 0)
        || (param.max != nullptr && parseText(param.type, param.max, bound) && compare(param.type, given, bound) > 0)) {
        return "factoryparam: outside the property's range";
    }
    Number image = {};
    if (!parseText(param.type, param.value, image) || compare(param.type, given, image) != 0) {
        return "factoryparam: not the value the static image was built with";
    }
    return nullptr;
}

// SCA-LAST: a struct value (members, any order, each once, all of them) or a sequence value (the
// elements in order, no more than max_count): each checked like a scalar factoryparam.
const char *checkComposite(const pcf::FactoryParam &param, const CF::DataType &item) noexcept {
    const bool structure = param.type == WF_T_STRUCT;
    if (item.type != (structure ? CF::PropertyType::STRUCT : CF::PropertyType::SEQUENCE) || item.data == nullptr
        || item.bytes != sizeof(CF::Properties)) {
        return "factoryparam: the value has another type than the property";
    }
    const CF::Properties &given = *static_cast<const CF::Properties *>(item.data);
    if (given.length != 0 && given.items == nullptr) {
        return "factoryparam: the value has another type than the property";
    }
    std::size_t parts = 0;
    for (std::size_t k = 0; k < k_tables.partCount; k++) {
        parts += same(k_tables.parts[k].part.component, param.component) && same(k_tables.parts[k].param, param.id)
            ? 1u : 0u;
    }
    if (structure) {
        for (std::size_t i = 0; i < given.length; i++) {
            const pcf::FactoryParam *member = nullptr;
            for (std::size_t k = 0; k < k_tables.partCount && member == nullptr; k++) {
                const pcf::FactoryParamPart &part = k_tables.parts[k];
                if (same(part.part.component, param.component) && same(part.param, param.id)
                    && same(part.part.id, given.items[i].id)) {
                    member = &part.part;
                }
            }
            if (member == nullptr) {
                return "factoryparam: not a member of the struct";
            }
            for (std::size_t j = 0; j < i; j++) {
                if (same(given.items[j].id, given.items[i].id)) {
                    return "factoryparam: a member of the struct given twice";
                }
            }
            const char *why = checkParam(*member, given.items[i]);
            if (why != nullptr) {
                return why;
            }
        }
        return given.length == parts ? nullptr : "factoryparam: a member of the struct is missing";
    }
    if (given.length > param.maxLength) {
        return "factoryparam: more elements than the property's max_count";
    }
    if (given.length != parts) {
        return "factoryparam: not the value the static image was built with (another number of elements)";
    }
    std::size_t at = 0;
    for (std::size_t k = 0; k < k_tables.partCount; k++) {
        const pcf::FactoryParamPart &part = k_tables.parts[k];
        if (same(part.part.component, param.component) && same(part.param, param.id)) {
            const char *why = checkParam(part.part, given.items[at++]);
            if (why != nullptr) {
                return why;
            }
        }
    }
    return nullptr;
}

std::size_t indexOf(const char *identifier) noexcept {
    for (std::size_t i = 0; i < k_tables.count; i++) {
        if (same(k_tables.factories[i].identifier, identifier)) {
            return i;
        }
    }
    return kSlots;
}

// The STRING value of `id`, or null; `bad` set when present but not a string.
const char *stringOf(const CF::Properties &properties, const char *id, bool &bad) noexcept {
    for (std::size_t i = 0; i < properties.length; i++) {
        const CF::DataType &item = properties.items[i];
        if (same(item.id, id)) {
            if (item.type != CF::PropertyType::STRING || item.data == nullptr) {
                bad = true;
                return nullptr;
            }
            return static_cast<const char *>(item.data);
        }
    }
    return nullptr;
}

bool isDevice(CF::ComponentEnumType type) noexcept {
    return type == CF::ComponentEnumType::DEVICE_COMPONENT || type == CF::ComponentEnumType::LOADABLE_DEVICE_COMPONENT
        || type == CF::ComponentEnumType::EXECUTABLE_DEVICE_COMPONENT;
}

bool isService(CF::ComponentEnumType type) noexcept {
    return type == CF::ComponentEnumType::SERVICE_COMPONENT || type == CF::ComponentEnumType::MANAGEABLE_SERVICE_COMPONENT;
}

bool knownQualifier(const char *id) noexcept {
    return same(id, pcf::QUALIFIER_DEVICE_ID) || same(id, pcf::QUALIFIER_SERVICE_NAME)
        || same(id, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR) || same(id, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR_ALT)
        || execopts::isOptionId(id);   // SCA-LAST: STACK_SIZE, PRIORITY (SCA226)
}

}  // namespace

namespace wf_sca {
namespace framework {

const pcf::Tables &pcf::tables() noexcept {
    return k_tables;
}

const pcf::FactoryEntry *pcf::findEntry(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    return i < k_tables.count ? &k_tables.factories[i] : nullptr;
}

const pcf::FactoryEntry *pcf::entryOf(const char *component) noexcept {
    for (std::size_t i = 0; i < k_tables.count; i++) {
        for (std::size_t k = 0; k < k_tables.factories[i].componentCount; k++) {
            if (same(k_tables.factories[i].components[k], component)) {
                return &k_tables.factories[i];
            }
        }
    }
    return nullptr;
}

const pcf::FactoryParam *pcf::findParam(const char *component, const char *id) noexcept {
    for (std::size_t i = 0; i < k_tables.paramCount; i++) {
        if (same(k_tables.params[i].component, component) && same(k_tables.params[i].id, id)) {
            return &k_tables.params[i];
        }
    }
    return nullptr;
}

// ============================================================ PlatformComponentFactory
pcf::PlatformComponentFactory::PlatformComponentFactory() noexcept
    : entry_(nullptr), node_(nullptr), manager_(nullptr), initialized_(false), released_(false), identifier_{},
      created_{{}, 0}, error_{nullptr, nullptr, WF_OK, nullptr} {}

CF::FrameworkStatus pcf::PlatformComponentFactory::refuse(const char *subject, const char *message) noexcept {
    error_ = {"createComponent", subject, WF_INVALID, message};
    if (node_ != nullptr) {
        node_->trace("createComponent", subject, WF_INVALID, message);
    }
    return CF::FrameworkStatus::CREATE_COMPONENT_FAILURE;
}

CF::Status pcf::PlatformComponentFactory::execute(const FactoryEntry &entry, Node &node,
                                                  const CF::Properties &parameters) noexcept {
    bool bad = false;
    const char *id = stringOf(parameters, EXEC_COMPONENT_IDENTIFIER, bad);
    const char *registry = stringOf(parameters, EXEC_COMPONENT_REGISTRY_IOR, bad);
    if (bad || id == nullptr || id[0] == '\0' || std::strlen(id) >= IDENTIFIER_BYTES || initialized_ || released_) {
        error_ = {"execute", id != nullptr ? id : EXEC_COMPONENT_IDENTIFIER, WF_INVALID,
                  "COMPONENT_IDENTIFIER missing or unusable, or the factory was started already"};
        return CF::Status::EXECUTE_FAIL;
    }
    DeviceManager *manager = nullptr;
    if (registry != nullptr) {
        manager = platform::managerOfRegistry(registry);
        if (manager == nullptr) {
            error_ = {"execute", registry, WF_INVALID, "COMPONENT_REGISTRY_IOR does not resolve"};
            return CF::Status::INVALID_OBJECT_REFERENCE;
        }
    }
    std::memcpy(identifier_, id, std::strlen(id) + 1);   // SCA449 2.
    entry_ = &entry;
    node_ = &node;
    (void)initialize();
    if (manager != nullptr) {   // SCA449 1.: register with that registry
        manager_ = manager;
        if (manager->registerComponent(componentType()) != CF::FrameworkStatus::OK) {
            error_ = manager->lastError();
            manager_ = nullptr;
            (void)releaseObject();
            return CF::Status::INVALID_STATE;
        }
    }
    return CF::Status::OK;
}

CF::Status pcf::PlatformComponentFactory::initialize() noexcept {
    if (released_ || entry_ == nullptr) {
        return CF::Status::INITIALIZE_ERROR;
    }
    initialized_ = true;
    return CF::Status::OK;
}

CF::Status pcf::PlatformComponentFactory::releaseObject() noexcept {
    if (released_) {
        return CF::Status::OK;
    }
    released_ = true;
    initialized_ = false;
    CF::Status result = CF::Status::OK;
    for (std::size_t i = created_.length; manager_ != nullptr && i-- > 0;) {
        const CF::ComponentSequence deployed = manager_->deployedComponents();
        bool registered = false;
        for (std::size_t k = 0; k < deployed.length; k++) {
            registered = registered || same(deployed.items[k].identifier, created_.items[i].identifier);
        }
        if (registered && manager_->unregisterComponent(created_.items[i].identifier) != CF::FrameworkStatus::OK) {
            result = CF::Status::RELEASE_ERROR;
        }
    }
    created_.length = 0;
    if (manager_ != nullptr) {
        DeviceManager *manager = manager_;
        manager_ = nullptr;
        const CF::ComponentSequence deployed = manager->deployedComponents();
        for (std::size_t k = 0; k < deployed.length; k++) {
            if (same(deployed.items[k].identifier, identifier_)) {
                (void)manager->unregisterComponent(identifier_);
                break;
            }
        }
    }
    if (node_ != nullptr) {
        node_->trace("releaseObject", identifier_, result == CF::Status::OK ? WF_OK : WF_STATE, "platform component factory");
    }
    return result;
}

CF::FrameworkStatus pcf::PlatformComponentFactory::createComponent(const char *componentId,
                                                                   const CF::Properties &qualifiers,
                                                                   CF::ComponentType &component) noexcept {
    component = CF::ComponentType{};
    if (!initialized_ || entry_ == nullptr || node_ == nullptr) {
        return refuse(componentId, "the platform component factory is not initialised");
    }
    if (componentId == nullptr || componentId[0] == '\0') {
        return refuse("", "no component identifier");
    }
    const ComponentEntry *target = node_->findComponent(componentId);
    // A child platform device of the DCD (compositepartofdevice): the executable device of a CPU domain.
    const platform::DeviceEntry *child = target == nullptr ? platform::findEntry(componentId) : nullptr;
    if (target != nullptr && !isDevice(target->type) && !isService(target->type)) {
        return refuse(componentId, "SCA416: a platform component factory deploys only devices and services");
    }
    bool named = false;
    for (std::size_t k = 0; k < entry_->componentCount; k++) {
        named = named || same(entry_->components[k], componentId);
    }
    if ((target == nullptr && child == nullptr) || !named) {
        return refuse(componentId, "not a component of this factory (no componentfactoryref names it)");
    }
    for (std::size_t i = 0; i < qualifiers.length; i++) {
        const char *id = qualifiers.items[i].id;
        if (id == nullptr || id[0] == '\0') {
            return refuse(componentId, "a qualifier has no id");
        }
        for (std::size_t k = 0; k < i; k++) {
            if (same(qualifiers.items[k].id, id)) {
                return refuse(id, "qualifier given twice");
            }
        }
        if (!knownQualifier(id) && findParam(componentId, id) == nullptr) {
            return refuse(id, "unknown qualifier: not a factoryparam property of the component");
        }
    }
    bool bad = false;
    const bool device = child != nullptr || isDevice(target->type);
    if (device) {   // SCA438
        const char *id = stringOf(qualifiers, QUALIFIER_DEVICE_ID, bad);
        if (bad || id == nullptr || !same(id, componentId)) {
            return refuse(componentId, "DEVICE_ID qualifier missing, no string, or not the componentinstantiation id");
        }
        if (stringOf(qualifiers, QUALIFIER_SERVICE_NAME, bad) != nullptr || bad) {
            return refuse(componentId, "SERVICE_NAME given for a device");
        }
        const char *composite = stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR, bad);
        const char *alternative = stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR_ALT, bad);
        if (bad || (composite != nullptr && alternative != nullptr)) {
            return refuse(componentId, "composite device reference no string, or given in both spellings");
        }
        composite = composite != nullptr ? composite : alternative;
        const platform::PlacementEntry *placement = child == nullptr ? platform::findPlacement(componentId) : nullptr;
        const char *parent = child != nullptr ? child->parent : (placement != nullptr ? placement->parent : nullptr);
        if (parent == nullptr && composite != nullptr) {
            return refuse(componentId, "composite device reference given: the DCD has no compositepartofdevice for it");
        }
        if (parent != nullptr && composite == nullptr) {
            return refuse(componentId, "Composite_DEVICE_IOR missing: the DCD makes it part of an aggregate device");
        }
        if (parent != nullptr) {
            CF::AggregateDevice *named_parent = static_cast<CF::AggregateDevice *>(
                wf_sca::ObjectReferences::resolve(composite, wf_sca::ReferenceKind::AGGREGATE_DEVICE));
            if (named_parent == nullptr || named_parent != platform::aggregateOf(parent)) {
                return refuse(componentId, "Composite_DEVICE_IOR does not name the started aggregate device of its "
                                           "compositepartofdevice");
            }
        }
    } else {   // SCA439
        const char *name = stringOf(qualifiers, QUALIFIER_SERVICE_NAME, bad);
        const std::size_t length = std::strlen(componentId);
        if (bad || name == nullptr || std::strncmp(name, componentId, length) != 0 || name[length] != '\\'
            || name[length + 1] == '\0') {
            return refuse(componentId, "SERVICE_NAME qualifier missing or not \"<usagename>\\<type>\"");
        }
        if (stringOf(qualifiers, QUALIFIER_DEVICE_ID, bad) != nullptr
            || stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR, bad) != nullptr
            || stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR_ALT, bad) != nullptr || bad) {
            return refuse(componentId, "a device qualifier given for a service");
        }
    }
    for (std::size_t i = 0; i < qualifiers.length; i++) {   // SCA438 3. / SCA439 2.: factoryparam values
        const FactoryParam *param = knownQualifier(qualifiers.items[i].id) ? nullptr
            : findParam(componentId, qualifiers.items[i].id);
        const char *why = param != nullptr ? checkParam(*param, qualifiers.items[i]) : nullptr;
        if (why != nullptr) {
            return refuse(qualifiers.items[i].id, why);
        }
    }
    wf_exec_options options = {};   // SCA-LAST hook: the STACK_SIZE and PRIORITY qualifiers (SCA226)
    {
        const char *why = nullptr;
        if (!execopts::read(qualifiers, options, why)) {
            return refuse(componentId, why);
        }
    }
    for (std::size_t i = 0; i < created_.length; i++) {
        if (same(created_.items[i].identifier, componentId)) {
            return refuse(componentId, "created already: the static image holds one instance");
        }
    }
    if (created_.length == sizeof created_.items / sizeof created_.items[0]) {
        return refuse(componentId, "the factory's table is full");
    }
    if (options.set_stack || options.set_priority) {   // SCA-LAST hook: set before the threads start
        if (child != nullptr || !target->local) {
            return refuse(componentId, "STACK_SIZE / PRIORITY given: the component has no execution context in this "
                                       "process");
        }
        const wf_status st = execopts::apply(node_->app(), componentId, options);
        node_->trace("executeOptions", componentId, st, st == WF_OK ? "STACK_SIZE / PRIORITY qualifiers (SCA226)"
                                                                     : execopts::refusal(st));
        if (st != WF_OK) {
            return refuse(componentId, execopts::refusal(st));
        }
    }
    if (child != nullptr) {   // the factory starts the device: identifier, initialize, joins its parent
        wf_sca::PlatformDevice *dev = platform::device(componentId);
        if (dev == nullptr) {
            return refuse(componentId, "the board has no such device");
        }
        const CF::Status started = wf_sca::applyExecParams(*dev, qualifiers);
        if (started != CF::Status::OK) {
            return refuse(componentId, "the device did not start (identifier, initialize or joining its parent)");
        }
        component = {child->identifier, child->profile, CF::ComponentEnumType::DEVICE_COMPONENT, dev};
    } else {
        wf_component *object = node_->runtimeComponent(*target);
        if (target->local && object == nullptr) {
            return refuse(componentId, "the process has no such component");
        }
        component = {target->identifier, target->softwareProfile, target->type, object};
    }
    (void)created_.push(component);
    node_->trace("createComponent", componentId, WF_OK, identifier_);
    return CF::FrameworkStatus::OK;
}

bool pcf::PlatformComponentFactory::discard(const char *componentId) noexcept {
    for (std::size_t i = 0; i < created_.length; i++) {
        if (same(created_.items[i].identifier, componentId)) {
            created_.removeAt(i);
            return true;
        }
    }
    return false;
}

CF::ComponentType pcf::PlatformComponentFactory::componentType() noexcept {
    return {identifier_, "@FACTORY_SPD@", CF::ComponentEnumType::PLATFORM_COMPONENT_FACTORY_COMPONENT, this};
}

// ====================================================================== module functions
pcf::PlatformComponentFactory *pcf::factory(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    if (i >= k_tables.count) {
        return nullptr;
    }
    if (g_factory[i] == nullptr) {
        g_factory[i] = new (g_storage[i]) PlatformComponentFactory();
    }
    return g_factory[i];
}

CF::FrameworkStatus pcf::deploy(DeviceManager &manager, Node &node, const FactoryEntry &entry,
                                CF::Status &status) noexcept {
    status = CF::Status::OK;
    const std::size_t i = indexOf(entry.identifier);
    PlatformComponentFactory *f = factory(entry.identifier);
    if (f == nullptr || !same(entry.deviceManager, manager.identifier())) {
        status = CF::Status::INVALID_OBJECT_REFERENCE;
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    if (f->initialized()) {
        return CF::FrameworkStatus::OK;
    }
    wf_sca::ExecParams &params = g_params[i];
    params.~ExecParams();
    new (&params) wf_sca::ExecParams();
    char reference[wf_sca::ObjectReferences::REFERENCE_BYTES] = {};
    if (!platform::registryReference(manager, reference, sizeof reference)) {
        status = CF::Status::INVALID_OBJECT_REFERENCE;
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    (void)params.add(EXEC_COMPONENT_REGISTRY_IOR, reference);   // SCA449 1.
    (void)params.add(EXEC_COMPONENT_IDENTIFIER, entry.identifier);   // SCA449 2.
    status = f->execute(entry, node, params.properties());
    if (status != CF::Status::OK) {
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    g_started[i] = true;
    node.trace("execute", entry.identifier, WF_OK, "platform component factory (COMPONENT_IDENTIFIER, COMPONENT_REGISTRY_IOR)");
    return CF::FrameworkStatus::OK;
}

const CF::Properties *pcf::execParams(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    return i < k_tables.count && g_started[i] ? &g_params[i].properties() : nullptr;
}

CF::Properties pcf::qualifiers(const ComponentEntry &component) noexcept {
    CF::Properties out = {g_qualifier_items, 0, kQualifierCapacity};
    if (isService(component.type)) {   // SCA439 1.: "<usagename>\<type>"
        (void)std::snprintf(g_service_name, sizeof g_service_name, "%s\\%s", component.identifier,
                            component.componentType != nullptr ? component.componentType : "service");
        putString(out, QUALIFIER_SERVICE_NAME, g_service_name);
    } else {   // SCA438 1., and 2. when the DCD makes it part of an aggregate device that is started
        putString(out, QUALIFIER_DEVICE_ID, component.identifier);
        const platform::PlacementEntry *placement = platform::findPlacement(component.identifier);
        if (placement != nullptr && placement->parent != nullptr
            && platform::aggregateReference(placement->parent, g_composite, sizeof g_composite)) {
            putString(out, QUALIFIER_COMPOSITE_DEVICE_IOR, g_composite);
        }
    }
    putFactoryParams(out, component.identifier);   // SCA438 3. / SCA439 2.
    execopts::putSpdQualifiers(out, component.identifier);   // SCA-LAST: SCA226, the SPD stacksize / priority
    return out;
}

CF::Properties pcf::childQualifiers(const char *identifier, const char *composite) noexcept {
    CF::Properties out = {g_qualifier_items, 0, kQualifierCapacity};
    putString(out, QUALIFIER_DEVICE_ID, identifier);   // SCA438 1.
    if (composite != nullptr && std::strlen(composite) < sizeof g_composite) {   // SCA438 2.
        std::memcpy(g_composite, composite, std::strlen(composite) + 1);
        putString(out, QUALIFIER_COMPOSITE_DEVICE_IOR, g_composite);
    }
    putFactoryParams(out, identifier);   // SCA438 3.
    return out;
}

bool pcf::belongsTo(const char *deviceManager, const char *identifier) noexcept {
    const FactoryEntry *e = findEntry(identifier);
    return e != nullptr && same(e->deviceManager, deviceManager);
}

bool pcf::releaseUnregistered(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    PlatformComponentFactory *f = i < k_tables.count ? g_factory[i] : nullptr;
    if (f == nullptr || f->released() || !f->initialized()) {
        return false;
    }
    (void)f->releaseObject();
    return true;
}

}  // namespace framework
}  // namespace wf_sca
"""


def source(fw, factories: list[dict]) -> str:
    from wf.generators.sca.framework.code import c_string
    lines = [f"// PlatformComponentFactory.cpp - the platform component factories of deployment {fw.deployment} of "
             f"model {fw.model}.",
             "//",
             f"// Generated by WaveForge {fw.tool} (SCA backend, framework facade). Do not edit.",
             "// The tables are read from the generated DCDs (componentplacement of",
             f"// {FACTORY_SPD}, componentfactoryref, componentfactoryproperties), the PRFs",
             "// (factoryparam values) and the model (the factoryparam values the image is built with).",
             "// SCA 4.1-aligned, not assessed.",
             '#include "wf_sca/PlatformComponentFactory.hpp"', "",
             "#include <cerrno>", "#include <cfloat>", "#include <cmath>", "#include <cstdint>", "#include <cstdio>",
             "#include <cstdlib>", "#include <cstring>", "#include <new>", "",
             '#include "wf_sca/ExecOptions.hpp"',   # SCA-LAST: STACK_SIZE / PRIORITY qualifiers (SCA226)
             '#include "wf_sca/ExecParams.hpp"', '#include "wf_sca/PlatformDeployment.hpp"', "",
             "using namespace wf_sca::framework;", "", "namespace {", ""]
    for n, f in enumerate(factories):
        names = ", ".join(c_string(c) for c in f["components"]) or "nullptr"
        lines.append(f"const char *const k_components_{n}[] = {{{names}}};")
    if factories:
        lines.append("const pcf::FactoryEntry k_factories[] = {")
        for n, f in enumerate(factories):
            lines.append(f"    {{{c_string(f['identifier'])}, {c_string(f['manager'])}, {c_string(f['descriptor'])}, "
                         f"{c_string(f['on'])}, k_components_{n}, {len(f['components'])}}},")
        lines.append("};")
        tables = "k_factories, sizeof k_factories / sizeof k_factories[0]"
    else:
        lines += ["// No DCD places a platform component factory: the table is empty.",
                  "const pcf::FactoryEntry k_factories[1] = {{nullptr, nullptr, nullptr, nullptr, nullptr, 0}};"]
        tables = "k_factories, 0"
    params = declared_params(fw, factories)
    if params:
        lines += ["// The factoryparam properties of the components the factories create (model kind factoryparam,",
                  "// scalar or string) and the value the process is built with.",
                  "const pcf::FactoryParam k_params[] = {"]
        for p in params:
            lines.append(f"    {{{c_string(p['component'])}, {c_string(p['id'])}, {WF_TYPES[p['type']]}, "
                         f"{p['max_length']}u, {c_string(p['min'])}, {c_string(p['max'])}, {c_string(p['value'])}}},")
        lines.append("};")
        tables += ", k_params, sizeof k_params / sizeof k_params[0]"
    else:
        lines.append("// No component a factory creates has a factoryparam property.")
        tables += ", nullptr, 0"
    values = [v for f in factories for v in f["values"]]
    if values:
        lines += ["// The factoryparam values the DCDs give (componentfactoryproperties, componentproperties, PRF);",
                  "// a struct or sequence value (value null) is in k_value_parts.",
                  "const pcf::QualifierValue k_values[] = {"]
        for v in values:
            text = v["value"] if v.get("kind", "simple") == "simple" else None
            lines.append(f"    {{{c_string(v['component'])}, {c_string(v['id'])}, {c_string(text)}, "
                         f"{c_string(v['source'])}}},")
        lines.append("};")
        tables += ", k_values, sizeof k_values / sizeof k_values[0]"
    else:
        lines.append("// No DCD gives a factoryparam value.")
        tables += ", nullptr, 0"
    # SCA-LAST: the members of the struct and the elements of the sequence factoryparam properties, and
    # of the values the DCDs give them
    parts = [part for p in params for part in p.get("parts", [])]
    owners = [p["id"] for p in params for _part in p.get("parts", [])]
    if parts:
        lines += ["// The members (id \"<property>.<member>\") of each struct factoryparam property and the elements",
                  "// of each sequence factoryparam property (id the property's), with the image's values.",
                  "const pcf::FactoryParamPart k_parts[] = {"]
        for owner, part in zip(owners, parts):
            lines.append(f"    {{{c_string(owner)}, {{{c_string(part['component'])}, {c_string(part['id'])}, "
                         f"{WF_TYPES[part['type']]}, {part['max_length']}u, {c_string(part['min'])}, "
                         f"{c_string(part['max'])}, {c_string(part['value'])}}}}},")
        lines.append("};")
        tables += ", k_parts, sizeof k_parts / sizeof k_parts[0]"
    else:
        lines.append("// No struct or sequence factoryparam property.")
        tables += ", nullptr, 0"
    value_parts = []
    for v in values:
        if v.get("kind") == "struct":
            value_parts += [(v, member, text) for member, text in v["value"]]
        elif v.get("kind") == "sequence":
            value_parts += [(v, None, text) for text in v["value"]]
    if value_parts:
        lines += ["// The members (structref) and elements (simplesequenceref) of the struct and sequence values.",
                  "const pcf::QualifierPart k_value_parts[] = {"]
        for v, member, text in value_parts:
            lines.append(f"    {{{c_string(v['component'])}, {c_string(v['id'])}, {c_string(member)}, "
                         f"{c_string(text)}}},")
        lines.append("};")
        tables += ", k_value_parts, sizeof k_value_parts / sizeof k_value_parts[0]"
    else:
        lines.append("// No DCD gives a struct or sequence factoryparam value.")
        tables += ", nullptr, 0"
    components = [c for f in factories for c in f["components"]]
    most = max([sum(1 for v in values if v["component"] == c) for c in components] + [0])
    composites = max([sum(1 for v in values if v["component"] == c and v.get("kind", "simple") != "simple")
                      for c in components] + [0])
    items = max([sum(1 for v, _m, _t in value_parts if v["component"] == c) for c in components] + [0])
    lines += [f"const pcf::Tables k_tables = {{{tables}}};",
              "// DEVICE_ID or SERVICE_NAME, Composite_DEVICE_IOR, STACK_SIZE and PRIORITY (SCA-LAST, SCA226), and",
              "// the most factoryparam values of one component",
              f"constexpr std::size_t kQualifierCapacity = {4 + most};",
              "// SCA-LAST: the most struct and sequence values of one component, and their members and elements",
              f"constexpr std::size_t kCompositeCapacity = {max(composites, 1)};",
              f"constexpr std::size_t kCompositeItemCapacity = {max(items, 1)};", "", "}  // namespace"]
    return "\n".join(lines) + "\n" + SOURCE.replace("@FACTORY_SPD@", FACTORY_SPD)


def plan(fw, has_code: bool, by_path: dict[str, str], make) -> list:
    if not has_code:
        return []
    return [make("framework/include/wf_sca/PlatformComponentFactory.hpp", HEADER.replace("@TOOL@", fw.tool),
                 "standard:sca"),
            make("framework/src/PlatformComponentFactory.cpp", source(fw, rows(fw, by_path)),
                 f"deployment:{fw.deployment}")]


DEMO_TEXT = r"""
// ---- SCA-REST: the platform component factory of the DCDs (SCA449, SCA438, SCA439, SCA416) ----
namespace screst_pcf {

namespace pcf = wf_sca::framework::pcf;
namespace pd = wf_sca::framework::platform;

pcf::PlatformComponentFactory g_probe;   // a second factory object for the refusals of execute
CF::DataType g_items[3];
char g_reference[wf_sca::ObjectReferences::REFERENCE_BYTES];

// A factoryparam property of a component a factory creates, with values createComponent must refuse
// (generated from the model): another value of its type (not the one the image holds), a value
// outside its range, a text that is not a value of its type (a string: longer than max_length), and a
// CF type that is not its own; and its own CF type with the image's value, which passes.
struct ParamProbe {
    const char *component;
    const char *id;
    const char *other;          // null: the type has no other value in the range
    const char *outside;        // null: no range narrower than the type
    const char *unreadable;
    const char *unreadableWhy;  // the part of the factory's message it is refused with
    CF::PropertyType wrongType;
    CF::PropertyType ownType;
    const char *image;          // the value the image holds
    CF::PropertyType prfType;   // SCA-LAST: the type the PRF declares it with (u64 ulong, i64 long, i8 short)
};
@PARAM_PROBES@
constexpr std::size_t kProbeItems = @PROBE_ITEMS@;
CF::DataType g_probe_items[kProbeItems];

CF::Properties props(const char *id0, const char *v0, const char *id1 = nullptr, const char *v1 = nullptr) {
    const char *ids[2] = {id0, id1};
    const char *values[2] = {v0, v1};
    std::size_t n = 0;
    for (std::size_t i = 0; i < 2; i++) {
        if (ids[i] == nullptr) {
            continue;
        }
        g_items[n] = CF::DataType{};
        g_items[n].id = ids[i];
        g_items[n].type = CF::PropertyType::STRING;
        g_items[n].data = const_cast<char *>(values[i]);
        g_items[n].bytes = std::strlen(values[i]) + 1;
        n++;
    }
    return {g_items, n, 3};
}

bool refused(pcf::PlatformComponentFactory &f, const char *id, const CF::Properties &q) {
    CF::ComponentType out = {};
    return f.createComponent(id, q, out) == CF::FrameworkStatus::CREATE_COMPONENT_FAILURE && out.componentObject == nullptr;
}

// Refused, and for the reason `why` names (a part of the factory's message).
bool refusedFor(pcf::PlatformComponentFactory &f, const char *id, const CF::Properties &q, const char *why) {
    if (!refused(f, id, q)) {
        return false;
    }
    const char *message = f.lastError().message;
    if (message == nullptr || std::strstr(message, why) == nullptr) {
        wf_log("       refused for another reason: %s (expected: %s)", message != nullptr ? message : "-", why);
        return false;
    }
    return true;
}

// A typed value of `type` from its text (the probes' image values), or false.
bool typedValue(CF::PropertyType type, const char *text, CF::DataType &item) {
    char *end = nullptr;
    switch (type) {
    case CF::PropertyType::OCTET: item.value.octet_value = static_cast<std::uint8_t>(std::strtoull(text, &end, 10)); break;
    case CF::PropertyType::USHORT: item.value.ushort_value = static_cast<std::uint16_t>(std::strtoull(text, &end, 10)); break;
    case CF::PropertyType::ULONG: item.value.ulong_value = static_cast<std::uint32_t>(std::strtoull(text, &end, 10)); break;
    case CF::PropertyType::ULONGLONG: item.value.ulonglong_value = std::strtoull(text, &end, 10); break;
    case CF::PropertyType::INT8: item.value.int8_value = static_cast<std::int8_t>(std::strtoll(text, &end, 10)); break;
    case CF::PropertyType::SHORT: item.value.short_value = static_cast<std::int16_t>(std::strtoll(text, &end, 10)); break;
    case CF::PropertyType::LONG: item.value.long_value = static_cast<std::int32_t>(std::strtoll(text, &end, 10)); break;
    case CF::PropertyType::LONGLONG: item.value.longlong_value = std::strtoll(text, &end, 10); break;
    case CF::PropertyType::BOOLEAN: item.value.boolean_value = std::strcmp(text, "true") == 0; return true;
    case CF::PropertyType::FLOAT: item.value.float_value = std::strtof(text, &end); break;
    case CF::PropertyType::DOUBLE: item.value.double_value = std::strtod(text, &end); break;
    case CF::PropertyType::STRING:
        item.data = const_cast<char *>(text);
        item.bytes = std::strlen(text) + 1;
        return true;
    default: return false;
    }
    return end != nullptr && *end == '\0';
}

// A copy of `base` in which qualifier `id` is the STRING `value` (added when `base` has none); with
// `value` null, a typed value of `type` (`typedText`, or zero) instead. `drop`: without qualifier `id`.
CF::Properties variant(const CF::Properties &base, const char *id, const char *value,
                       CF::PropertyType type = CF::PropertyType::STRING, const char *typedText = nullptr,
                       bool drop = false) {
    std::size_t n = 0;
    bool placed = false;
    for (std::size_t i = 0; i <= base.length && n < kProbeItems; i++) {
        const bool last = i == base.length;
        if (last && placed) {
            break;
        }
        if (!last && std::strcmp(base.items[i].id, id) != 0) {
            g_probe_items[n++] = base.items[i];
            continue;
        }
        placed = true;
        if (drop) {
            continue;
        }
        CF::DataType &item = g_probe_items[n++];
        item = CF::DataType{};
        item.id = id;
        if (value != nullptr) {
            item.type = CF::PropertyType::STRING;
            item.data = const_cast<char *>(value);
            item.bytes = std::strlen(value) + 1;
        } else {
            item.type = type;
            if (typedText != nullptr) {
                (void)typedValue(type, typedText, item);
            }
        }
    }
    return {g_probe_items, n, kProbeItems};
}

fw::DeviceManager *managerOf(const char *identifier) {
    for (std::size_t m = 0; m < g_manager_count; m++) {
        if (std::strcmp(g_managers[m]->identifier(), identifier) == 0) {
            return g_managers[m];
        }
    }
    return nullptr;
}

// "id=value (source), ..." of the factoryparam values the DCD gives `component`.
const char *givenValues(const char *component, char *out, std::size_t bytes) {
    out[0] = '\0';
    const pcf::Tables &t = pcf::tables();
    for (std::size_t i = 0; i < t.valueCount; i++) {
        if (std::strcmp(t.values[i].component, component) == 0) {
            std::size_t used = std::strlen(out);
            if (t.values[i].value != nullptr) {
                (void)std::snprintf(out + used, bytes - used, "%s%s=%s (%s)", used ? ", " : "", t.values[i].id,
                                    t.values[i].value, t.values[i].source);
                continue;
            }
            // SCA-LAST: a struct or sequence value, "{member=value, ...}" or "{element, ...}"
            (void)std::snprintf(out + used, bytes - used, "%s%s={", used ? ", " : "", t.values[i].id);
            bool first = true;
            for (std::size_t k = 0; k < t.valuePartCount; k++) {
                const pcf::QualifierPart &part = t.valueParts[k];
                if (std::strcmp(part.component, component) == 0 && std::strcmp(part.id, t.values[i].id) == 0) {
                    used = std::strlen(out);
                    (void)std::snprintf(out + used, bytes - used, "%s%s%s%s", first ? "" : ", ",
                                        part.member != nullptr ? part.member : "", part.member != nullptr ? "=" : "",
                                        part.value);
                    first = false;
                }
            }
            used = std::strlen(out);
            (void)std::snprintf(out + used, bytes - used, "} (%s)", t.values[i].source);
        }
    }
    return out[0] != '\0' ? out : "none";
}

}  // namespace screst_pcf

// The child devices of the board a factory created (SCA438): its refusals.
void screst_factory_children(const wf_sca::framework::pcf::FactoryEntry &e, wf_sca::framework::pcf::PlatformComponentFactory &f) {
    namespace pcf = wf_sca::framework::pcf;
    namespace pd = wf_sca::framework::platform;
    using screst_pcf::refusedFor;
    using screst_pcf::variant;
    const pd::Tables &t = pd::tables();
    for (std::size_t k = 0; k < t.deviceCount; k++) {
        const pd::DeviceEntry &child = t.devices[k];
        if (child.factory == nullptr || std::strcmp(child.factory, e.identifier) != 0 || child.parent == nullptr) {
            continue;
        }
        const bool reference = pd::aggregateReference(child.parent, screst_pcf::g_reference, sizeof screst_pcf::g_reference);
        const CF::Properties right = pcf::childQualifiers(child.identifier, screst_pcf::g_reference);
        const char *id = child.identifier;
        const bool missing = refusedFor(f, id, variant(right, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR, nullptr,
                                                       CF::PropertyType::STRING, nullptr, true), "Composite_DEVICE_IOR missing");
        const bool unknown = refusedFor(f, id, variant(right, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR,
                                                       "wfref:AggregateDevice:nowhere"), "does not name");
        const bool both = refusedFor(f, id, variant(right, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR_ALT, screst_pcf::g_reference),
                                     "both spellings");
        const bool other = refusedFor(f, id, variant(right, pcf::QUALIFIER_DEVICE_ID, "not_this_device"), "DEVICE_ID");
        const bool service = refusedFor(f, id, variant(right, pcf::QUALIFIER_SERVICE_NAME, "x\\y"), "SERVICE_NAME given");
        const bool undeclared = refusedFor(f, id, variant(right, "FACTORY_PARAM_X", "1"), "unknown qualifier");
        const bool twice = refusedFor(f, id, right, "created already");
        step(reference && missing && unknown && both && other && service && undeclared && twice,
             "PlatformComponentFactory(%s).createComponent(%s) refused: no Composite_DEVICE_IOR, unknown aggregate, "
             "both spellings, other DEVICE_ID, SERVICE_NAME, undeclared qualifier; again: created already (SCA438)",
             e.identifier, id);
    }
}

// The factoryparam qualifiers of the components a factory created (SCA438 3., SCA439 2.).
void screst_factory_params(const wf_sca::framework::pcf::FactoryEntry &e, wf_sca::framework::pcf::PlatformComponentFactory &f) {
    namespace pcf = wf_sca::framework::pcf;
    using screst_pcf::refusedFor;
    using screst_pcf::variant;
    for (const screst_pcf::ParamProbe &p : screst_pcf::k_param_probes) {
        if (p.component == nullptr || pcf::entryOf(p.component) != &e) {
            continue;
        }
        const fw::ComponentEntry *c = g_node.findComponent(p.component);
        if (c == nullptr) {
            step(false, "factoryparam %s of %s: no such component", p.id, p.component);
            continue;
        }
        char given[640];   // SCA-LAST: struct and sequence values too
        wf_log("       factoryparam values the DeviceManager passed for %s: %s", p.component,
               screst_pcf::givenValues(p.component, given, sizeof given));
        const CF::Properties base = pcf::qualifiers(*c);
        const bool other = p.other == nullptr
            || refusedFor(f, p.component, variant(base, p.id, p.other), "not the value the static image was built with");
        const bool outside = p.outside == nullptr
            || refusedFor(f, p.component, variant(base, p.id, p.outside), "outside the property's range");
        const bool unreadable = refusedFor(f, p.component, variant(base, p.id, p.unreadable), p.unreadableWhy);
        const bool typed = refusedFor(f, p.component, variant(base, p.id, nullptr, p.wrongType), "another type");
        const bool own = refusedFor(f, p.component, variant(base, p.id, nullptr, p.ownType, p.image), "created already");
        // SCA-LAST: the image's value with the PRF's narrower type, as a DeviceManager converts the DCD's text
        const bool prf = p.prfType == p.ownType
            || refusedFor(f, p.component, variant(base, p.id, nullptr, p.prfType, p.image), "created already");
        if (p.prfType != p.ownType) {
            wf_log("       factoryparam %s=%s typed as the PRF declares it (%s): %s", p.id, p.image,
                   p.prfType == CF::PropertyType::ULONG ? "ulong" : p.prfType == CF::PropertyType::LONG ? "long" : "short",
                   prf ? "accepted" : "refused");
        }
        const bool unknown = refusedFor(f, p.component, variant(base, "FACTORY_PARAM_X", "1"), "unknown qualifier");
        const bool again = refusedFor(f, p.component, base, "created already");
        step(other && outside && unreadable && typed && own && prf && unknown && again,
             "PlatformComponentFactory(%s).createComponent(%s) factoryparam %s=%s: refused %s (other value), %s "
             "(out of range), unreadable, other CF type, undeclared; typed / DCD value: created already",
             e.identifier, p.component, p.id, p.image, p.other != nullptr ? p.other : "-",
             p.outside != nullptr ? p.outside : "-");
    }
}

// SCA-LAST: the struct (structref) and sequence (simplesequenceref) factoryparam qualifiers: the DCD's
// value passes the checks (the component is created already), other values are refused for their reason.
namespace scalast_pcf {

// A struct or sequence factoryparam property of a component a factory creates (generated from the
// model): `other` a value for its first member or element that the image does not hold (null: none),
// `maxCount` the sequence's max_count (0: a struct, or too many elements to probe).
struct CompositeProbe {
    const char *component;
    const char *id;
    bool structure;
    const char *other;
    std::size_t maxCount;
};
@COMPOSITE_PROBES@
constexpr std::size_t kCompositeProbeItems = @COMPOSITE_ITEMS@;
CF::DataType g_value_items[kCompositeProbeItems];
CF::Properties g_value;
CF::DataType g_qualifiers[screst_pcf::kProbeItems];

// `base` with qualifier `id` of type `type` over `value` (null: no data).
CF::Properties withValue(const CF::Properties &base, const char *id, CF::PropertyType type, const CF::Properties *value) {
    std::size_t n = 0;
    for (std::size_t i = 0; i < base.length && n < screst_pcf::kProbeItems; i++) {
        g_qualifiers[n] = base.items[i];
        if (std::strcmp(base.items[i].id, id) == 0) {
            g_qualifiers[n].type = type;
            g_qualifiers[n].data = const_cast<CF::Properties *>(value);
            g_qualifiers[n].bytes = value != nullptr ? sizeof *value : 0;
        }
        n++;
    }
    return {g_qualifiers, n, screst_pcf::kProbeItems};
}

enum class Change { OTHER, FEWER, MORE };

// A copy of `image` changed: OTHER, the first item is `p.other`; FEWER, without the last item; MORE, a
// struct with a member id it does not have, a sequence of max_count + 1 elements.
const CF::Properties *changed(const CF::Properties &image, const CompositeProbe &p, Change change) {
    std::size_t n = 0;
    const std::size_t count = change == Change::MORE && !p.structure ? p.maxCount + 1 : image.length;
    for (std::size_t i = 0; i < count && n < kCompositeProbeItems && image.length != 0; i++) {
        g_value_items[n++] = image.items[i % image.length];
    }
    if (change == Change::OTHER && n != 0) {
        g_value_items[0].type = CF::PropertyType::STRING;
        g_value_items[0].data = const_cast<char *>(p.other);
        g_value_items[0].bytes = std::strlen(p.other) + 1;
    } else if (change == Change::FEWER && n != 0) {
        n--;
    } else if (change == Change::MORE && p.structure && n != 0) {
        g_value_items[0].id = "no_such_member";
    }
    g_value = {g_value_items, n, kCompositeProbeItems};
    return &g_value;
}

// "{member=value, ...}" or "{element, ...}" of a value of STRING items.
const char *text(const CF::Properties &value, bool structure, char *out, std::size_t bytes) {
    (void)std::snprintf(out, bytes, "{");
    for (std::size_t i = 0; i < value.length; i++) {
        const std::size_t used = std::strlen(out);
        const CF::DataType &item = value.items[i];
        (void)std::snprintf(out + used, bytes - used, "%s%s%s%s", i != 0 ? ", " : "", structure ? item.id : "",
                            structure ? "=" : "", item.type == CF::PropertyType::STRING && item.data != nullptr
                                ? static_cast<const char *>(item.data) : "?");
    }
    const std::size_t used = std::strlen(out);
    (void)std::snprintf(out + used, bytes - used, "}");
    return out;
}

}  // namespace scalast_pcf

void scalast_factory_composites(const wf_sca::framework::pcf::FactoryEntry &e, wf_sca::framework::pcf::PlatformComponentFactory &f) {
    namespace pcf = wf_sca::framework::pcf;
    namespace sp = scalast_pcf;
    using screst_pcf::refusedFor;
    for (const sp::CompositeProbe &p : sp::k_composite_probes) {
        if (p.component == nullptr || pcf::entryOf(p.component) != &e) {
            continue;
        }
        const fw::ComponentEntry *c = g_node.findComponent(p.component);
        const CF::Properties base = c != nullptr ? pcf::qualifiers(*c) : CF::Properties{};
        const CF::DataType *given = nullptr;
        for (std::size_t i = 0; i < base.length; i++) {
            given = std::strcmp(base.items[i].id, p.id) == 0 ? &base.items[i] : given;
        }
        const CF::PropertyType type = p.structure ? CF::PropertyType::STRUCT : CF::PropertyType::SEQUENCE;
        if (given == nullptr || given->type != type || given->data == nullptr) {
            step(false, "factoryparam %s of %s: the DeviceManager passed no %s value", p.id, p.component,
                 p.structure ? "struct" : "sequence");
            continue;
        }
        const CF::Properties &image = *static_cast<const CF::Properties *>(given->data);
        char shown[160];
        (void)sp::text(image, p.structure, shown, sizeof shown);
        const bool other = p.other == nullptr || refusedFor(f, p.component,
            sp::withValue(base, p.id, type, sp::changed(image, p, sp::Change::OTHER)), "not the value the static image");
        const bool fewer = refusedFor(f, p.component, sp::withValue(base, p.id, type, sp::changed(image, p, sp::Change::FEWER)),
                                      p.structure ? "a member of the struct is missing" : "another number of elements");
        const bool more = (!p.structure && p.maxCount == 0) || refusedFor(f, p.component,
            sp::withValue(base, p.id, type, sp::changed(image, p, sp::Change::MORE)),
            p.structure ? "not a member of the struct" : "more elements than the property's max_count");
        const bool typed = refusedFor(f, p.component, sp::withValue(base, p.id, CF::PropertyType::ULONG, nullptr),
                                      "another type");
        const bool again = refusedFor(f, p.component, base, "created already");
        char changedText[96] = "-";
        if (p.other != nullptr) {
            (void)std::snprintf(changedText, sizeof changedText, "%s%s%s (other value)",
                                p.structure ? image.items[0].id : "first element ", p.structure ? "=" : "", p.other);
        }
        // a short step title, the values and refusals on the detail lines below it
        step(other && fewer && more && typed && again, "createComponent(%s) %s factoryparam %s (%s)", p.component,
             p.structure ? "struct" : "sequence", p.id, p.structure ? "structref" : "simplesequenceref");
        wf_log("       PlatformComponentFactory(%s): DCD value %s=%s: created already", e.identifier, p.id, shown);
        wf_log("       refused: %s, %s, %s, other CF type", changedText,
               p.structure ? "a member missing" : "one element fewer",
               p.structure ? "an unknown member" : (p.maxCount != 0 ? "max_count + 1 elements" : "-"));
    }
}

// After the DeviceManagers registered their components: each factory was started with its execute
// parameters, registered, and created the components that name it; then its refusals.
void screst_factories() {
    namespace pcf = wf_sca::framework::pcf;
    using screst_pcf::props;
    using screst_pcf::refused;
    const pcf::Tables &t = pcf::tables();
    if (t.count == 0) {
        step(true, "DCDs: no platform component factory (no device or service of this process)");
        return;
    }
    for (std::size_t i = 0; i < t.count; i++) {
        const pcf::FactoryEntry &e = t.factories[i];
        pcf::PlatformComponentFactory *f = pcf::factory(e.identifier);
        fw::DeviceManager *manager = screst_pcf::managerOf(e.deviceManager);
        const CF::Properties *params = pcf::execParams(e.identifier);
        bool registered = false;
        if (manager != nullptr) {
            const CF::ComponentSequence deployed = manager->deployedComponents();
            for (std::size_t k = 0; k < deployed.length; k++) {
                registered = registered || (std::strcmp(deployed.items[k].identifier, e.identifier) == 0
                    && deployed.items[k].type == CF::ComponentEnumType::PLATFORM_COMPONENT_FACTORY_COMPONENT
                    && deployed.items[k].componentObject == static_cast<void *>(f));
            }
        }
        const bool ok = f != nullptr && manager != nullptr && params != nullptr && params->length == 2 && registered
            && f->initialized() && std::strcmp(f->identifier(), e.identifier) == 0 && f->manager() == manager;
        step(ok, "DeviceManager(%s) deploys PlatformComponentFactory %s with COMPONENT_IDENTIFIER and "
             "COMPONENT_REGISTRY_IOR -> identifier %s, registered as PLATFORM_COMPONENT_FACTORY_COMPONENT",
             manager != nullptr ? manager->label() : "?", e.identifier, f != nullptr ? f->identifier() : "?");
        if (f == nullptr || manager == nullptr) {
            continue;
        }
        char names[200] = "";
        const CF::ComponentSequence created = f->createdComponents();
        for (std::size_t k = 0; k < created.length; k++) {
            const std::size_t used = std::strlen(names);
            (void)std::snprintf(names + used, sizeof names - used, "%s%s", k ? ", " : "", created.items[k].identifier);
        }
        step(created.length == e.componentCount && e.componentCount > 0,
             "PlatformComponentFactory(%s) created %u of %u component(s) its componentfactoryrefs name (board's "
             "child at deployPlatformDevices, the model's at registerDevice): %s",
             e.identifier, static_cast<unsigned>(created.length), static_cast<unsigned>(e.componentCount), names);

        screst_factory_children(e, *f);   // SCA438 2.: Composite_DEVICE_IOR

        // createComponent refusals on the running factory
        const char *device = nullptr;
        const char *service = nullptr;
        const char *application = nullptr;
        const fw::Deployment &d = fw::deployment();
        for (std::size_t k = 0; k < d.componentCount; k++) {
            const fw::ComponentEntry &c = d.components[k];
            if (device == nullptr && c.type == CF::ComponentEnumType::DEVICE_COMPONENT && pcf::entryOf(c.identifier) == &e) {
                device = c.identifier;
            }
            if (service == nullptr && c.type != CF::ComponentEnumType::DEVICE_COMPONENT && c.deviceManager != nullptr
                && pcf::entryOf(c.identifier) == &e) {
                service = c.identifier;
            }
            if (application == nullptr && c.deviceManager == nullptr) {
                application = c.identifier;
            }
        }
        if (device != nullptr) {
            const bool sca416 = application == nullptr || refused(*f, application, props(pcf::QUALIFIER_DEVICE_ID, application));
            const bool none = refused(*f, device, props(nullptr, nullptr));
            const bool wrong = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, "not_this_device"));
            const bool undefined = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device, "FACTORY_PARAM_X", "1"));
            const bool composite = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device,
                                                              pcf::QUALIFIER_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:x"));
            const bool doubled = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device, pcf::QUALIFIER_DEVICE_ID, device));
            const bool twice = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device));
            const bool unknown = refused(*f, "no_such_component", props(pcf::QUALIFIER_DEVICE_ID, "no_such_component"));
            step(sca416 && none && wrong && undefined && composite && doubled && twice && unknown
                     && f->createdComponents().length == e.componentCount,
                 "PlatformComponentFactory(%s).createComponent refused: application component %s (SCA416); %s "
                 "without DEVICE_ID, other DEVICE_ID, undefined qualifier, composite reference, DEVICE_ID twice, "
                 "second time; unknown id", e.identifier,
                 application != nullptr ? application : "-", device);
        }

        screst_factory_params(e, *f);   // SCA438 3. / SCA439 2.: factoryparam qualifiers
        scalast_factory_composites(e, *f);   // SCA-LAST: struct and sequence factoryparam qualifiers

        if (service != nullptr) {   // SCA439: SERVICE_NAME "<usagename>\<type>"
            char other[96];
            (void)std::snprintf(other, sizeof other, "not_%s\\type", service);
            const bool none = refused(*f, service, props(nullptr, nullptr));
            const bool plain = refused(*f, service, props(pcf::QUALIFIER_SERVICE_NAME, service));
            const bool wrong = refused(*f, service, props(pcf::QUALIFIER_SERVICE_NAME, other));
            const bool device_id = refused(*f, service, props(pcf::QUALIFIER_DEVICE_ID, service));
            const CF::Properties right = pcf::qualifiers(*g_node.findComponent(service));
            const bool with_device = screst_pcf::refusedFor(*f, service, screst_pcf::variant(right, pcf::QUALIFIER_DEVICE_ID,
                                                                                               service),
                                                            "a device qualifier given for a service");
            step(none && plain && wrong && device_id && with_device && f->createdComponents().length == e.componentCount,
                 "PlatformComponentFactory(%s).createComponent(%s) refused: without SERVICE_NAME, SERVICE_NAME "
                 "without \\<type>, another usagename, DEVICE_ID only, SERVICE_NAME with DEVICE_ID (SCA439)",
                 e.identifier, service);
        }

        // execute refusals on a second factory object
        pcf::PlatformComponentFactory &probe = screst_pcf::g_probe;
        const bool before = refused(probe, device != nullptr ? device : "x", props(pcf::QUALIFIER_DEVICE_ID, "x"));
        const bool no_id = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_REGISTRY_IOR, "x"))
            == CF::Status::EXECUTE_FAIL;
        const bool empty_id = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, ""))
            == CF::Status::EXECUTE_FAIL;
        const bool bad_registry = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, "probe_factory",
                                                                 pcf::EXEC_COMPONENT_REGISTRY_IOR,
                                                                 "wfref:ComponentRegistry:nowhere"))
            == CF::Status::INVALID_OBJECT_REFERENCE;
        const bool again = f->execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, e.identifier))
            == CF::Status::EXECUTE_FAIL;
        const bool reference = wf_sca::framework::platform::registryReference(*manager, screst_pcf::g_reference,
                                                                               sizeof screst_pcf::g_reference);
        const CF::Status taken = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, e.identifier,
                                                                pcf::EXEC_COMPONENT_REGISTRY_IOR, screst_pcf::g_reference));
        step(before && no_id && empty_id && bad_registry && again && reference && taken == CF::Status::INVALID_STATE
                 && probe.released(),
             "PlatformComponentFactory.execute refused: no COMPONENT_IDENTIFIER / empty -> EXECUTE_FAIL, unknown "
             "COMPONENT_REGISTRY_IOR -> INVALID_OBJECT_REFERENCE, started twice -> EXECUTE_FAIL, identifier "
             "registered already -> %s (released again)", CF::to_string(taken));
    }
}

// After DeviceManager::shutdown: every factory was released and unregistered; it creates nothing more.
void screst_factories_released() {
    namespace pcf = wf_sca::framework::pcf;
    const pcf::Tables &t = pcf::tables();
    for (std::size_t i = 0; i < t.count; i++) {
        pcf::PlatformComponentFactory *f = pcf::factory(t.factories[i].identifier);
        CF::ComponentType out = {};
        const bool closed = f != nullptr && f->released() && f->manager() == nullptr
            && f->createdComponents().length == 0
            && f->createComponent(t.factories[i].components[0], screst_pcf::props(pcf::QUALIFIER_DEVICE_ID,
                                                                                  t.factories[i].components[0]), out)
                == CF::FrameworkStatus::CREATE_COMPONENT_FAILURE;
        step(closed, "PlatformComponentFactory(%s) released by DeviceManager shutdown: unregistered, "
             "createComponent refused", t.factories[i].identifier);
    }
}
"""


CF_TYPES = {"u8": "OCTET", "u16": "USHORT", "u32": "ULONG", "u64": "ULONGLONG", "i8": "INT8", "i16": "SHORT",
            "i32": "LONG", "i64": "LONGLONG", "bool": "BOOLEAN", "f32": "FLOAT", "f64": "DOUBLE", "string": "STRING"}


def param_probe(inst_id: str, prop: dict) -> dict:
    """Values createComponent must refuse for one factoryparam property (the demo's checks): another
    value of its type in its range, one outside its range, a text that is not a value of its type (a
    string: one character over max_length), and a CF type that is not its own."""
    from wf.generators.sca.common import format_value
    t, v, rng = prop["type"], prop["value"], prop.get("range") or {}
    probe = {"component": inst_id, "id": prop["id"], "image": format_value(t, v), "own": CF_TYPES[t],
             "wrong": "DOUBLE" if t != "f64" else "LONG", "unreadable": "x",
             "why": "not a value of the property's type", "other": None, "outside": None}
    # SCA-LAST: the PRF's type when it is narrower (u64 ulong, i64 long, i8 short) and holds the value
    from wf.generators.sca.common import prf_fits
    narrower = {"u64": "ULONG", "i64": "LONG", "i8": "SHORT"}
    probe["prf"] = narrower[t] if t in narrower and prf_fits(t, v) else CF_TYPES[t]
    if t == "string":
        most = prop.get("max_length", 0)
        probe.update(unreadable="y" * (most + 1), why="longer than the property's max_length", wrong="ULONG")
        if len(v) < most:
            probe["other"] = v + "x"
        elif v:
            probe["other"] = ("y" if v[0] != "y" else "z") + v[1:]
    elif t == "bool":
        probe.update(other=format_value(t, not v), unreadable="maybe")
    elif t in TYPE_LIMITS:
        lo, hi = TYPE_LIMITS[t]
        rlo, rhi = max(lo, int(rng.get("min", lo))), min(hi, int(rng.get("max", hi)))
        probe["other"] = next((format_value(t, c) for c in (v + 1, v - 1) if rlo <= c <= rhi), None)
        if "max" in rng and int(rng["max"]) < hi:
            probe["outside"] = format_value(t, int(rng["max"]) + 1)
        elif "min" in rng and int(rng["min"]) > lo:
            probe["outside"] = format_value(t, int(rng["min"]) - 1)
    else:   # f32, f64
        rlo, rhi = rng.get("min"), rng.get("max")
        probe["other"] = next((format_value(t, c) for c in (v + 1.0, v - 1.0)
                               if (rlo is None or c >= rlo) and (rhi is None or c <= rhi)), None)
        if rhi is not None:
            probe["outside"] = format_value(t, rhi + 1.0)
        elif rlo is not None:
            probe["outside"] = format_value(t, rlo - 1.0)
    return probe


def param_probes(fw) -> list[dict]:
    from wf.generators.sca.common import property_kinds
    out = []
    for domain in factory_domains(fw.view):
        for inst in deployed_by_factory(fw.view, domain):
            out += [param_probe(inst["id"], p) for p in inst.get("properties", [])
                    if p["type"] in PARAM_TYPES and "factoryparam" in property_kinds(p)]
    return out


def _scalar_table(probes: list[dict]) -> str:
    from wf.generators.sca.framework.code import c_string
    rows = [f"    {{{c_string(p['component'])}, {c_string(p['id'])}, {c_string(p['other'])}, {c_string(p['outside'])}, "
            f"{c_string(p['unreadable'])}, {c_string(p['why'])}, CF::PropertyType::{p['wrong']}, "
            f"CF::PropertyType::{p['own']}, {c_string(p['image'])}, CF::PropertyType::{p['prf']}}}," for p in probes]
    return ("const ParamProbe k_param_probes[] = {\n" + "\n".join(rows) + "\n};" if rows else
            "const ParamProbe k_param_probes[1] = {{nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, "
            "CF::PropertyType::STRING, CF::PropertyType::STRING, nullptr, CF::PropertyType::STRING}};"
            "   // no factoryparam property")


def demo_text(fw) -> str:
    """DEMO_TEXT with the factoryparam probes of this deployment."""
    from wf.generators.sca.framework.code import c_string
    probes = param_probes(fw)
    # SCA-LAST: the factoryparam values of one component, struct and sequence ones too, and 2 more for
    # STACK_SIZE and PRIORITY in the qualifiers a probe starts from
    from wf.generators.sca.common import property_kinds
    instances = [i for d in factory_domains(fw.view) for i in deployed_by_factory(fw.view, d)]
    most = max([sum(1 for p in i.get("properties", []) if "factoryparam" in property_kinds(p)) for i in instances]
               + [sum(1 for p in probes if p["component"] == c) for c in {p["component"] for p in probes}] + [0])
    composites = composite_probes(fw)
    rows = [f"    {{{c_string(p['component'])}, {c_string(p['id'])}, {'true' if p['structure'] else 'false'}, "
            f"{c_string(p['other'])}, {p['max_count']}u}}," for p in composites]
    table = ("const CompositeProbe k_composite_probes[] = {\n" + "\n".join(rows) + "\n};" if rows else
             "const CompositeProbe k_composite_probes[1] = {{nullptr, nullptr, false, nullptr, 0u}};   "
             "// no struct or sequence factoryparam property")
    items = max([p["items"] for p in composites] + [1])
    return (DEMO_TEXT.replace("@PARAM_PROBES@", _scalar_table(probes))
            .replace("@PROBE_ITEMS@", str(5 + most)).replace("@COMPOSITE_PROBES@", table)
            .replace("@COMPOSITE_ITEMS@", str(items)))


# SCA-LAST: a sequence with more elements than this is not probed with max_count + 1 elements
COMPOSITE_PROBE_MOST = 64


def composite_probes(fw) -> list[dict]:
    """The struct and sequence factoryparam properties the DCD passes (structref, simplesequenceref):
    another value for the first member or element, the sequence's max_count, the items a probe needs."""
    out = []
    for domain in factory_domains(fw.view):
        for inst in deployed_by_factory(fw.view, domain):
            passed, _kept = factoryparams(inst)
            for p in passed:
                if p["type"] == "struct":
                    first = p["fields"][0]
                    other = param_probe(inst["id"], {**first, "id": f"{p['id']}.{first['id']}",
                                                     "value": p["value"][first["id"]]})["other"]
                    out.append({"component": inst["id"], "id": p["id"], "structure": True, "other": other,
                                "max_count": 0, "items": len(p["fields"])})
                elif p["type"] == "sequence":
                    other = param_probe(inst["id"], {"id": p["id"], "type": p["elem"], "value": p["value"][0],
                                                     "range": p.get("range"),
                                                     "max_length": p.get("max_length", 0)})["other"]
                    most = p["max_count"] if p["max_count"] < COMPOSITE_PROBE_MOST else 0
                    out.append({"component": inst["id"], "id": p["id"], "structure": False, "other": other,
                                "max_count": most, "items": max(len(p["value"]), most + 1)})
    return out


def library_sources(fw) -> list[str]:
    return ["  src/PlatformComponentFactory.cpp"] if fw.process is not None else []
