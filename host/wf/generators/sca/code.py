"""SCA interfaces as code: IDL, the lightweight C++ mapping, the per-component adapters and
the per-process assembly of adapters."""
from __future__ import annotations

import re

from wf.artifacts import Artifact
from wf.generators.sca import cpp_extra_text, cpp_runtime_text, cpp_text
from wf.generators.sca.common import (CF_DEVICE_SUPPORTED, CF_PORT_ACCESSOR, CF_SUPPORTED, DRAFT_LABEL, SCALARS,
                                      View, idl_escape, is_allocation, is_configurable, is_queryable,
                                      property_kinds, repid_version)

BACKEND = "sca"

CPP_KEYWORDS = {
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor", "bool", "break", "case", "catch",
    "char", "char16_t", "char32_t", "char8_t", "class", "compl", "concept", "const", "const_cast", "consteval",
    "constexpr", "constinit", "continue", "co_await", "co_return", "co_yield", "decltype", "default", "delete",
    "do", "double", "dynamic_cast", "else", "enum", "explicit", "export", "extern", "false", "float", "for",
    "friend", "goto", "if", "inline", "int", "long", "mutable", "namespace", "new", "noexcept", "not", "not_eq",
    "nullptr", "operator", "or", "or_eq", "private", "protected", "public", "register", "reinterpret_cast",
    "requires", "return", "short", "signed", "sizeof", "static", "static_assert", "static_cast", "struct",
    "switch", "template", "this", "thread_local", "throw", "true", "try", "typedef", "typeid", "typename",
    "union", "unsigned", "using", "virtual", "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
}


def idl_name(name: str) -> str:
    """IDL identifiers that clash with a keyword (case-insensitively) are escaped with '_'."""
    return idl_escape(name)


def cpp_name(name: str) -> str:
    return name + "_" if name in CPP_KEYWORDS else name


_INNER_UNDERSCORES = re.compile(r"(?<=[A-Za-z0-9])__+(?=[A-Za-z0-9])")


def cpp_single_underscores(text: str) -> str:
    """C++ text with every identifier's inner run of underscores reduced to one.

    A model id may contain two adjacent underscores (the lowered interface and connection
    ids always do); a C++ identifier that contains them is reserved. String literals,
    #include lines and comments are left as they are, so ids and file names stay exact.
    """
    out = []
    for line in text.split("\n"):
        if "__" not in line or line.lstrip().startswith("#include"):
            out.append(line)
            continue
        parts, pos, in_string = [], 0, False
        start = 0
        while pos < len(line):
            ch = line[pos]
            if in_string:
                if ch == "\\":
                    pos += 1
                elif ch == '"':
                    in_string = False
                    parts.append(line[start:pos + 1])
                    start = pos + 1
            elif ch == '"':
                parts.append(_INNER_UNDERSCORES.sub("_", line[start:pos]))
                start = pos
                in_string = True
            elif line.startswith("//", pos):
                parts.append(_INNER_UNDERSCORES.sub("_", line[start:pos]))
                parts.append(line[pos:])
                start = len(line)
                break
            pos += 1
        if start < len(line):
            rest = line[start:]
            parts.append(rest if in_string else _INNER_UNDERSCORES.sub("_", rest))
        out.append("".join(parts))
    return "\n".join(out)


def _art(path: str, content: str, origin: str) -> Artifact:
    return Artifact(path=f"gen/sca/{path}", content=content, backend=BACKEND, origin=origin)


def _cpp_art(art: Artifact) -> Artifact:
    return Artifact(path=art.path, content=cpp_single_underscores(art.content), backend=art.backend,
                    origin=art.origin)


def _fixed(text: str, view: View) -> str:
    return text.replace("@TOOL@", view.ir["tool_version"]).lstrip("\n")


def _c_string(text: str) -> str:
    out = []
    for ch in str(text):
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif " " <= ch <= "~":
            out.append(ch)
        else:
            out.append("\\%03o" % (ord(ch) & 0xFF))
    return '"' + "".join(out) + '"'


# ---------------------------------------------------------------------------- IDL
def _unique(name: str, taken: set[str], suffix: str = "_") -> str:
    """`name`, made different (case-insensitively) from every name in `taken`."""
    while name.lower() in taken:
        name += suffix
    return name


def _idl_message(view: View, msg: dict) -> list[str]:
    guard = f"WF_SCA_{view.model.upper()}_{msg['id'].upper()}_STRUCT"
    sname = view.idl_message(msg["id"])
    typedefs, members = [], []
    # A member may not have the name of its struct or of a type used in the struct.
    taken = {sname.lower()}
    for f in msg["fields"]:
        if f["type"] == "bytes":
            taken.add(f"{sname}_{f['id']}_seq".lower())
        elif f["type"] == "array":
            taken.add(f"{sname}_{f['id']}_array".lower())
        elif f["type"] == "time":   # WINNF-TIME2
            taken.add(f"{sname}_{f['id']}_time".lower())
    for f in msg["fields"]:
        name = _unique(idl_name(f["id"]), taken)
        taken.add(name.lower())
        if f["type"] == "bytes":
            tname = f"{sname}_{f['id']}_seq"
            typedefs.append(f"    typedef sequence<octet, {f['max_bytes']}> {tname};")
            members.append(f"        {tname} {name};   // bytes, at most {f['max_bytes']}")
        elif f["type"] == "array":
            tname = f"{sname}_{f['id']}_array"
            typedefs.append(f"    typedef {SCALARS[f['elem']][1]} {tname}[{f['count']}];")
            members.append(f"        {tname} {name};   // array of {f['count']} {f['elem']}")
        elif f["type"] == "time":   # WINNF-TIME2: the model type time is the runtime's wf_time
            tname = f"{sname}_{f['id']}_time"
            typedefs += [f"    struct {tname} {{   // a time: ns in timebase tb, its uncertainty, flags (wf_time)",
                         "        long long ns;", "        unsigned long uncertainty_ns;",
                         "        unsigned short tb;", "        unsigned short flags;", "    };"]
            members.append(f"        {tname} {name};   // time")
        else:
            note = "   // model i8: classic IDL has no signed 8-bit integer" if f["type"] == "i8" else ""
            members.append(f"        {SCALARS[f['type']][1]} {name};{note}")
    lines = [f"#ifndef {guard}", f"#define {guard}"]
    lines.append(f"    // Message {msg['id']} version {msg['version']}: at most {msg['max_wire_bytes']} bytes in the "
                 "WaveForge wire encoding.")
    lines.append(f"    // Type hash {msg['type_hash']}.")
    lines.extend(typedefs)
    lines.append(f"    struct {sname} {{")
    lines.extend(members)
    lines.append("    };")
    lines.append(f"#endif // {guard}")
    return lines


