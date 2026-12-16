"""WP-F: multi-node control plane (APU <-> R5), host simulation.

For a deployment whose framework process is a Linux process on the build machine and which has
RTOS processes with components, this module generates

  gen/sca/framework/include/wf_sca/RemoteResource.hpp   ControlLink + RemoteResource (CF proxies)
  gen/sca/framework/src/RemoteResource.cpp
  gen/sca/framework/demo/sca_split_demo.cpp             the facade drives the remote components

and the CMake block of the `sca_split_demo` executable. The remote side is the control agent of
the runtime (runtime/src/wf_ctl.c), enabled by `--control` in the generated wf_main.c of each RTOS
process (native backend, `WP-F hook`). The link is simulated with two shm_ring transports; the
RPMsg/OpenAMP transport of the ZCU102 is hardware-dependent and is not generated.
"""
from __future__ import annotations

from wf.generators.sca.framework.code import c_string, cpp_literal, template
from wf.generators.sca.framework.model import SCALAR_TYPES, kinds_of

CONTROL_HEADER = "framework/include/wf_sca/RemoteControl.hpp"   # every deployment with the facade library
CONTROL_SOURCE = "framework/src/remote_control.cpp"
HEADER = "framework/include/wf_sca/RemoteResource.hpp"
SOURCE = "framework/src/RemoteResource.cpp"
DEMO = "framework/demo/sca_split_demo.cpp"

# model scalar -> (CF::PropertyType enumerator, PropertyValue member, printf format, cast)
_SCALARS = {
    "u8": ("OCTET", "octet_value", "%llu", "unsigned long long"),
    "u16": ("USHORT", "ushort_value", "%llu", "unsigned long long"),
    "u32": ("ULONG", "ulong_value", "%llu", "unsigned long long"),
    "u64": ("ULONGLONG", "ulonglong_value", "%llu", "unsigned long long"),
    "i8": ("INT8", "int8_value", "%lld", "long long"),
    "i16": ("SHORT", "short_value", "%lld", "long long"),
    "i32": ("LONG", "long_value", "%lld", "long long"),
    "i64": ("LONGLONG", "longlong_value", "%lld", "long long"),
}


def remote_processes(fw) -> list[dict]:
    """RTOS- and bare-metal-simulator processes of the deployment that host components (they get the control agent)."""
    if fw.single_process or fw.process is None or fw.process.get("execution") != "native_process":
        return []
    # Only the RTOS simulator on the build machine: on a board the link is RPMsg (hardware).
    return [p for p in fw.ir["processes"]
            if p.get("execution") in ("freertos_posix_sim", "baremetal_host_sim")   # BAREMETAL: bare-metal node too
            and p["instances"]]


def _new_value(prop: dict):
    value = int(prop["value"])
    rng = prop.get("range") or {}
    lo, hi = rng.get("min"), rng.get("max")
    bits = int(prop["type"][1:])
    if prop["type"].startswith("u"):
        lo, hi = (0 if lo is None else lo), ((1 << bits) - 1 if hi is None else hi)
    else:
        lo = -(1 << (bits - 1)) if lo is None else lo
        hi = (1 << (bits - 1)) - 1 if hi is None else hi
    for candidate in (value + 1, value - 1):
        if lo <= candidate <= hi:
            return candidate
    return None


def _choice(fw):
    """(remote process, component entry, property, new value) of the demo, or None."""
    remotes = {p["id"]: p for p in remote_processes(fw)}
    for comp in fw.components:
        if comp["process"] not in remotes or comp["fpga"] or comp["local"] or comp["kind"] != "application":
            continue   # create() drives the application components of a remote process (not its devices)
        for prop in comp["inst"]["properties"]:
            kinds = prop.get("kinds") or (["configure", "query"] if prop["access"] == "readwrite" else ["query"])
            if prop["access"] != "readwrite" or "configure" not in kinds or "query" not in kinds:
                continue
            if prop["type"] not in _SCALARS:
                continue
            value = _new_value(prop)
            if value is not None:
                return remotes[comp["process"]], comp, prop, value
    return None


