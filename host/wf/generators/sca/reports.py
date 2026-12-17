"""Human-readable SCA output: README, mapping with the coverage checklist, platform note
and the traceability starter."""
from __future__ import annotations

import csv
import io

from wf.artifacts import Artifact
from wf.generators.sca.common import (CF_DEVICE_DECLARED, CF_DEVICE_SUPPORTED, CF_SUPPORTED, COMPONENT_TYPE,
                                      DRAFT_LABEL, EXTERNAL_DEVICE_MANAGER_SPD, EXTERNAL_DOMAIN_MANAGER_NAME,
                                      PORT_TYPES, PRF_SIMPLE_TYPES, SCALARS, STATUS_LINE, View, format_value,
                                      is_allocation, is_configurable, md_table, property_kinds)

BACKEND = "sca"

# The one sentence that names what is not claimed. Tests whitelist it by exact text.
NOT_CLAIMED = "Nothing in this directory is SCA compliant, conformant or certified."

TRACE_COLUMNS = ["family", "capability", "sca_interface_or_descriptor", "applies_to", "realised_by",
                 "responsibility", "official_tag", "applicability", "status", "evidence"]

COVERAGE_STATES = ("Supported", "Partial", "Draft", "Not supported")

# SCA-FINAL (S-10): the list of the Appendix C declarations (wf.generators.sca.appendix_c, written after
# the framework IDL; the name is repeated here so that this module does not import it).
APPENDIX_C_FILE = "appendix_c_coverage.md"


def _art(name: str, lines: list[str] | str, origin: str) -> Artifact:
    content = lines if isinstance(lines, str) else "\n".join(lines) + "\n"
    return Artifact(path=f"gen/sca/{name}", content=content, backend=BACKEND, origin=origin)


def has_framework(view: View) -> bool:
    return bool(getattr(view, "framework_files", False))


def type_text(prop: dict) -> str:
    """The SCA-side type of a property, in words."""
    ptype = prop["type"]
    if ptype == "string":
        return f"string, at most {prop['max_length']} characters"
    if ptype == "struct":
        return "struct of " + ", ".join(f"{f['id']}: {PRF_SIMPLE_TYPES[f['type']]}" for f in prop["fields"])
    if ptype == "sequence":
        return f"sequence of {PRF_SIMPLE_TYPES[prop['elem']]}, at most {prop['max_count']}"
    return PRF_SIMPLE_TYPES[ptype]


def _status_block(view: View) -> list[str]:
    lines = [
        "## Status and limits",
        "",
        f"{NOT_CLAIMED} The output is SCA 4.1-aligned: it is shaped after SCA 4.1 so that an "
        "assessment can start from it, and no assessment has taken place.",
        "",
        "- Descriptors were validated against the DTD text of the official SCA 4.1 release (Appendix D-1) and "
        "the CF IDL was compared with its Appendix C IDL, as reconstructed from the release's PDF files by "
        "`third_party/import_sca41_official.sh`; requirement ids in `traceability.csv` come from the "
        f"specification. No assessment has taken place: the output is {DRAFT_LABEL}.",
        "- The transports between components are WaveForge native transports. They are not a "
        "standardised SCA transfer mechanism. The SCA interfaces are C++ classes that are called in-process; "
        "no ORB is involved in this directory.",
        "- The base application and base device interfaces are implemented by generated adapters over the "
        "runtime's application manager (`wf_app`). The core framework interfaces (device manager, domain "
        "manager, application factory, registries, file system) exist only as the in-process facade under "
        "`framework/`, when that directory is present; it is not a core framework product.",
        "- No Application Environment Profile check of the component code has been done. Log service, "
        "event service and naming service are not provided.",
        "- A statement about SCA can only follow an independent assessment against the official "
        "requirements, on a real operating environment.",
    ]
    if view.ir["board"]["qualification"] == "illustrative":
        lines.append(f"- Board pack `{view.board}` is illustrative. Nothing generated for it has run on hardware.")
    if view.standard.get("version") not in (None, "4.1"):
        lines.append(f"- The model asks for SCA version {view.standard.get('version')}. This backend only "
                     "knows the 4.1 domain profile and writes that.")
    return lines


# ---------------------------------------------------------------------------- README
def _describe(path: str, view: View) -> str:
    name = path[len("gen/sca/"):]
    if name.endswith(".spd.xml"):
        return "Software Package Descriptor: identity, implementations, references to the SCD and PRF, devices used"
    if name.endswith(".scd.xml"):
        return "Software Component Descriptor: component type, supported interfaces, ports"
    if name.endswith(".prf.xml"):
        return "Properties Descriptor: simple, simplesequence and struct properties with kinds, units and ranges"
    if name.endswith(".sad.xml"):
        return "Software Assembly Descriptor: application instances, assembly controller, connections"
    if name.endswith(".dcd.xml"):
        return "Device Configuration Descriptor: device and service instances and FPGA proxies of one CPU domain"
    fixed = {
        "idl/CF_base.idl": "Base application interfaces in IDL (module CF); transcribed, not the official file",
        "idl/CF_device.idl": "Base device interfaces in IDL (module CF); transcribed, not the official file",
        "idl/CF_file.idl": "`CF::File` and `CF::FileSystem` in IDL, which `CF_device.idl` uses; transcribed, not the official file",
        "idl/CF_application.idl": "`CF::ApplicationManager` in IDL; transcribed, not the official file",
        f"idl/{view.model}.components.idl": "One IDL interface per component, inheriting the six base application interfaces",
        f"idl/{view.model}.devices.idl": "One IDL interface per device component, adding the base device interfaces",
        "include/CF/CF.hpp": "The base application interfaces as heap-free, exception-free C++ abstract classes, "
                             "and the SCA exception types",
        "include/CF/CFDevice.hpp": "The base device interfaces as C++ abstract classes",
        "include/CF/CFApplication.hpp": "`CF::ApplicationManager` as a C++ abstract class",
        "include/wf_sca/Resource.hpp": "`wf_sca::Resource`: the base application interfaces over `wf_app`",
        "include/wf_sca/Device.hpp": "`wf_sca::Device`: the base device interfaces over `wf_app`",
        "include/wf_sca/ApplicationManager.hpp": "`wf_sca::ApplicationManager`: the whole assembly as one SCA object",
        "include/wf_sca/Raising.hpp": "Header-only wrappers that raise the SCA exceptions as C++ exceptions",
        "src/Resource.cpp": "Implementation of `wf_sca::Resource`",
        "src/Device.cpp": "Implementation of `wf_sca::Device`",
        "src/ApplicationManager.cpp": "Implementation of `wf_sca::ApplicationManager`",
        "CMakeLists.txt": "Static library target `wf_sca_adapters` (needs target `wf_runtime`)",
        "sca_mapping.md": "How the model maps to SCA, the coverage checklist, per-instance tables, status and limits",
        "platform.md": "How RTOS and FPGA parts are represented",
        "traceability.csv": "Requirements-traceability starter, keyed by capability family",
        "traceability.md": "How to fill the traceability matrix",
        "README.md": "This file",
        APPENDIX_C_FILE: "Every declaration of the official SCA 4.1 Appendix C IDL: generated (with its file) or not "
                         "generated (with the reason), and the WaveForge composites",   # SCA-FINAL (S-10)
    }
    if name in fixed:
        return fixed[name]
    if name.startswith("idl/"):
        base = name[len("idl/"):-len(".idl")]
        if base in view.source_interfaces:
            return "IDL of one request/reply or operations interface: one IDL interface with its operations"
        return "IDL of one push interface: the message struct and a one-operation interface"
    if name.startswith("processes/") and name.endswith("_sca.hpp"):
        return f"`{name.split('/')[1]}_ScaAssembly`: the adapters of every component of this process and its application manager"
    if name.startswith("processes/"):
        return f"Implementation of `{name.split('/')[1]}_ScaAssembly`"
    if name.endswith("_sca.hpp"):
        comp = view.components[name.split("/")[1]]
        extra = {"device": f" and `{comp['id']}_Device`", "service": f" and `{comp['id']}_Service`"}.get(comp["kind"], "")
        return f"`{comp['id']}_Resource`{extra}: SCA-facing adapter of this software component"
    if name.endswith("_sca.cpp"):
        return f"Port, connection and typed-property code of `{name.split('/')[1]}_Resource`"
    return ""


def _cpp_scalar(ptype: str, value) -> str:
    text = format_value(ptype, value)
    if ptype == "f32":
        return (text if any(c in text for c in ".e") else text + ".0") + "f"
    if ptype in ("u32", "u64"):
        return text + "u"
    return text


def _cpp_string(text) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _usage(view: View) -> list[str]:
    """A short, model-specific example of driving the components of one process through the adapters."""
    sw = view.software_components()
    if not sw:
        return []
    process = next((view.host_process[i["id"]] for i in view.ir["instances"]
                    if not view.is_fpga(i) and view.host_process[i["id"]]), None)
    if process is None:
        return []
    members = [i for i in view.ir["instances"] if not view.is_fpga(i) and view.host_process[i["id"]] == process]
    code = [
        "```cpp",
        f'#include "{process}_sca.hpp"   // gen/sca/processes/{process}',
        'extern "C" {',
        f'#include "assembly.h"          // gen/processes/{process}: declares wf_assembly_app and wf_assembly_wire()',
        "}",
        "",
        f"static {process}_ScaAssembly sca(wf_assembly_app);   // static storage; no dynamic memory",
        "",
        "void drive() {",
        "    CF::Status status = CF::Status::OK;",
        "    CF::ApplicationManager &application = sca.manager();",
        "    status = application.initialize();               // LifeCycle::initialize of every component",
    ]
    shown = set()
    for inst in members:
        comp = view.components[inst["component"]]
        for prop in comp["properties"]:
            if not is_configurable(prop) or prop["type"] in shown:
                continue
            value = next(p["value"] for p in inst["properties"] if p["id"] == prop["id"])
            call = f"sca.get_{inst['id']}().configure_{prop['id']}"
            if prop["type"] == "string":
                code.append(f"    status = {call}({_cpp_string(value)});   // PropertySet::configure, string")
                shown.add("string")
            elif prop["type"] == "struct":
                code.append(f"    {comp['id']}_Resource::{prop['id']}_t {prop['id']} = {{}};")
                for f in prop["fields"]:
                    if f["type"] != "string":
                        code.append(f"    {prop['id']}.{f['id']} = {_cpp_scalar(f['type'], value[f['id']])};")
                        break
                code.append(f"    status = {call}({prop['id']});   // PropertySet::configure, struct")
                shown.add("struct")
            elif prop["type"] == "sequence":
                items = ", ".join(_cpp_scalar(prop["elem"], v) for v in value) or "0"
                code.append(f"    const {SCALARS[prop['elem']][4]} {prop['id']}[] = {{{items}}};")
                code.append(f"    status = {call}({prop['id']}, {len(value)});   // PropertySet::configure, sequence")
                shown.add("sequence")
            elif "scalar" not in shown:
                code.append(f"    status = {call}({_cpp_scalar(prop['type'], value)});   // PropertySet::configure")
                shown.add("scalar")
                shown.add(prop["type"])
    conn = next((c for c in view.sca_connections()
                 if view.host_process.get(c["from"]["instance"]) == process and not view.is_fpga(view.instances[c["from"]["instance"]])), None)
    code.append("    status = application.start();                    // ControllableInterface::start")
    if conn:
        user = conn["from"]["instance"]
        code += [
            "",
            f"    // PortAccessor of {user}: disconnect and connect the model's connection {conn['id']}.",
            f'    const CF::PortAccessor::ConnectionIdType link = {{"{conn["id"]}", "{conn["from"]["port"]}"}};   // connection, port',
            "    const CF::PortAccessor::Disconnections off = {&link, 1};",
            f"    status = sca.get_{user}().disconnectPorts(off);   // sends on it are now refused and counted",
            "    CF::PortAccessor::ConnectionType entry = {link, {nullptr, nullptr, nullptr}};",
            "    const CF::PortAccessor::Connections on = {&entry, 1, 1};",
            f"    status = sca.get_{user}().connectUsesPorts(on);",
        ]
    dev = next((i for i in members if i["kind"] == "device"), None)
    if dev:
        comp = view.components[dev["component"]]
        alloc = next((p for p in comp["properties"] if is_allocation(p)), None)
        code += ["", f"    // Base device interfaces of {dev['id']}."]
        if alloc:
            code += ["    bool allocated = false;",
                     f"    status = sca.get_{dev['id']}().allocate_{alloc['id']}(1, allocated);   // CapacityManagement::allocateCapacity",
                     f"    CF::UsageType usage = sca.get_{dev['id']}().usageState();   // ACTIVE or BUSY now",
                     f"    status = sca.get_{dev['id']}().deallocate_{alloc['id']}(1);",
                     "    (void)usage;"]
        else:
            code.append(f"    CF::UsageType usage = sca.get_{dev['id']}().usageState(); (void)usage;")
    code += [
        "",
        "    status = application.stop();                     // ControllableInterface::stop",
        "    status = application.releaseObject();            // LifeCycle::releaseObject",
        "    (void)status;",
        "}",
        "```",
    ]
    return [
        "",
        "### Using the adapters",
        "",
        f"Process `{process}` (`{view.executable(process)}`), in a C++ file linked into that executable or into a "
        "test program built from the same generated assembly. Call `wf_assembly_wire()` (or let the generated "
        "`wf_main` do it) before the first operation:",
        "",
        *code,
        "",
        "`wf_assembly_app` and `assembly.h` come from the native backend's output. Every operation returns a "
        "`CF::Status`; `CF::to_string(status)` gives its name. "
        "`tests/sca/cpp/sca_adapter_walk.cpp` in the WaveForge repository is a complete program of this kind.",
    ]