def _param(view: View, base: str, *types: str) -> str:
    """A parameter name that cannot collide with any name visible in the operation's scope."""
    taken = {n.lower() for n in view.idl_names().values()} | {"cf", "components", "devices"}
    taken |= {t.lower() for t in types}
    return _unique(base, taken, "_arg")


def _operation(view: View, iface_name: str, base: str) -> str:
    """An operation name: not a keyword, and not the name of its interface."""
    name = idl_name(base)
    return name + "_op" if name.lower() == iface_name.lower() else name


def interface_idl(view: View, iface: dict) -> Artifact:
    """One push interface: one operation that carries one message."""
    msg = view.messages[iface["message"]]
    iname, mname = view.idl_interface(iface["id"]), view.idl_message(msg["id"])
    guard = f"WF_SCA_{view.model.upper()}_{iface['id'].upper()}_IDL"
    ver = repid_version(iface.get("version"))
    lines = [
        f"// {iface['id']}.idl - interface {iface['id']} version {iface['version']} of model {view.model}.",
        "//",
        f"// Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit: change the model.",
        "//",
        f"// SCA 4.1-aligned interface definition ({DRAFT_LABEL}). A WaveForge 'push'",
        "// interface is one operation that carries one message. Between components the message",
        "// travels over a WaveForge native transport in the WaveForge wire encoding",
        "// (docs/interfaces.md), not over an ORB and not in CDR: this IDL documents the interface,",
        "// it does not describe the bytes on the link. Delivery is asynchronous through a bounded",
        "// queue, so the operation is oneway: the sender gets no reply and no result. What happens",
        "// when the queue is full is the overflow policy of the connection (return_full, drop_new,",
        "// drop_oldest or keep_latest); with return_full the sender sees the refusal in the status",
        "// its WaveForge send call returns, which has no form in this IDL.",
        f"// Repository id: {view.interface_repid(iface['id'])}",
    ]
    if iname != iface["id"] or mname != msg["id"]:
        lines.append("// IDL names differ from the model ids where an id is an IDL keyword or collides with "
                     "another name without regard to case.")
    lines += ["", f"#ifndef {guard}", f"#define {guard}", "", f"module {view.idl_module()} {{", ""]
    lines.extend(_idl_message(view, msg))
    lines.extend([
        "",
        f"    interface {iname} {{",
        f"        oneway void {_operation(view, iname, 'push')}(in {mname} {_param(view, 'message', iname)});",
        "    };",
        f"#pragma version {iname} {ver}",
        "",
        "};",
        "",
        f"#endif // {guard}",
        "",
    ])
    return _art(f"idl/{iface['id']}.idl", "\n".join(lines), f"interface:{iface['id']}")


def source_interface_idl(view: View, src: dict) -> Artifact:
    """A request/reply or operations interface as written in the model: one IDL interface with
    one operation per model operation, and the mapping to the lowered push connections."""
    iname = view.idl_interface(src["id"])
    guard = f"WF_SCA_{view.model.upper()}_{src['id'].upper()}_IDL"
    ver = repid_version(src.get("version"))
    ops = src["operations"]
    lines = [
        f"// {src['id']}.idl - interface {src['id']} version {src['version']} of model {view.model} "
        f"(style {src['style']}).",
        "//",
        f"// Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit: change the model.",
        "//",
        f"// SCA 4.1-aligned interface definition ({DRAFT_LABEL}).",
        f"// Repository id: {view.interface_repid(src['id'])}",
        "//",
        "// How this interface runs. The operations below are NOT synchronous remote calls. Each",
        "// operation is lowered to one-way WaveForge connections: a request message from the uses",
        "// (client) port to the provides (server) port and, when the operation has a reply, a reply",
        "// message back. Both travel asynchronously through bounded queues over a WaveForge native",
        "// transport; the client handles the reply in its own handler and matches it to the request",
        "// by a field of the messages. The IDL result type stands for that reply message.",
        "//",
        "// Operation -> lowered push interfaces, runtime ports of a port `p`, runtime connections of a",
        "// connection `c` (these are the ids in wf_app.connections and in the adapters' tables):",
    ]
    for op in ops:
        req = f"{op['request_interface']} (message {op['request']}), port p_{op['id']}, connection c__{op['id']}"
        lines.append(f"//   {op['id']}: request  {req}")
        if op.get("reply"):
            lines.append(f"//   {' ' * len(op['id'])}  reply    {op['reply_interface']} (message {op['reply']}), "
                         f"port p_{op['id']}_reply, connection c__{op['id']}_reply")
        else:
            lines.append(f"//   {' ' * len(op['id'])}  no reply (one-way)")
    lines += [
        "// In the descriptors and in CF::PortAccessor the port and the connection appear once, as",
        "// written in the model; connecting or disconnecting them switches all their runtime connections.",
        "",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        f"module {view.idl_module()} {{",
        "",
    ]
    done: set[str] = set()
    for op in ops:
        for mid in (op["request"], op.get("reply")):
            if mid and mid not in done:
                done.add(mid)
                lines.extend(_idl_message(view, view.messages[mid]))
                lines.append("")
    lines.append(f"    interface {iname} {{")
    taken = {iname.lower()}
    for op in ops:
        name = _unique(_operation(view, iname, op["id"]), taken)
        taken.add(name.lower())
        req = view.idl_message(op["request"])
        result = view.idl_message(op["reply"]) if op.get("reply") else "void"
        prefix = "" if op.get("reply") else "oneway "
        lines.append(f"        {prefix}{result} {name}(in {req} {_param(view, 'request', iname, name)});")
    lines += ["    };", f"#pragma version {iname} {ver}", "", "};", "", f"#endif // {guard}", ""]
    return _art(f"idl/{src['id']}.idl", "\n".join(lines), f"interface:{src['id']}")


