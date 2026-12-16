"""sca_corba backend: the generated waveform behind CORBA objects (omniORB), SCA 4.1-aligned.

`plan(ir)` is a pure function of the resolved IR. It emits nothing unless the model's standard
is "sca". Output goes under gen/sca_corba/:

  README.md                      always: what is mapped, what is not, how to run it, or why
                                 nothing is built for this deployment
  CMakeLists.txt                 detects omniORB and omniidl, skips cleanly when they are absent
  idl/                           the application-level object and the component interfaces served
  include/wf_corba/, src/        servants over the SCA backend's adapter classes, the server
  processes/<process>/           main() of the server of one Linux process
  client/sca_corba_client.cpp    the client that drives a server

The backend builds on the output of the native backend (gen/processes/<p>/assembly.c, the
component libraries) and of the sca backend (gen/sca/idl, the adapter classes). It asks the sca
backend for its plan to learn the file names, so the two cannot drift apart.

Optional transfer mechanism for the Linux management plane only: the ORB allocates and runs
its own threads. It is excluded from the zero-heap claim; the data plane keeps using the static
transports. Nothing here is verified against the official SCA 4.1 IDL (draft).
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from wf.artifacts import Artifact

BACKEND = "sca_corba"
ROOT = "gen/sca_corba"
_TEMPLATES = Path(__file__).resolve().parent / "templates"

# Tool versions the generated code was developed and run with (recorded in the README).
TOOLING = (
    ("omniORB (libomniorb4-dev, libomniorb4-3t64, libomnithread4-dev)", "4.3.2+ds1-1.1build2"),
    ("omniidl (IDL compiler, back end cxx)", "4.3.2+ds1-1.1build2"),
    ("omniorb-nameserver (omniNames), omniorb (nameclt, catior); optional", "4.3.2+ds1-1.1build2"),
    ("g++", "13.3.0"),
    ("CMake", "3.28.3"),
)
INSTALL_COMMAND = "apt-get install -y libomniorb4-dev omniidl omniorb-nameserver omniorb"

# Module of the application-level interface (idl/WFRemote.idl). A model with this id cannot be served.
REMOTE_MODULE = "WFRemote"

# WP-G: the framework IDL of the sca backend (gen/sca/framework/idl) compiled into the stubs, and
# the facade's file services compiled into the server (gen/sca/framework/src).
FRAMEWORK_IDL = ("CF_framework.idl", "CF_StandardEvent.idl", "CosEventComm.idl")
FRAMEWORK_SOURCES = ("FileServices.cpp", "framework_files.cpp")


def _template(name: str) -> str:
    return (_TEMPLATES / name).read_text(encoding="utf-8")


def _art(path: str, content: str, origin: str) -> Artifact:
    return Artifact(path=f"{ROOT}/{path}", content=content, backend=BACKEND, origin=origin)


def _c_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Plan:
    """What the backend needs to know: the IR, the sca backend's files, the Linux processes."""

    def __init__(self, ir: dict):
        from wf.generators import sca
        from wf.generators.sca.code import idl_name

        self.ir = ir
        self.model = ir["model_id"]
        self.deployment = ir["deployment"]
        self.tool = ir["tool_version"]
        self.idl_name = idl_name
        self.components = {c["id"]: c for c in ir["components"]}
        self.instances = {i["id"]: i for i in ir["instances"]}

        self.sca = {a.path: a for a in sca.plan(ir)}
        self.idl_files = sorted(PurePosixPath(p).name for p in self.sca
                                if p.startswith("gen/sca/idl/") and p.endswith(".idl"))
        self.cf_idl = self.sca["gen/sca/idl/CF_base.idl"].content if "gen/sca/idl/CF_base.idl" in self.sca else ""
        self.adapter_sources, self.adapter_includes = self._adapter_library()
        self.components_idl = self._sca_text(f"gen/sca/idl/{self.model}.components.idl")
        self.devices_idl = self._sca_text(f"gen/sca/idl/{self.model}.devices.idl")
        # The device interfaces and the application manager, when the sca backend has them.
        self.has_device_idl = ("CF_device.idl" in self.idl_files and bool(self.devices_idl)
                               and "wf_sca/Device.hpp" in self.adapter_headers())
        self.has_application_manager = ("CF_application.idl" in self.idl_files
                                        and "wf_sca/ApplicationManager.hpp" in self.adapter_headers())
        # Interfaces of module CF that gen/sca/idl only declares ("interface X;") and never
        # defines. Their C++ stubs do not link, so idl/WFPlaceholders.idl defines them empty.
        idl_text = "\n".join(self.sca[p].content for p in sorted(self.sca)
                             if p.startswith("gen/sca/idl/") and p.endswith(".idl"))
        forward = sorted(set(re.findall(r"^\s*interface\s+(\w+)\s*;", idl_text, re.M)))
        self.placeholders = [n for n in forward
                             if not re.search(r"^\s*interface\s+" + n + r"\s*[:{]", idl_text, re.M)]
        self.placeholder_includes = sorted(
            PurePosixPath(p).name for p in self.sca
            if p.startswith("gen/sca/idl/") and p.endswith(".idl")
            and any(re.search(r"^\s*interface\s+" + n + r"\s*;", self.sca[p].content, re.M)
                    for n in self.placeholders))

        # WP-G: the facade's file services and event channels are served too when the sca backend
        # wrote the framework IDL (gen/sca/framework/idl) and the file services sources.
        self.framework_idl = [f"framework/idl/{n}" for n in FRAMEWORK_IDL]
        self.framework_sources = [f"framework/src/{n}" for n in FRAMEWORK_SOURCES]
        self.has_framework = (all(f"gen/sca/{p}" in self.sca for p in self.framework_idl + self.framework_sources)
                              and "gen/sca/framework/include/wf_sca/FileServices.hpp" in self.sca
                              and {"CF_application.idl", "CF_device.idl"} <= set(self.idl_files))

        self.reason = ""          # why nothing is built, when nothing is
        self.servers: list[dict] = []
        self.other_processes: list[dict] = []
        self._find_servers()
        # WP-G: the facade's DomainManager, DeviceManagers, ApplicationFactory and ApplicationManager
        # are served by a domain server when the sca backend wrote the facade for a served process.
        self.domain = self._find_domain()

    # -- WP-G: the facade library and the process it runs ------------------------------------
    def _find_domain(self) -> dict | None:
        """The domain server: the process of gen/sca/framework/main/<process>_sca_main.cpp, the
        sources and compile definitions of wf_sca_framework (gen/sca/framework/CMakeLists.txt)."""
        cmake = self.sca.get("gen/sca/framework/CMakeLists.txt")
        if not self.has_framework or not self.has_application_manager or cmake is None:
            return None
        m = re.search(r"add_library\(wf_sca_framework\s+STATIC\s+([^)]*)\)", cmake.content)
        sources = [s for s in m.group(1).split() if s.endswith(".cpp")] if m else []
        m = re.search(r"target_compile_definitions\(wf_sca_framework\s+PUBLIC\s+([^)]*)\)", cmake.content)
        definitions = m.group(1).split() if m else []
        mains = [PurePosixPath(p).name[:-len("_sca_main.cpp")] for p in self.sca
                 if p.startswith("gen/sca/framework/main/") and p.endswith("_sca_main.cpp")]
        servers = [srv for srv in self.servers if srv["process"] in mains]
        if not sources or len(servers) != 1 or not all(f"gen/sca/framework/{s}" in self.sca for s in sources):
            return None
        server = servers[0]
        own = {PurePosixPath(s).name for s in self.framework_sources}
        return {
            "process": server["process"],
            "exe": f"{self.model.lower()}_corba_domain",
            "cmake_dir": server["cmake_dir"],
            "libraries": server["libraries"],
            # FileServices.cpp and framework_files.cpp are in wf_corba_file_services already
            "sources": [f"framework/{s}" for s in sources if PurePosixPath(s).name not in own],
            "definitions": definitions,
        }

    # -- the sca backend's adapter library -------------------------------------------------
    def _adapter_library(self) -> tuple[list[str], list[str]]:
        """Sources and include directories of wf_sca_adapters, relative to gen/sca."""
        cmake = self.sca.get("gen/sca/CMakeLists.txt")
        sources: list[str] = []
        includes: list[str] = []
        if cmake is not None:
            text = re.sub(r"#[^\n]*", "", cmake.content)
            m = re.search(r"add_library\(wf_sca_adapters\s+STATIC\s+([^)]*)\)", text)
            if m:
                sources = [s for s in m.group(1).split() if s.endswith(".cpp")]
                # WP-G: sources and include directories added to the library further down (the platform
                # devices, execute parameters) belong to it as well.
                for extra in re.findall(r"target_sources\(wf_sca_adapters\s+PRIVATE\s+([^)]*)\)", text):
                    sources += [s for s in extra.split() if s.endswith(".cpp") and s not in sources]
            prefix = "${CMAKE_CURRENT_SOURCE_DIR}/"
            for found in re.findall(r"target_include_directories\(wf_sca_adapters\s+PUBLIC\s+([^)]*)\)", text):
                includes += [s[len(prefix):] for s in found.split() if s.startswith(prefix) and s[len(prefix):] not in includes]
        if not sources:   # the library is described differently: fall back to the file layout
            sources = sorted(p[len("gen/sca/"):] for p in self.sca
                             if p.endswith(".cpp") and (p.startswith("gen/sca/src/") or p.startswith("gen/sca/components/")))
        if not includes:
            includes = ["include"] + sorted({str(PurePosixPath(s).parent) for s in sources if s.startswith("components/")})
        return sources, includes

    def adapter_headers(self) -> list[str]:
        """Headers of the adapter library, as include names, base classes first."""
        names = []
        for inc in self.adapter_includes:
            prefix = f"gen/sca/{inc}/"
            for path in sorted(self.sca):
                if path.startswith(prefix) and path.endswith(".hpp"):
                    names.append(path[len(prefix):])
        order = {"CF/CF.hpp": 0, "wf_sca/Resource.hpp": 1}
        return sorted(dict.fromkeys(names), key=lambda n: (order.get(n, 2 if "/" in n else 3), n))

    def _sca_text(self, path: str) -> str:
        return self.sca[path].content if path in self.sca else ""

    def served(self, component: str) -> dict:
        """How one component is served: the IDL interface (and with it the skeleton class), the
        adapter class of the sca backend, and whether the device interfaces are served."""
        model = self.idl_name(self.model)
        name = self.idl_name(component)
        header = self.adapter_header_text(component)
        declared = re.compile(r"\binterface\s+" + re.escape(name) + r"\s*:([^{]*)\{")
        if (self.has_device_idl and declared.search(self.devices_idl)
                and re.search(r"\bclass\s+" + re.escape(component) + r"_Device\b", header)):
            return {"module": "Devices", "interface": f"{model}::Devices::{name}", "device": True,
                    "adapter": f"{component}_Device", "two_args": True,
                    "header": f"{self.model}.devices.hh"}
        cls = f"{component}_Resource"
        two_args = re.search(re.escape(cls) + r"\(\s*wf_app\s*&", header) is not None
        m = declared.search(self.components_idl)
        if m and "PortAccessor" in m.group(1):
            return {"module": "Components", "interface": f"{model}::Components::{name}", "device": False,
                    "adapter": cls, "two_args": two_args, "header": f"{self.model}.components.hh"}
        # The component interface has no PortAccessor: idl/<Model>_remote.idl adds it.
        return {"module": "Remote", "interface": f"{model}::Remote::{name}", "device": False,
                "adapter": cls, "two_args": two_args, "header": f"{self.model}_remote.hh"}

    def remote_components(self) -> list[str]:
        return [c for c in _served_components(self) if self.served(c)["module"] == "Remote"]

    def adapter_header_text(self, component: str) -> str:
        for path, art in self.sca.items():
            if path.endswith(f"/{component}_sca.hpp"):
                return art.content
        return ""

    def nonscalar_rows(self) -> list[list[str]]:
        """README rows for the property types that are not scalars."""
        return [
            ["`string`", "`string`; longer than `max_length` is refused"],
            ["`struct`", "`CF::Properties`, one `DataType` per field (id = field id, value as in this table); "
                         "`configure` may name a subset of the fields, the others keep their value"],
            ["`sequence`", "`CORBA::OctetSeq`, `UShortSeq`, `ULongSeq`, `ULongLongSeq`, `ShortSeq` (also for `i8`), "
                           "`LongSeq`, `LongLongSeq`, `BooleanSeq`, `FloatSeq`, `DoubleSeq` by element type; more than "
                           "`max_count` elements is refused. The SCA 4.1 IDL names such sequences `CF::ULongSeq` and "
                           "so on; the standard `CORBA::` sequences used here have the same element types (draft)"],
        ]

    # -- which processes get a server ------------------------------------------------------
    def _find_servers(self) -> None:
        from wf.generators.native import view as native_view

        if not self.sca or not self.idl_files:
            self.reason = "the sca backend produced no IDL for this model"
            return
        if self.model.lower() == REMOTE_MODULE.lower():
            self.reason = (f"the model id '{self.model}' collides with the IDL module {REMOTE_MODULE} "
                           "of the application-level interface")
            return
        view = native_view.build(self.ir)
        linux = []
        for proc in view["processes"]:
            if proc["execution"] == "native_process" and proc["kind"] == "linux" and proc.get("platform"):
                linux.append(proc)
            else:
                self.other_processes.append(proc)
        # processes of the deployment the native view does not list (the simulated FPGA domain)
        listed = {p["id"] for p in view["processes"]}
        self.other_processes += [{"id": p["id"], "kind": p["kind"], "execution": p.get("execution", "")}
                                 for p in self.ir.get("processes", []) if p["id"] not in listed]
        if not linux:
            kinds = sorted({f"{p['kind']}/{p['execution']}" for p in view["processes"]}) or ["none"]
            self.reason = ("deployment '" + self.deployment + "' has no Linux process that runs on the build host "
                           "(processes: " + ", ".join(kinds) + "). The CORBA server is built with the host "
                           "tool chain and hosts a Linux process; cross-compiled Linux domains, RTOS domains "
                           "and FPGA domains are not served")
            return
        start = {inst: n for n, inst in enumerate(self.ir.get("start_order", []))}
        base = f"{self.model.lower()}_corba_server"
        for proc in linux:
            ids = [i["id"] for i in proc["instances"]]
            ids.sort(key=lambda i: start.get(i, len(start)))
            self.servers.append({
                "process": proc["id"],
                "exe": base if len(linux) == 1 else f"{base}_{proc['id']}",
                "cmake_dir": proc["cmake_dir"],
                "instances": [self.instances[i] for i in ids],
                "libraries": [f"wf_component_{v['id']}_{v['impl']}" for v in proc["variants"]],
            })