OPERATION_ROWS = [
    ["`ComponentIdentifier::identifier`", "`identifier()`",
     "`<instance>:<application name>` once `create()` deployed the component through its factory (SCA77), "
     "else `wf_component.identifier`; fixed storage of `WF_SCA_IDENTIFIER_MAX` octets", "-"],
    ["`LifeCycle::initialize`", "`initialize()`", "`wf_app_component_initialize`", "`InitializeError`"],
    ["`LifeCycle::releaseObject`", "`releaseObject()`", "`wf_app_component_stop` when started, then `wf_app_component_release`",
     "`ReleaseError`"],
    ["`ControllableInterface::start`", "`start()`", "`wf_app_component_start`", "`StartError`"],
    ["`ControllableInterface::stop`", "`stop()`", "`wf_app_component_stop`", "`StopError`"],
    ["`ControllableInterface::started`", "`started()`", "the state kept by the application manager", "-"],
    ["`PropertySet::configure`", "`configure(CF::Properties &)`",
     "`wf_app_configure` per property; an entry with an unknown id, a wrong type or size, or a property that "
     "is not of kind configure is rejected and flagged",
     "`InvalidConfiguration`, `PartialConfiguration`"],
    ["`PropertySet::query`", "`query(CF::Properties &)`", "`wf_app_query` per property; zero length returns all",
     "`UnknownProperties`"],
    ["`TestableInterface::runTest`", "`runTest(testid, CF::Properties &)`", "`wf_app_component_run_test`",
     "`UnknownTest`, `UnknownProperties`"],
    ["`PortAccessor::connectUsesPorts`", "`connectUsesPorts(...)`",
     "`wf_app_connect` for a connection of the model; `wf_app_connect_ports` for a new connectionId with a provides "
     "port reference (FIX-SCA S-08); all entries or none (SCA519)", "`InvalidPort`"],
    ["`PortAccessor::disconnectPorts`", "`disconnectPorts(...)`",
     "`wf_app_disconnect`, or `wf_app_disconnect_port` for a run-time connection (from either end); zero length "
     "disconnects all of the component", "`InvalidPort`"],
    ["`PortAccessor::getProvidesPorts`", "`getProvidesPorts(...)`",
     "the generated port table: name, repository id and the reference `connectUsesPorts` takes", "`InvalidPort`"],
]

DEVICE_ROWS = [
    ["`DeviceAttributes::operationalState`", "`operationalState()`", "`wf_app_operational_state`", "-"],
    ["`AdministratableInterface::adminState`", "`adminState()`, `adminState(AdminType)`",
     "`wf_app_admin_state`, `wf_app_set_admin_state`", "-"],
    ["`CapacityManagement::usageState`", "`usageState()`", "`wf_app_usage_state`", "-"],
    ["`CapacityManagement::allocateCapacity`", "`allocateCapacity(CF::Properties &, bool &allocated)`",
     "`wf_app_allocate_capacity` per allocation property; rolled back when one fails",
     "`InvalidCapacity`, `InvalidState`"],
    ["`CapacityManagement::deallocateCapacity`", "`deallocateCapacity(CF::Properties &)`", "`wf_app_deallocate_capacity`",
     "`InvalidCapacity`, `InvalidState`"],
    ["`LoadableInterface::load`, `unload`", "`load(...)`, `unload(...)`", "none: not supported on this static target",
     "`LoadFail` (`CF_ENOTSUP`), `InvalidFileName`"],
    ["`ExecutableInterface::execute`, `terminate`", "`execute(...)`, `terminate(...)`",
     "none: not supported on this static target", "`ExecuteFail` (`CF_ENOTSUP`), `InvalidProcess`"],
]