def components_idl(view: View) -> Artifact:
    guard = f"WF_SCA_{view.model.upper()}_COMPONENTS_IDL"
    lines = [
        f"// {view.model}.components.idl - the component interfaces of model {view.model}.",
        "//",
        f"// Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit: change the model.",
        f"// SCA 4.1-aligned interface definition ({DRAFT_LABEL}).",
        "//",
        "// Each component is the set of SCA base application interfaces that the generated",
        "// adapter <Component>_Resource realises over the WaveForge runtime (see CF_base.idl for",
        "// the status of those definitions). For application and service components these are the",
        "// repository ids named by componentrepid in the software component descriptors; a device",
        f"// component adds the base device interfaces in {view.model}.devices.idl.",
        "",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        '#include "CF_base.idl"',
        "",
        f"module {view.idl_module()} {{",
        "    module Components {",
    ]
    bases = ", ".join(f"CF::{name}" for name, _ in CF_SUPPORTED)
    for comp in view.ir["components"]:
        lines.append("")
        lines.append(f"        // {comp['kind']} component; repository id "
                     f"IDL:{view.idl_module()}/Components/{idl_name(comp['id'])}:1.0")
        lines.append(f"        interface {idl_name(comp['id'])} : {bases} {{")
        lines.append("        };")
    lines.extend(["", "    };", "};", "", f"#endif // {guard}", ""])
    return _art(f"idl/{view.model}.components.idl", "\n".join(lines), f"model:{view.model}")


def devices_idl(view: View) -> Artifact | None:
    devices = [c for c in view.ir["components"] if c["kind"] == "device"]
    if not devices:
        return None
    guard = f"WF_SCA_{view.model.upper()}_DEVICES_IDL"
    lines = [
        f"// {view.model}.devices.idl - the device components of model {view.model}.",
        "//",
        f"// Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit: change the model.",
        f"// SCA 4.1-aligned interface definition ({DRAFT_LABEL}).",
        "//",
        "// A device component is its base application interfaces plus the SCA base device",
        "// interfaces that the generated adapter <Component>_Device realises: DeviceAttributes,",
        "// AdministratableInterface and CapacityManagement (CF_device.idl). These are the",
        "// repository ids named by componentrepid in the device components' descriptors.",
        "// LoadableInterface and ExecutableInterface are not inherited: the adapter declares their",
        "// operations, and they always fail on this static target.",
        "",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        '#include "CF_device.idl"',
        f'#include "{view.model}.components.idl"',
        "",
        f"module {view.idl_module()} {{",
        "    module Devices {",
    ]
    bases = ", ".join(f"CF::{name}" for name, _ in CF_DEVICE_SUPPORTED)
    for comp in devices:
        name = idl_name(comp["id"])
        lines.append("")
        lines.append(f"        // repository id {view.component_repid(comp['id'])}")
        lines.append(f"        interface {name} : ::{view.idl_module()}::Components::{name}, {bases} {{")
        lines.append("        };")
    lines.extend(["", "    };", "};", "", f"#endif // {guard}", ""])
    return _art(f"idl/{view.model}.devices.idl", "\n".join(lines), f"model:{view.model}")


# ---------------------------------------------------------------------------- C++ adapters
def _const_names(prefix: str, ids: list[str]) -> dict[str, str]:
    upper = [i.upper() for i in ids]
    if len(set(upper)) == len(upper):
        return {i: f"{prefix}_{i.upper()}" for i in ids}
    return {i: f"{prefix}_{i}" for i in ids}


def adapter_class(comp: dict) -> str:
    """The most specific adapter class generated for a component."""
    return f"{comp['id']}_{ {'device': 'Device', 'service': 'Service'}.get(comp['kind'], 'Resource') }"


def adapter_rows(view: View, comp: dict) -> list[tuple[str, str, str, str, str | None]]:
    """Connection rows (instance, port, connection id, peer, source connection) of a component's
    software instances."""
    rows = []
    for inst in view.instances_of(comp["id"]):
        if view.is_fpga(inst):
            continue
        for conn in view.connections:
            for mine, other in (("from", "to"), ("to", "from")):
                if conn[mine]["instance"] == inst["id"]:
                    source = (conn.get("lowered_from") or {}).get("connection")
                    rows.append((inst["id"], conn[mine]["port"], conn["id"],
                                 f"{conn[other]['instance']}.{conn[other]['port']}", source))
    return rows


def _prop_cpp(prop: dict) -> tuple[str, str, str]:
    """(SCA / mapping type text, CF::PropertyType enumerator, C++ value type) of a property."""
    ptype = prop["type"]
    if ptype in SCALARS:
        sca, _idl, enum, _member, ctype = SCALARS[ptype]
        return sca, enum, ctype
    if ptype == "string":
        return f"string, at most {prop['max_length']} characters", "STRING", "char"
    if ptype == "struct":
        return "struct", "STRUCT", f"{prop['id']}_t"
    return f"sequence of {prop['elem']}, at most {prop['max_count']}", "SEQUENCE", f"{prop['id']}_t"


def _field_decl(field: dict) -> str:
    name = cpp_name(field["id"])
    if field["type"] == "string":
        return f"char {name}[{field['max_length'] + 1}];   // string, at most {field['max_length']} characters"
    return f"{SCALARS[field['type']][4]} {name};"