# ------------------------------------------------------------------------------------ files

def _remote_idl(plan: Plan) -> str:
    model = plan.idl_name(plan.model)
    guard = f"WF_SCA_CORBA_{plan.model.upper()}_REMOTE_IDL"
    lines = [
        f"// {plan.model}_remote.idl - the component interfaces served over CORBA, model {plan.model}.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend). Do not edit: change the model.",
        "//",
        f"// Each interface is the component interface of {plan.model}.components.idl (the repository id",
        "// named by componentrepid in the software component descriptor) plus CF::PortAccessor, so",
        "// that one object reference offers every base application interface of the component.",
        "// SCA 4.1-aligned, draft, unverified against the official files.",
        "",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        '#include "CF_base.idl"',
        f'#include "{plan.model}.components.idl"',
        "",
        f"module {model} {{",
        "    module Remote {",
    ]
    for comp in plan.remote_components():
        name = plan.idl_name(comp)
        lines += ["", f"        interface {name} : ::{model}::Components::{name}, CF::PortAccessor {{", "        };"]
    lines += ["", "    };", "};", "", f"#endif // {guard}", ""]
    return "\n".join(lines)


def _served_components(plan: Plan) -> list[str]:
    seen: dict[str, None] = {}
    for server in plan.servers:
        for inst in server["instances"]:
            seen.setdefault(inst["component"])
    return sorted(seen)


