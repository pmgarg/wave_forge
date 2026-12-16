"""Human-readable SCA output: README, mapping, platform note and the traceability starter."""
from __future__ import annotations

import csv
import io

from wf.artifacts import Artifact
from wf.generators.sca.common import (CF_SUPPORTED, COMPONENT_TYPE, EXTERNAL_DEVICE_MANAGER_SPD,
                                      EXTERNAL_DOMAIN_MANAGER_NAME, PORT_TYPES, SCALARS, STATUS_LINE, View,
                                      format_value, md_table)

BACKEND = "sca"

# The one sentence that names what is not claimed. Tests whitelist it by exact text.
NOT_CLAIMED = "Nothing in this directory is SCA compliant, conformant or certified."

TRACE_COLUMNS = ["family", "capability", "sca_interface_or_descriptor", "applies_to", "realised_by",
                 "responsibility", "official_tag", "applicability", "status", "evidence"]


def _art(name: str, lines: list[str] | str, origin: str) -> Artifact:
    content = lines if isinstance(lines, str) else "\n".join(lines) + "\n"
    return Artifact(path=f"gen/sca/{name}", content=content, backend=BACKEND, origin=origin)


def _status_block(view: View) -> list[str]:
    lines = [
        "## Status and limits",
        "",
        f"{NOT_CLAIMED} The output is SCA-targeting: it is shaped after SCA 4.1 so that an "
        "assessment can start from it, and no assessment has taken place.",
        "",
        "- The official SCA 4.1 specification, its Appendix D domain-profile DTDs, its Appendix C IDL and "
        "the JTEL application requirements list could not be obtained when this generator was written. "
        "Descriptors and IDL are written from knowledge of the specification and are not yet validated "
        "against the official files.",
        "- The transports between components are WaveForge native transports. They are not a "
        "standardised SCA transfer mechanism.",
        "- There is no core framework here. The runtime's application manager (`wf_app`) drives the "
        "lifecycle in-house; registration, installation, naming, logging and events need an external "
        "core framework.",
        "- A statement about SCA can only follow an independent assessment against the official "
        "requirements, on a real operating environment.",
    ]
    if view.ir["board"]["qualification"] == "illustrative":
        lines.append(f"- Board pack `{view.board}` is illustrative. Nothing generated for it has run on hardware.")
    if view.standard.get("version") not in (None, "4.1"):
        lines.append(f"- The model asks for SCA version {view.standard.get('version')}. This backend only "
                     "knows the 4.1-era domain profile and writes that.")
    return lines


# ---------------------------------------------------------------------------- README
def _describe(path: str, view: View) -> str:
    name = path[len("gen/sca/"):]
    if name.endswith(".spd.xml"):
        return "Software Package Descriptor: identity, implementations, references to the SCD and PRF"
    if name.endswith(".scd.xml"):
        return "Software Component Descriptor: component type, supported interfaces, ports"
    if name.endswith(".prf.xml"):
        return "Properties Descriptor: one simple property per model property"
    if name.endswith(".sad.xml"):
        return "Software Assembly Descriptor: application instances, assembly controller, connections"
    if name.endswith(".dcd.xml"):
        return "Device Configuration Descriptor: device and service instances and FPGA proxies of one CPU domain"
    fixed = {
        "idl/CF_base.idl": "SCA base application interfaces in IDL (module CF), transcribed, not the official file",
        f"idl/{view.model}.components.idl": "One IDL interface per component, inheriting the realised CF interfaces",
        "include/CF/CF.hpp": "The same CF interfaces as heap-free, exception-free C++ abstract classes",
        "include/wf_sca/Resource.hpp": "Adapter class from the CF interfaces to the runtime's `wf_component`",
        "src/Resource.cpp": "Adapter implementation: each CF operation delegated to `wf_component_ops`",
        "CMakeLists.txt": "Static library target `wf_sca_adapters` (needs target `wf_runtime`)",
        "sca_mapping.md": "How the model maps to SCA, per-instance table, status and limits",
        "platform.md": "How RTOS and FPGA parts are represented",
        "traceability.csv": "Requirements-traceability starter, keyed by capability family",
        "traceability.md": "How to fill the traceability matrix",
        "README.md": "This file",
    }
    if name in fixed:
        return fixed[name]
    if name.startswith("idl/"):
        return "IDL of one model interface: the message struct and a one-operation interface"
    if name.endswith("_sca.hpp"):
        return f"`{name.split('/')[1]}_Resource`: SCA-facing adapter class of this software component"
    if name.endswith("_sca.cpp"):
        return f"Port, connection and property tables of `{name.split('/')[1]}_Resource`"
    return ""