def _helper_decls(cid: str, props: list[dict], device: bool) -> list[str]:
    h: list[str] = []
    types = [p for p in props if p["type"] in ("struct", "sequence")]
    if types:
        h += ["", "    // Value types of the struct and sequence properties: the runtime's in-memory layout",
              f"    // (the same layout as the C types {cid}_<property>_t of the generated component)."]
        for p in types:
            h.append(f"    struct {p['id']}_t {{")
            if p["type"] == "struct":
                h += [f"        {_field_decl(f)}" for f in p["fields"]]
            else:
                h.append("        std::uint32_t count;   // elements in use")
                h.append(f"        {SCALARS[p['elem']][4]} items[{p['max_count']}];")
            h.append("    };")
    strings = [p for p in props if p["type"] == "string"]
    if strings:
        h += ["", "    // Storage a string property needs: max_length + 1."]
        consts = _const_names("SIZE", [p["id"] for p in strings])
        for p in strings:
            h.append(f"    static constexpr std::size_t {consts[p['id']]} = {p['max_length'] + 1};")
    helpers = [p for p in props if is_configurable(p) or is_queryable(p)]
    if helpers:
        h += ["", "    // Typed helpers: one-property CF::PropertySet::configure / query calls."]
    for p in helpers:
        _sca, _enum, ctype = _prop_cpp(p)
        pid = p["id"]
        if p["type"] in SCALARS:
            if is_configurable(p):
                h.append(f"    CF::Status configure_{pid}({ctype} value) noexcept;")
            if is_queryable(p):
                h.append(f"    CF::Status query_{pid}({ctype} &value) noexcept;")
        elif p["type"] == "string":
            if is_configurable(p):
                h.append(f"    CF::Status configure_{pid}(const char *value) noexcept;   // NUL terminated")
            if is_queryable(p):
                h.append(f"    CF::Status query_{pid}(char *value, std::size_t capacity) noexcept;"
                         f"   // capacity >= {p['max_length'] + 1}")
        else:
            if is_configurable(p):
                h.append(f"    CF::Status configure_{pid}(const {ctype} &value) noexcept;")
                if p["type"] == "sequence":
                    h.append(f"    CF::Status configure_{pid}(const {SCALARS[p['elem']][4]} *items, "
                             "std::uint32_t count) noexcept;")
            if is_queryable(p):
                h.append(f"    CF::Status query_{pid}({ctype} &value) noexcept;")
    del device
    return h


def _helper_defs(cls: str, props: list[dict], prop_c: dict[str, str]) -> list[str]:
    c: list[str] = []
    for p in props:
        _sca, enum, ctype = _prop_cpp(p)
        pid, const = p["id"], prop_c[p["id"]]
        if p["type"] in SCALARS:
            member = SCALARS[p["type"]][3]
            if is_configurable(p):
                c += ["", f"CF::Status {cls}::configure_{pid}({ctype} value) noexcept {{",
                      "    CF::DataType item{};", f"    item.id = {const};",
                      f"    item.type = CF::PropertyType::{enum};", f"    item.value.{member} = value;",
                      "    CF::Properties properties{&item, 1, 1};", "    return configure(properties);", "}"]
            if is_queryable(p):
                c += ["", f"CF::Status {cls}::query_{pid}({ctype} &value) noexcept {{",
                      "    CF::DataType item{};", f"    item.id = {const};",
                      "    CF::Properties properties{&item, 1, 1};",
                      "    const CF::Status status = query(properties);",
                      "    if (status == CF::Status::OK) {", f"        value = item.value.{member};", "    }",
                      "    return status;", "}"]
            continue
        if p["type"] == "string":
            if is_configurable(p):
                c += ["", f"CF::Status {cls}::configure_{pid}(const char *value) noexcept {{",
                      "    CF::DataType item{};", f"    item.id = {const};",
                      "    item.type = CF::PropertyType::STRING;",
                      "    item.data = const_cast<char *>(value);   // read only by configure",
                      "    item.bytes = 0;                          // up to the NUL",
                      "    CF::Properties properties{&item, 1, 1};", "    return configure(properties);", "}"]
            if is_queryable(p):
                c += ["", f"CF::Status {cls}::query_{pid}(char *value, std::size_t capacity) noexcept {{",
                      "    CF::DataType item{};", f"    item.id = {const};", "    item.data = value;",
                      "    item.bytes = capacity;", "    CF::Properties properties{&item, 1, 1};",
                      "    return query(properties);", "}"]
            continue
        if is_configurable(p):
            c += ["", f"CF::Status {cls}::configure_{pid}(const {ctype} &value) noexcept {{",
                  "    CF::DataType item{};", f"    item.id = {const};",
                  f"    item.type = CF::PropertyType::{enum};",
                  f"    item.data = const_cast<{ctype} *>(&value);   // read only by configure",
                  "    item.bytes = sizeof(value);", "    CF::Properties properties{&item, 1, 1};",
                  "    return configure(properties);", "}"]
            if p["type"] == "sequence":
                c += ["", f"CF::Status {cls}::configure_{pid}(const {SCALARS[p['elem']][4]} *items, "
                          "std::uint32_t count) noexcept {",
                      f"    {ctype} value{{}};   // unused elements stay zero",
                      f"    if (count > {p['max_count']}u || (count > 0 && items == nullptr)) {{",
                      "        return CF::Status::INVALID_CONFIGURATION;", "    }",
                      "    value.count = count;",
                      "    for (std::uint32_t i = 0; i < count; ++i) {", "        value.items[i] = items[i];",
                      "    }", f"    return configure_{pid}(value);", "}"]
        if is_queryable(p):
            c += ["", f"CF::Status {cls}::query_{pid}({ctype} &value) noexcept {{",
                  "    CF::DataType item{};", f"    item.id = {const};", "    item.data = &value;",
                  "    item.bytes = sizeof(value);", "    CF::Properties properties{&item, 1, 1};",
                  "    return query(properties);", "}"]
    return c


def _layout_asserts(cls: str, props: list[dict]) -> list[str]:
    c: list[str] = []
    for p in props:
        if p["type"] not in ("struct", "sequence"):
            continue
        t = f"{cls}::{p['id']}_t"
        c.append(f'static_assert(sizeof({t}) == {p["storage_bytes"]}, "layout of {p["id"]}");')
        if p["type"] == "struct":
            for f in p["fields"]:
                c.append(f'static_assert(offsetof({t}, {cpp_name(f["id"])}) == {f["offset"]}, '
                         f'"layout of {p["id"]}");')
        else:
            c.append(f'static_assert(offsetof({t}, items) == {p.get("items_offset", 4)}, "layout of {p["id"]}");')
    return c