def _lightweight_hpp(plan: Plan) -> str:
    lines = [
        "// wf_corba/lightweight.hpp - the SCA backend's adapter classes, with their namespace CF renamed.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend). Do not edit.",
        "//",
        "// gen/sca/include/CF/CF.hpp (heap-free C++ mapping) and the omniORB C++ mapping of the same",
        "// IDL both define namespace CF. In the CORBA programs the lightweight one is WFCF: the",
        "// adapter headers are included here, and their sources are compiled by ../../CMakeLists.txt,",
        "// with the macro CF defined as WFCF. Include this file instead of the adapter headers.",
        "#ifndef WF_CORBA_LIGHTWEIGHT_HPP",
        "#define WF_CORBA_LIGHTWEIGHT_HPP",
        "",
        "// Everything the adapter headers include is included first, so the rename cannot reach it.",
        "#include <cstddef>",
        "#include <cstdint>",
        "#include <cstring>",
        "",
        '#include "wf/wf.h"',
        "",
        "#ifdef CF",
        '#error "the macro CF is already defined"',
        "#endif",
        "#define CF WFCF",
    ]
    lines += [f'#include "{name}"' for name in plan.adapter_headers()]
    lines += ["#undef CF", "", "#endif  // WF_CORBA_LIGHTWEIGHT_HPP", ""]
    return "\n".join(lines)