def _counter(comp: dict):
    """A read-only integer query property of the remote component (it shows traffic), or None.
    A counter is usually 32 or 64 bits wide: those come first, in model order."""
    found = []
    for prop in comp["inst"]["properties"]:
        kinds = prop.get("kinds") or (["configure", "query"] if prop["access"] == "readwrite" else ["query"])
        if prop["access"] == "readonly" and "query" in kinds and prop["type"] in _SCALARS \
                and "allocation" not in kinds:
            found.append(prop)
    found.sort(key=lambda p: int(p["type"][1:]) < 32)   # stable: model order within each group
    return found[0] if found else None


def _connection(fw, comp: dict):
    """A connection of the assembly from the remote component to a component of the facade's
    process (the demo switches it at both ends), or None."""
    local = {c["identifier"] for c in fw.components if c["local"]}
    for conn in fw.connections:
        if conn["uses_component"] == comp["identifier"] and conn["provides_component"] in local:
            return conn
    return None


def _incoming(fw, comp: dict):
    """A connection of the assembly from a component of the facade's process to the remote
    component (the demo asks the local adapter for a new connection to it, which is refused), or None."""
    local = {c["identifier"] for c in fw.components if c["local"]}
    for conn in fw.connections:
        if conn["provides_component"] == comp["identifier"] and conn["uses_component"] in local:
            return conn
    return None


def _runtime_pair(fw):
    """For the demo of a connection made at run time inside one remote process: a data connection of
    the model whose two ends are in the same remote process on a local queue, and a provides port of
    that process with the same interface to point its uses port at (another one than the model's peer
    when there is one). A dict, or None when the deployment has no such pair."""
    remotes = {p["id"] for p in remote_processes(fw)}
    for conn in fw.ir["connections"]:
        f, t = conn["from"], conn["to"]
        if conn.get("class") != "data" or (conn.get("transport") or {}).get("id") != "local_queue" \
                or f.get("process") not in remotes or f.get("process") != t.get("process"):
            continue
        targets = []
        for inst in fw.ir["instances"]:
            if inst.get("process") != f["process"]:
                continue
            handlers = inst.get("handlers") or {}   # provides port -> context
            handled = set(handlers) if isinstance(handlers, dict) else {h.get("port") for h in handlers}
            targets += [(inst["id"], port["id"]) for port in inst.get("ports", [])
                        if port["direction"] == "provides" and port["interface"] == conn["interface"]
                        and port["id"] in handled]
        others = [x for x in targets if x != (t["instance"], t["port"])]
        if others or targets:
            to, to_port = (others or targets)[0]
            return {"id": conn["id"], "uses": f["instance"], "uses_port": f["port"], "to": to, "to_port": to_port}
    return None


def enabled(fw) -> bool:
    return _choice(fw) is not None


def demo_cpp(fw) -> str:
    remote, comp, prop, value = _choice(fw)
    enum, field, fmt, cast = _SCALARS[prop["type"]]
    local = next((c["identifier"] for c in fw.components if c["local"]), "none")
    remotes = "\n".join(f"    {{{c_string(p['id'])}, {c_string(p['domain'])}}}," for p in remote_processes(fw))
    counter = _counter(comp) or prop
    conn = _connection(fw, comp) or {}
    pair = _runtime_pair(fw) or {}
    incoming = _incoming(fw, comp) or {}
    text = template("sca_split_demo.cpp.tmpl", fw)
    for key, val in {
        "@HAS_RUNTIME_PAIR@": "1" if pair else "0",
        "@RT_MODEL@": pair.get("id", ""),
        "@RT_USES@": pair.get("uses", ""),
        "@RT_USES_PORT@": pair.get("uses_port", ""),
        "@RT_TO@": pair.get("to", ""),
        "@RT_TO_PORT@": pair.get("to_port", ""),
        "@HAS_INCOMING@": "1" if incoming else "0",
        "@IN_MODEL@": incoming.get("id", ""),
        "@IN_USES@": incoming.get("uses_component", ""),
        "@IN_USES_PORT@": incoming.get("uses_port", ""),
        "@IN_PROVIDES_PORT@": incoming.get("provides_port", ""),
        "@HAS_CONNECTION@": "1" if conn else "0",
        "@CONNECTION@": conn.get("id", ""),
        "@CONN_USES_PORT@": conn.get("uses_port", ""),
        "@CONN_PEER@": conn.get("provides_component", ""),
        "@CONN_PEER_PORT@": conn.get("provides_port", ""),
        "@PROP_SAD@": cpp_literal(prop["type"], prop["value"]),
        "@HAS_COUNTER@": "1" if _counter(comp) else "0",
        "@COUNTER_TYPE@": f"CF::PropertyType::{_SCALARS[counter['type']][0]}",
        "@COUNTER_FIELD@": _SCALARS[counter["type"]][1],
        "@COUNTER@": counter["id"],
        "@REMOTES@": remotes,
        "@DEPLOYMENT@": fw.deployment,
        "@PROCESS@": fw.process_id,
        "@REMOTE_PROCESS@": remote["id"],
        "@REMOTE_DOMAIN@": remote["domain"],
        "@REMOTE_COMPONENT@": comp["identifier"],
        "@LOCAL_COMPONENT@": local,
        "@LOCAL_DOMAIN@": fw.process["domain"],
        "@PROP_TYPE@": f"CF::PropertyType::{enum}",
        "@PROP_FIELD@": field,
        "@PROP_FMT@": fmt,
        "@PROP_PRINT@": f"static_cast<{cast}>",
        "@PROP_VALUE@": cpp_literal(prop["type"], value),
        "@PROP@": prop["id"],
    }.items():
        text = text.replace(key, val)
    return text