def readme(view: View, artifacts: list[Artifact]) -> Artifact:
    ir = view.ir
    own = ["gen/sca/README.md", "gen/sca/sca_mapping.md", "gen/sca/platform.md",
           "gen/sca/traceability.csv", "gen/sca/traceability.md",
           f"gen/sca/{APPENDIX_C_FILE}"]   # SCA-FINAL (S-10)
    paths = sorted([a.path for a in artifacts] + own)
    sw = [c["id"] for c in view.software_components()]
    no_adapter = [c["id"] for c in ir["components"] if c["id"] not in sw]
    fw = has_framework(view)
    lines = [
        f"# SCA 4.1-aligned output for {view.model} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        f"- Model: `{view.model}`, digest `{ir['model_digest']}`",
        f"- Deployment: `{view.deployment}` on board `{view.board}` ({ir['board']['qualification']})",
        f"- Requested standard: {view.standard_text()}",
        f"- Generator: WaveForge {ir['tool_version']}, IR `{ir['ir_digest']}`",
        "",
        "## Files",
        "",
    ]
    rows = [[f"`{p[len('gen/sca/'):]}`", _describe(p, view)] for p in paths]
    if fw:
        rows.append([f"`framework/`, `{view.board}.dpd.xml`, `{view.model}.dmd.xml`, `{view.board}_{view.deployment}.pdd.xml`, "
                     f"`{view.model}.add.xml`",
                     "Core framework facade (device manager, domain manager, application factory, registries) and the "
                     "platform descriptors, from the framework generator; see `framework/README.md`"])
    lines += md_table(["File", "Content"], rows)
    lines += [
        "",
        "## The SCA interfaces as code",
        "",
        "- `idl/CF_base.idl`: `CF::ComponentIdentifier`, `CF::LifeCycle`, `CF::ControllableInterface`, "
        "`CF::PropertySet`, `CF::TestableInterface`, `CF::PortAccessor`, and `CF::ResourceComponent`, a "
        "WaveForge-defined composite that is not an SCA 4.1 type and that no component interface inherits.",
        "- `idl/CF_device.idl`: `CF::DeviceAttributes`, `CF::AdministratableInterface`, `CF::CapacityManagement`, "
        "`CF::LoadableInterface`, `CF::ExecutableInterface`, `CF::DeviceComponent`.",
        "- `idl/CF_application.idl`: `CF::ApplicationManager`.",
        "- `include/CF/*.hpp` hold the same interfaces as C++ pure abstract classes. This is a lightweight "
        "mapping chosen by WaveForge for zero dynamic memory: operations return `CF::Status` instead of "
        "throwing, sequences are fixed-capacity spans over caller storage, strings are `const char *`. It is "
        "not the standard CORBA C++ mapping.",
        "- `components/<Component>/<Component>_sca.hpp` declares `<Component>_Resource`, which implements the "
        "six base application interfaces for one component instance, named by its identifier: "
        "`<Component>_Resource(wf_app &app, const char *identifier)`. A device component also gets "
        "`<Component>_Device` (the resource adapter plus the base device interfaces) and a service component "
        "`<Component>_Service`.",
        "- `processes/<process>/<process>_sca.hpp` declares `<process>_ScaAssembly`: one adapter per component "
        "instance of the process, and a `wf_sca::ApplicationManager` for the whole assembly.",
        "- Every operation goes through the runtime's application manager (`wf_app_*`), so the life-cycle "
        "state it keeps is the only one; the adapters hold no state of their own besides the last status.",
        "",
        "### Base application interfaces (`wf_sca::Resource`)",
        "",
    ]
    lines += md_table(["SCA operation", "C++", "Runtime call", "SCA exception (see below)"], OPERATION_ROWS)
    lines += [
        "",
        "`connectUsesPorts` and `disconnectPorts` are real: a disconnected connection refuses the sender's "
        "loan, commit and send, and counts each refusal (`wf_conn_stats.refused`); a connected one carries "
        "traffic again. Ports and connections are named as written in the model, or by their runtime ids.",
        "",
        "Connections made at run time (FIX-SCA S-08, SCA7): `connectUsesPorts` with a connectionId the model does "
        "not have and the `portReference` that `getProvidesPorts` of another adapter returned connects the uses port "
        "to that provides port, if it has the same interface and is in the same process. The runtime points the "
        "uses port's own sending connection at the new port (`wf_app_connect_ports`) once its queued messages are "
        "delivered; the context queues were sized for it at generation time. A uses port carries one connection at "
        "a time, so its model connection is disconnected first. The connections are recorded in a static table of "
        "`WF_SCA_RUNTIME_CONNECTIONS` slots (generated: the number of uses ports that can take one; a CMake cache "
        "variable). Both ends report the connection (`connected`, `getProvidesPorts` with its id) and either end "
        "can disconnect it; releasing either component ends it. `InvalidPort::errorCode` follows SCA 4.1 section "
        "3.1.3.2.1.2.3.6: 1 invalid port reference (none, another interface, not in this process), 2 invalid "
        "connectionId, 3 no such port, 4 maximum connections (the port is connected, or the table is full); "
        "WaveForge adds 5 refused by the runtime (messages still queued after `WF_SCA_DRAIN_TIMEOUT_US`) and 6 bad "
        "argument. `lastInvalidReason()` says which rule refused. A request/reply port, a port whose sending end is "
        "in another process, and a remote connection take only the connections of the model.",
        "",
        "Behaviour an SCA user may not expect (FIX-SCA S-08, review finding): `disconnectPorts` at the provides "
        "end of a connection, and a zero-length `disconnectPorts` (SCA11), also end the model connections into the "
        "component; `connectUsesPorts` makes a connection at its uses end only (SCA7), so it is made again there. "
        "`configure`, `query` and `runTest` before `initialize` or after `releaseObject` return `INVALID_STATE` "
        "with no entry flagged (the ids may be valid; over CORBA `BAD_INV_ORDER` / `OBJECT_NOT_EXIST`); the "
        "runtime keeps the last values after the release for the process report.",
        "",
        "Rules of the runtime that these operations inherit:",
        "",
        "- One control thread. Life-cycle operations (`initialize`, `releaseObject`, `start`, `stop`, `runTest`) "
        "are not queued: a call that collides with another life-cycle call on the same component, or comes in "
        "the wrong state, is refused by the runtime with `WF_STATE` and reported as `INITIALIZE_ERROR`, "
        "`RELEASE_ERROR`, `START_ERROR` or `STOP_ERROR` (the matching SCA exception in `Raising.hpp`); "
        "`lastRuntimeStatus()` tells the cause. Nothing changed, so the call can be repeated.",
        "- `stop` does not stop traffic into a component. It calls the component's stop operation; messages "
        "that are queued or still arrive are delivered until the execution contexts stop. `disconnectPorts` is "
        "what keeps messages away.",
        "- A connection is cut where it is sent. When the sending end of a connection is in another process, "
        "`disconnectPorts` and `connectUsesPorts` in this process only record the state and return "
        "`STATICALLY_CONNECTED` instead of `OK` (both count as success, see `CF::succeeded`); the same request "
        "has to be made in the process that sends.",
        "- Capacity: the runtime takes one allocation property per call and tracks at most 16 allocation "
        "properties per component. `allocateCapacity` with several properties is all or nothing: the adapter "
        "gives back what the call had already allocated when a later property cannot be allocated.",
        "",
        "### Base device interfaces (`wf_sca::Device`, device components only)",
        "",
    ]
    lines += md_table(["SCA operation", "C++", "Runtime call", "SCA exception"], DEVICE_ROWS)
    lines += [
        "",
        "### Application manager (`wf_sca::ApplicationManager`)",
        "",
        "`initialize`, `start`, `stop` and `releaseObject` act on every component in start order (reverse order "
        "for stop and release). `configure` and `query` are routed by component: a property id of the form "
        "`<instance>.<property>` goes to that instance, an id without a dot to the assembly controller. "
        "`connectUsesPorts` and `disconnectPorts` take connection ids of the model; `getProvidesPorts` lists "
        "the provides end of each connection. `getComponents` returns identifier, type and SPD name of each "
        "component; `runTest(identifier, testid)` runs one component's test.",
        "",
        "### SCA exceptions",
        "",
        "The adapters never throw and never allocate: each operation returns a `CF::Status`, so they can be "
        "used in builds without exceptions and after the point where dynamic memory is frozen. The exception "
        "types of the IDL are declared in `CF/CF.hpp` and `CF/CFDevice.hpp` with the IDL's member names. "
        "`wf_sca/Raising.hpp` (header only, for code compiled with exceptions) wraps an adapter so that the "
        "operations have the IDL shape: `wf_sca::Raising<T>` and `wf_sca::RaisingDevice<T>` return `void` and "
        "raise the exception the IDL names, for example `CF::PropertySet::InvalidConfiguration` with "
        "`invalidProperties`, or `CF::PortAccessor::InvalidPort` with `invalidConnections`.",
        "",
        "Software components with an adapter in this deployment: " + (", ".join(f"`{c}`" for c in sw) or "none") + ".",
    ]
    if no_adapter:
        lines.append("No adapter (FPGA logic only in this deployment, so there is no `wf_component`): "
                     + ", ".join(f"`{c}`" for c in no_adapter) + ".")
    lines += _usage(view)
    lines += [
        "",
        "## Launch model: one static image per process",
        "",
        "An SCA core framework usually loads and executes one file per component. This output does not: all "
        "components of one process are linked into one executable (`wf_<process>`), which is started once "
        "(its entry point is `wf_main`). Inside it every component is a separate object with its own "
        "identifier, reached through `<process>_ScaAssembly::find(identifier)` or the application manager"
        + (", and registered with the facade's component registry under `framework/`" if fw else "") + ". "
        "This is why every SPD of a process names the same `code` file with the entry point `wf_main`, and "
        "why `CF::LoadableInterface` and `CF::ExecutableInterface` operations report that they are not "
        "supported. A component has no entry point of its own; `componentinstantiation` ids in the SAD and "
        "DCD are the identifiers.",
        "",
        "## Why the SPDs say `sca_non_compliant` and `aep_non_compliant`",
        "",
        "The SPD attributes `softpkg/@type` and `implementation/@aepcompliance` default to the positive value "
        "when they are left out. No component here has been assessed against the SCA requirements, and no "
        "check of its operating-system calls against an Application Environment Profile has been run, so the "
        "generator writes the negative values for every component. They are statements of fact about the "
        "evidence, not about the design; they change only when such evidence exists.",
        "",
        "## Building and checking",
        "",
        "Syntax check of every generated C++ file, from the output directory, with the path of the "
        "WaveForge runtime headers in `WF_RUNTIME_INCLUDE`:",
        "",
        "```sh",
        "for f in gen/sca/src/*.cpp gen/sca/components/*/*.cpp gen/sca/processes/*/*.cpp; do",
        "  g++ -std=c++17 -fno-exceptions -fno-rtti -Wall -Wextra -fsyntax-only \\",
        '      -I "$WF_RUNTIME_INCLUDE" -I gen/sca/include $(printf -- "-I %s " gen/sca/components/*/) \\',
        '      -I "$(dirname "$f")" "$f"',
        "done",
        "```",
        "",
        "`CMakeLists.txt` builds the same files as the static library `wf_sca_adapters` when it is added to "
        "a build that already defines the target `wf_runtime`. The library is compiled without exceptions and "
        "without RTTI; `-fno-rtti` is exported to the C++ files of every target that links it (a usage "
        "requirement), because a class derived from `wf_sca::Resource` or `wf_sca::Device` compiled with RTTI "
        "would need type information the library does not have. `-fno-exceptions` is not exported: a file "
        "that includes `wf_sca/Raising.hpp` is compiled with exceptions. The IDL files parse with an IDL "
        "compiler, for example `omniidl -Igen/sca/idl -nf <file>`.",
        "",
        "The adapters do no locking: call them from the thread that drives the application manager.",
        "",
    ]
    lines += _status_block(view)
    lines += uof_statement(view)   # WP-A (quick win 10)
    lines += [
        "",
        "## What is uncertain relative to the official SCA 4.1 files",
        "",
        "Each item is a place where the official DTD or IDL may differ from what is written here.",
        "",
        "1. Every descriptor starts with `<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"no\"?>` and a "
        "`DOCTYPE` with a SYSTEM identifier that is the 4.1 DTD file name (`<root>.4.1.dtd`), the form of the example "
        "in SCA 4.1 Appendix D-1 D-1.1 (SCA502); no public identifier, as the official text defines none. The DTD "
        "files are not shipped here.",
        "2. SPD: `author` is a generator note and `softpkg/@version` is the model version unless the model "
        "records an author or a version for the component.",
        "3. SPD: `usesdevice` names the device's own integer allocation properties (for example a channel "
        "count) with the capacity each instance asks, one unit per connected application component instance; "
        "the SAD repeats the amounts as `deploymentdependencies`. A device without an integer allocation "
        "property declares the runtime's built-in capacity `wf.users` (action external; its total is the "   # SCA-FINAL
        "number of instances the assembly connects to the device instance) and `usesdevice` names that. "
        "`code` carries "
        "`stacksize` and `priority` (the largest stack and highest priority of the component's execution "
        "contexts) and the SAD `coreaffinity` the union of their cores; `dependency` repeats the "
        "implementation's `os` and `processor` as the D-1 Attachment 1 allocation properties os_name and "
        "processor_name.",
        "4. SCD: `componenttype` uses the `CF::ComponentEnumType` names of Appendix D-1 D-1.9.1.2 "
        f"(`{COMPONENT_TYPE['application']}`, `{COMPONENT_TYPE['device']}`, `{COMPONENT_TYPE['service']}`); "
        "`componentrepid` is a "
        f"WaveForge-defined repository id (see `idl/{view.model}.components.idl`).",
        "5. SCD: the model's `event` connection class has no `porttype`; it is written as `control`.",
        "6. PRF: a query-only property is written as `mode=\"readonly\"` with `kindtype=\"configure\"`. The "
        "simple types have no 64-bit integer: a model `u64` / `i64` is declared `ulong` / `long`, a default, "
        "range bound or override outside that type is not written (the descriptor says why), and configure "
        "accepts the declared 32-bit type as well as the 64-bit one. A model "
        "`i8` is written as `short` with a range of -128 to 127. A struct has only a configuration kind in "
        "the DTD. The model's `event` kind has no PRF kind.",
        "7. SAD: an end on a device is written as `deviceusedbythiscomponentref`, an end on another platform "
        "component as `domainfinder` with type `servicename`. `hostcollocation` groups instances per CPU "
        "domain and `processcollocation` names the process.",
        "8. DCD: " + ("`devicemanagersoftpkg` names `framework/DeviceManager.spd.xml`, the package of the "
                      "generated in-process facade; `domainmanager` has `type=\"resolve_initial_reference\"` "   # SCA-FINAL
                      "and the domain's name: the program binds the DomainManager as an initial reference of "
                      "that name and each DeviceManager resolves it and registers "
                      "(`framework/include/wf_sca/DomainRegistration.hpp`); `localfile` and `ior_string` need an "
                      "ORB and are refused with NOT_SUPPORTED."
                      if fw else
                      f"`devicemanagersoftpkg` (`{EXTERNAL_DEVICE_MANAGER_SPD}`) and `domainmanager` "
                      f"(`{EXTERNAL_DOMAIN_MANAGER_NAME}`) are placeholders for an external core framework."),
        "9. `idl/CF_*.idl` hold the part of SCA 4.1 Appendix C that is implemented here. Every declaration of "
        "module CF in them has the shape of the official Appendix C IDL, except `CF::ResourceComponent`, "
        "`CF::DeviceComponent` and `CF::ExecutableDeviceComponent`: these composite interfaces are WaveForge's "
        "(a third-party copy defines them too); the official text defines those components in UML, not in IDL. "
        # SCA-FINAL (S-10): the per-declaration list
        f"`{APPENDIX_C_FILE}` lists every declaration of the official Appendix C IDL with its status here "
        "(generated, with its file, or not generated, with the reason) and the WaveForge composites.",
        "10. The C++ classes are a WaveForge mapping of the IDL (status results, fixed-capacity sequences), "
        "not the CORBA C++ language mapping.",
        "",
        "To validate the descriptors against the official DTDs, run `third_party/import_sca41_official.sh` "
        "on the release (or set `WF_SCA_OFFICIAL_DIR`; `WF_SCA_DTD_DIR` names any other DTD directory) and run "
        "`python3 -m pytest tests/sca -q` in the WaveForge repository.",
    ]
    return _art("README.md", lines, f"model:{view.model}")


# ---------------------------------------------------------------------------- mapping
def _reached(view: View, inst: dict) -> str:
    conns = [c for c in view.connections if inst["id"] in (c["from"]["instance"], c["to"]["instance"])]
    transports = sorted({c["transport"]["id"] for c in conns})
    how = ", ".join(transports) if transports else "no connection"
    if view.is_fpga(inst):
        return f"device proxy on CPU domain {view.host_domain[inst['id']] or 'none'}; links over {how}"
    return f"`wf_component` in executable {view.executable(inst['process'])}; links over {how}"


def uof_rows(view: View) -> list[list[str]]:
    """WP-A (quick win 10): the SCA 4.1 Appendix F Units of Functionality this output realises.
    Only realised units are listed; "partly" says what is missing. Never a conformance claim."""
    fw = has_framework(view)
    has_device = any(c["kind"] == "device" for c in view.software_components())
    res = "`wf_sca::Resource` (`<Component>_Resource`)"
    rows = [
        ["BaseComponent: Interrogable", "SCA 4.1-aligned", res,
         "`identifier`: `<componentinstantiation id>:<application name>` for an application component deployed "
         "by `create()` (SCA77), the DCD componentinstantiation id for a device (SCA442)"],
        ["BaseComponent: LifeCycle, Releasable", "SCA 4.1-aligned", res, "`initialize`, `releaseObject`"],
        ["BaseComponent: Controllable", "SCA 4.1-aligned", res, "`start`, `stop`, `started`"],
        ["BaseComponent: Configurable", "SCA 4.1-aligned", res,
         "`configure`, `query`; values are typed scalars or fixed-size storage, not a CORBA `any`"],
        ["BaseComponent: Connectable", "partly SCA 4.1-aligned", res,
         "the connections of the model, and at run time a uses port to any provides port of its interface in the "
         "process (FIX-SCA S-08); one connection per uses port; not across processes"],
        ["BaseComponent: Testable", "partly SCA 4.1-aligned", res,
         "built-in tests 0 and 1, and the model's `tests` (user hook `<Component>_test`); `testValues` are "
         "configured before and queried after the test"],
    ]
    if has_device:
        rows.append(["Device: Allocatable, Manageable", "SCA 4.1-aligned", "`wf_sca::Device` (`<Component>_Device`)",
                     "capacity of allocation-kind integer properties; LOCKED, SHUTTING_DOWN, UNLOCKED"])
    if fw:
        facade = "`framework/` (see `framework/README.md`)"
        rows += [
            ["AppDeploymentData, DeviceMgrDeploymentData", "SCA 4.1-aligned", facade,
             "`deployedComponents` of the application and of each device manager"],
            ["AppReleasable", "SCA 4.1-aligned", facade, "`releaseObject` of the application manager"],
            ["Deployment", "partly SCA 4.1-aligned", facade,
             "static, pre-planned deployment: `create()` allocates, obtains the application components from their "
             "component factories, initialises, configures and connects; no matching, load or execute"],
            ["Channel Extension", "partly SCA 4.1-aligned", facade,
             "one channel per deployment (PDD, ADD); `create()` recognises `DEPLOYMENT_CHANNEL`"],
            ["Application Installable", "partly SCA 4.1-aligned", facade, "only the software assembly compiled in"],
            ["Management Registration, Un-Registration, Releasable", "partly SCA 4.1-aligned", facade,
             "in-process registries only"],
        ]
    if view.corba_domains:
        rows.append(["CORBA Provider", "partly SCA 4.1-aligned", "`gen/sca_corba` (separate backend)",
                     "component objects only; the facade is not served over CORBA"])
    return rows