def _features_hpp(plan: Plan) -> str:
    """Compile-time switches read from the IDL text of the sca backend, so that the servants
    follow the IDL when its owner brings it closer to the official files."""
    official_invalid_port = "ConnectionErrorType" in plan.cf_idl
    lines = [
        "// wf_corba/idl_features.hpp - what the IDL in gen/sca/idl looks like in this tree.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend). Do not edit.",
        "#ifndef WF_CORBA_IDL_FEATURES_HPP",
        "#define WF_CORBA_IDL_FEATURES_HPP",
        "",
        "// 1: CF::PortAccessor::InvalidPort carries `ConnectionErrorType invalidConnections`",
        "//    (as in the SCA 4.1 Appendix C IDL); 0: it carries `errorCode` and `msg`.",
        f"#define WF_CORBA_INVALID_PORT_HAS_CONNECTION {1 if official_invalid_port else 0}",
        "",
        "// 1: the base device interfaces exist (CF_device.idl, <Model>.devices.idl, wf_sca/Device.hpp)",
        "//    and the device components are served with them.",
        f"#define WF_CORBA_HAS_DEVICE_IDL {1 if plan.has_device_idl else 0}",
        "",
        "// 1: CF::ApplicationManager exists (CF_application.idl, wf_sca/ApplicationManager.hpp): the",
        "//    application object inherits it and delegates to the adapter.",
        f"#define WF_CORBA_HAS_APPLICATION_MANAGER {1 if plan.has_application_manager else 0}",
        "",
        "// 1: the framework IDL and the facade's file services exist (gen/sca/framework): the server",
        "//    also serves CF::FileManager (/domain, read-only) and CF::EventChannelRegistry (WP-G).",
        f"#define WF_CORBA_HAS_FRAMEWORK {1 if plan.has_framework else 0}",
        "",
        "// 1: the facade's DomainManager, DeviceManagers, ApplicationFactory and ApplicationManager are",
        "//    served by the domain server (include/wf_corba/domain.hpp, idl/WFDomain.idl; WP-G).",
        f"#define WF_CORBA_HAS_DOMAIN {1 if plan.domain else 0}",
        "",
        "#endif  // WF_CORBA_IDL_FEATURES_HPP",
        "",
    ]
    return "\n".join(lines)


WF_TYPES = {"u8": "WF_T_U8", "u16": "WF_T_U16", "u32": "WF_T_U32", "u64": "WF_T_U64", "i8": "WF_T_I8",
            "i16": "WF_T_I16", "i32": "WF_T_I32", "i64": "WF_T_I64", "bool": "WF_T_BOOL", "f32": "WF_T_F32",
            "f64": "WF_T_F64", "string": "WF_T_STRING"}
SCALAR_BYTES = {"u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8, "bool": 1,
                "f32": 4, "f64": 8}


def _property_layouts(plan: Plan) -> str:
    """Where the fields of struct properties and the items of sequence properties are in memory,
    from the offsets the resolver put into the IR."""
    lines = [
        "// property_layouts.cpp - the in-memory layout of the struct and sequence properties of the model.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend) for deployment {plan.deployment}.",
        "// Do not edit: change the model.",
        "//",
        "// The offsets are those of the generated C types <Component>_<property>_t (the resolver computes",
        "// them and the generated C code asserts them). The servants use them to convert between the",
        "// runtime's value and CORBA::Any; see wf_corba/servants.hpp.",
        '#include "wf_corba/servants.hpp"',
        "",
        "namespace wf_corba {",
        "",
    ]
    rows = []
    fields_out: list[str] = []
    for comp_id in _served_components(plan):
        for prop in plan.components[comp_id]["properties"]:
            if prop["type"] == "struct":
                var = f"k_fields_{comp_id}_{prop['id']}"
                fields_out.append(f"const FieldLayout {var}[] = {{")
                for f in prop["fields"]:
                    fields_out.append(f"    {{{_c_string(f['id'])}, {WF_TYPES[f['type']]}, {int(f['offset'])}u, "
                                      f"{int(f['storage_bytes'])}u}},")
                fields_out += ["};", ""]
                rows.append(f"    {{{_c_string(comp_id)}, {_c_string(prop['id'])}, WF_T_U8, 0u, 0u, 0u, {var}, "
                            f"{len(prop['fields'])}u}},")
            elif prop["type"] == "sequence":
                rows.append(f"    {{{_c_string(comp_id)}, {_c_string(prop['id'])}, {WF_TYPES[prop['elem']]}, "
                            f"{SCALAR_BYTES[prop['elem']]}u, {int(prop['max_count'])}u, {int(prop['items_offset'])}u, "
                            "nullptr, 0u},")
    if fields_out:
        lines += ["namespace {", ""] + fields_out + ["}  // namespace", ""]
    lines += ["// {component, property, element type, element bytes, max_count, items offset, fields, field count}",
              "const PropertyLayout k_property_layouts[] = {"]
    lines += rows
    lines += ["    {nullptr, nullptr, WF_T_U8, 0u, 0u, 0u, nullptr, 0u}   // terminator", "};", "",
              "}  // namespace wf_corba", ""]
    return "\n".join(lines)