def _usage(view: View) -> list[str]:
    """A short, model-specific example of driving one real component through its adapter."""
    for comp in view.software_components():
        inst = next(i for i in view.instances_of(comp["id"]) if not view.is_fpga(i))
        cid, iid = comp["id"], inst["id"]
        rw = next((p for p in comp["properties"] if p["access"] == "readwrite"), None)
        ro = next((p for p in comp["properties"] if p["access"] == "readonly"), None)
        code = [
            "```cpp",
            f'#include "{cid}_sca.hpp"',
            'extern "C" {',
            f'#include "assembly.h"   // gen/processes/{inst["process"]}/assembly.h: declares wf_assembly_app',
            "}",
            "",
            f'wf_component *object = wf_app_find(&wf_assembly_app, "{iid}");   // the runtime object of instance {iid}',
            f"{cid}_Resource {iid}(*object);",
            "",
            f"CF::LifeCycle &life_cycle = {iid};            // usable through each SCA interface",
            f"CF::ControllableInterface &control = {iid};",
            "CF::Status status = life_cycle.initialize();   // LifeCycle::initialize",
        ]
        if rw:
            code.append(f"status = {iid}.configure_{rw['id']}({format_value(rw['type'], inst_value(inst, rw['id']))});"
                        "   // PropertySet::configure")
        if ro:
            code += [f"{SCALARS[ro['type']][4]} {ro['id']} = {{}};",
                     f"status = {iid}.query_{ro['id']}({ro['id']});   // PropertySet::query"]
        code += [
            "status = control.start();                      // ControllableInterface::start",
            "status = control.stop();                       // ControllableInterface::stop",
            "status = life_cycle.releaseObject();           // LifeCycle::releaseObject",
            "```",
        ]
        return [
            "",
            "### Using an adapter",
            "",
            f"Instance `{iid}` of component `{cid}`, in a C++ file linked into the process that owns it "
            f"(`{view.executable(inst['process'])}`) or into a test program built from the same generated assembly:",
            "",
            *code,
            "",
            "`wf_assembly_app` and `assembly.h` come from the native backend's output; `wf_app_find` is a "
            "runtime function. Every call returns a `CF::Status`; `CF::to_string(status)` gives its name. "
            "`tests/sca/cpp/sca_real_components.cpp` in the WaveForge repository is a complete program of this kind.",
        ]
    return []


def inst_value(inst: dict, prop_id: str):
    return next(p["value"] for p in inst["properties"] if p["id"] == prop_id)