def cmake_lines(fw) -> list[str]:
    """The sca_split_demo block of gen/sca/framework/CMakeLists.txt (empty when not enabled)."""
    if not enabled(fw):
        return []
    targets = fw.process_component_targets()
    needed = ["wf_platform_posix", "wf_gen_common"] + targets
    assembly = f"${{CMAKE_CURRENT_SOURCE_DIR}}/../../processes/{fw.process_id}"
    remote = remote_processes(fw)[0]["id"]
    return [
        f"# ---- WP-F: sca_split_demo, the facade in process {fw.process_id} drives the RTOS process(es) ----",
        "# over the control link (runtime wf_ctl, two shm_ring transports: an RPMsg-style host simulation).",
        f"#   WF_RUN_ID=demo <build>/wf_{remote} --control &   WF_RUN_ID=demo <build>/sca/framework/sca_split_demo",
        "set(WF_SCA_SPLIT_DEMO_NEEDS " + " ".join(needed) + ")",
        "foreach(needed IN LISTS WF_SCA_SPLIT_DEMO_NEEDS)",
        "  if(NOT TARGET ${needed})",
        '    message(STATUS "sca_split_demo: target ${needed} not found; the demo is not built")',
        "    return()",
        "  endif()",
        "endforeach()",
        "add_executable(sca_split_demo demo/sca_split_demo.cpp",
        f"  {assembly}/assembly.c)",
        "if(DEFINED WF_GEN_FLAGS)",
        f'  set_source_files_properties({assembly}/assembly.c PROPERTIES COMPILE_OPTIONS "${{WF_GEN_FLAGS}}")',
        "endif()",
        f"target_include_directories(sca_split_demo PRIVATE {assembly})",
        'if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")',
        "  set_source_files_properties(demo/sca_split_demo.cpp PROPERTIES COMPILE_OPTIONS "
        "\"-fno-exceptions;-fno-rtti;-Wall;-Wextra\")",
        "endif()",
        "target_link_libraries(sca_split_demo PRIVATE wf_sca_framework wf_sca_adapters",
        *[f"  {t}" for t in targets],
        "  wf_gen_common wf_runtime wf_platform_posix)",
        "if(COMMAND wf_link_strict)",
        "  wf_link_strict(sca_split_demo)",
        "endif()",
        "",
    ]