def _placeholders_idl(plan: Plan) -> str:
    lines = [
        "// WFPlaceholders.idl - empty definitions of interfaces that gen/sca/idl only declares.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend). Do not edit.",
        "//",
        "// STATUS: placeholder, NOT the SCA definition. The IDL of the SCA backend declares these",
        "// interfaces of module CF (\"interface X;\") as parameter types and does not define them.",
        "// The C++ stubs omniidl generates for a declared-only interface do not link, so each one is",
        "// defined here, empty, for the CORBA programs of this directory only. No object of these",
        "// types is served and no operation that takes one is supported. With the official SCA 4.1",
        "// IDL this file is not needed.",
        "",
        "#ifndef WF_SCA_CORBA_PLACEHOLDERS_IDL",
        "#define WF_SCA_CORBA_PLACEHOLDERS_IDL",
        "",
    ]
    lines += [f'#include "{name}"' for name in plan.placeholder_includes]
    lines += ["", "module CF {"]
    lines += [f"    interface {name} {{\n    }};" for name in plan.placeholders]
    lines += ["};", "", "#endif // WF_SCA_CORBA_PLACEHOLDERS_IDL", ""]
    return "\n".join(lines)


def _wfremote_idl(plan: Plan) -> str:
    if plan.has_application_manager:
        status = [
            "// STATUS: draft, unverified against the official files. WaveformApplication is the",
            "// CF::ApplicationManager of idl/CF_application.idl (written by the SCA backend; see the",
            "// status note in that file) for the assembly of one server process, plus",
            "// CF::ComponentIdentifier and one WaveForge-specific attribute that lists the component",
            "// objects. The attribute is not part of SCA: in the specification the components of an",
            "// application are reported through the registration data of a core framework, which is",
            "// not there. Narrow the object to CF::ApplicationManager to use only the SCA part.",
        ]
        include = '#include "CF_application.idl"'
        ports = [
            "    //   CF::PortAccessor           the connection table of the process: an entry names a",
            "    //                              connection by its id (portName is optional).",
            "    //                              connectUsesPorts / disconnectPorts connect and disconnect",
            "    //                              at run time; getProvidesPorts with an empty request",
            "    //                              lists every connection with its provides end.",
            "    //   name                       CF::ApplicationManager::name: the application name.",
        ]
        interface = [
            "    interface WaveformApplication : CF::ApplicationManager, CF::ComponentIdentifier {",
            "        readonly attribute ComponentEntries components;    // in start order",
        ]
    else:
        status = [
            "// STATUS: WaveForge-specific, draft. This is NOT an SCA interface. It plays the role the",
            "// SCA 4.1 ApplicationManager plays for a running application (one object through which",
            "// the whole assembly is initialised, configured, started, stopped and released), but it is",
            "// not CF::ApplicationManager and it has not been compared with the official SCA 4.1 IDL",
            "// (draft, unverified against the official files).",
            "//",
            "// It inherits the SCA 4.1 base application interfaces of idl/CF_base.idl (written by the",
            "// SCA backend; see the status note in that file).",
        ]
        include = ""
        ports = [
            "    //   CF::PortAccessor           the assembly has no external ports: empty requests succeed,",
            "    //                              anything else raises InvalidPort.",
        ]
        interface = [
            "    interface WaveformApplication : CF::ComponentIdentifier, CF::LifeCycle, CF::ControllableInterface,",
            "                                    CF::PropertySet, CF::TestableInterface, CF::PortAccessor {",
            "        readonly attribute string name;                    // application name",
            "        readonly attribute ComponentEntries components;    // in start order",
        ]
    return (_template("WFRemote.idl.tmpl").replace("@TOOL@", plan.tool)
            .replace("@STATUS@", "\n".join(status))
            .replace("@APP_INCLUDE@\n", include + "\n" if include else "")
            .replace("@PORTS_COMMENT@", "\n".join(ports))
            .replace("@INTERFACE@", "\n".join(interface)))