def uof_statement(view: View) -> list[str]:
    lines = [
        "",
        "## Units of Functionality: alignment statement",
        "",
        "The SCA 4.1 Appendix F Units of Functionality (UoF) that this output realises, and how far. A unit "
        "that is not in the table is not realised here. The statement describes design alignment only; "
        "nothing here was assessed.",
        "",
    ]
    lines += md_table(["Unit of Functionality (Appendix F)", "Statement", "Realised by", "Limits"], uof_rows(view))
    return lines


def coverage_rows(view: View) -> list[list[str]]:
    """The coverage checklist: area, SCA 4.1 item, state, implemented by, note."""
    fw = has_framework(view)
    has_device = any(c["kind"] == "device" for c in view.software_components())
    has_service = any(c["kind"] == "service" for c in view.software_components())
    has_source = bool(view.source_interfaces)
    # WP-A: as descriptors.has_builtin_tests: a component with an instance that runs as software.
    any_tests = any(not view.is_fpga(i) for c in view.software_components() for i in view.instances_of(c["id"]))
    res = "`include/wf_sca/Resource.hpp`, `src/Resource.cpp`"
    dev = "`include/wf_sca/Device.hpp`, `src/Device.cpp`"
    app = "`include/wf_sca/ApplicationManager.hpp`, `src/ApplicationManager.cpp`"
    fwk = "`framework/` (see `framework/README.md`)" if fw else "none"
    rows = [
        ["Base application", "`CF::ComponentIdentifier`", "Supported", f"`idl/CF_base.idl`, `include/CF/CF.hpp`, {res}",
         "identifier is the instance id, equal to the `componentinstantiation` id"],
        ["Base application", "`CF::LifeCycle` (`initialize`, `releaseObject`)", "Supported", res,
         "through `wf_app_component_initialize` / `_release`; errors as `InitializeError` / `ReleaseError`; one "
         "control thread: a colliding call is refused (`WF_STATE`), not queued"],
        ["Base application", "`CF::ControllableInterface` (`start`, `stop`, `started`)", "Supported", res,
         "through `wf_app_component_start` / `_stop`; `stop` waits for the component's running handlers and "
         "timer hooks, then no more of them run until `start` (messages that arrive meanwhile are refused and "
         "counted, `disconnectPorts` stops the senders); a failed `stop` leaves it started and working"],
        ["Base application", "`CF::PropertySet` (`configure`, `query`)", "Supported", f"{res}, `components/*/*_sca.*`",
         "simple, string, struct and sequence properties; values are typed scalars or the runtime's fixed-size "
         "storage, not a CORBA `any`"],
        ["Base application", "`CF::TestableInterface` (`runTest`)", "Partial", res,
         "runs the component's `run_test`: test 0 (presence), test 1 (generated self check) and the tests the model "
         "declares (component `tests`, user hook `<Component>_test`), all declared as PRF `test` elements; other ids "
         "are `UnknownTest`. `testValues` entries name properties (or `test<id>.<property>`): writable ones are "
         "configured before the test, every one is queried after it; an unknown one is `UnknownProperties`. Inputs "
         "and results are scalar or string properties only"],
        ["Base application", "`CF::PortAccessor` (`connectUsesPorts`, `disconnectPorts`)", "Partial", res,
         "connects and disconnects the model's connections through `wf_app_connect` / `_disconnect`; at run time "
         "a uses port can be connected to any provides port of its interface in the same process with the "
         "reference from `getProvidesPorts` (FIX-SCA S-08: static table of `WF_SCA_RUNTIME_CONNECTIONS` slots, "
         "`errorCode` values of section 3.1.3.2.1.2.3.6, all or nothing per SCA519); not across processes; a "
         "connection whose sending end is in another process is only recorded here (status "
         "`STATICALLY_CONNECTED`) and is cut by the same request in the sending process"],
        ["Base application", "`CF::PortAccessor::getProvidesPorts`", "Partial", res,
         "returns port name, repository id and a reference (component handle and port) that `connectUsesPorts` "
         "of another adapter in the process takes; over CORBA a `WFRemote::ProvidesPort` object"],
        # WP-A (quick win 9) and FIX-SCA (review finding S-04): the component interface inherits the six base
        # application interfaces one by one; CF::ResourceComponent is WaveForge's name, not an SCA 4.1 type.
        ["Base application", "Per-component interface (`<Module>::Components::<Component>`)", "Supported",
         f"`idl/{view.model}.components.idl`, `components/*/*_sca.hpp` (`<Component>_Resource`)",
         "inherits the six base application interfaces one by one, the same list as `supportsinterface` "
         "in each SCD"],
        ["Base application", "`CF::ResourceComponent`", "Not supported", "`idl/CF_base.idl` (declaration only)",
         "WaveForge-defined composite, not an SCA 4.1 type (only the deleted draft requirements SCA38 and SCA39 "
         "name it); no component interface inherits it, so a component reference cannot be narrowed to it"],
        ["Base device", "`CF::DeviceAttributes` (`operationalState`)", "Supported" if has_device else "Draft",
         f"`idl/CF_device.idl`, `include/CF/CFDevice.hpp`, {dev}", "" if has_device else "this deployment has no software device component"],
        ["Base device", "`CF::AdministratableInterface` (`adminState`)", "Supported" if has_device else "Draft", dev,
         "LOCKED, SHUTTING_DOWN, UNLOCKED kept by the runtime"],
        ["Base device", "`CF::CapacityManagement` (`usageState`, `allocateCapacity`, `deallocateCapacity`)",
         "Supported" if has_device else "Draft", f"{dev}, `components/*/*_sca.hpp` (`<Component>_Device`)",
         "allocation-kind integer properties, at most 16 per component; several properties in one call are "
         "all or nothing; usage state IDLE / ACTIVE / BUSY follows the allocations"],
        ["Base device", "`CF::LoadableInterface` (`load`, `unload`)", "Not supported", dev,
         "declared; always fails with `LoadFail` / `InvalidFileName` on this static target"],
        ["Base device", "`CF::ExecutableInterface` (`execute`, `terminate`)", "Not supported", dev,
         "declared; always fails with `ExecuteFail` / `InvalidProcess` on this static target"],
        # SCA-FINAL (S-10): generated since WP-C (CF_device.idl, CFDevice.hpp) and used by the board aggregate.
        ["Base device", "`CF::AggregateDeviceAttributes`, `CF::AggregateDevice`", "Supported",
         "`idl/CF_device.idl`, `include/CF/CFDevice.hpp`, `include/wf_sca/Device.hpp`, "
         "`include/wf_sca/PlatformDevice.hpp`",
         "`CF::DeviceComponent` inherits `AggregateDeviceAttributes`: `compositeDevice` is the aggregate the "
         "device joined, null when it joined none (SCA266, SCA267); the board aggregate `wf_sca::BoardDevice` "
         "realises `CF::AggregateDevice` (`devices`, `addDevice`, `removeDevice`; at most 16 children). The model "
         "itself has no composite devices"],
        ["Base device", "Service component", "Partial" if has_service else "Draft",
         "`components/*/*_sca.hpp` (`<Component>_Service`)",
         "the base application interfaces plus `serviceName()`; no service registration outside the facade"],
        ["Application", "`CF::ApplicationManager`", "Partial", f"`idl/CF_application.idl`, `include/CF/CFApplication.hpp`, {app}",
         "whole-assembly life cycle, property routing, connections, `runTest`, `name`; `getComponents` is a C++ "
         "helper; deployment attributes are in the facade when present"],
        ["Core framework", "`ApplicationFactory`, `DomainManager`, `DeviceManager`, registries, file system",
         "Draft" if fw else "Not supported", fwk,
         "in-process facade, not a core framework product" if fw else "needs an external core framework"],
        ["Descriptors", "SPD", "Draft", "`<Component>.spd.xml`", "valid against the official Appendix D-1 DTD text"],
        ["Descriptors", "SCD", "Draft", "`<Component>.scd.xml`", "every supported interface is listed; `maxconnections` from the model"],
        ["Descriptors", "PRF: `simple` (incl. string), units, range, kinds, action", "Draft", "`<Component>.prf.xml`", ""],
        ["Descriptors", "PRF: `simplesequence`", "Draft", "`<Component>.prf.xml`", "sequence properties of scalar elements"],
        ["Descriptors", "PRF: `struct`", "Draft", "`<Component>.prf.xml`", "member ids are `<property>.<field>`"],
        ["Descriptors", "PRF: `structsequence`", "Not supported", "none", "the model has no sequence of structs"],
        # WP-A (quick win 9): PRF `test` is emitted for every component that runs as software.
        ["Descriptors", "PRF: `test`", "Draft" if any_tests else "Not supported",
         "`<Component>.prf.xml`" if any_tests else "none",
         "test 0 (presence) and test 1 (generated self check) of `runTest`; no input or result values"
         if any_tests else "no component runs as software in this deployment"],
        ["Descriptors", "PRF: `enumerations`", "Not supported", "none", "the model has no enumerations"],
        ["Descriptors", "SAD", "Draft" if view.has_sad else "Not supported",
         f"`{view.sad_name()}`" if view.has_sad else "none", "" if view.has_sad else "the model has no application instance"],
        ["Descriptors", "DCD", "Draft" if view.dcd_domains else "Not supported",
         ", ".join(f"`{view.dcd_name(d)}`" for d in view.dcd_domains) or "none",
         "" if view.dcd_domains else "this deployment has no device or service instance"],
        ["Descriptors", "DPD, DMD, PDD, ADD", "Draft" if fw else "Not supported",
         "framework generator output in this directory" if fw else "none", ""],
        ["IDL", "Base interfaces (Appendix C)", "Draft", "`idl/CF_base.idl`, `idl/CF_device.idl`, `idl/CF_application.idl`",
         "transcribed and reduced; parses with omniidl"],
        ["IDL", "Port interfaces of the model", "Supported", "`idl/<Interface>.idl`",
         "WaveForge-defined; push interfaces have one operation"
         + (", request/reply and operations interfaces one operation per model operation" if has_source else "")],
        ["Transfer", "Standardised transfer mechanism (for example CORBA)", "Not supported", "none",
         "WaveForge native transports; the separate `sca_corba` backend, when selected, adds a CORBA binding"],
        # WP-A (quick win 9): rule A-CODE-10 of `wf agent check` exists; the SPDs still say aep_non_compliant.
        ["Environment", "Check of component code against an Application Environment Profile", "Partial",
         "`wf agent check` rule A-CODE-10 (`host/wf/agent/aep.py`)",
         "checks the calls of component code against WaveForge's AEP function tables when it is run; it is not "
         "run by the generator, so the SPDs say `aep_non_compliant`"],
        ["Services", "Log, event and naming services", "Not supported", "none", ""],
        ["Requirements", "Official requirement tags", "Not supported", "`traceability.csv`",
         "the tag column is empty on purpose; no tag was invented"],
    ]
    return rows