def readme_lines(fw) -> list[str]:
    """The paragraph of gen/sca/framework/README.md about sca_split_demo (empty when not generated)."""
    if not enabled(fw):
        return []
    remote, comp, prop, _ = _choice(fw)
    return [
        "",
        "### sca_split_demo: the facade drives the other CPU domain (WP-F, host simulation)",
        "",
        f"`sca_split_demo` is process `{fw.process_id}` with the facade. It drives the components of the RTOS-simulator "
        f"process `{remote['id']}` (domain `{remote['domain']}`) over a control link: RPMsg-style request/reply "
        "messages (`wf/wf_ctl.h` of the runtime) on two shm_ring transports. `attachRemoteProcesses` "
        "(`include/wf_sca/RemoteControl.hpp`) opens the link, takes the remote registration and makes one "
        "`RemoteResource` proxy (`include/wf_sca/RemoteResource.hpp`) per remote component. One DeviceManager per "
        "CPU domain registers with the DomainManager (SCA216). `ApplicationFactory.create` initializes the remote "
        f"components through their proxies; the demo then configures and queries `{comp['identifier']}` "
        f"(`{prop['id']}`, and every property at once); one `ApplicationManager.start` starts the components of both "
        "processes in start order, `stop` and `releaseObject` stop and release them all. A remote process that "
        "dies is noticed through the link's heartbeat: the facade's calls on it then fail at once. "
        "Start the remote process with `--control` first, under the same `WF_RUN_ID`, or run the whole deployment "
        f"with `wf run <out> --sca` (it starts `wf_{remote['id']}` with `--control` and `wf_{fw.process_id}_sca`):",
        "",
        "```",
        f"WF_RUN_ID=demo <build>/wf_{remote['id']} --control &",
        "WF_RUN_ID=demo <build>/sca/framework/sca_split_demo",
        "```",
        "",
        "On the ZCU102 the link would be an RPMsg endpoint pair (OpenAMP) between the APU and the R5. That "
        "transport needs the hardware and is not generated.",
    ]


def library_sources(fw) -> list[str]:
    """Sources of wf_sca_framework added by WP-F (CMake lines)."""
    return ["  src/remote_control.cpp"] + (["  src/RemoteResource.cpp"] if enabled(fw) else [])


def remote_properties(fw) -> list[dict]:
    """The assembly's values for the remote components (phase 3): the same rule as fw.properties for
    the local ones (scalar readwrite properties of kind configure, SAD-effective value)."""
    if not enabled(fw):
        return []
    remotes = {p["id"] for p in remote_processes(fw)}
    out = []
    for comp in fw.components:
        if comp["local"] or comp["fpga"] or comp["process"] not in remotes:
            continue
        for prop in comp["inst"]["properties"]:
            if "configure" not in kinds_of(prop) or prop["access"] != "readwrite" or prop["type"] not in SCALAR_TYPES:
                continue
            out.append({"component": comp["identifier"], "id": prop["id"], "type": prop["type"],
                        "value": prop["value"]})
    return out


def _remote_property_lines(fw) -> list[str]:
    props = remote_properties(fw)
    lines = [f"#define WF_SCA_REMOTE_PROPERTY_COUNT {len(props)}"]
    for n, p in enumerate(props):
        lines.append(f"const {SCALAR_TYPES[p['type']][1]} k_remote_value_{n} = {cpp_literal(p['type'], p['value'])};"
                     f"   // {p['component']}.{p['id']}")
    if props:
        lines.append("const PropertyEntry k_remote_properties[] = {")
        for n, p in enumerate(props):
            lines.append(f"    {{{c_string(p['component'])}, {c_string(p['id'])}, {SCALAR_TYPES[p['type']][0]}, "
                         f"&k_remote_value_{n}, static_cast<std::uint32_t>(sizeof k_remote_value_{n})}},")
        lines.append("};")
    return lines


def control_cpp(fw) -> str:
    remotes = remote_processes(fw) if enabled(fw) else []
    table = "\n".join(f"    {{{c_string(p['id'])}, {c_string(p['domain'])}}}," for p in remotes)
    return (template("remote_control.cpp.tmpl", fw).replace("@REMOTE_COUNT@", str(len(remotes)))
            .replace("@REMOTE_TABLE@", table).replace("@REMOTE_PROPERTIES@", "\n".join(_remote_property_lines(fw))))


def plan(fw, has_code: bool, make) -> list:
    """The WP-F artifacts; `make(path, text, origin)` builds one."""
    if not has_code:
        return []
    out = [make(CONTROL_HEADER, template("RemoteControl.hpp.tmpl", fw), "standard:sca"),
           make(CONTROL_SOURCE, control_cpp(fw), f"deployment:{fw.deployment}")]
    if not enabled(fw):
        return out
    return out + [
        make(HEADER, template("RemoteResource.hpp.tmpl", fw), "standard:sca"),
        make(SOURCE, template("RemoteResource.cpp.tmpl", fw), "standard:sca"),
        make(DEMO, demo_cpp(fw), f"process:{fw.process_id}"),
    ]