def adapter(view: View, comp: dict) -> list[Artifact]:
    cid = comp["id"]
    kind = comp["kind"]
    cls = f"{cid}_Resource"
    guard = f"WF_SCA_{cid.upper()}_SCA_HPP"
    ports, props = comp["ports"], comp["properties"]
    sca_ports = view.sca_ports(comp)
    port_ids = [p["id"] for p in ports] + [p["id"] for p in sca_ports if p["lowered"]]
    port_c = _const_names("PORT", list(dict.fromkeys(port_ids)))
    prop_c = _const_names("PROP", [p["id"] for p in props])
    rows = adapter_rows(view, comp)
    sw_instances = [i["id"] for i in view.instances_of(cid) if not view.is_fpga(i)]
    tool = view.ir["tool_version"]
    final = " final" if kind == "application" else ""
    comp_type = {"device": "DEVICE_COMPONENT", "service": "MANAGEABLE_SERVICE_COMPONENT"}.get(
        kind, "MANAGEABLE_APPLICATION_COMPONENT")
    allocs = [p for p in props if is_allocation(p) and p["type"] in SCALARS]

    h = [
        f"// {cid}_sca.hpp - SCA-facing adapter of component {cid} ({kind}), model {view.model}.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        "//",
        f"// {cls} implements CF::ComponentIdentifier, CF::LifeCycle, CF::ControllableInterface,",
        "// CF::PropertySet, CF::TestableInterface and CF::PortAccessor (CF/CF.hpp) over the runtime's",
        "// application manager. The delegation is in wf_sca/Resource.hpp; this file adds the tables",
        "// and the typed property helpers generated from the model.",
    ]
    if kind == "device":
        h += [f"// {cid}_Device adds the base device interfaces CF::DeviceAttributes,",
              "// CF::AdministratableInterface and CF::CapacityManagement (wf_sca/Device.hpp) and the",
              "// declared-only CF::LoadableInterface / CF::ExecutableInterface."]
    elif kind == "service":
        h += [f"// {cid}_Service is the same adapter for a service component: it adds the name under",
              "// which the descriptors make the service findable."]
    h += [
        "//",
        f"// SCA 4.1-aligned code ({DRAFT_LABEL}): a lightweight C++ mapping",
        "// chosen by WaveForge, heap-free and exception-free. Not the standard CORBA C++ mapping,",
        "// not assessed against the SCA requirements.",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        '#include "wf_sca/Device.hpp"' if kind == "device" else '#include "wf_sca/Resource.hpp"',
        "",
        f"class {cls}{final} : public wf_sca::Resource {{",
        "public:",
        f"    // `identifier` is the id of one {cid} instance of the application `app`",
        f"    // (instances in this deployment: {', '.join(sw_instances)}). bound() tells whether it was found.",
        f"    {cls}(wf_app &app, const char *identifier) noexcept;",
        "",
        f"    static constexpr const char *COMPONENT_ID = {_c_string(cid)};",
        f"    static constexpr const char *COMPONENT_REPID = {_c_string(view.component_repid(cid))};",
        f"    static constexpr const char *PROFILE = {_c_string(view.spd_name(cid))};",
        f"    static constexpr CF::ComponentInfo::Type COMPONENT_TYPE = CF::ComponentInfo::{comp_type};",
        f"    static constexpr std::size_t PORT_COUNT = {len(ports)};   // runtime ports",
        f"    static constexpr std::size_t PROPERTY_COUNT = {len(props)};",
        f"    static constexpr std::size_t STATIC_CONNECTION_COUNT = {len(rows)};",
    ]
    if port_c:
        h += ["", "    // Port names (CF::PortAccessor)."]
        for p in sca_ports:
            if p["lowered"]:
                h.append(f"    static constexpr const char *{port_c[p['id']]} = {_c_string(p['id'])};"
                         f"   // {p['direction']}, {view.interface_repid(p['interface'])}; as written in the model")
        for p in ports:
            note = f"{p['direction']}, {view.port_repid(p)}"
            if p.get("lowered_from"):
                low = p["lowered_from"]
                note = f"runtime port of {low['port']}: {low['operation']} {low['role']}, {p['direction']}"
            h.append(f"    static constexpr const char *{port_c[p['id']]} = {_c_string(p['id'])};   // {note}")
    if props:
        h += ["", "    // Property ids (CF::PropertySet)."]
        for p in props:
            h.append(f"    static constexpr const char *{prop_c[p['id']]} = {_c_string(p['id'])};"
                     f"   // {_prop_cpp(p)[0]}; {p['access']}; kinds {', '.join(property_kinds(p))}")
    h += _helper_decls(cid, props, kind == "device")
    h += ["};"]
    if kind == "device":
        dcls = f"{cid}_Device"
        h += [
            "",
            f"// The device adapter: {cls} plus the SCA base device interfaces.",
            f"class {dcls} final : public {cls}, public wf_sca::Device {{",
            "public:",
            f"    {dcls}(wf_app &app, const char *identifier) noexcept",
            f"        : {cls}(app, identifier), wf_sca::Device(static_cast<wf_sca::Resource &>(*this)) {{}}",
            "",
            "    // WP-C: releaseObject of a device: LOCKED, removed from its parent, released,",
            "    // unregistered from its manager (SCA237, SCA239, SCA241; wf_sca::Device::releaseDevice).",
            "    CF::Status releaseObject() noexcept override { return releaseDevice(); }",
        ]
        if allocs:
            h += ["", "    // Typed helpers: one-property CF::CapacityManagement::allocateCapacity /",
                  "    // deallocateCapacity calls on the allocation-kind properties."]
            for p in allocs:
                h.append(f"    CF::Status allocate_{p['id']}(std::uint64_t amount, bool &allocated) noexcept {{")
                h.append(f"        return allocate({prop_c[p['id']]}, amount, allocated);")
                h.append("    }")
                h.append(f"    CF::Status deallocate_{p['id']}(std::uint64_t amount) noexcept {{")
                h.append(f"        return deallocate({prop_c[p['id']]}, amount);")
                h.append("    }")
        h += ["};"]
    elif kind == "service":
        scls = f"{cid}_Service"
        h += [
            "",
            f"// The service adapter: {cls} for a service component.",
            f"class {scls} final : public {cls} {{",
            "public:",
            f"    {scls}(wf_app &app, const char *identifier) noexcept : {cls}(app, identifier) {{}}",
            "    // The name under which the descriptors make this service findable (domainfinder",
            "    // type servicename): the instance id.",
            "    const char *serviceName() const noexcept { return identifier(); }",
            "};",
        ]
    h += ["", f"#endif  // {guard}", ""]

    c = [
        f"// {cid}_sca.cpp - see {cid}_sca.hpp.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        f'#include "{cid}_sca.hpp"',
        "",
        "#include <cstddef>",
        "",
    ]
    asserts = _layout_asserts(cls, props)
    if asserts:
        c += ["// The value types must have the layout the model resolver computed for the runtime."]
        c += asserts
        c.append("")
    c += [
        "namespace {",
        "",
        "// Runtime ports of the component: name, provides?, interface repository id, and for a",
        "// port lowered from a request/reply or operations port: that port and its direction.",
        "const wf_sca::PortInfo k_ports[] = {",
    ]
    for p in ports:
        low = p.get("lowered_from")
        provides = "true" if p["direction"] == "provides" else "false"
        if low:
            src_provides = (low["role"] == "request") == (p["direction"] == "provides")
            c.append(f"    {{{_c_string(p['id'])}, {provides}, {_c_string(view.port_repid(p))}, "
                     f"{_c_string(low['port'])}, {'true' if src_provides else 'false'}}},")
        else:
            c.append(f"    {{{_c_string(p['id'])}, {provides}, {_c_string(view.port_repid(p))}, nullptr, false}},")
    c += [
        "    {nullptr, false, nullptr, nullptr, false}   // terminator, not counted",
        "};",
        "",
        "// Connections of the model for the instances of this component in this deployment:",
        "// instance, runtime port, runtime connection id, peer, connection as written in the model.",
        "const wf_sca::StaticConnection k_connections[] = {",
    ]
    for inst, port, conn, peer, source in rows:
        c.append(f"    {{{_c_string(inst)}, {_c_string(port)}, {_c_string(conn)}, {_c_string(peer)}, "
                 f"{_c_string(source) if source else 'nullptr'}}},")
    c += [
        "    {nullptr, nullptr, nullptr, nullptr, nullptr}   // terminator, not counted",
        "};",
        "",
        "}  // namespace",
        "",
        f"{cls}::{cls}(wf_app &app, const char *identifier) noexcept",
        "    : wf_sca::Resource(app, identifier, k_ports, PORT_COUNT, k_connections, STATIC_CONNECTION_COUNT, PROFILE) {}",
    ]
    c += _helper_defs(cls, props, prop_c)
    c.append("")
    return [
        _art(f"components/{cid}/{cid}_sca.hpp", "\n".join(h), f"component:{cid}"),
        _art(f"components/{cid}/{cid}_sca.cpp", "\n".join(c), f"component:{cid}"),
    ]