def _lowering(view: View) -> list[str]:
    lines = [
        "",
        "## Request/reply and operations interfaces",
        "",
        "A model interface of style `request_reply` or `operations` is one IDL interface with one operation "
        "per model operation (`idl/<Interface>.idl`). The runtime does not call across components; before "
        "code generation each operation is lowered to one-way message connections: a request connection from "
        "the client to the server and, when the operation has a reply, a reply connection back. A reply is "
        "matched to its request by the application. The SCD, SAD and DCD show the port and the connection as "
        "written in the model; the adapters accept both the model names and the runtime names.",
        "",
    ]
    if not view.source_interfaces:
        lines.append("This model has no such interface.")
        return lines
    rows = []
    for src in view.source_interfaces.values():
        for op in src["operations"]:
            sig = (f"`{op['reply']} {op['id']}(in {op['request']})`" if op.get("reply")
                   else f"`oneway void {op['id']}(in {op['request']})`")
            rows.append([f"`{src['id']}`", src.get("style", ""), sig, f"`{op['request_interface']}`",
                         f"`{op['reply_interface']}`" if op.get("reply_interface") else "-"])
    lines += md_table(["Interface", "Style", "IDL operation", "Runtime request interface", "Runtime reply interface"], rows)
    rows = []
    for conn in view.sca_connections():
        if conn["lowered"]:
            rows.append([f"`{conn['id']}`", f"`{conn['from']['instance']}.{conn['from']['port']}`",
                         f"`{conn['to']['instance']}.{conn['to']['port']}`",
                         ", ".join(f"`{c['id']}` ({c['from']['instance']}.{c['from']['port']} to "
                                   f"{c['to']['instance']}.{c['to']['port']})" for c in conn["runtime"])])
    if rows:
        lines += ["", "Connections of this kind in this deployment:", ""]
        lines += md_table(["Connection (model)", "Client (uses)", "Server (provides)", "Runtime connections"], rows)
    lines += ["", "The runtime request and reply interfaces have no IDL file of their own."]
    return lines


def mapping(view: View) -> Artifact:
    ir = view.ir
    lines = [
        f"# Model-to-SCA mapping for {view.model} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        f"Requested standard: {view.standard_text()}.",
        "",
        "## Coverage checklist",
        "",
        "State of each SCA 4.1 item in this output. Supported: implemented and exercised by the WaveForge "
        "tests. Partial: implemented with the stated restriction. Draft: written, " + DRAFT_LABEL + ". "
        "Not supported: absent, or declared only. None of the states is a statement about an assessment.",
        "",
    ]
    lines += md_table(["Area", "SCA 4.1 item", "State", "Implemented by", "Note"], coverage_rows(view))
    lines += ["", "## Concepts", ""]
    lines += md_table(["Model", "SCA 4.1", "Where it is written"], [
        ["component kind `application`", f"component type `{COMPONENT_TYPE['application']}`; placed by the assembly descriptor",
         "`<Component>.scd.xml`, `<Model>.sad.xml`; `<Component>_Resource`"],
        ["component kind `device`", f"component type `{COMPONENT_TYPE['device']}`; placed by a device configuration descriptor",
         "`<Component>.scd.xml`, `<Board>_<domain>.dcd.xml`; `<Component>_Device`"],
        ["component kind `service`", f"component type `{COMPONENT_TYPE['service']}`; placed by a device configuration descriptor",
         "`<Component>.scd.xml`, `<Board>_<domain>.dcd.xml`; `<Component>_Service`"],
        ["implementation in a domain", "`implementation` with `code`, `os`, `processor`, `compiler`", "`<Component>.spd.xml`"],
        ["push interface carrying one message", "an interface with one operation, `oneway void push(in <Message> message)`",
         "`idl/<Interface>.idl`; repository id in the SCD"],
        ["request/reply or operations interface", "one interface with one operation per model operation",
         "`idl/<Interface>.idl`; see the section on these interfaces"],
        ["port, uses or provides", "`uses` / `provides` port with `maxconnections`", "`<Component>.scd.xml`; `PORT_*` in `<Component>_sca.hpp`"],
        ["property of a scalar type or string", "`simple` property", "`<Component>.prf.xml`"],
        ["property of type struct", "`struct` property with one `simple` per field", "`<Component>.prf.xml`; `<property>_t` in `<Component>_sca.hpp`"],
        ["property of type sequence", "`simplesequence` property", "`<Component>.prf.xml`; `<property>_t` in `<Component>_sca.hpp`"],
        ["property kinds", "`kind` elements; an allocation property also has `action`", "`<Component>.prf.xml`; `wf_property_desc.kinds`"],
        ["property value of an instance", "`simpleref`, `simplesequenceref`, `structref` in `componentproperties`",
         "`<Model>.sad.xml` or the DCD"],
        ["hook `on_initialize`", "`CF::LifeCycle::initialize`", "`wf_app_component_initialize`; `initialize()`"],
        ["hook `on_release`", "`CF::LifeCycle::releaseObject`", "`wf_app_component_release`; `releaseObject()`"],
        ["hooks `on_start`, `on_stop`", "`CF::ControllableInterface::start`, `stop`, attribute `started`",
         "`wf_app_component_start` / `_stop`; `start()`, `stop()`, `started()`"],
        ["hook `on_configure`, generated getters", "`CF::PropertySet::configure`, `query`",
         "`wf_app_configure` / `wf_app_query`; `configure()`, `query()`"],
        ["generated `run_test` operation", "`CF::TestableInterface::runTest`", "`wf_app_component_run_test`; `runTest()`"],
        ["instance id", "`componentinstantiation/@id`; `CF::ComponentIdentifier::identifier` is "
         "`<componentinstantiation id>:<application name>` for a deployed application component (SCA77)",
         "`wf_component.identifier`; `Resource::instanceId()`, `Resource::identifier()`"],
        ["connection", "`connectinterface` with `usesport` and `providesport`; `CF::PortAccessor`",
         "`<Model>.sad.xml` (or a DCD when both ends are platform components); `wf_app_connect` / `_disconnect`"],
        ["capacity of a device", "allocation property; `CF::CapacityManagement`", "`wf_app_allocate_capacity` / `_deallocate_capacity`"],
        ["transport binding of a connection", "a transfer mechanism. Here it is a WaveForge native transport, explicitly NOT a standardised SCA transfer mechanism",
         "XML comment on each `connectinterface`; `docs/interfaces.md`"],
        ["assembly and start order", "assembly with an assembly controller: the first application instance in start order; `CF::ApplicationManager`",
         "`<Model>.sad.xml`; `wf_sca::ApplicationManager` over `wf_app_*`"],
        # FIX-SCA (review finding S-04): since WP-C / WP-D a CPU domain is a node with its own DCD and
        # ExecutableDevice; hostcollocation only says that its members are on one host.
        ["CPU domain of a board", "a node: a device manager with one device configuration descriptor and an "
         "`ExecutableDevice` (`<domain>_executable_device`) for its processor; `hostcollocation` in the SAD only "
         "says that the instances it groups run on one host",
         "`<Board>_<domain>.dcd.xml`; `<Model>.sad.xml`" + ("; `wf_sca::ExecutableDevice`" if has_framework(view) else "")],
        ["process", "`processcollocation` of each instance; one executable", "`<Model>.sad.xml`, DCD; `<process>_ScaAssembly`"],
        ["FPGA domain", "not an SCA node: reached through a device proxy on a CPU domain", "`platform.md`"],
    ])
    lines += [
        "",
        "Interfaces every component supports (listed as `supportsinterface` in each SCD):",
        "",
    ]
    lines += [f"- `{repid}`" for _name, repid in CF_SUPPORTED]
    lines += ["", "A device component also supports:", ""]
    lines += [f"- `{repid}`" for _name, repid in CF_DEVICE_SUPPORTED]
    lines += [
        "",
        "Declared for the shape, not listed in the SCD, every operation fails on this static target: "
        + ", ".join(f"`{repid}`" for _name, repid in CF_DEVICE_DECLARED) + ".",
        "",
        "## Property types and kinds",
        "",
    ]
    lines += md_table(["Model type", "PRF type", "IDL type", "C++ member of `CF::DataType`"],
                      [[f"`{t}`", f"`{PRF_SIMPLE_TYPES[t]}`", f"`{v[1]}`", f"`{v[3]}`"] for t, v in SCALARS.items()]
                      + [["`string`", "`string` (`simple`)", "`string`", "`data` / `bytes` (NUL-terminated characters)"],
                         ["`struct`", "`struct` of `simple`", "`CF::Properties`", "`data` / `bytes` (the runtime's C struct)"],
                         ["`sequence`", "`simplesequence`", "sequence of the element type", "`data` / `bytes` (count, then items)"]])
    lines += [
        "",
        "`i8` has no direct SCA simple type: `octet` is unsigned and `char` is a character. It is written as "
        "`short` with a range of -128 to 127. `u64` and `i64` are declared `ulong` and `long` in the PRF "
        "because the SCA simple types stop at 32 bits; the runtime and the adapters carry 64 bits. A value "
        "outside 32 bits is never written into a descriptor, and configure accepts the declared `ulong` / "
        "`long` and widens it.",
        "",
    ]
    lines += md_table(["Model kind", "PRF", "Runtime and adapter"], [
        ["`configure`", "`kind kindtype=\"configure\"`", "accepted by `configure`"],
        ["`query`", "with `configure`: nothing more; alone: `mode=\"readonly\"` with kind `configure`", "returned by `query`"],
        ["`allocation`", "`kind kindtype=\"allocation\"`, `action type=\"external\"`", "`allocateCapacity` / `deallocateCapacity` of a device"],
        ["`execparam`", "`kind kindtype=\"execparam\"`", "applied by the generated start-up code; no command line exists"],
        ["`factoryparam`", "`kind kindtype=\"factoryparam\"`", "as `execparam`"],
        ["`test`", "`kind kindtype=\"test\"`", "not carried by `runTest`"],
        ["`event`", "not written (no such kind in the DTD)", "kept in `wf_property_desc.kinds`"],
    ])
    lines += [
        "",
        "Connection classes map to the SCD `porttype`: "
        + ", ".join(f"`{k}` to `{v}`" for k, v in PORT_TYPES.items()) + ".",
        "",
        "## Components",
        "",
    ]
    rows = []
    for comp in ir["components"]:
        rows.append([f"`{comp['id']}`", comp["kind"], COMPONENT_TYPE[comp["kind"]],
                     f"`{view.softpkg_id(comp['id'])}`", f"`{view.component_repid(comp['id'])}`",
                     ", ".join(f"`{p['id']}` ({p['direction']} `{p['interface']}`)" for p in view.sca_ports(comp)),
                     "; ".join(f"`{p['id']}` ({type_text(p)}; {p['access']}; {', '.join(property_kinds(p))})"
                               for p in comp["properties"])])
    lines += md_table(["Component", "Kind", "Component type", "Package id", "Repository id", "Ports", "Properties"], rows)
    lines += ["", "## Interfaces", ""]
    rows = []
    for src in view.source_interfaces.values():
        rows.append([f"`{src['id']}`", src.get("version", ""), f"`{view.interface_repid(src['id'])}`",
                     ", ".join(f"`{op['id']}`" for op in src["operations"]), f"`idl/{src['id']}.idl`"])
    for i in ir["interfaces"]:
        if i.get("lowered_from"):
            continue
        rows.append([f"`{i['id']}`", i["version"], f"`{view.interface_repid(i['id'])}`",
                     f"`push` carrying `{i['message']}`", f"`idl/{i['id']}.idl`"])
    lines += md_table(["Interface", "Version", "Repository id", "Operations", "IDL file"], rows)
    lines += [
        "",
        "The repository id carries the major and minor number of the model version; the patch number is dropped. "
        "An IDL name that would clash with another name or an IDL keyword gets a suffix or an escape; the "
        "IDL file says so.",
    ]
    lines += _lowering(view)
    lines += ["", "## Instances", ""]
    rows = []
    for inst in ir["instances"]:
        dom = view.domains[inst["domain"]]
        placed = view.placed_in[inst["id"]]
        if placed == "sad":
            where = f"`{view.sad_name()}`"
        elif placed:
            where = f"`{view.dcd_name(placed)}`"
        else:
            where = "not placed: the board has no CPU domain to represent it"
        rows.append([f"`{inst['id']}`", f"`{inst['component']}`", inst["kind"],
                     f"{inst['domain']} ({dom['kind']})", dom.get("os", "none"), inst["memory_profile"],
                     _reached(view, inst), where, f"`{view.instance_uuid(inst['id'])}`"])
    lines += md_table(["Instance", "Component", "Kind", "Domain", "OS", "Memory profile", "How it is reached",
                       "Placed by", "Instantiation id and identifier"], rows)
    lines += ["", "## Connections", ""]
    rows = []
    for conn in view.sca_connections():
        doc = conn["doc"]
        where = f"`{view.sad_name()}`" if doc == "sad" else (f"`{view.dcd_name(doc)}`" if doc else "not written")
        tr = conn["runtime"][0]["transport"]
        rows.append([f"`{conn['id']}`", f"`{conn['from']['instance']}.{conn['from']['port']}`",
                     f"`{conn['to']['instance']}.{conn['to']['port']}`", f"`{conn['interface']}`", conn["class"],
                     f"{tr['id']} ({tr['qualification']}); WaveForge native, not a standardised SCA transfer mechanism",
                     where])
    lines += md_table(["Connection", "Uses end", "Provides end", "Interface", "Class", "Transfer mechanism", "Written in"], rows)
    lines += [
        "",
        "Connecting and disconnecting at run time (`CF::PortAccessor`) switches a connection in the process "
        "that holds its sending end. In any other process the request only records the state and returns "
        "`STATICALLY_CONNECTED`; to cut the traffic, make the request in the sending process.",
        "",
    ]
    rows = []
    for conn in view.connections:
        sender, receiver = view.host_process.get(conn["from"]["instance"]), view.host_process.get(conn["to"]["instance"])
        if sender != receiver:
            rows.append([f"`{conn['id']}`", f"`{sender}`" if sender else "none (FPGA logic)",
                         f"`{receiver}`" if receiver else "none (FPGA logic)"])
    if rows:
        lines += ["Runtime connections of this deployment that cross a process boundary:", ""]
        lines += md_table(["Runtime connection", "Switched in process (sending end)", "Recorded only in process"], rows)
    else:
        lines.append("In this deployment every connection has both ends in one process.")
    controller = view.assembly_controller()
    lines += [
        "",
        "An end that is placed by the same descriptor as the connection is written as a "
        "`componentinstantiationref`. In the SAD, an end on a device instance is written as "
        "`deviceusedbythiscomponentref`, which refers to the `usesdevice` element of the other end's SPD; any "
        "other end on a platform component of another descriptor is written as `domainfinder` with type "
        "`servicename` and the instance id as name.",
        "",
        "Assembly controller: " + (f"`{controller}`" if controller
                                   else "none (the model has no application instance, so no SAD is written)")
        + f". Start order used by the application manager: {', '.join(f'`{i}`' for i in ir['start_order'])}.",
        "",
    ]
    lines += _status_block(view)
    lines += ["", "The specific points of uncertainty are listed in `README.md`."]
    return _art("sca_mapping.md", lines, f"model:{view.model}")