def readme(view: View, artifacts: list[Artifact]) -> Artifact:
    ir = view.ir
    own = ["gen/sca/README.md", "gen/sca/sca_mapping.md", "gen/sca/platform.md",
           "gen/sca/traceability.csv", "gen/sca/traceability.md"]
    paths = sorted([a.path for a in artifacts] + own)
    sw = [c["id"] for c in view.software_components()]
    no_adapter = [c["id"] for c in ir["components"] if c["id"] not in sw]
    lines = [
        f"# SCA-targeting output for {view.model} (deployment {view.deployment})",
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
    lines += md_table(["File", "Content"], [[f"`{p[len('gen/sca/'):]}`", _describe(p, view)] for p in paths])
    lines += [
        "",
        "## The SCA interfaces as code",
        "",
        "- `idl/CF_base.idl` holds `CF::ComponentIdentifier`, `CF::LifeCycle`, `CF::ControllableInterface`, "
        "`CF::PropertySet`, `CF::TestableInterface` and `CF::PortAccessor`.",
        "- `include/CF/CF.hpp` holds the same interfaces as C++ pure abstract classes. This is a lightweight "
        "mapping chosen by WaveForge for zero dynamic memory: operations return `CF::Status` instead of "
        "throwing, sequences are fixed-capacity spans, strings are `const char *`. It is not the standard "
        "CORBA C++ mapping.",
        "- `components/<Component>/<Component>_sca.hpp` declares `<Component>_Resource`, a final class that "
        "implements all six interfaces on top of one runtime component object (`wf_component`).",
        "",
    ]
    lines += md_table(
        ["SCA operation", "C++ (`wf_sca::Resource`)", "Runtime operation it calls"],
        [["`ComponentIdentifier::identifier`", "`identifier()`", "`wf_component.identifier`"],
         ["`LifeCycle::initialize`", "`initialize()`", "`wf_component_ops.initialize`"],
         ["`LifeCycle::releaseObject`", "`releaseObject()`", "`wf_component_ops.release_object` (after `stop` when running)"],
         ["`ControllableInterface::start`", "`start()`", "`wf_component_ops.start`"],
         ["`ControllableInterface::stop`", "`stop()`", "`wf_component_ops.stop`"],
         ["`ControllableInterface::started`", "`started()`", "`wf_component.state == WF_STATE_RUNNING`"],
         ["`PropertySet::configure`", "`configure(CF::Properties &)`",
          "`wf_component_ops.configure` per property; unknown, read-only and wrongly typed entries are rejected first"],
         ["`PropertySet::query`", "`query(CF::Properties &)`", "`wf_component_ops.query` per property"],
         ["`TestableInterface::runTest`", "`runTest(testid, CF::Properties &)`", "`wf_component_ops.run_test`"],
         ["`PortAccessor::connectUsesPorts`", "`connectUsesPorts(...)`",
          "none: validates against the static tables, returns `STATICALLY_CONNECTED`"],
         ["`PortAccessor::disconnectPorts`", "`disconnectPorts(...)`",
          "none: validates against the static tables, returns `STATICALLY_CONNECTED`"],
         ["`PortAccessor::getProvidesPorts`", "`getProvidesPorts(...)`",
          "none: returns the interface repository id of each provides port, with a null handle"]])
    lines += [
        "",
        "Software components with an adapter in this deployment: " + (", ".join(f"`{c}`" for c in sw) or "none") + ".",
    ]
    if no_adapter:
        lines.append("No adapter (FPGA logic only in this deployment, so there is no `wf_component`): "
                     + ", ".join(f"`{c}`" for c in no_adapter) + ".")
    lines += _usage(view)
    lines += [
        "",
        "Syntax check of every generated C++ file, from the output directory, with the path of the "
        "WaveForge runtime headers in `WF_RUNTIME_INCLUDE`:",
        "",
        "```sh",
        "for f in gen/sca/src/*.cpp gen/sca/components/*/*.cpp; do",
        "  g++ -std=c++17 -fno-exceptions -fno-rtti -Wall -Wextra -fsyntax-only \\",
        '      -I "$WF_RUNTIME_INCLUDE" -I gen/sca/include -I "$(dirname "$f")" "$f"',
        "done",
        "```",
        "",
        "`CMakeLists.txt` builds the same files as the static library `wf_sca_adapters` when it is added to "
        "a build that already defines the target `wf_runtime`.",
        "",
        "Use one lifecycle driver per component at a time: either the application manager (`wf_app_*`) or "
        "the adapter. The adapter does no locking and writes `wf_component.state` when it drives the lifecycle.",
        "",
    ]
    lines += _status_block(view)
    lines += [
        "",
        "## What is uncertain relative to the official SCA 4.1 files",
        "",
        "Each item is a place where the official DTD or IDL may differ from what is written here.",
        "",
        "1. No `DOCTYPE` is declared. The official public identifiers and DTD file names are not known here.",
        "2. SPD: the `type` attribute of `softpkg` and the `aepcompliance` attribute of `implementation` are "
        "written as known from earlier SCA versions, with the values `sca_non_compliant` and "
        "`aep_non_compliant`. They are set on purpose: nothing has been assessed, and an omitted attribute "
        "would default to the positive value. The `softpkg` `version` attribute is omitted because the model "
        "records no component version; `author` is a generator note because the model records no author.",
        "3. SPD: several components are statically linked into one executable per process, so several SPDs "
        "name the same `code` file. The entry point is the executable on Linux and `wf_main` on an RTOS.",
        "4. SCD: `corbaversion` may no longer exist in 4.1; it is written with the value `none`. The "
        "`componenttype` values `resource`, `device` and `service` may be a different enumeration in 4.1. "
        "`componentrepid` is a WaveForge-defined repository id (see `idl/" + view.model + ".components.idl`).",
        "5. SCD: the model's `event` connection class has no `porttype`; it is written as `control`.",
        "6. PRF: a read-only property is written as `mode=\"readonly\"` with `kindtype=\"configure\"`, the "
        "query-only form of earlier versions; 4.1 may name this differently. `ulonglong` and `longlong` are "
        "assumed to be valid simple types. A model `i8` is written as `short` with a range of -128 to 127.",
        "7. SAD: `findcomponent/namingservice` is used for registration information although 4.1 registers "
        "components through a component registry and treats the naming service as optional. Endpoints on "
        "platform components are written as `findby/namingservice`; 4.1 may expect a domain finder or a "
        "device reference instead. `hostcollocation` groups instances per CPU domain; the 4.1 attributes for "
        "process collocation and core affinity are not written.",
        f"8. DCD: `devicemanagersoftpkg` (`{EXTERNAL_DEVICE_MANAGER_SPD}`) and `domainmanager` "
        f"(`{EXTERNAL_DOMAIN_MANAGER_NAME}`) are placeholders for an external core framework, not references "
        "to generated files.",
        "9. The descriptors introduced for deployment in SCA 4.x (platform deployment and application "
        "deployment descriptors) and the domain manager configuration descriptor are not generated. Their "
        "structure is not known well enough here to write them honestly; `platform.md` and `sca_mapping.md` "
        "carry the deployment information instead.",
        "10. `componentinstantiation` ids are derived UUIDs. The identifier the runtime reports is the model "
        "instance id, which is written as `usagename`.",
        "11. `idl/CF_base.idl` is transcribed from knowledge of SCA 4.1 Appendix C: type names, exception "
        "members and operation signatures need checking against the official IDL.",
        "",
        "To validate once the official DTDs are available, set `WF_SCA_DTD_DIR` to their directory and run "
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


def mapping(view: View) -> Artifact:
    ir = view.ir
    lines = [
        f"# Model-to-SCA mapping for {view.model} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        f"Requested standard: {view.standard_text()}.",
        "",
        "## Concepts",
        "",
    ]
    lines += md_table(["Model", "SCA 4.1", "Where it is written"], [
        ["component kind `application`", f"component type `{COMPONENT_TYPE['application']}`; placed by the assembly descriptor",
         "`<Component>.scd.xml`, `<Model>.sad.xml`"],
        ["component kind `device`", f"component type `{COMPONENT_TYPE['device']}`; placed by a device configuration descriptor",
         "`<Component>.scd.xml`, `<Board>_<domain>.dcd.xml`"],
        ["component kind `service`", f"component type `{COMPONENT_TYPE['service']}`; placed by a device configuration descriptor",
         "`<Component>.scd.xml`, `<Board>_<domain>.dcd.xml`"],
        ["implementation in a domain", "`implementation` with `code`, `os`, `processor`, `compiler`", "`<Component>.spd.xml`"],
        ["push interface carrying one message", "an interface with one operation, `void push(in <Message> msg)`",
         "`idl/<Interface>.idl`; repository id in the SCD"],
        ["port, uses or provides", "`uses` / `provides` port", "`<Component>.scd.xml`; names in `<Component>_sca.hpp`"],
        ["property", "`simple` property; `readwrite` is configure and query, `readonly` is query only",
         "`<Component>.prf.xml`; instance values as `simpleref` in the SAD or DCD"],
        ["hook `on_initialize`", "`CF::LifeCycle::initialize`", "`wf_component_ops.initialize`; `initialize()` in `CF/CF.hpp`"],
        ["hook `on_release`", "`CF::LifeCycle::releaseObject`", "`wf_component_ops.release_object`; `releaseObject()`"],
        ["hooks `on_start`, `on_stop`", "`CF::ControllableInterface::start`, `stop`, attribute `started`",
         "`wf_component_ops.start` / `stop`; `start()`, `stop()`, `started()`"],
        ["hook `on_configure`, generated getters", "`CF::PropertySet::configure`, `query`",
         "`wf_component_ops.configure` / `query`; `configure()`, `query()`"],
        ["generated `run_test` operation", "`CF::TestableInterface::runTest`", "`wf_component_ops.run_test`; `runTest()`"],
        ["instance id", "`CF::ComponentIdentifier::identifier`", "`wf_component.identifier`; `usagename` in the SAD or DCD"],
        ["connection", "`connectinterface` with `usesport` and `providesport`", "`<Model>.sad.xml` (or a DCD when both ends are platform components)"],
        ["transport binding of a connection", "a transfer mechanism. Here it is a WaveForge native transport, explicitly NOT a standardised SCA transfer mechanism",
         "XML comment on each `connectinterface`; `docs/interfaces.md`"],
        ["assembly and start order", "assembly with an assembly controller: the first application instance in start order",
         "`<Model>.sad.xml`; driven by `wf_app_*`"],
        ["CPU domain of a board", "a node: `hostcollocation` in the SAD, one device configuration descriptor",
         "`<Model>.sad.xml`, `<Board>_<domain>.dcd.xml`"],
        ["FPGA domain", "not an SCA node: reached through a device proxy on a CPU domain", "`platform.md`"],
    ])
    lines += [
        "",
        "Interfaces every component realises (listed as `supportsinterface` in each SCD):",
        "",
    ]
    lines += [f"- `{repid}`" for _name, repid in CF_SUPPORTED]
    lines += [
        "",
        "`CF::PortAccessor` is not listed in the SCDs because ports are wired statically. The generated C++ "
        "adapter still offers its three operations; they validate against the static tables.",
        "",
        "## Property types",
        "",
    ]
    lines += md_table(["Model type", "SCA simple type", "IDL type", "C++ member of `CF::PropertyValue`"],
                      [[f"`{t}`", f"`{v[0]}`", f"`{v[1]}`", f"`{v[3]}`"] for t, v in SCALARS.items()])
    lines += [
        "",
        "`i8` has no direct SCA simple type: `octet` is unsigned and `char` is a character. It is written as "
        "`short` with a range of -128 to 127.",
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
                     ", ".join(f"`{p['id']}` ({p['direction']} `{p['interface']}`)" for p in comp["ports"]),
                     ", ".join(f"`{p['id']}` ({SCALARS[p['type']][0]}, {p['access']})" for p in comp["properties"])])
    lines += md_table(["Component", "Kind", "Component type", "Package id", "Repository id", "Ports", "Properties"], rows)
    lines += ["", "## Interfaces", ""]
    lines += md_table(["Interface", "Version", "Repository id", "Operation", "IDL file"],
                      [[f"`{i['id']}`", i["version"], f"`{view.interface_repid(i['id'])}`",
                        f"`void push(in {i['message']} msg)`", f"`idl/{i['id']}.idl`"] for i in ir["interfaces"]])
    lines += [
        "",
        "The repository id carries the major and minor number of the model version; the patch number is dropped.",
        "",
        "## Instances",
        "",
    ]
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
                       "Placed by", "Instantiation id"], rows)
    lines += ["", "## Connections", ""]
    rows = []
    for conn in view.connections:
        doc = view.conn_doc[conn["id"]]
        where = f"`{view.sad_name()}`" if doc == "sad" else (f"`{view.dcd_name(doc)}`" if doc else "not written")
        tr = conn["transport"]
        rows.append([f"`{conn['id']}`", f"`{conn['from']['instance']}.{conn['from']['port']}`",
                     f"`{conn['to']['instance']}.{conn['to']['port']}`", f"`{conn['interface']}`", conn["class"],
                     f"{tr['id']} ({tr['qualification']}); WaveForge native, not a standardised SCA transfer mechanism",
                     where])
    lines += md_table(["Connection", "Uses end", "Provides end", "Interface", "Class", "Transfer mechanism", "Written in"], rows)
    lines += [
        "",
        "An end that is placed by the same descriptor as the connection is written as a "
        "`componentinstantiationref`. An end on a platform component placed by another descriptor is written "
        f"as `findby/namingservice` with the name `{view.model}/<instance>`.",
        "",
        f"Assembly controller: " + (f"`{next(i for i in ir['start_order'] if view.placed_in[i] == 'sad')}`"
                                     if view.has_sad else "none (the model has no application instance, so no SAD is written)")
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
        "would load and control the RTOS image is not defined here.",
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
                             f"`{view.registration_name(inst['id'])}`"])
    if rows:
        lines += md_table(["Descriptor", "Instance", "Component", "Kind", "Realised as", "Lookup name used by the SAD"], rows)
    else:
        lines.append("This deployment has no device or service instance, so no device configuration descriptor is written.")
    if view.unplaced:
        lines += ["", "Not represented in any descriptor (no CPU domain available): "
                  + ", ".join(f"`{i}`" for i in view.unplaced) + "."]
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
def trace_rows(view: View) -> list[list[str]]:
    ir = view.ir
    model = view.model
    sw = {c["id"] for c in view.software_components()}
    all_ids = ";".join(c["id"] for c in ir["components"])
    sw_ids = ";".join(c["id"] for c in ir["components"] if c["id"] in sw) or "none"
    assemblies = "; ".join(f"gen/processes/{p['id']}/assembly.c" for p in ir["processes"] if p["kind"] != "fpga")
    mains = "; ".join(f"gen/processes/{p['id']}/wf_main.c" for p in ir["processes"] if p["kind"] != "fpga")
    rows: list[list[str]] = []

    def add(family, capability, ref, applies, realised, responsibility):
        rows.append([family, capability, ref, applies, realised, responsibility, "", "UNDETERMINED", "NOT_RUN", ""])

    # -- per component ------------------------------------------------------
    for comp in ir["components"]:
        cid = comp["id"]
        insts = view.instances_of(cid)
        impls = sorted({i["implementation"] for i in insts if not view.is_fpga(i)})
        gen_c = f"gen/components/{cid}/{cid}_gen.c"
        user_c = "; ".join(f"user/{cid}/{cid}_{impl}.c" for impl in impls)
        adapter = f"gen/sca/components/{cid}/{cid}_sca.cpp ({cid}_Resource); gen/sca/src/Resource.cpp"
        add("descriptors", "Software package descriptor", "SPD", cid, f"gen/sca/{view.spd_name(cid)}", "generated")
        add("descriptors", "Software component descriptor", "SCD", cid, f"gen/sca/{view.scd_name(cid)}", "generated")
        if comp["properties"]:
            add("descriptors", "Properties descriptor", "PRF", cid, f"gen/sca/{view.prf_name(cid)}", "generated")
        for iface in sorted({p["interface"] for p in comp["ports"]}):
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
        add("lifecycle_initialize_release", "initialize and releaseObject callable through the SCA interface",
            "CF::LifeCycle", cid, adapter, "generated")
        add("start_stop_control", "start and stop operations", "CF::ControllableInterface::start; CF::ControllableInterface::stop",
            cid, f"{gen_c} (wf_component_ops.start, wf_component_ops.stop)", "generated")
        add("start_stop_control", "start and stop behaviour of the component", "CF::ControllableInterface::start; CF::ControllableInterface::stop",
            cid, f"{user_c} ({cid}_on_start, {cid}_on_stop)", "user")
        add("start_stop_control", "start, stop and the started attribute callable through the SCA interface",
            "CF::ControllableInterface", cid, adapter, "generated")
        if comp["properties"]:
            add("property_configure_query", "configure of a read-write property", "CF::PropertySet::configure", cid,
                f"{gen_c} (wf_component_ops.configure)", "generated")
            add("property_configure_query", "Component reaction to a configured property", "CF::PropertySet::configure", cid,
                f"{user_c} ({cid}_on_configure)", "user")
            add("property_configure_query", "query of read-write and read-only properties", "CF::PropertySet::query", cid,
                f"{gen_c} (wf_component_ops.query)", "generated")
            add("property_configure_query", "configure with an unknown property id or a wrong type is rejected",
                "CF::PropertySet::configure (InvalidConfiguration, PartialConfiguration)", cid,
                f"{adapter}; {gen_c} (wf_component_ops.configure)", "generated")
            add("property_configure_query", "configure of a read-only property is rejected",
                "CF::PropertySet::configure (InvalidConfiguration, PartialConfiguration)", cid,
                f"{adapter} (wf_property_desc.readonly); {gen_c} (wf_component_ops.configure)", "generated")
            add("property_configure_query", "query with an unknown property id is rejected",
                "CF::PropertySet::query (UnknownProperties)", cid, adapter, "generated")
            add("property_configure_query", "configure and query callable through the SCA interface, with typed helpers",
                "CF::PropertySet", cid, f"gen/sca/components/{cid}/{cid}_sca.hpp; {adapter}", "generated")
        add("testable_interface", "runTest operation", "CF::TestableInterface::runTest", cid,
            f"{gen_c} (wf_component_ops.run_test)", "generated")
        add("testable_interface", "runTest callable through the SCA interface; unknown test id reported",
            "CF::TestableInterface::runTest (UnknownTest)", cid, adapter, "generated")
        add("port_connection", "Ports listed by name with their interface repository id",
            "CF::PortAccessor::getProvidesPorts; SCD ports", cid,
            f"gen/sca/components/{cid}/{cid}_sca.cpp (k_ports); gen/sca/{view.scd_name(cid)}", "generated")
        if comp["kind"] == "device":
            add("device_management", "Capacity, administrative, operational and usage state of a device",
                "CF::CapacityManagement; CF::AdministratableInterface; CF::DeviceAttributes", cid,
                "not realised in this version", "user")

    # -- assembly -----------------------------------------------------------
    sad = f"gen/sca/{view.sad_name()}" if view.has_sad else "not generated: the model has no application instance"
    add("descriptors", "Software assembly descriptor", "SAD", "assembly", sad, "generated")
    for dom in view.dcd_domains:
        add("descriptors", f"Device configuration descriptor of CPU domain {dom}", "DCD", "assembly",
            f"gen/sca/{view.dcd_name(dom)}", "generated")
    add("descriptors", "Component interfaces defined in IDL", "SCD componentrepid", all_ids,
        f"gen/sca/idl/{model}.components.idl; gen/sca/idl/CF_base.idl", "generated")
    add("descriptors", "Descriptors validated against the official DTDs", "SPD; SCD; PRF; SAD; DCD", "assembly",
        "tests/sca with WF_SCA_DTD_DIR set to the official DTD directory", "user")
    add("descriptors", "Base interface IDL checked against the official IDL", "SCA 4.1 Appendix C", "assembly",
        "gen/sca/idl/CF_base.idl is a transcription and must be replaced or compared", "user")
    add("descriptors", "Deployment descriptors (platform deployment, application deployment, domain manager configuration)",
        "PDD; ADD; DMD", "assembly", "not generated in this version", "generated")
    add("component_identification", "Identifier assigned from the assembly descriptor", "SAD componentinstantiation",
        "assembly", f"{sad} (usagename is the identifier the runtime reports; the id attribute is a derived UUID)", "generated")
    add("port_connection", "Connections between uses and provides ports are made", "SAD connectinterface; CF::PortAccessor::connectUsesPorts",
        "assembly", f"{assemblies} (static wiring)", "generated")
    add("port_connection", "Connection request at run time", "CF::PortAccessor::connectUsesPorts", sw_ids,
        "gen/sca/src/Resource.cpp (validates port and connection id; returns STATICALLY_CONNECTED; no dynamic connection)", "generated")
    add("port_connection", "Disconnection", "CF::PortAccessor::disconnectPorts", sw_ids,
        "gen/sca/src/Resource.cpp (validates only); links end at wf_app_release", "runtime")
    add("port_connection", "Dynamic connection and disconnection by a core framework", "CF::PortAccessor",
        "assembly", "not realised: wiring is static in this version", "external_core_framework")
    add("lifecycle_initialize_release", "Assembly initialised in start order, with rollback on failure", "CF::LifeCycle::initialize",
        "assembly", "wf_app_initialize", "runtime")
    add("lifecycle_initialize_release", "Assembly released in reverse order", "CF::LifeCycle::releaseObject",
        "assembly", "wf_app_release", "runtime")
    add("start_stop_control", "Assembly started in start order, with rollback on failure", "CF::ControllableInterface::start",
        "assembly", "wf_app_start", "runtime")
    add("start_stop_control", "Assembly stopped in reverse order", "CF::ControllableInterface::stop",
        "assembly", "wf_app_stop", "runtime")
    add("start_stop_control", "Started state of each component", "CF::ControllableInterface::started",
        "assembly", "wf_component.state (owned by the application manager)", "runtime")
    add("property_configure_query", "Initial property values applied before start", "SAD componentproperties; CF::PropertySet::configure",
        "assembly", f"{mains} (configure step); {sad}", "generated")
    add("property_configure_query", "configure by instance and property id", "CF::PropertySet::configure",
        "assembly", "wf_app_configure", "runtime")
    add("property_configure_query", "query by instance and property id", "CF::PropertySet::query",
        "assembly", "wf_app_query", "runtime")
    add("core_framework_registration", "Component registration with a core framework", "CF::ComponentRegistry::registerComponent",
        all_ids, "none: needs an external core framework", "external_core_framework")
    add("core_framework_registration", "Application installation, creation and release by a core framework",
        "ApplicationFactory; ApplicationManager; DomainManager", "assembly",
        "none: wf_app is an in-house application manager, not a core framework", "external_core_framework")
    add("core_framework_registration", "Device and service registration with a device manager", "DeviceManager; DCD",
        "assembly", f"none: {EXTERNAL_DEVICE_MANAGER_SPD} is a placeholder", "external_core_framework")
    add("core_framework_registration", "Lookup of platform components named in the assembly descriptor", "SAD findby",
        "assembly", f"none: names of the form {model}/<instance> are written, nothing resolves them", "external_core_framework")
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
        "matrix, organised by capability family because the official requirement tags are not available here.",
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
        ["`official_tag`", "Empty. The official requirement tag goes here"],
        ["`applicability`", "`UNDETERMINED` until someone decides against the official list"],
        ["`status`", "`NOT_RUN` until a test or inspection has been done"],
        ["`evidence`", "Empty. Reference to the test log, review record or report"],
    ])
    doc += [
        "",
        "## How to fill it",
        "",
        "1. Obtain the official SCA 4.1 application requirements list from the JTEL and the specification "
        "with its appendices.",
        "2. For each official requirement that applies to an application or device component, find the row "
        "of the matching capability and write the official tag into `official_tag`. Add rows for "
        "requirements that have no row; do not force a requirement onto a row that does not match. "
        "No tag number in this file was invented: the column is empty on purpose.",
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
        f"{NOT_CLAIMED} Every row starts as `UNDETERMINED` and `NOT_RUN`. Nothing is claimed until an "
        "independent assessment has been carried out against the official requirements.",
    ]
    return [Artifact(path="gen/sca/traceability.csv", content=buf.getvalue(), backend=BACKEND,
                     origin=f"model:{view.model}"),
            _art("traceability.md", doc, f"model:{view.model}")]


def plan(view: View, artifacts: list[Artifact]) -> list[Artifact]:
    return [readme(view, artifacts), mapping(view), platform(view)] + traceability(view)