# ---------------------------------------------------------------------------- per-process assembly
def process_instances(view: View, process: str) -> list[dict]:
    """Software instances of a process, in the application's start order."""
    order = {iid: n for n, iid in enumerate(view.ir["start_order"])}
    members = [i for i in view.ir["instances"] if i.get("process") == process and not view.is_fpga(i)]
    return sorted(members, key=lambda i: order.get(i["id"], len(order)))


def sca_processes(view: View) -> list[str]:
    return [p["id"] for p in view.ir["processes"] if process_instances(view, p["id"])]


def assembly(view: View, process: str) -> list[Artifact]:
    insts = process_instances(view, process)
    cls = f"{process}_ScaAssembly"
    guard = f"WF_SCA_{process.upper()}_SCA_ASSEMBLY_HPP"
    tool = view.ir["tool_version"]
    comps = list(dict.fromkeys(i["component"] for i in insts))
    controller = view.assembly_controller()
    if controller not in [i["id"] for i in insts]:
        controller = None
    devices = [i for i in insts if i["kind"] == "device"]
    n, nd = len(insts), max(len(devices), 1)

    h = [
        f"// {process}_sca.hpp - the SCA adapters of process {process}, model {view.model}.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        "//",
        f"// {cls} owns one adapter per component instance of the process and the",
        "// wf_sca::ApplicationManager for its wf_app (the generated assembly defines",
        "// `extern wf_app wf_assembly_app;`). Static storage only: put the object where it lives",
        "// for the whole run. SCA 4.1-aligned code, not assessed against the SCA requirements.",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        '#include "wf_sca/ApplicationManager.hpp"',
        '#include "wf_sca/Device.hpp"',
    ]
    h += [f'#include "{c}_sca.hpp"' for c in comps]
    h += [
        "",
        f"class {cls} final {{",
        "public:",
        f"    explicit {cls}(wf_app &app) noexcept;",
        f"    {cls}(const {cls} &) = delete;",
        f"    {cls} &operator=(const {cls} &) = delete;",
        "",
        f"    static constexpr const char *PROCESS_ID = {_c_string(process)};",
        f"    static constexpr std::size_t COMPONENT_COUNT = {n};",
        f"    static constexpr std::size_t DEVICE_COUNT = {len(devices)};",
        "",
        "    // The adapters, by instance id.",
    ]
    for inst in insts:
        acls = adapter_class(view.components[inst["component"]])
        h.append(f"    {acls} &get_{inst['id']}() noexcept {{ return {inst['id']}_; }}")
    h += [
        "",
        "    // CF::ApplicationManager for the whole process" +
        (f" (assembly controller: {controller})." if controller else
         " (the assembly controller is not in this process: the last component in start order stands in)."),
        "    wf_sca::ApplicationManager &manager() noexcept { return manager_; }",
        "",
        "    // The adapters in start order, and by identifier (null when unknown).",
        "    std::size_t componentCount() const noexcept { return COMPONENT_COUNT; }",
        "    wf_sca::Resource &component(std::size_t index) noexcept { return *components_[index]; }",
        "    wf_sca::Resource *find(const char *identifier) noexcept;",
        "    // The device part of a device component's adapter (null for other components).",
        "    wf_sca::Device *findDevice(const char *identifier) noexcept;",
        "    // True when every adapter found its component in the wf_app.",
        "    bool bound() const noexcept;",
        "",
        "private:",
    ]
    for inst in insts:
        h.append(f"    {adapter_class(view.components[inst['component']])} {inst['id']}_;")
    h += [
        f"    wf_sca::Resource *components_[{n}];",
        f"    wf_sca::Device *devices_[{nd}];",
        "    wf_sca::ApplicationManager manager_;",
        "};",
        "",
        f"#endif  // {guard}",
        "",
    ]

    c = [
        f"// {process}_sca.cpp - see {process}_sca.hpp.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        f'#include "{process}_sca.hpp"',
        "",
        "#include <cstring>",
        "",
        f"{cls}::{cls}(wf_app &app) noexcept",
    ]
    inits = [f"{inst['id']}_(app, {_c_string(inst['id'])})" for inst in insts]
    inits.append("components_{" + ", ".join(f"&{i['id']}_" for i in insts) + "}")
    inits.append("devices_{" + (", ".join(f"&{i['id']}_" for i in devices) if devices else "nullptr") + "}")
    inits.append(f"manager_(app, {_c_string(controller) if controller else 'nullptr'}, components_, COMPONENT_COUNT)")
    c.append("    : " + ",\n      ".join(inits) + " {}")
    c += [
        "",
        f"wf_sca::Resource *{cls}::find(const char *identifier) noexcept {{",
        "    for (std::size_t i = 0; i < COMPONENT_COUNT; ++i) {",
        "        if (components_[i]->identifiedBy(identifier)) {   // FIX-SCA S-13: instance id or SCA identifier",
        "            return components_[i];",
        "        }",
        "    }",
        "    return nullptr;",
        "}",
        "",
        f"wf_sca::Device *{cls}::findDevice(const char *identifier) noexcept {{",
        "    for (std::size_t i = 0; i < DEVICE_COUNT; ++i) {",
        "        if (devices_[i]->resource().identifiedBy(identifier)) {   // FIX-SCA S-13",
        "            return devices_[i];",
        "        }",
        "    }",
        "    return nullptr;",
        "}",
        "",
        f"bool {cls}::bound() const noexcept {{",
        "    for (std::size_t i = 0; i < COMPONENT_COUNT; ++i) {",
        "        if (!components_[i]->bound()) {",
        "            return false;",
        "        }",
        "    }",
        "    return true;",
        "}",
        "",
    ]
    return [
        _art(f"processes/{process}/{process}_sca.hpp", "\n".join(h), f"process:{process}"),
        _art(f"processes/{process}/{process}_sca.cpp", "\n".join(c), f"process:{process}"),
    ]