# ---------------------------------------------------------------------------- platform
def platform(view: View) -> Artifact:
    ir = view.ir
    lines = [
        f"# Platform representation for {view.model} on {view.board} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        f"Board: {ir['board']['name']} (`{view.board}`, {ir['board']['qualification']}).",
        "",
        "## Domains",
        "",
    ]
    rows = []
    for dom_id in view.domain_order:
        d = view.domains[dom_id]
        if d["kind"] == "fpga":
            role = "FPGA logic; not an SCA node"
            dcd = "-"
        else:
            role = "CPU domain; treated as one node"
            dcd = f"`{view.dcd_name(dom_id)}`" if dom_id in view.dcd_domains else "none (no platform component placed here)"
        exes = "-" if d["kind"] == "fpga" else ", ".join(f"`{view.executable(p)}`" for p in d.get("processes", []))
        rows.append([f"`{dom_id}`", d["kind"], d.get("os", "none"), d.get("arch", ""), role, dcd, exes])
    lines += md_table(["Domain", "Kind", "OS", "Arch", "Role towards SCA", "Device configuration descriptor",
                       "Executables"], rows)
    lines += [
        "",
        "## Linux and RTOS parts",
        "",
        "Each CPU domain is treated as one node. Application instances are placed by the assembly "
        "descriptor and grouped per CPU domain with `hostcollocation`. Device and service instances are "
        "placed by the device configuration descriptor of their CPU domain. All components of one process "
        "are statically linked into one executable; on an RTOS that executable is the firmware image and "
        "the platform start-up task calls `wf_main`.",
        "",
        "An RTOS domain has no core framework of its own in this design. Its components are driven by the "
        "runtime's application manager inside the image. How an external core framework on the Linux side "
        "would load and control the RTOS image is not defined here. The C++ adapters of this directory need a "
        "hosted C++17 compiler; for an RTOS process they are generated but are not part of the image unless "
        "the integrator adds them.",
        "",
        "## FPGA parts",
        "",
        "Components in the FPGA domain are reached through a device proxy on a CPU domain. They are inside "
        "the product boundary but are not claimed as independent SCA components. The proxy is placed on "
        "the first CPU domain, in board order, that has a connection with the FPGA instance (or on the "
        "first CPU domain when it has none). The descriptors place that proxy; the SPD implementation "
        "names the executable that holds the CPU-side end of the links.",
        "",
        "This backend describes the placement only. The register block, the stream interfaces and the "
        "CPU-side access code come from the FPGA and native backends (`gen/fpga`, `gen/processes`); whether "
        "configure and query reach the FPGA registers is decided there.",
        "",
    ]
    fpga = [i for i in ir["instances"] if view.is_fpga(i)]
    if fpga:
        rows = []
        for inst in fpga:
            conns = [c for c in view.connections if inst["id"] in (c["from"]["instance"], c["to"]["instance"])]
            placed = view.placed_in[inst["id"]]
            where = f"`{view.sad_name()}`" if placed == "sad" else (f"`{view.dcd_name(placed)}`" if placed else "not placed")
            rows.append([f"`{inst['id']}`", f"`{inst['component']}`", inst["kind"], f"`{inst['domain']}`",
                         f"`{view.host_domain[inst['id']] or 'none'}`", f"`{view.executable(view.host_process[inst['id']])}`",
                         ", ".join(f"`{c['id']}` over {c['transport']['id']}" for c in conns), where])
        lines += md_table(["FPGA instance", "Component", "Kind", "FPGA domain", "Proxy CPU domain",
                           "CPU-side executable", "Links", "Placed by"], rows)
    else:
        lines.append("This deployment places no instance in an FPGA domain.")
    lines += ["", "## Platform components per CPU domain", ""]
    rows = []
    for dom_id in view.dcd_domains:
        for inst in ir["instances"]:
            if view.placed_in[inst["id"]] == dom_id:
                rows.append([f"`{view.dcd_name(dom_id)}`", f"`{inst['id']}`", f"`{inst['component']}`", inst["kind"],
                             "FPGA proxy" if view.is_fpga(inst) else "software",
                             f"`{view.service_name(inst['id'])}`"])
    if rows:
        lines += md_table(["Descriptor", "Instance", "Component", "Kind", "Realised as", "Name used by the SAD"], rows)
    else:
        lines.append("This deployment has no device or service instance, so no device configuration descriptor is written.")
    if view.unplaced:
        lines += ["", "Not represented in any descriptor (no CPU domain available): "
                  + ", ".join(f"`{i}`" for i in view.unplaced) + "."]
    if has_framework(view):
        lines += [
            "",
            "The device configuration descriptors name the device manager package `framework/DeviceManager.spd.xml` "
            f"and the domain manager `{view.model}_{view.deployment}`: both are the in-process facade generated "
            "under `framework/`, not a core framework product. The device package descriptor "
            f"`{view.board}.dpd.xml` describes the board.",
            "",
        ]
    else:
        lines += [
            "",
            "The device manager and the domain manager named in the device configuration descriptors "
            f"(`{EXTERNAL_DEVICE_MANAGER_SPD}`, `{EXTERNAL_DOMAIN_MANAGER_NAME}`) are placeholders for an external "
            "core framework. They are not generated.",
            "",
        ]
    lines += _status_block(view)
    return _art("platform.md", lines, f"model:{view.model}")


# ---------------------------------------------------------------------------- traceability
# Official SCA 4.1 requirement ids (SCAnnn) per interface, operation or descriptor, taken from the
# numbered requirements of the SCA 4.1 specification (section 3.1.3) and Appendix D-1, and cross-checked
# with Appendix F Attachment 1 (conformance mapping). Only ids and the section are recorded here, no
# requirement text. The section of each group is given in the comment.
OFFICIAL_TAGS: dict[str, tuple[str, ...]] = {
    "CF::ComponentIdentifier::identifier": ("SCA6",),                                 # 3.1.3.2.1.1
    "CF::PortAccessor::connectUsesPorts": ("SCA7", "SCA519", "SCA8"),                 # 3.1.3.2.1.2.5.1
    "CF::PortAccessor::disconnectPorts": ("SCA10", "SCA11", "SCA12"),                 # 3.1.3.2.1.2.5.2
    "CF::PortAccessor::getProvidesPorts": ("SCA13", "SCA14"),                         # 3.1.3.2.1.2.5.3
    "CF::LifeCycle::initialize": ("SCA15",),                                          # 3.1.3.2.1.3.5.1
    "CF::LifeCycle::releaseObject": ("SCA16", "SCA17", "SCA18"),                      # 3.1.3.2.1.3.5.2
    "CF::LifeCycle": ("SCA15", "SCA16", "SCA17", "SCA18"),                            # 3.1.3.2.1.3
    "CF::TestableInterface::runTest": ("SCA19", "SCA21", "SCA23", "SCA24", "SCA25"),  # 3.1.3.2.1.4.5.1
    "CF::TestableInterface": ("SCA19", "SCA21", "SCA23", "SCA24", "SCA25"),
    "CF::PropertySet::configure": ("SCA26", "SCA27", "SCA28"),                        # 3.1.3.2.1.5.5.1
    "CF::PropertySet::query": ("SCA29", "SCA30", "SCA31"),                            # 3.1.3.2.1.5.5.2
    "CF::PropertySet": ("SCA26", "SCA27", "SCA28", "SCA29", "SCA30", "SCA31"),
    "CF::ControllableInterface::started": ("SCA32",),                                 # 3.1.3.2.1.6.4.1
    "CF::ControllableInterface::start": ("SCA33", "SCA34"),                           # 3.1.3.2.1.6.5.1
    "CF::ControllableInterface::stop": ("SCA36", "SCA37"),                            # 3.1.3.2.1.6.5.2
    "CF::ControllableInterface": ("SCA32", "SCA33", "SCA34", "SCA36", "SCA37"),
    "CF::ApplicationManager": ("SCA41", "SCA42", "SCA43", "SCA44", "SCA45", "SCA46", "SCA47", "SCA49",
                               "SCA50", "SCA51", "SCA53", "SCA55", "SCA523", "SCA58", "SCA59"),  # 3.1.3.3.1.1
    "CF::ApplicationFactory": ("SCA65", "SCA69", "SCA70", "SCA74", "SCA75", "SCA84", "SCA91", "SCA102",
                               "SCA103"),                                             # 3.1.3.3.1.3 (subset)
    "CF::DomainManager": ("SCA109", "SCA110", "SCA435", "SCA111", "SCA112"),          # 3.1.3.3.1.4
    "CF::ComponentRegistry::registerComponent": ("SCA131", "SCA132", "SCA133"),       # 3.1.3.3.1.6.5.1
    "CF::DeviceManager": ("SCA215", "SCA216", "SCA217", "SCA218"),                    # 3.1.3.3.2.4.3 (subset)
    "CF::AdministratableInterface::adminState": ("SCA243", "SCA244"),                 # 3.1.3.4.1.1.4.1
    "CF::CapacityManagement::usageState": ("SCA248",),                                # 3.1.3.4.1.2.4.1
    "CF::CapacityManagement::allocateCapacity": ("SCA250", "SCA251", "SCA252", "SCA253", "SCA254", "SCA255"),
    "CF::CapacityManagement::deallocateCapacity": ("SCA257", "SCA258", "SCA259", "SCA261"),  # 3.1.3.4.1.2.5
    "CF::DeviceAttributes::operationalState": ("SCA263",),                            # 3.1.3.4.1.3.4.1
    "CF::LoadableInterface": ("SCA268", "SCA269", "SCA271", "SCA272", "SCA273", "SCA274", "SCA276"),  # 3.1.3.4.1.5
    "CF::ExecutableInterface": ("SCA279", "SCA280", "SCA282", "SCA284", "SCA285", "SCA286", "SCA287",
                                "SCA288", "SCA289", "SCA291"),                        # 3.1.3.4.1.6
    "SCA core framework": ("SCA82",),                                                 # 3.1.3.2.2.2.3
    "SCA application environment profile": ("SCA173", "SCA451"),                      # 3.1.3.2.2.1.4; 3.1.1
    "SCA transfer mechanism": ("SCA452", "SCA457"),                                   # 3.1.2; 3.1.3.2.2.1.4
    "SCA log service": ("SCA453", "SCA420", "SCA421", "SCA423"),                      # 3.1.2.1; 3.1.3.1.2.1.3
    "SCA event service": ("SCA454", "SCA424"),                                        # 3.1.2.2.1; 3.1.3.1.2.1.3
    "SCA 4.1 Appendix C": ("SCA463",),                                                # 3.1.3.6
    # Appendix D-1: file extension of each descriptor (SCA494 to SCA500, SCA503, SCA504), the XML
    # declaration and DOCTYPE of every XML file (SCA502); spec 3.1.3.6 (SCA463), SPD per component (SCA169).
    "SPD": ("SCA503", "SCA502", "SCA169"), "SCD": ("SCA495", "SCA502"), "PRF": ("SCA494", "SCA502"),
    "SAD": ("SCA496", "SCA502"), "DCD": ("SCA497", "SCA502"), "DMD": ("SCA498", "SCA502"),
    "PDD": ("SCA499", "SCA502"), "ADD": ("SCA500", "SCA502"), "DPD": ("SCA504", "SCA502"),
}
# WaveForge tests that exercise a capability family (evidence for status EXERCISED). A test that
# exercises a row is not an assessment against the requirement text.
_EVIDENCE_ADAPTERS = ("tests/sca/test_sca_integration.py::test_adapters_walk_the_real_showcase_components_on_linux; "
                      "tests/sca/test_sca_integration.py::test_generic_adapters_remote_connection_refused_lifecycle_and_capacity_rollback; "
                      "tests/sca_corba/test_sca_corba_orb.py::test_per_component_scenario_drives_each_component_object")