def _server_main(plan: Plan, server: dict) -> str:
    model = plan.idl_name(plan.model)
    lines = [
        f"// server_main.cpp - {server['exe']}: process {server['process']} of model {plan.model} behind CORBA objects.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend) for deployment {plan.deployment}.",
        "// Do not edit: change the model.",
        "//",
        "// One servant per component instance of the process, in start order, each over the adapter",
        "// class the SCA backend generated for its component, plus the application object.",
        "// The work is in wf_corba/server.hpp and wf_corba/servants.hpp.",
        "#include <cstdio>",
        "#include <exception>",
        "",
        '#include "wf_corba/server.hpp"',
    ]
    served = {inst["component"]: plan.served(inst["component"]) for inst in server["instances"]}
    lines += [f'#include "{h}"' for h in sorted({s["header"] for s in served.values()})]
    lines += [
        "",
        "int main(int argc, char **argv)",
        "{",
        "    wf_corba::Server server(argc, argv);",
        "",
        "    if (server.ok()) {",
        "        try {",
    ]
    for inst in server["instances"]:
        comp = inst["component"]
        how = served[comp]
        var = f"adapter_{inst['id']}"
        ctor = (f"static {how['adapter']} {var}(server.application(), {_c_string(inst['id'])});" if how["two_args"]
                else f"static {how['adapter']} {var}(server.component({_c_string(inst['id'])}));")
        lines += [
            f"            // {inst['id']}: {comp} ({inst['kind']}), interface {how['interface']}",
            f"            (void)server.component({_c_string(inst['id'])});",
            f"            {ctor}",
        ]
        if how["device"]:
            lines += [
                f"            server.add(new wf_corba::DeviceServant<POA_{how['interface']}>(",
                f"                           {var}, {var}, server, {_c_string(comp)}),",
                f"                       {_c_string(inst['kind'])});",
            ]
        else:
            lines += [
                f"            server.add(new wf_corba::ComponentServant<POA_{how['interface']}>(",
                f"                           {var}, server, {_c_string(comp)}),",
                f"                       {_c_string(inst['kind'])});",
            ]
    lines += [
        "        } catch (const std::exception &e) {",
        "            server.fail(e.what());",
        "        } catch (const CORBA::Exception &e) {",
        "            server.fail(e._name());",
        "        }",
        "    }",
        "    return server.run();",
        "}",
        "",
    ]
    return "\n".join(lines)


def _runtime_pair(plan: Plan) -> str:
    """FIX-SCA S-08: the client's k_runtime_pair: a uses port of a served process that can be
    connected at run time to another provides port of the same interface (all empty if none)."""
    from wf.generators.sca.code import runtime_connection_pair

    for server in plan.servers:
        pair = runtime_connection_pair(plan.ir, server["process"])
        if pair is not None:
            other = pair["other"] or ("", "")
            fields = [pair["connection"], *pair["uses"], *pair["target"], *other]
            return "{" + ", ".join(_c_string(f) for f in fields) + "}"
    return "{" + ", ".join(['""'] * 7) + "}"


def _client(plan: Plan) -> str:
    rows = []
    allocation = []
    for comp_id in _served_components(plan):
        for prop in plan.components[comp_id]["properties"]:
            if prop["access"] == "readonly":
                rows.append(f"    {{{_c_string(comp_id)}, {_c_string(prop['id'])}}},")
            if "allocation" in prop.get("kinds", []) and plan.served(comp_id)["device"]:
                allocation.append(f"    {{{_c_string(comp_id)}, {_c_string(prop['id'])}}},")
    text = _template("client.cpp.tmpl")
    return (text.replace("@TOOL@", plan.tool).replace("@MODEL@", plan.model)
            .replace("@RUNTIME_PAIR@", _runtime_pair(plan))
            .replace("@DEPLOYMENT@", plan.deployment)
            .replace("@SERVER_NAMES@", ", ".join(s["exe"] for s in plan.servers))
            .replace("@READONLY_ROWS@\n", "".join(r + "\n" for r in rows))
            .replace("@ALLOCATION_ROWS@\n", "".join(r + "\n" for r in allocation)))