def runtime_connection_slots(view: View) -> int:
    """FIX-SCA S-08: uses ports of the busiest process that can take a connection made at run time.

    Such a port has its sending end in the same process (a local queue or a direct call) and is not
    one of the one-way ports a request/reply port is lowered to. Each carries one connection at a time.
    """
    counts: dict[str, int] = {}
    for conn in view.ir["connections"]:
        if conn["scope"] == "intra_process" and "lowered_from" not in conn:
            process = conn["from"]["process"]
            counts[process] = counts.get(process, 0) + 1
    return max([1, *counts.values()])


def runtime_connection_pair(ir: dict, process: str | None = None) -> dict | None:
    """FIX-SCA S-08: a uses port and another provides port it could be connected to at run time.

    The first connection of the model (in model order) that is in one process, uses a local queue and
    is not lowered from a request/reply port, with the first provides port of the same interface in
    that process that is not the connection's own destination. None when the model has no such pair
    (or none in `process`). Used for the run-time connection steps of sca_demo and the CORBA client.
    Returns {"connection", "uses": (instance, port), "model_target": (instance, port),
    "target": (instance, port), "other": (instance, port) or None}; "other" is a provides port of
    another interface in that process (not a request/reply part), for the refusal with errorCode 1.
    """
    members: dict[str, str] = {}
    for proc in ir.get("processes", []):
        for inst in proc.get("instances", []):
            members[inst] = proc["id"]

    def provides(process_id: str) -> list[tuple[str, str, str]]:
        return [(inst["id"], port["id"], port["interface"]) for inst in ir["instances"]
                if members.get(inst["id"]) == process_id for port in inst["ports"]
                if port["direction"] == "provides" and "lowered_from" not in port]

    for conn in ir.get("connections", []):
        frm, to = conn["from"], conn["to"]
        if (conn["scope"] != "intra_process" or "lowered_from" in conn
                or conn["transport"]["id"] != "local_queue"
                or (process is not None and frm["process"] != process)):
            continue
        ports = provides(frm["process"])
        target = next(((i, p) for i, p, itf in ports
                       if itf == conn["interface"] and (i, p) != (to["instance"], to["port"])), None)
        if target is not None:
            other = next(((i, p) for i, p, itf in ports if itf != conn["interface"]), None)
            return {"connection": conn["id"], "uses": (frm["instance"], frm["port"]),
                    "model_target": (to["instance"], to["port"]), "target": target, "other": other}
    return None


def runtime_connection_lines(view: View) -> list[str]:
    n = runtime_connection_slots(view)
    return [
        "# FIX-SCA S-08: slots of the static table of connections made at run time",
        "# (CF::PortAccessor::connectUsesPorts with a new connectionId); one per uses port that can take one.",
        f'set(WF_SCA_RUNTIME_CONNECTIONS "{n}" CACHE STRING "Slots for connections made at run time (SCA adapters)")',
        "target_compile_definitions(wf_sca_adapters PUBLIC WF_SCA_RUNTIME_CONNECTIONS=${WF_SCA_RUNTIME_CONNECTIONS})",
    ]