TRACE_EVIDENCE = {
    "property_configure_query": _EVIDENCE_ADAPTERS + "; tests/sca_corba/test_sca_corba_orb.py::test_negative_requests_raise_the_cf_exceptions_at_the_client",
    "testable_interface": _EVIDENCE_ADAPTERS,
    "port_connection": _EVIDENCE_ADAPTERS,
    "lifecycle": _EVIDENCE_ADAPTERS,
    "lifecycle_initialize_release": _EVIDENCE_ADAPTERS + "; tests/sca_framework/test_fw_demo.py::test_ref_complete_sequence",
    "start_stop_control": _EVIDENCE_ADAPTERS + "; tests/sca_framework/test_fw_demo.py::test_ref_complete_sequence",
    "device_management": "tests/sca/test_sca_integration.py::test_generic_adapters_remote_connection_refused_lifecycle_and_capacity_rollback; "
                         "tests/sca_corba/test_sca_corba_orb.py::test_showcase_string_struct_sequence_and_device_capacity_through_corba",
    "component_identification": "tests/sca/test_sca_integration.py::test_adapters_walk_the_real_showcase_components_on_linux; "
                                "tests/sca/test_sca_descriptors.py::test_every_instance_is_placed_exactly_once_in_the_right_descriptor",
    "application_management": "tests/sca_framework/test_fw_demo.py::test_ref_complete_sequence",
    # By reference rather than by family.
    "SCA 4.1 Appendix C": "tests/sca_corba/test_sca_corba_reference_idl.py::test_generated_cf_idl_matches_the_official_appendix_c_idl; "
                          "tests/sca/test_sca_code.py::test_all_generated_idl_compiles_with_omniidl",
    "descriptors": "tests/sca/test_sca_descriptors.py::test_descriptors_validate_against_the_sca_4_1_dtd_copy; "
                   "tests/sca/test_sca_descriptors.py::test_every_xml_file_is_well_formed_with_root_doctype_and_draft_label; "
                   "tests/sca_framework/test_fw_descriptors.py::test_valid_against_the_sca_4_1_dtd_files",
}


def official_tags(ref: str) -> str:
    """The official requirement ids of an interface / operation / descriptor reference, `;`-separated."""
    tags: list[str] = []
    iface = ""
    for part in ref.split(";"):
        key = part.split("(")[0].strip()
        if key.startswith("CF::") and key.count("::") >= 2:
            iface = key.rsplit("::", 1)[0]
        elif iface and key and "::" not in key and key[0].islower():
            key = f"{iface}::{key}"           # "allocateCapacity; deallocateCapacity"
        found = OFFICIAL_TAGS.get(key) or OFFICIAL_TAGS.get(key.split(" ")[0])
        if found is None and key.startswith("SCA "):
            found = next((v for k, v in OFFICIAL_TAGS.items() if key.startswith(k)), None)
        for tag in found or ():
            if tag not in tags:
                tags.append(tag)
    return ";".join(tags)


def _status(family: str, ref: str, realised: str, responsibility: str, tags: str) -> tuple[str, str]:
    """(status, evidence) of a row. EXERCISED only where a WaveForge test exercises the row."""
    if responsibility == "external_core_framework":
        return "NOT_ASSESSED", "needs an external core framework or operating environment; not realised by this output"
    if realised.startswith("none") or "not supported" in realised or "not realised" in realised:
        return "NOT_ASSESSED", "not realised by this output"
    if responsibility == "user":
        return "NOT_ASSESSED", "depends on user code or a user action"
    if not tags:
        return "NOT_ASSESSED", "no official requirement id mapped to this row"
    evidence = TRACE_EVIDENCE.get(ref) or TRACE_EVIDENCE.get(family)
    if evidence is None:
        return "NOT_ASSESSED", "no WaveForge test exercises this row"
    return "EXERCISED", evidence


