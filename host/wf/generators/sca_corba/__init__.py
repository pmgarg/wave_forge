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

        self.reason = ""          # why nothing is built, when nothing is
        self.servers: list[dict] = []
        self.other_processes: list[dict] = []
        self._find_servers()

    # -- the sca backend's adapter library -------------------------------------------------
    def _adapter_library(self) -> tuple[list[str], list[str]]:
        """Sources and include directories of wf_sca_adapters, relative to gen/sca."""
        cmake = self.sca.get("gen/sca/CMakeLists.txt")
        sources: list[str] = []
        includes: list[str] = []
        if cmake is not None:
            m = re.search(r"add_library\(wf_sca_adapters\s+STATIC\s+([^)]*)\)", cmake.content)
            if m:
                sources = [s for s in m.group(1).split() if s.endswith(".cpp")]
            m = re.search(r"target_include_directories\(wf_sca_adapters\s+PUBLIC\s+([^)]*)\)", cmake.content)
            if m:
                prefix = "${CMAKE_CURRENT_SOURCE_DIR}/"
                includes = [s[len(prefix):] for s in m.group(1).split() if s.startswith(prefix)]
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

    def adapter_header_text(self, component: str) -> str:
        for path, art in self.sca.items():
            if path.endswith(f"/{component}_sca.hpp"):
                return art.content
        return ""

    def nonscalar_rows(self) -> list[list[str]]:
        """README rows for the property types that are not scalars."""
        return [
            ["`string`", "not carried in this version: refused with `InvalidConfiguration` / `CF::UnknownProperties`"],
            ["`struct`", "not carried in this version"],
            ["`sequence`", "not carried in this version"],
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
    for comp in _served_components(plan):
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
        "#endif  // WF_CORBA_IDL_FEATURES_HPP",
        "",
    ]
    return "\n".join(lines)


def _adapter_class(plan: Plan, component: str) -> tuple[str, bool]:
    """(adapter class of a component, True when its constructor takes (wf_app &, identifier))."""
    cls = f"{component}_Resource"
    text = plan.adapter_header_text(component)
    two_args = re.search(re.escape(cls) + r"\(\s*wf_app\s*&", text) is not None
    return cls, two_args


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
        f'#include "{plan.model}_remote.hh"',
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
        cls, two_args = _adapter_class(plan, comp)
        var = f"adapter_{inst['id']}"
        ctor = (f"static {cls} {var}(server.application(), {_c_string(inst['id'])});" if two_args
                else f"static {cls} {var}(server.component({_c_string(inst['id'])}));")
        lines += [
            f"            // {inst['id']}: {comp} ({inst['kind']})",
            f"            (void)server.component({_c_string(inst['id'])});",
            f"            {ctor}",
            f"            server.add(new wf_corba::ComponentServant<POA_{model}::Remote::{plan.idl_name(comp)}>(",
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


def _client(plan: Plan) -> str:
    rows = []
    for comp_id in _served_components(plan):
        for prop in plan.components[comp_id]["properties"]:
            if prop["access"] == "readonly":
                rows.append(f"    {{{_c_string(comp_id)}, {_c_string(prop['id'])}}},")
    text = _template("client.cpp.tmpl")
    return (text.replace("@TOOL@", plan.tool).replace("@MODEL@", plan.model)
            .replace("@DEPLOYMENT@", plan.deployment)
            .replace("@SERVER_NAMES@", ", ".join(s["exe"] for s in plan.servers))
            .replace("@READONLY_ROWS@\n", "".join(r + "\n" for r in rows))
            .replace("@SHOW_SEQUENCES@\n", ""))


def _cmakelists(plan: Plan) -> str:
    idl = [f'  "${{WF_CORBA_SCA_DIR}}/idl/{name}"' for name in plan.idl_files]
    idl += ['  "${CMAKE_CURRENT_SOURCE_DIR}/idl/WFRemote.idl"',
            f'  "${{CMAKE_CURRENT_SOURCE_DIR}}/idl/{plan.model}_remote.idl"']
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
            f"target_link_libraries({s['exe']} PRIVATE wf_corba_servants",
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
    text = _template("CMakeLists.txt.tmpl")
    return (text.replace("@TOOL@", plan.tool).replace("@MODEL@", plan.model)
            .replace("@DEPLOYMENT@", plan.deployment)
            .replace("@PRODUCT_COMMENTS@", "\n".join(products))
            .replace("@IDL_FILES@", "\n".join(idl))
            .replace("@ADAPTER_SOURCES@",
                     "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in plan.adapter_sources))
            .replace("@ADAPTER_INCLUDES@",
                     "\n".join(f'  "${{WF_CORBA_SCA_DIR}}/{s}"' for s in plan.adapter_includes))
            .replace("@SERVERS@\n", "\n".join(servers)))


def _static(plan: Plan, name: str) -> str:
    usage = plan.servers[0]["exe"] if len(plan.servers) == 1 else f"{plan.model.lower()}_corba_server_<process>"
    return _template(name).replace("@TOOL@", plan.tool).replace("@SERVER_USAGE@", usage)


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
        _art("idl/WFRemote.idl", _static(p, "WFRemote.idl.tmpl"), "standard:sca"),
        _art(f"idl/{p.model}_remote.idl", _remote_idl(p), origin),
        _art("include/wf_corba/lightweight.hpp", _lightweight_hpp(p), origin),
        _art("include/wf_corba/idl_features.hpp", _features_hpp(p), "standard:sca"),
        _art("include/wf_corba/servants.hpp", _static(p, "servants.hpp.tmpl"), "standard:sca"),
        _art("include/wf_corba/server.hpp", _static(p, "server.hpp.tmpl"), "standard:sca"),
        _art("src/servants.cpp", _static(p, "servants.cpp.tmpl"), "standard:sca"),
        _art("src/server.cpp", _static(p, "server.cpp.tmpl"), "standard:sca"),
        _art("client/sca_corba_client.cpp", _client(p), origin),
    ]
    for server in p.servers:
        out.append(_art(f"processes/{server['process']}/server_main.cpp", _server_main(p, server),
                        f"process:{server['process']}"))
    return sorted(out, key=lambda a: a.path)


__all__ = ["plan", "Plan", "TOOLING", "INSTALL_COMMAND"]