def cmakelists(view: View) -> Artifact:
    comps = [c["id"] for c in view.software_components()]
    procs = sca_processes(view)
    lines = [
        f"# SCA adapters of model {view.model}, deployment {view.deployment}.",
        f"# Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit.",
        "#",
        "# Defines the static library wf_sca_adapters: the SCA base application, base device and",
        "# application manager interfaces (include/CF), their adapters to the runtime's application",
        "# manager (include/wf_sca), one <Component>_Resource class per software component (and",
        "# <Component>_Device / <Component>_Service by kind) and one <process>_ScaAssembly per process.",
        "# SCA 4.1-aligned code; see README.md.",
        "#",
        "# Add this directory after the target wf_runtime exists, for example",
        "#   add_subdirectory(sca)",
        "# and link wf_sca_adapters into a C++ program that reaches the wf_app of its process.",
        "if(NOT TARGET wf_runtime)",
        '  message(STATUS "wf_sca_adapters: target wf_runtime not found; SCA adapters are not built")',
        "  return()",
        "endif()",
        "",
        "include(CheckLanguage)",
        "check_language(CXX)",
        "if(NOT CMAKE_CXX_COMPILER)",
        '  message(STATUS "wf_sca_adapters: no C++ compiler; SCA adapters are not built")',
        "  return()",
        "endif()",
        "enable_language(CXX)",
        "",
        "add_library(wf_sca_adapters STATIC",
        "  src/Resource.cpp",
        "  src/Device.cpp",
        "  src/ApplicationManager.cpp",
    ]
    lines += [f"  components/{c}/{c}_sca.cpp" for c in comps]
    lines += [f"  processes/{p}/{p}_sca.cpp" for p in procs]
    lines += [
        ")",
        "target_include_directories(wf_sca_adapters PUBLIC",
        "  ${CMAKE_CURRENT_SOURCE_DIR}/include",
    ]
    lines += [f"  ${{CMAKE_CURRENT_SOURCE_DIR}}/components/{c}" for c in comps]
    lines += [f"  ${{CMAKE_CURRENT_SOURCE_DIR}}/processes/{p}" for p in procs]
    lines += [
        ")",
        "target_link_libraries(wf_sca_adapters PUBLIC wf_runtime)",
    ]
    lines += runtime_connection_lines(view)   # FIX-SCA S-08
    from wf.generators.sca import platform_devices   # WP-C hook: platform devices, FPGA device adapters
    lines += platform_devices.cmake_lines(view)
    lines += [
        "target_compile_features(wf_sca_adapters PUBLIC cxx_std_17)",
        'if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")',
        "  # The product rule: no exceptions, no RTTI, no heap. A caller that wants the SCA",
        "  # exceptions includes wf_sca/Raising.hpp in its own translation units, which are",
        "  # compiled with exceptions enabled, so -fno-exceptions stays PRIVATE.",
        "  target_compile_options(wf_sca_adapters PRIVATE -fno-exceptions -Wall -Wextra)",
        "  # -fno-rtti is a usage requirement (review 05 S-07): the public headers define classes",
        "  # (<Component>_Device, <Component>_Resource) whose bases' typeinfo this library does not",
        "  # emit, so every C++ file that links it is compiled without RTTI as well. C files of a",
        "  # consumer are not affected.",
        '  target_compile_options(wf_sca_adapters PUBLIC "$<$<COMPILE_LANGUAGE:CXX>:-fno-rtti>")',
        "endif()",
        "",
    ]
    return _art("CMakeLists.txt", "\n".join(lines), f"model:{view.model}")


# SCA-LAST: the file interfaces CF_device.idl uses (LoadableInterface::load takes a CF::FileSystem), so
# that every IDL file of this directory defines what it names (omniidl warned about a forward
# declaration never defined). The text is the framework IDL's (framework/idl.py), which then leaves
# these definitions out and includes this file.
FILE_IDL_BLOCKS = ("FileException", "OctetSequence", "File", "FileSystem")


def file_idl(view: View) -> str:
    from wf.generators.sca.framework.idl import BLOCKS
    lines = [
        "// CF_file.idl - SCA 4.1 file interfaces, module CF: CF::File, CF::FileSystem and the types they use.",
        "//",
        f"// Generated by WaveForge {view.ir['tool_version']} (SCA backend). Do not edit.",
        "//",
        "// STATUS: draft, unverified against the official files; names and signatures compared with a",
        "// third-party copy of the SCA 4.1 Appendix C IDL (CFFile.idl, CFFileSystem.idl).",
        "// CF_device.idl includes it for LoadableInterface::load; the facade realises the interfaces",
        "// (framework/idl/CF_framework.idl, include/wf_sca/FileServices.hpp) when it is generated.",
        "",
        "#ifndef WF_SCA_CF_FILE_IDL",
        "#define WF_SCA_CF_FILE_IDL",
        "",
        '#include "CF_base.idl"',
        "",
        "module CF {",
    ]
    for name, _state, text in BLOCKS:
        if name in FILE_IDL_BLOCKS:
            lines.append(text.rstrip("\n"))
    lines += ["};", "", "#endif // WF_SCA_CF_FILE_IDL", ""]
    return "\n".join(lines)


def plan(view: View) -> list[Artifact]:
    out = [
        _art("idl/CF_base.idl", _fixed(cpp_text.CF_BASE_IDL, view), "standard:sca"),
        _art("idl/CF_file.idl", file_idl(view), "standard:sca"),   # SCA-LAST
        _art("idl/CF_device.idl", _fixed(cpp_text.CF_DEVICE_IDL, view), "standard:sca"),
        _art("idl/CF_application.idl", _fixed(cpp_text.CF_APPLICATION_IDL, view), "standard:sca"),
    ]
    for src in view.ir.get("source_interfaces", []):
        out.append(source_interface_idl(view, src))
    for iface in view.ir["interfaces"]:
        if not iface.get("lowered_from"):
            out.append(interface_idl(view, iface))
    out.append(components_idl(view))
    dev = devices_idl(view)
    if dev is not None:
        out.append(dev)
    for path, text in (
        ("include/CF/CF.hpp", cpp_text.CF_HPP),
        ("include/CF/CFDevice.hpp", cpp_text.CF_DEVICE_HPP),
        ("include/CF/CFApplication.hpp", cpp_text.CF_APPLICATION_HPP),
        ("include/wf_sca/Resource.hpp", cpp_runtime_text.RESOURCE_HPP),
        ("include/wf_sca/Device.hpp", cpp_runtime_text.DEVICE_HPP),
        ("include/wf_sca/ApplicationManager.hpp", cpp_runtime_text.APPMGR_HPP),
        ("include/wf_sca/Raising.hpp", cpp_extra_text.RAISING_HPP),
        ("src/Resource.cpp", cpp_runtime_text.RESOURCE_CPP),
        ("src/Device.cpp", cpp_runtime_text.DEVICE_CPP),
        ("src/ApplicationManager.cpp", cpp_runtime_text.APPMGR_CPP),
    ):
        out.append(_art(path, _fixed(text, view), "standard:sca"))
    for comp in view.software_components():
        out.extend(_cpp_art(a) for a in adapter(view, comp))
    for process in sca_processes(view):
        out.extend(_cpp_art(a) for a in assembly(view, process))
    from wf.generators.sca import platform_devices   # WP-C hook: platform devices, FPGA device adapters
    out.extend(_cpp_art(a) if not a.path.endswith(".xml") else a for a in platform_devices.plan(view))
    out.append(cmakelists(view))
    return out


__all__ = ["plan", "adapter_rows", "adapter_class", "idl_name", "cpp_name", "process_instances", "sca_processes",
           "CF_PORT_ACCESSOR"]