def trace_rows(view: View) -> list[list[str]]:
    ir = view.ir
    model = view.model
    fw = has_framework(view)
    sw = {c["id"] for c in view.software_components()}
    all_ids = ";".join(c["id"] for c in ir["components"])
    sw_ids = ";".join(c["id"] for c in ir["components"] if c["id"] in sw) or "none"
    cpu = [p for p in ir["processes"] if p["kind"] != "fpga"]
    assemblies = "; ".join(f"gen/processes/{p['id']}/assembly.c" for p in cpu)
    mains = "; ".join(f"gen/processes/{p['id']}/wf_main.c" for p in cpu)
    sca_assemblies = "; ".join(f"gen/sca/processes/{p['id']}/{p['id']}_sca.hpp" for p in cpu) or "none"
    res = "gen/sca/src/Resource.cpp (wf_sca::Resource)"
    dev = "gen/sca/src/Device.cpp (wf_sca::Device)"
    mgr = "gen/sca/src/ApplicationManager.cpp (wf_sca::ApplicationManager)"
    facade = "gen/sca/framework (in-process facade; see gen/sca/framework/README.md)"
    rows: list[list[str]] = []

    def add(family, capability, ref, applies, realised, responsibility):
        tags = official_tags(ref)
        status, evidence = _status(family, ref, realised, responsibility, tags)
        rows.append([family, capability, ref, applies, realised, responsibility, tags, "UNDETERMINED", status, evidence])

    # -- per component ------------------------------------------------------
    for comp in ir["components"]:
        cid = comp["id"]
        insts = view.instances_of(cid)
        impls = sorted({i["implementation"] for i in insts if not view.is_fpga(i)})
        gen_c = f"gen/components/{cid}/{cid}_gen.c"
        user_c = "; ".join(f"user/{cid}/{cid}_{impl}.c" for impl in impls)
        cls = {"device": f"{cid}_Device", "service": f"{cid}_Service"}.get(comp["kind"], f"{cid}_Resource")
        adapter = f"gen/sca/components/{cid}/{cid}_sca.hpp ({cls}); {res}"
        add("descriptors", "Software package descriptor", "SPD", cid, f"gen/sca/{view.spd_name(cid)}", "generated")
        add("descriptors", "Software component descriptor", "SCD", cid, f"gen/sca/{view.scd_name(cid)}", "generated")
        if comp["properties"] or comp["kind"] in ("device", "service"):
            add("descriptors", "Properties descriptor", "PRF", cid, f"gen/sca/{view.prf_name(cid)}", "generated")
        for iface in sorted({p["interface"] for p in view.sca_ports(comp)}):
            add("descriptors", f"Port interface {iface} defined in IDL", f"{view.interface_repid(iface)}", cid,
                f"gen/sca/idl/{iface}.idl", "generated")
        if cid not in sw:
            add("lifecycle", "Lifecycle, control, properties and test of FPGA logic through its CPU-side proxy",
                "CF::LifeCycle; CF::ControllableInterface; CF::PropertySet; CF::TestableInterface", cid,
                "gen/fpga (FPGA backend output); no wf_component in this deployment", "generated")
            continue
        add("component_identification", "Component reports its identifier", "CF::ComponentIdentifier::identifier", cid,
            f"wf_component.identifier in {assemblies}; {cid}_instance_id in {gen_c}", "generated")
        add("component_identification", "Identifier callable through the SCA interface", "CF::ComponentIdentifier::identifier",
            cid, adapter, "generated")
        add("lifecycle_initialize_release", "initialize operation", "CF::LifeCycle::initialize", cid,
            f"{gen_c} (wf_component_ops.initialize)", "generated")
        add("lifecycle_initialize_release", "initialize behaviour of the component", "CF::LifeCycle::initialize", cid,
            f"{user_c} ({cid}_on_initialize)", "user")
        add("lifecycle_initialize_release", "releaseObject operation", "CF::LifeCycle::releaseObject", cid,
            f"{gen_c} (wf_component_ops.release_object)", "generated")
        add("lifecycle_initialize_release", "releaseObject behaviour of the component", "CF::LifeCycle::releaseObject", cid,
            f"{user_c} ({cid}_on_release)", "user")
        add("lifecycle_initialize_release", "initialize and releaseObject callable through the SCA interface, "
            "state kept by the application manager", "CF::LifeCycle (InitializeError, ReleaseError)", cid,
            f"{adapter} (wf_app_component_initialize, wf_app_component_release)", "generated")
        add("start_stop_control", "start and stop operations", "CF::ControllableInterface::start; CF::ControllableInterface::stop",
            cid, f"{gen_c} (wf_component_ops.start, wf_component_ops.stop)", "generated")
        add("start_stop_control", "start and stop behaviour of the component", "CF::ControllableInterface::start; CF::ControllableInterface::stop",
            cid, f"{user_c} ({cid}_on_start, {cid}_on_stop)", "user")
        add("start_stop_control", "start, stop and the started attribute callable through the SCA interface",
            "CF::ControllableInterface (StartError, StopError)", cid,
            f"{adapter} (wf_app_component_start, wf_app_component_stop)", "generated")
        if comp["properties"]:
            kinds = sorted({p["type"] if p["type"] in ("string", "struct", "sequence") else "simple" for p in comp["properties"]})
            add("property_configure_query", "configure of a property of kind configure (" + ", ".join(kinds) + ")",
                "CF::PropertySet::configure", cid, f"{gen_c} (wf_component_ops.configure); wf_app_configure", "generated")
            add("property_configure_query", "Component reaction to a configured property", "CF::PropertySet::configure", cid,
                f"{user_c} ({cid}_on_configure)", "user")
            add("property_configure_query", "query of the properties of kind query", "CF::PropertySet::query", cid,
                f"{gen_c} (wf_component_ops.query); wf_app_query", "generated")
            add("property_configure_query", "configure with an unknown property id, a wrong type or a wrong size is rejected",
                "CF::PropertySet::configure (InvalidConfiguration, PartialConfiguration)", cid,
                f"{adapter}; wf_app_configure", "generated")
            add("property_configure_query", "configure of a read-only or non-configure property is rejected",
                "CF::PropertySet::configure (InvalidConfiguration, PartialConfiguration)", cid,
                f"{adapter} (wf_property_desc.kinds); wf_app_configure", "generated")
            add("property_configure_query", "query with an unknown property id is rejected",
                "CF::PropertySet::query (UnknownProperties)", cid, adapter, "generated")
            add("property_configure_query", "configure and query callable through the SCA interface, with typed helpers",
                "CF::PropertySet", cid, f"gen/sca/components/{cid}/{cid}_sca.cpp; {adapter}", "generated")
        add("testable_interface", "runTest operation", "CF::TestableInterface::runTest", cid,
            f"{gen_c} (wf_component_ops.run_test)", "generated")
        add("testable_interface", "runTest callable through the SCA interface; unknown test id reported",
            "CF::TestableInterface::runTest (UnknownTest)", cid, f"{adapter} (wf_app_component_run_test)", "generated")
        add("port_connection", "Ports listed by name with their interface repository id",
            "CF::PortAccessor::getProvidesPorts; SCD ports", cid,
            f"gen/sca/components/{cid}/{cid}_sca.cpp (k_ports); gen/sca/{view.scd_name(cid)}", "generated")
        add("port_connection", "Connections of the component connected and disconnected at run time",
            "CF::PortAccessor::connectUsesPorts; CF::PortAccessor::disconnectPorts (InvalidPort)", cid,
            f"{adapter} (wf_app_connect, wf_app_disconnect)", "generated")
        if comp["kind"] == "device":
            dadapter = f"gen/sca/components/{cid}/{cid}_sca.hpp ({cid}_Device); {dev}"
            add("device_management", "Operational state of the device", "CF::DeviceAttributes::operationalState", cid,
                f"{dadapter} (wf_app_operational_state)", "generated")
            add("device_management", "Administrative state of the device read and set",
                "CF::AdministratableInterface::adminState", cid,
                f"{dadapter} (wf_app_admin_state, wf_app_set_admin_state)", "generated")
            add("device_management", "Usage state follows the allocated capacity", "CF::CapacityManagement::usageState", cid,
                f"{dadapter} (wf_app_usage_state)", "generated")
            alloc = [p["id"] for p in comp["properties"] if is_allocation(p)]
            add("device_management", "Capacity allocated and deallocated on the allocation properties"
                + (f" ({', '.join(alloc)})" if alloc else " (the component has none)"),
                "CF::CapacityManagement::allocateCapacity; deallocateCapacity (InvalidCapacity, InvalidState)", cid,
                f"{dadapter} (wf_app_allocate_capacity, wf_app_deallocate_capacity)", "generated")
            add("device_management", "Load and unload of files on the device",
                "CF::LoadableInterface (LoadFail, InvalidFileName)", cid,
                f"{dadapter}: declared, not supported on this static target", "external_core_framework")
            add("device_management", "Execute and terminate of processes on the device",
                "CF::ExecutableInterface (ExecuteFail, InvalidProcess)", cid,
                f"{dadapter}: declared, not supported on this static target", "external_core_framework")

    # -- assembly -----------------------------------------------------------
    sad = f"gen/sca/{view.sad_name()}" if view.has_sad else "not generated: the model has no application instance"
    add("descriptors", "Software assembly descriptor", "SAD", "assembly", sad, "generated")
    for dom in view.dcd_domains:
        add("descriptors", f"Device configuration descriptor of CPU domain {dom}", "DCD", "assembly",
            f"gen/sca/{view.dcd_name(dom)}", "generated")
    devices_idl = (f"gen/sca/idl/{model}.devices.idl; " if any(c["kind"] == "device" for c in ir["components"]) else "")
    add("descriptors", "Component interfaces defined in IDL", "SCD componentrepid", all_ids,
        f"gen/sca/idl/{model}.components.idl; {devices_idl}gen/sca/idl/CF_base.idl; gen/sca/idl/CF_device.idl",
        "generated")
    add("descriptors", "Descriptors validated against the official DTDs", "SPD; SCD; PRF; SAD; DCD", "assembly",
        "tests/sca and tests/sca_framework, against the official DTD text when third_party/import_sca41_official.sh "
        "has been run (WF_SCA_OFFICIAL_DIR), else against a third-party copy", "generated")
    add("descriptors", "Base interface IDL checked against the official IDL", "SCA 4.1 Appendix C", "assembly",
        "gen/sca/idl/CF_base.idl, CF_device.idl and CF_application.idl compared declaration by declaration with the "
        "official Appendix C IDL (the composite interfaces are WaveForge's)", "generated")
    add("descriptors", "Deployment descriptors (platform deployment, application deployment, domain manager configuration, device package)",
        "PDD; ADD; DMD; DPD", "assembly",
        f"gen/sca/{view.board}_{view.deployment}.pdd.xml; gen/sca/{model}.add.xml; gen/sca/{model}.dmd.xml; "
        f"gen/sca/{view.board}.dpd.xml (framework generator)" if fw else "not generated", "generated")
    add("component_identification", "Identifier assigned from the assembly descriptor", "SAD componentinstantiation",
        "assembly", f"{sad} (the id attribute is the identifier the runtime reports)", "generated")
    add("port_connection", "Connections between uses and provides ports are made at start-up", "SAD connectinterface; CF::PortAccessor::connectUsesPorts",
        "assembly", f"{assemblies} (connection table; every connection starts connected)", "generated")
    add("port_connection", "Connection and disconnection of the assembly's connections at run time",
        "CF::PortAccessor::connectUsesPorts; CF::PortAccessor::disconnectPorts", "assembly",
        f"{mgr}; {res}; wf_app_connect; wf_app_disconnect", "runtime")
    add("port_connection", "Sends on a disconnected connection are refused and counted", "CF::PortAccessor::disconnectPorts",
        "assembly", "wf_conn_set_enabled; wf_conn_stats.refused", "runtime")
    add("port_connection", "Connection to an object reference that the model does not name", "CF::PortAccessor::connectUsesPorts",
        "assembly", "not realised: the set of connections is static", "external_core_framework")
    add("lifecycle_initialize_release", "Assembly initialised in start order, with rollback on failure", "CF::LifeCycle::initialize",
        "assembly", f"wf_app_initialize; {mgr}", "runtime")
    add("lifecycle_initialize_release", "Assembly released in reverse order", "CF::LifeCycle::releaseObject",
        "assembly", f"wf_app_release; {mgr}", "runtime")
    add("start_stop_control", "Assembly started in start order, with rollback on failure", "CF::ControllableInterface::start",
        "assembly", f"wf_app_start; {mgr}", "runtime")
    add("start_stop_control", "Assembly stopped in reverse order", "CF::ControllableInterface::stop",
        "assembly", f"wf_app_stop; {mgr}", "runtime")
    add("start_stop_control", "Started state of each component", "CF::ControllableInterface::started",
        "assembly", "wf_component.state (owned by the application manager)", "runtime")
    add("property_configure_query", "Initial property values applied before start", "SAD componentproperties; CF::PropertySet::configure",
        "assembly", f"{mains} (configure step); {sad}", "generated")
    add("property_configure_query", "configure and query routed by instance and property id", "CF::ApplicationManager (CF::PropertySet)",
        "assembly", f"{mgr}; wf_app_configure; wf_app_query", "runtime")
    add("application_management", "The assembly as one object: life cycle, properties, connections, test, name",
        "CF::ApplicationManager", "assembly", f"{mgr}; {sca_assemblies}", "generated")
    add("application_management", "Components of the application listed with identifier, type and profile",
        "CF::ApplicationManager; CF::ComponentType", "assembly", f"{mgr} (getComponents)", "generated")
    if fw:
        add("core_framework_registration", "Component registration", "CF::ComponentRegistry::registerComponent",
            all_ids, facade, "generated")
        add("core_framework_registration", "Application installation, creation and release",
            "CF::ApplicationFactory; CF::ApplicationManager; CF::DomainManager", "assembly", facade, "generated")
        add("core_framework_registration", "Device and service registration with a device manager", "CF::DeviceManager; DCD",
            "assembly", facade, "generated")
        add("core_framework_registration", "A core framework product loads, executes and manages the components",
            "SCA core framework", "assembly", "none: the facade is in-process and static", "external_core_framework")
    else:
        add("core_framework_registration", "Component registration with a core framework", "CF::ComponentRegistry::registerComponent",
            all_ids, "none: needs an external core framework", "external_core_framework")
        add("core_framework_registration", "Application installation, creation and release by a core framework",
            "CF::ApplicationFactory; CF::DomainManager", "assembly",
            "none: wf_sca::ApplicationManager manages one static assembly", "external_core_framework")
        add("core_framework_registration", "Device and service registration with a device manager", "CF::DeviceManager; DCD",
            "assembly", f"none: {EXTERNAL_DEVICE_MANAGER_SPD} is a placeholder", "external_core_framework")
    add("core_framework_registration", "Lookup of platform components named in the assembly descriptor",
        "SAD deviceusedbythiscomponentref; domainfinder", "assembly",
        "static: the connection table of the generated assembly already joins the ends", "generated")
    add("operating_environment", "Component logic uses only the operating system services permitted for the chosen profile",
        f"SCA application environment profile ({view.standard.get('profile', 'profile not stated')})", sw_ids,
        "user/<Component>/ hook implementations", "user")
    add("operating_environment", "Generated code and runtime use only the permitted operating system services",
        "SCA application environment profile", "assembly", "runtime OS abstraction (runtime/); not assessed", "runtime")
    add("operating_environment", "Operating environment provides the required operating system services",
        "SCA application environment profile", "assembly", "none: platform and core framework supplier", "external_core_framework")
    add("operating_environment", "Standardised transfer mechanism between components", "SCA transfer mechanism",
        "assembly", "none: connections use WaveForge native transports", "external_core_framework")
    add("logging_events", "Log records sent to a log service", "SCA log service", all_ids,
        "none: wf_log is local diagnostic output only", "external_core_framework")
    add("logging_events", "Events sent through event channels", "SCA event service", all_ids,
        "none", "external_core_framework")
    return rows


def traceability(view: View) -> list[Artifact]:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(TRACE_COLUMNS)
    rows = trace_rows(view)
    writer.writerows(rows)
    families = []
    for row in rows:
        if row[0] not in families:
            families.append(row[0])
    doc = [
        f"# Traceability starter for {view.model} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        f"`traceability.csv` has {len(rows)} rows. It is a starting point for a requirements-traceability "
        "matrix, organised by capability family. `official_tag` names the SCA 4.1 requirement ids (SCAnnn) of the "
        "specification and Appendix D-1 that the row's interface, operation or descriptor carries; the mapping is "
        "WaveForge's reading and has not been reviewed.",
        "",
        "## Columns",
        "",
    ]
    doc += md_table(["Column", "Meaning"], [
        ["`family`", "Capability family: " + ", ".join(f"`{f}`" for f in families)],
        ["`capability`", "What has to be shown"],
        ["`sca_interface_or_descriptor`", "The SCA interface, operation or descriptor the capability belongs to, as known here"],
        ["`applies_to`", "Component ids separated by `;`, or `assembly`"],
        ["`realised_by`", "The generated file, user file or runtime function that realises it, or a statement that nothing does"],
        ["`responsibility`", "`generated`, `runtime`, `user` or `external_core_framework`"],
        ["`official_tag`", "SCA 4.1 requirement ids (`SCAnnn`, `;`-separated) of the section the reference belongs "
         "to, as numbered in the specification and Appendix D-1 and listed in Appendix F Attachment 1; empty when none maps"],
        ["`applicability`", "`UNDETERMINED` until someone decides against the official list"],
        ["`status`", "`EXERCISED`: a WaveForge test named in `evidence` exercises the row (not an assessment against "
         "the requirement text). `NOT_ASSESSED`: no such evidence; `evidence` says why"],
        ["`evidence`", "Test names for `EXERCISED`, the reason for `NOT_ASSESSED`"],
    ])
    doc += [
        "",
        "## How to fill it",
        "",
        "1. Obtain the official SCA 4.1 application requirements list from the JTEL and the specification "
        "with its appendices.",
        "2. Check each `official_tag` against the requirement text: remove ids that do not apply to the row, add "
        "rows for requirements that have no row; do not force a requirement onto a row that does not match. "
        "No tag number in this file was invented: every id is one the official specification or Appendix D-1 numbers.",
        "3. Set `applicability` to the decision for this product and profile, with the reason in `evidence`.",
        "4. Run the test or inspection, set `status`, and reference the record in `evidence`.",
        "5. Rows whose responsibility is `external_core_framework` cannot be closed with this output alone. "
        "They need a core framework and an operating environment.",
        "",
        "The file is generated: keep the filled matrix under your own configuration control and merge by "
        "the `family`, `capability` and `applies_to` columns when the model changes.",
        "",
        "## What is claimed",
        "",
        f"{NOT_CLAIMED} Every row starts as `UNDETERMINED`; `EXERCISED` only says that a WaveForge test exercises "
        "the row. Nothing is claimed until an independent assessment has been carried out against the official "
        "requirements.",
    ]
    return [Artifact(path="gen/sca/traceability.csv", content=buf.getvalue(), backend=BACKEND,
                     origin=f"model:{view.model}"),
            _art("traceability.md", doc, f"model:{view.model}")]


def plan(view: View, artifacts: list[Artifact]) -> list[Artifact]:
    return [readme(view, artifacts), mapping(view), platform(view)] + traceability(view)