def _cmakelists(plan: Plan) -> str:
    idl = [f'  "${{WF_CORBA_SCA_DIR}}/idl/{name}"' for name in plan.idl_files]
    if plan.has_framework:   # WP-G: defines CF::FileSystem, so the placeholder is not compiled
        idl += [f'  "${{WF_CORBA_SCA_DIR}}/{name}"' for name in plan.framework_idl]
    idl += ['  "${CMAKE_CURRENT_SOURCE_DIR}/idl/WFRemote.idl"']
    if plan.has_framework:
        idl += ['  "${CMAKE_CURRENT_SOURCE_DIR}/idl/WFLog.idl"',
                '  "${CMAKE_CURRENT_SOURCE_DIR}/idl/CosEventChannelAdmin.idl"']
    if plan.domain:
        idl += ['  "${CMAKE_CURRENT_SOURCE_DIR}/idl/WFDomain.idl"']
    if plan.placeholders and not plan.has_framework:
        idl += ['  "${CMAKE_CURRENT_SOURCE_DIR}/idl/WFPlaceholders.idl"']
    if plan.remote_components():
        idl += [f'  "${{CMAKE_CURRENT_SOURCE_DIR}}/idl/{plan.model}_remote.idl"']
    servers = []
    for s in plan.servers:
        servers += [
            f"# {s['exe']}: process {s['process']}; instances in start order: "
            + ", ".join(i["id"] for i in s["instances"]),
            f"add_executable({s['exe']}",
            f"  processes/{s['process']}/server_main.cpp",
            "  src/server.cpp",
            f'  "${{CMAKE_CURRENT_SOURCE_DIR}}/../{s["cmake_dir"]}/assembly.c"',
            ")",
            f'target_include_directories({s["exe"]} PRIVATE "${{CMAKE_CURRENT_SOURCE_DIR}}/../{s["cmake_dir"]}")',
            f"target_link_libraries({s['exe']} PRIVATE wf_corba_servants"
            + (" wf_corba_framework" if plan.has_framework else ""),
        ]
        servers += [f"  {lib}" for lib in s["libraries"]]
        servers += [
            "  wf_gen_common wf_runtime wf_osal_posix)",
            'if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")',
            f"  set_source_files_properties(processes/{s['process']}/server_main.cpp src/server.cpp",
            '                              PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra")',
            "endif()",
            "# With WF_STRICT the heap guard is linked as in the native process: it counts allocator calls",
            "# of the waveform's strict execution contexts after start. ORB threads are not strict contexts.",
            "if(WF_STRICT)",
            f"  target_link_libraries({s['exe']} PRIVATE wf_heap_guard)",
            "endif()",
            "",
        ]
    products = [f"#   {s['exe']:<28} process {s['process']} of the deployment behind CORBA objects"
                for s in plan.servers]
    if plan.domain:
        products.append(f"#   {plan.domain['exe']:<28} process {plan.domain['process']} under the core framework "
                        "facade, its DomainManager behind CORBA objects")
    text = _template("CMakeLists.txt.tmpl")
    return (text.replace("@TOOL@", plan.tool).replace("@MODEL@", plan.model)
            .replace("@DEPLOYMENT@", plan.deployment)
            .replace("@PRODUCT_COMMENTS@", "\n".join(products))
            .replace("@IDL_FILES@", "\n".join(idl))
            .replace("@ADAPTER_SOURCES@",
                     "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in plan.adapter_sources))
            .replace("@ADAPTER_INCLUDES@",
                     "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in plan.adapter_includes))
            .replace("@FRAMEWORK@\n", _framework_cmake(plan))
            .replace("@SERVERS@\n", "\n".join(servers) + _domain_cmake(plan)))


def _framework_cmake(plan: Plan) -> str:
    """WP-G: the facade's file services (lightweight CF renamed WFCF) and the framework servants."""
    if not plan.has_framework:
        return ""
    sources = "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in plan.framework_sources)
    return f"""# ---- WP-G: the facade's file services and event channels, served -------------------
# FileManager / FileSystem / File over the domain profile (gen/sca/framework/src, compiled with the
# lightweight namespace renamed, as the adapters are) and EventChannelRegistry over the runtime's
# channels. See include/wf_corba/framework.hpp.
add_library(wf_corba_file_services STATIC
{sources}
)
target_compile_definitions(wf_corba_file_services PRIVATE CF=WFCF)
target_include_directories(wf_corba_file_services PUBLIC "${{WF_CORBA_SCA_DIR}}/framework/include")
target_link_libraries(wf_corba_file_services PUBLIC wf_corba_adapters)
add_library(wf_corba_framework STATIC src/framework.cpp)
target_include_directories(wf_corba_framework PUBLIC "${{CMAKE_CURRENT_SOURCE_DIR}}/include")
target_link_libraries(wf_corba_framework PUBLIC wf_corba_stubs wf_corba_file_services)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(wf_corba_framework PRIVATE -Wall -Wextra)
endif()

"""


def _domain_cmake(plan: Plan) -> str:
    """WP-G: the facade (lightweight CF renamed WFCF) and the domain server of its process."""
    d = plan.domain
    if not d:
        return ""
    sources = "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in d["sources"])
    definitions = "\n".join(f"  {x}" for x in d["definitions"])
    libraries = "\n".join(f"  {lib}" for lib in d["libraries"])
    exe = d["exe"]
    assembly = f'${{CMAKE_CURRENT_SOURCE_DIR}}/../{d["cmake_dir"]}'
    return f"""# ---- WP-G: the core framework facade, served: {exe} ----
# The facade of gen/sca/framework (wf_sca_framework of the SCA backend) compiled a second time with
# the lightweight namespace renamed, as the adapters are, and the domain server of process
# {d['process']}: DomainManager, DeviceManagers, ApplicationFactory and ApplicationManager over CORBA.
# See include/wf_corba/domain.hpp.
add_library(wf_corba_facade STATIC
{sources}
)
target_compile_definitions(wf_corba_facade PRIVATE CF=WFCF)
target_compile_definitions(wf_corba_facade PUBLIC
{definitions}
)
target_link_libraries(wf_corba_facade PUBLIC wf_corba_file_services wf_corba_adapters wf_runtime)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  # The product rule of the facade: no exceptions, no RTTI, no heap.
  target_compile_options(wf_corba_facade PRIVATE -fno-exceptions -fno-rtti -Wall -Wextra)
endif()
add_executable({exe}
  processes/{d['process']}/domain_main.cpp
  src/domain.cpp
  "{assembly}/assembly.c"
)
target_include_directories({exe} PRIVATE "{assembly}")
target_link_libraries({exe} PRIVATE wf_corba_servants wf_corba_framework wf_corba_facade
{libraries}
  wf_gen_common wf_runtime wf_osal_posix)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  set_source_files_properties(processes/{d['process']}/domain_main.cpp src/domain.cpp
                              PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra")
endif()
if(WF_STRICT)
  target_link_libraries({exe} PRIVATE wf_heap_guard)
endif()

"""


def _domain_main(plan: Plan) -> str:
    d = plan.domain
    return "\n".join([
        f"// domain_main.cpp - {d['exe']}: process {d['process']} of model {plan.model} under the core framework",
        "// facade, its DomainManager, DeviceManagers, ApplicationFactory and ApplicationManager over CORBA.",
        "//",
        f"// Generated by WaveForge {plan.tool} (sca_corba backend) for deployment {plan.deployment}.",
        "// Do not edit: change the model. The work is in wf_corba/domain.hpp.",
        '#include "wf_corba/domain.hpp"',
        "",
        "int main(int argc, char **argv)",
        "{",
        "    wf_corba::DomainServer server(argc, argv);",
        "    return server.run();",
        "}",
        "",
    ])


def _domain_client(plan: Plan) -> str:
    """The domain scenario of the client, with the scalar properties of the process."""
    server = next(srv for srv in plan.servers if srv["process"] == plan.domain["process"])
    rows = []
    application = ""
    for inst in server["instances"]:
        if inst["kind"] == "application" and not application:
            application = inst["id"]
        for prop in plan.components[inst["component"]]["properties"]:
            if prop["type"] in SCALAR_BYTES:
                name, writable = inst["id"] + "." + prop["id"], prop["access"] != "readonly"
                rows.append(f"    {{{_c_string(name)}, {_c_string(prop['type'])}, {str(writable).lower()}}},")
    return (_static(plan, "client_domain.inc.tmpl")
            .replace("@DOMAIN_PROPERTIES@\n", "".join(r + "\n" for r in rows))
            .replace("@DOMAIN_APP_INSTANCE@", application))


def _static(plan: Plan, name: str) -> str:
    usage = plan.servers[0]["exe"] if len(plan.servers) == 1 else f"{plan.model.lower()}_corba_server_<process>"
    domain = plan.domain["exe"] if plan.domain else f"{plan.model.lower()}_corba_domain"
    return (_template(name).replace("@TOOL@", plan.tool).replace("@SERVER_USAGE@", usage)
            .replace("@DOMAIN_EXE@", domain))


def served_domains(ir: dict) -> list[str]:
    """CPU domains that get a CORBA server from this backend (one per Linux process on the build
    host). The sca backend uses this for the corba_provider attributes of the DMD and DCDs; it
    repeats the conditions of Plan._find_servers without planning the sca backend's files."""
    from wf.generators.native import view as native_view

    if ir.get("standard", {}).get("name") != "sca" or ir["model_id"].lower() == REMOTE_MODULE.lower():
        return []
    view = native_view.build(ir)
    return sorted({p["domain"] for p in view["processes"]
                   if p["execution"] == "native_process" and p["kind"] == "linux" and p.get("platform")})


def plan(ir: dict) -> list[Artifact]:
    if ir.get("standard", {}).get("name") != "sca":
        return []
    from wf.generators.sca_corba import readme

    p = Plan(ir)
    origin = f"model:{p.model}"
    out = [_art("README.md", readme.render(p), origin)]
    if not p.servers:
        return out
    out += [
        _art("CMakeLists.txt", _cmakelists(p), origin),
        _art("idl/WFRemote.idl", _wfremote_idl(p), "standard:sca"),
        _art("include/wf_corba/lightweight.hpp", _lightweight_hpp(p), origin),
        _art("include/wf_corba/idl_features.hpp", _features_hpp(p), "standard:sca"),
        _art("include/wf_corba/servants.hpp", _static(p, "servants.hpp.tmpl"), "standard:sca"),
        _art("include/wf_corba/server.hpp", _static(p, "server.hpp.tmpl"), "standard:sca"),
        _art("src/servants.cpp", _static(p, "servants.cpp.tmpl"), "standard:sca"),
        _art("src/server.cpp", _static(p, "server.cpp.tmpl"), "standard:sca"),
        _art("src/property_layouts.cpp", _property_layouts(p), origin),
    ]
    if p.has_framework:   # WP-G
        out += [
            _art("include/wf_corba/framework.hpp", _static(p, "framework.hpp.tmpl"), "standard:sca"),
            _art("src/framework.cpp", _static(p, "framework.cpp.tmpl"), "standard:sca"),
            _art("idl/WFLog.idl", _static(p, "WFLog.idl.tmpl"), "standard:sca"),
            _art("idl/CosEventChannelAdmin.idl", _static(p, "CosEventChannelAdmin.idl.tmpl"), "standard:sca"),
        ]
    if p.domain:   # WP-G: the domain server
        out += [
            _art("idl/WFDomain.idl", _static(p, "WFDomain.idl.tmpl"), "standard:sca"),
            _art("include/wf_corba/domain.hpp", _static(p, "domain.hpp.tmpl"), "standard:sca"),
            _art("src/domain.cpp", _static(p, "domain.cpp.tmpl"), "standard:sca"),
            _art(f"processes/{p.domain['process']}/domain_main.cpp", _domain_main(p), f"process:{p.domain['process']}"),
        ]
    out += [
        _art("client/sca_corba_client.cpp", _client(p), origin),
    ]
    if p.has_framework:   # WP-G: the client's steps on the framework objects
        out.append(_art("client/sca_corba_client_framework.inc", _static(p, "client_framework.inc.tmpl"), origin))
    if p.domain:   # WP-G: the client's steps on the domain server
        out.append(_art("client/sca_corba_client_domain.inc", _domain_client(p), origin))
    if p.placeholders:
        out.append(_art("idl/WFPlaceholders.idl", _placeholders_idl(p), "standard:sca"))
    if p.remote_components():
        out.append(_art(f"idl/{p.model}_remote.idl", _remote_idl(p), origin))
    for server in p.servers:
        out.append(_art(f"processes/{server['process']}/server_main.cpp", _server_main(p, server),
                        f"process:{server['process']}"))
    return sorted(out, key=lambda a: a.path)


__all__ = ["plan", "Plan", "TOOLING", "INSTALL_COMMAND"]
