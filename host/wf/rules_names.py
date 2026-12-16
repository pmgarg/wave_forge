"""Name and value rules of review 01 (findings F-03, F-06, F-10, F-15).

Generated C, CMake and IDL derive identifiers from the ids in the model: macros in upper case,
header guards, type names such as ``<Component>_state``, hook names such as
``<Component>_on_<port>``, variables such as ``ctx_<instance>_<context>`` and executables named
``wf_<process>``. Two ids that are different in the model can therefore become the same name in
the generated code, and an id can be a word the C compiler reserves. These rules find such models
in ``wf validate``, with the path of the element to rename, instead of leaving them to the code
generator (E-GEN-01) or to the C compiler.

The rules only add diagnostics. They never change the model or the IR.

Rules
  E-NAME-01  two ids that differ only in upper and lower case, where generated names collide
  W-NAME-01  two ids that differ only in upper and lower case, where the generated code still
             builds on a case-sensitive file system (warning)
  E-NAME-02  an id that is a reserved word of C or C++, a name of the C standard headers, or a
             name the generated code uses itself
  E-NAME-03  an id with the prefix reserved for the runtime (wf_) or the generated support code
             (wfgen_)
  E-NAME-04  two elements of one component or one message that generate the same C name
  E-NAME-05  two different components, messages or interfaces that generate the same name
  E-NAME-06  a process id that is also the name of a fixed build target        (per deployment)
  E-NAME-07  generated variables of one process that have the same name        (per deployment)
  E-VALUE-01 a property value that is not a finite number (NaN, Infinity)
  E-VALUE-02 a property value that does not fit the floating-point type of the property

The name tables below mirror wf/generators/native/view.py and the native templates;
tests/core/test_review01_rules.py checks that they stay in step.
"""
from __future__ import annotations

import math

from wf.diagnostics import Diagnostics

# Same words as C_RESERVED in the native generator (which refuses them late, as E-GEN-01).
C_RESERVED = frozenset("""
auto break case char const continue default do double else enum extern float for goto if inline int
long register restrict return short signed sizeof static struct switch typedef union unsigned void
volatile while _Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn _Static_assert
_Thread_local bool true false NULL main errno
alignas alignof and and_eq asm bitand bitor catch char16_t char32_t class compl constexpr const_cast
decltype delete dynamic_cast explicit export friend mutable namespace new noexcept not not_eq nullptr
operator or or_eq private protected public reinterpret_cast static_assert static_cast template this
thread_local throw try typeid typename using virtual wchar_t xor xor_eq
""".split())

# Types and macros of the standard headers that every generated file includes.
C_STANDARD_NAMES = frozenset("""
int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t intptr_t uintptr_t intmax_t uintmax_t
size_t ptrdiff_t max_align_t offsetof FILE EOF
""".split())

# File-scope names of the generated C files that include component and message headers
# (assembly.c, <Component>_gen.c, the generated component test and its harness).
GENERATED_FIXED_NAMES = frozenset("""
app_components app_connections conn_entry context_entry context_started failed ingress_entry io_poll
k_conns k_contexts k_elsewhere k_ingresses k_links k_timers link_entry link_initialized link_started
timer_entry timer_started CONTEXT_STOP_TIMEOUT_US COUNT_OF
bool_ok op_configure op_initialize op_query op_release_object op_run_test op_start op_stop text_ok
SUITE test_connections test_handlers test_heap test_lifecycle test_properties test_example
INSTANCE_ID QUEUE_DEPTH frozen thaw uut_app uut_component uut_components uut_connections wired
""".split())

RESERVED_PREFIXES = ("wf_", "wfgen_")
LIFECYCLE_HOOKS = ("initialize", "start", "stop", "release", "configure")
FLT_MAX = 3.4028234663852886e38

# CMake targets of a generated build that are named wf_<something>: a process <something> would
# define the executable wf_<something> a second time. Component libraries
# (wf_component_<Component>_<implementation>) are added per model.
FIXED_BUILD_TARGETS = {
    "gen_common": "the library of generated message codecs",
    "gen_test": "the library of the generated component tests",
    "runtime": "the WaveForge runtime library",
    "heap_guard": "the heap guard of strict builds",
    "heap_guard_cxx": "the C++ heap guard of strict builds",                     # PMR (REQ-07)
    "platform_posix": "the POSIX platform of the runtime",
    "platform_freertos_sim": "the FreeRTOS simulator platform of the runtime",
    "platform_freertos_sim_obj": "the FreeRTOS simulator platform of the runtime",
    "osal_posix": "the POSIX layer of the runtime",
    "osal_posix_obj": "the POSIX layer of the runtime",
    "main_posix_obj": "the POSIX entry point of the runtime",
    "freertos_kernel": "the FreeRTOS kernel library",
    "platform_baremetal_sim": "the bare-metal host platform of the runtime",        # BAREMETAL
    "platform_baremetal_sim_obj": "the bare-metal host platform of the runtime",    # BAREMETAL
    "sca_adapters": "the library of generated SCA adapters",
}

_SOFTWARE_KINDS = ("linux", "rtos", "baremetal")   # BAREMETAL: baremetal added
_FLOATS = ("f32", "f64")


def _has_software(comp: dict) -> bool:
    """The native backend generates C for a component only when it has a software implementation;
    an FPGA-only component becomes SystemVerilog, where the backend prefixes every model id."""
    return any(impl.get("target_kind") != "fpga" for _, impl in _ids(comp.get("implementations")))


# --------------------------------------------------------------------------- helpers

def _ids(items) -> list[tuple[int, dict]]:
    """(index, item) of the list entries that are objects with a string id (the schema says all are)."""
    return [(i, item) for i, item in enumerate(items or []) if isinstance(item, dict) and isinstance(item.get("id"), str)]


def _case_rule(entries: list[tuple[str, str, str]], why: str, diags: Diagnostics, cross_only: bool = False,
               collides: bool = True, of: str = "") -> None:
    """Ids of one namespace, as (what, id, path), that differ only in case: E-NAME-01 when names
    generated from them collide, W-NAME-01 (`collides` False) when the generated code still builds
    on a case-sensitive file system. Identical ids are not reported here: inside one list that is
    E-REF-01, across lists E-NAME-05. With `cross_only`, only pairs of different kinds are reported
    (the pairs of one kind belong to another call)."""
    seen: dict[str, tuple[str, str]] = {}
    for what, ident, path in entries:
        first = seen.setdefault(ident.lower(), (what, ident))
        if first[1] != ident and not (cross_only and first[0] == what):
            text = f"{what} '{ident}' and {first[0]} '{first[1]}'{of} differ only in upper and lower case; {why}"
            hint = "rename one of them so that the ids also differ when written in one case"
            if collides:
                diags.error("E-NAME-01", path, text, hint)
            else:
                diags.warning("W-NAME-01", path, text, hint)


def _reserved_rule(what: str, ident: str, path: str, diags: Diagnostics, type_name: bool = False,
                   of: str = "") -> None:
    """E-NAME-02 and E-NAME-03 for one id that becomes (part of) a C identifier."""
    name = f"{what} '{ident}'{of}"
    if ident in C_RESERVED:
        diags.error("E-NAME-02", path, f"{name} is a reserved word in C or C++; the generated code cannot use it "
                    "as a name", "rename it in the model")
    elif type_name and ident in C_STANDARD_NAMES:
        diags.error("E-NAME-02", path, f"{name} is a name the C standard headers define; the generated type of the "
                    "same name would not compile", "rename it in the model")
    elif type_name and ident in GENERATED_FIXED_NAMES:
        diags.error("E-NAME-02", path, f"{name} is a name the generated code uses itself; the generated type of the "
                    "same name would not compile", "rename it in the model")
    for prefix in RESERVED_PREFIXES:
        if ident.lower().startswith(prefix):
            owner = "the runtime" if prefix == "wf_" else "the generated support code"
            diags.error("E-NAME-03", path, f"{name} starts with '{prefix}', the prefix reserved for {owner}",
                        "rename it in the model")
            break


class _Names:
    """Generated names of one namespace with the element each one comes from."""

    def __init__(self) -> None:
        self.entries: list[tuple[str, str, str, str]] = []      # (name, owner, origin, path)

    def add(self, name: str, owner: str, origin: str, path: str) -> None:
        self.entries.append((name, owner, origin, path))

    def first_by_name(self) -> dict[str, tuple[str, str, str]]:
        table: dict[str, tuple[str, str, str]] = {}
        for name, owner, origin, path in self.entries:
            table.setdefault(name, (owner, origin, path))
        return table


def _component_names(comp: dict, cpath: str) -> list[tuple[str, str, str]]:
    """(C name, origin, path) of everything the native backend derives from one component: the list
    checked by component_variants() in the generator, plus the test harness and the macros."""
    cid = comp["id"]
    upper = cid.upper()
    ports = _ids(comp.get("ports"))
    provides = [(i, p) for i, p in ports if p.get("direction") == "provides"]
    uses = [(i, p) for i, p in ports if p.get("direction") == "uses"]
    out = [(cid, "the component type", cpath),
           (f"{cid}_state", "the user state type", cpath),
           (f"{cid}_state_of", "the state accessor", cpath),
           (f"{cid}_instance_id", "the instance id accessor", cpath),
           (f"{cid}_request_stop", "the stop request", cpath),
           (f"{cid}_ops", "the operations table", cpath),
           (f"{cid}_properties", "the property table", cpath),
           (f"{cid}_user_tests", "the user test entry", cpath),
           (f"{upper}_PROPERTY_COUNT", "the property count", cpath),
           (f"{upper}_STATE_H", "the header guard of the user state file", cpath),
           (f"{upper}_HARNESS_QUEUE_DEPTH", "the queue depth of the test harness", cpath),
           (f"WF_COMPONENT_{upper}_H", "the header guard of the component", cpath),
           (f"WF_COMPONENT_{upper}_INTERNAL_H", "the header guard of the internal header", cpath)]
    out += [(f"{cid}_on_{hook}", f"life-cycle hook '{hook}'", cpath) for hook in LIFECYCLE_HOOKS]
    out += [(f"{cid}_harness_{name}", f"test harness function '{name}'", cpath)
            for name in ("component", "self", "run", "start", "initialize", "bring_up", "stop", "shut_down",
                         "reset", "release", "stop_requested")]
    for i, port in provides:
        origin, ppath = f"provides port '{port['id']}'", f"{cpath}/ports/{i}"
        out += [(f"{cid}_on_{port['id']}", origin, ppath), (f"{cid}_handle_{port['id']}", origin, ppath),
                (f"{cid}_harness_inject_{port['id']}", origin, ppath)]
    for i, port in uses:
        origin, ppath = f"uses port '{port['id']}'", f"{cpath}/ports/{i}"
        out += [(f"{cid}_{port['id']}_{op}", origin, ppath) for op in ("loan", "commit", "cancel", "send")]
        out += [(f"{cid}_harness_{port['id']}_{op}", origin, ppath)
                for op in ("count", "at", "clear", "refused", "set_full", "set_connected")]
    for i, prop in _ids(comp.get("properties")):
        origin, ppath = f"property '{prop['id']}'", f"{cpath}/properties/{i}"
        out += [(f"{cid}_get_{prop['id']}", origin, ppath),
                (f"{cid}_harness_configure_{prop['id']}", origin, ppath),
                (f"{upper}_PROP_{prop['id'].upper()}", origin, ppath)]
        if prop.get("access") == "readonly":
            out.append((f"{cid}_set_{prop['id']}", origin, ppath))
        if prop.get("type") in ("struct", "sequence"):
            out.append((f"{cid}_{prop['id']}_t", f"the value type of property '{prop['id']}'", ppath))
        if prop.get("type") == "string":
            out.append((f"{upper}_{prop['id'].upper()}_MAX_LENGTH", origin, ppath))
        if prop.get("type") == "sequence":
            out.append((f"{upper}_{prop['id'].upper()}_MAX_COUNT", origin, ppath))
    for ii, impl in _ids(comp.get("implementations")):
        if impl.get("target_kind") == "fpga":
            continue
        for ti, timer in _ids(impl.get("timers")):
            origin, tpath = f"timer '{timer['id']}'", f"{cpath}/implementations/{ii}/timers/{ti}"
            out += [(f"{cid}_on_timer_{timer['id']}", origin, tpath),
                    (f"{cid}_handle_timer_{timer['id']}", origin, tpath),
                    (f"{cid}_harness_fire_{timer['id']}", origin, tpath)]
    return out


def _message_names(msg: dict, mpath: str) -> list[tuple[str, str, str]]:
    mid = msg["id"]
    upper = mid.upper()
    return [(mid, "the message type", mpath),
            (f"{mid}_encode", "the encoder", mpath), (f"{mid}_decode", "the decoder", mpath),
            (f"{upper}_MAX_WIRE_BYTES", "the wire size macro", mpath),
            (f"{upper}_TYPE_HASH32", "the type hash macro", mpath), (f"{upper}_TYPE_HASH", "the type hash macro", mpath),
            (f"{upper}_VERSION", "the version macro", mpath),
            (f"WF_MSG_{upper}_H", "the header guard of the message", mpath)]


def _model_names(model: dict) -> tuple[_Names, _Names]:
    """(C identifiers, header file names) that components and messages put into every generated file."""
    names, headers = _Names(), _Names()
    for ci, comp in _ids(model.get("components")):
        if not _has_software(comp):
            continue
        cpath, owner = f"/components/{ci}", f"component '{comp['id']}'"
        seen = set()
        for name, origin, path in _component_names(comp, cpath):
            if name not in seen:                # inside one component: E-NAME-04
                seen.add(name)
                names.add(name, owner, origin, path)
        for suffix, origin in (("", "the component header"), ("_internal", "the internal header"),
                               ("_state", "the user state header"), ("_harness", "the test harness header")):
            headers.add(f"{comp['id']}{suffix}.h", owner, origin, cpath)
    for mi, msg in _ids(model.get("messages")):
        mpath, owner = f"/messages/{mi}", f"message '{msg['id']}'"
        for name, origin, path in _message_names(msg, mpath):
            names.add(name, owner, origin, path)
        headers.add(f"{msg['id']}.h", owner, "the message header", mpath)
    return names, headers


# --------------------------------------------------------------------------- model rules

def _case_rules(model: dict, diags: Diagnostics) -> None:
    comps = [("component", c["id"], f"/components/{i}") for i, c in _ids(model.get("components"))]
    msgs = [("message", m["id"], f"/messages/{i}") for i, m in _ids(model.get("messages"))]
    ifaces = [("interface", f["id"], f"/interfaces/{i}") for i, f in _ids(model.get("interfaces"))]
    macros = ("generated C macros and header guards are written in upper case (for example "
              "WF_{kind}_<ID>_H), so the two would define the same names")
    idl = "the generated IDL declares both in one module, and IDL compares names without regard to case"
    _case_rule(msgs, macros.format(kind="MSG"), diags)
    _case_rule(comps, macros.format(kind="COMPONENT"), diags)
    _case_rule(msgs + comps, "their generated headers are found through one include path and differ only in case, "
               "which fails on a file system that ignores case, and their macros share one upper-case prefix",
               diags, cross_only=True, collides=False)
    _case_rule(ifaces, idl, diags)
    _case_rule(msgs + ifaces, idl, diags, cross_only=True)
    asm = model.get("assembly") or {}
    _case_rule([("instance", x["id"], f"/assembly/instances/{i}") for i, x in _ids(asm.get("instances"))],
               "the generated macros WF_INSTANCE_<ID> are written in upper case and would be defined twice", diags)
    _case_rule([("connection", x["id"], f"/assembly/connections/{i}") for i, x in _ids(asm.get("connections"))],
               "the generated macros WF_CONNECTION_<ID> are written in upper case and would be defined twice", diags)
    for mi, msg in _ids(model.get("messages")):
        _case_rule([("field", f["id"], f"/messages/{mi}/fields/{i}") for i, f in _ids(msg.get("fields"))],
                   "the generated IDL struct would have two members that IDL treats as the same name", diags,
                   of=f" of message '{msg['id']}'")
    for ci, comp in _ids(model.get("components")):
        cpath, of = f"/components/{ci}", f" of component '{comp['id']}'"
        on_fpga = any(impl.get("target_kind") == "fpga" for _, impl in _ids(comp.get("implementations")))
        _case_rule([("port", p["id"], f"{cpath}/ports/{i}") for i, p in _ids(comp.get("ports"))],
                   "the FPGA backend writes port names in upper case in generated constants, so the two would "
                   "collide" if on_fpga else
                   "the generated code still builds, but the FPGA backend could not tell them apart and readers of "
                   "the run report easily confuse them", diags, collides=on_fpga, of=of)
        _case_rule([("property", p["id"], f"{cpath}/properties/{i}") for i, p in _ids(comp.get("properties"))],
                   f"the generated macros {comp['id'].upper()}_PROP_<ID> are written in upper case and would be "
                   "defined twice", diags, of=of)
        for pi, prop in _ids(comp.get("properties")):
            _case_rule([("field", f["id"], f"{cpath}/properties/{pi}/fields/{i}") for i, f in _ids(prop.get("fields"))],
                       "the generated C still builds, but descriptors and tools that ignore case cannot tell them "
                       "apart", diags, collides=False, of=f" of property '{prop['id']}'{of}")
        _case_rule([("implementation", x["id"], f"{cpath}/implementations/{i}")
                    for i, x in _ids(comp.get("implementations"))],
                   "the user file and the generated directory of an implementation are named after its id, and "
                   "file names that differ only in case cannot coexist on a file system that ignores case",
                   diags, collides=False, of=of)
        for ii, impl in _ids(comp.get("implementations")):
            ipath = f"{cpath}/implementations/{ii}"
            for key, what in (("contexts", "context"), ("timers", "timer")):
                _case_rule([(what, x["id"], f"{ipath}/{key}/{i}") for i, x in _ids(impl.get(key))],
                           "the generated code still builds, but the names are easily confused in the run report "
                           "and in the generated documents", diags, collides=False,
                           of=f" of implementation '{impl['id']}'{of}")


def _reserved_rules(model: dict, diags: Diagnostics) -> None:
    for mi, msg in _ids(model.get("messages")):
        _reserved_rule("message", msg["id"], f"/messages/{mi}", diags, type_name=True)
        for fi, field in _ids(msg.get("fields")):
            _reserved_rule("field", field["id"], f"/messages/{mi}/fields/{fi}", diags, of=f" of message '{msg['id']}'")
    for ci, comp in _ids(model.get("components")):
        cpath = f"/components/{ci}"
        _reserved_rule("component", comp["id"], cpath, diags, type_name=True)
        if not _has_software(comp):
            continue
        for pi, port in _ids(comp.get("ports")):
            _reserved_rule("port", port["id"], f"{cpath}/ports/{pi}", diags, of=f" of component '{comp['id']}'")
        for pi, prop in _ids(comp.get("properties")):
            _reserved_rule("property", prop["id"], f"{cpath}/properties/{pi}", diags, of=f" of component '{comp['id']}'")
            for fi, field in _ids(prop.get("fields")):
                _reserved_rule("field", field["id"], f"{cpath}/properties/{pi}/fields/{fi}", diags,
                               of=f" of property '{prop['id']}' of component '{comp['id']}'")


def _local_rules(model: dict, diags: Diagnostics) -> None:
    """E-NAME-04: the same generated name twice inside one message or one component."""
    for mi, msg in _ids(model.get("messages")):
        seen: dict[str, str] = {}
        for fi, field in _ids(msg.get("fields")):
            members = [(field["id"], f"field '{field['id']}'")]
            if field.get("type") == "bytes":
                members.insert(0, (f"{field['id']}_len", f"the length member of bytes field '{field['id']}'"))
            for name, origin in members:
                if name in seen and seen[name] != origin:
                    diags.error("E-NAME-04", f"/messages/{mi}/fields/{fi}",
                                f"message '{msg['id']}': {origin} and {seen[name]} both become the member "
                                f"'{name}' of the generated C struct", "rename one of the fields")
                seen.setdefault(name, origin)
    for ci, comp in _ids(model.get("components")):
        if not _has_software(comp):
            continue
        seen2: dict[str, tuple[str, str]] = {}
        pairs: set[tuple[str, str]] = set()
        for name, origin, path in _component_names(comp, f"/components/{ci}"):
            first = seen2.setdefault(name, (origin, path))
            if first[0] != origin and (origin, first[0]) not in pairs:
                pairs.add((origin, first[0]))       # one diagnostic per pair of elements
                if origin.lower() == first[0].lower():
                    continue                        # ids that differ only in case: E-NAME-01 says so
                # report at the model element (port, timer, property) rather than at the component
                where = path if path.count("/") > 2 else first[1]
                diags.error("E-NAME-04", where,
                            f"component '{comp['id']}': {origin} and {first[0]} both generate the C name '{name}'",
                            "rename one of them in the model")


def _global_rules(model: dict, diags: Diagnostics) -> None:
    """E-NAME-05: the same generated name from two different components or messages, and an
    interface with the id of a message."""
    names, headers = _model_names(model)
    pairs: set[tuple[str, str]] = set()
    for table, kind in ((names, "C name"), (headers, "header file")):
        seen: dict[str, tuple[str, str, str]] = {}
        for name, owner, origin, path in table.entries:
            first = seen.setdefault(name, (owner, origin, path))
            if first[0] == owner or (owner, first[0]) in pairs:
                continue
            pairs.add((owner, first[0]))            # one diagnostic per pair of elements
            if owner.lower() == first[0].lower():
                continue                            # ids that differ only in case: E-NAME-01 says so
            diags.error("E-NAME-05", path if path.count("/") >= first[2].count("/") else first[2],
                        f"{owner} and {first[0]} both generate the {kind} '{name}': it is {origin} of {owner} "
                        f"and {first[1]} of {first[0]}", "rename one of them in the model")
    messages = {m["id"]: i for i, m in _ids(model.get("messages"))}
    for ii, iface in _ids(model.get("interfaces")):
        if iface["id"] in messages:
            diags.error("E-NAME-05", f"/interfaces/{ii}",
                        f"interface '{iface['id']}' and message '{iface['id']}' have the same id; the generated "
                        "IDL would declare an interface and a struct of that name in one module",
                        f"rename the interface, for example '{iface['id']}Push'")


def _number_rule(ptype, value, path: str, what: str, diags: Diagnostics) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return
    if isinstance(value, float) and not math.isfinite(value):
        diags.error("E-VALUE-01", path, f"{what} is {value!r}; a property value must be a finite number",
                    "write a number; NaN and Infinity are not JSON and have no portable C constant")
        return
    if ptype not in _FLOATS:
        return
    limit = FLT_MAX if ptype == "f32" else 1.7976931348623157e308
    try:
        fits = abs(float(value)) <= limit
    except OverflowError:
        fits = False
    if not fits:
        diags.error("E-VALUE-02", path, f"{what} is {value!r}, which does not fit the type {ptype} "
                    f"(largest magnitude {limit:.7g})", f"use a smaller value or the type "
                    f"{'f64' if ptype == 'f32' else 'of a scaled integer'}")


def _property_numbers(prop: dict, value, path: str, what: str, diags: Diagnostics) -> None:
    """Number rules for a value written in the shape of `prop` (default or instance override)."""
    ptype = prop.get("type")
    if ptype == "sequence":
        if isinstance(value, list):
            for i, element in enumerate(value):
                _number_rule(prop.get("elem"), element, f"{path}/{i}", f"element {i} of {what}", diags)
    elif ptype == "struct":
        if isinstance(value, dict):
            types = {f["id"]: f.get("type") for _, f in _ids(prop.get("fields"))}
            for fid, fvalue in value.items():
                _number_rule(types.get(fid), fvalue, f"{path}/{fid}", f"field '{fid}' of {what}", diags)
    else:
        _number_rule(ptype, value, path, what, diags)


def _value_rules(model: dict, diags: Diagnostics) -> None:
    components = {}
    for ci, comp in _ids(model.get("components")):
        components[comp["id"]] = comp
        for pi, prop in _ids(comp.get("properties")):
            ppath = f"/components/{ci}/properties/{pi}"
            what = f"property '{prop['id']}' of component '{comp['id']}'"
            if "default" in prop:
                _property_numbers(prop, prop["default"], f"{ppath}/default", f"the default of {what}", diags)
            numeric = prop.get("elem") if prop.get("type") == "sequence" else prop.get("type")
            for key in ("min", "max"):
                if isinstance(prop.get("range"), dict) and key in prop["range"]:
                    _number_rule(numeric, prop["range"][key], f"{ppath}/range/{key}", f"range {key} of {what}", diags)
            for fi, field in _ids(prop.get("fields")):
                if "default" in field:
                    _number_rule(field.get("type"), field["default"], f"{ppath}/fields/{fi}/default",
                                 f"the default of field '{field['id']}' of {what}", diags)
    for ii, inst in _ids((model.get("assembly") or {}).get("instances")):
        comp = components.get(inst.get("component"))
        if comp is None or not isinstance(inst.get("properties"), dict):
            continue
        props = {p["id"]: p for _, p in _ids(comp.get("properties"))}
        for pid, value in inst["properties"].items():
            if pid in props:
                _property_numbers(props[pid], value, f"/assembly/instances/{ii}/properties/{pid}",
                                  f"the value of property '{pid}' of instance '{inst['id']}'", diags)


def check_model_names(model: dict, diags: Diagnostics) -> None:
    """Deployment-independent rules E-NAME-01 .. E-NAME-05 and E-VALUE-01/02."""
    _case_rules(model, diags)
    _reserved_rules(model, diags)
    _local_rules(model, diags)
    _global_rules(model, diags)
    _value_rules(model, diags)


# --------------------------------------------------------------------------- deployment rules

def check_deployment_names(model: dict, dep: dict, dpath: str, placed: dict, connections: list[dict],
                           ppaths: dict, diags: Diagnostics) -> None:
    """W-NAME-01 for process ids, E-NAME-06 and E-NAME-07. `placed` maps instance id to
    {"domain", "impl", "process", "component"}; `connections` are resolved IR connections."""
    process_path: dict[str, str] = {}
    members: dict[str, list[str]] = {}
    for inst_id, p in placed.items():
        process_path.setdefault(p["process"], ppaths.get(inst_id, dpath))
        members.setdefault(p["process"], []).append(inst_id)
    _case_rule([("process", pid, path) for pid, path in process_path.items()],
               "the executables wf_<process> and the generated directories gen/processes/<process> would differ "
               "only in case, which fails on a file system that ignores case", diags, collides=False)

    targets = dict(FIXED_BUILD_TARGETS)
    for _, comp in _ids(model.get("components")):
        for _, impl in _ids(comp.get("implementations")):
            targets.setdefault(f"component_{comp['id']}_{impl['id']}",
                               f"the library of implementation '{impl['id']}' of component '{comp['id']}'")
    for pid, path in process_path.items():
        if pid in targets:
            diags.error("E-NAME-06", path,
                        f"process '{pid}' would be built as the executable 'wf_{pid}', which is already the name "
                        f"of a fixed target of the generated build ({targets[pid]})",
                        "choose another process name in \"process\" of the placements")

    type_names = _model_names(model)[0].first_by_name()
    for pid, inst_ids in members.items():
        if not any(placed[i]["domain"]["kind"] in _SOFTWARE_KINDS for i in inst_ids):
            continue
        variables: list[tuple[str, str, str]] = []          # (C name, origin, path)
        if any(c["to"]["process"] == pid and c["scope"] != "intra_process" for c in connections):
            io = "the I/O context the runtime adds for links from other processes"
            variables += [("ctx_wf_io", io, dpath), ("timer_wf_io", "the polling timer of " + io[4:], dpath)]
        for inst_id in inst_ids:
            path = ppaths.get(inst_id, dpath)
            variables += [(f"inst_{inst_id}", f"instance '{inst_id}'", path),
                          (f"comp_{inst_id}", f"instance '{inst_id}'", path)]
            for ctx in placed[inst_id]["impl"].get("contexts", []):
                var = f"ctx_{inst_id}_{ctx['id']}"
                origin = f"context '{inst_id}.{ctx['id']}'"
                variables += [(prefix + var, origin, path) for prefix in ("", "cfg_", "queue_", "stack_", "affinity_")]
            for timer in placed[inst_id]["impl"].get("timers", []):
                var = f"timer_{inst_id}_{timer['id']}"
                origin = f"timer '{inst_id}.{timer['id']}'"
                variables += [(var, origin, path), ("cfg_" + var, origin, path)]
        for conn in connections:
            cid, origin = conn["id"], f"connection '{conn['id']}'"
            src, dst = conn["from"]["process"] == pid, conn["to"]["process"] == pid
            if not (src or dst):
                continue
            remote = conn["scope"] != "intra_process"
            if src:
                variables += [(f"conn_{cid}", origin, dpath), (f"cfg_conn_{cid}", origin, dpath)]
            if remote and dst:
                variables += [(f"ingress_{cid}", origin, dpath), (f"cfg_ingress_{cid}", origin, dpath)]
            if remote:
                variables += [(f"link_{cid}_{'tx' if src else 'rx'}", origin, dpath), (f"scratch_{cid}", origin, dpath)]
            variables.append((f"pool_{cid}", origin, dpath))
        seen: dict[str, tuple[str, str]] = {}
        pairs: set[tuple[str, str]] = set()
        for name, origin, path in variables:
            if name in seen:
                first = seen[name]
                if first[0] != origin and (origin, first[0]) not in pairs:
                    pairs.add((origin, first[0]))
                    diags.error("E-NAME-07", path if path != dpath else first[1],
                                f"process '{pid}': {origin} and {first[0]} both generate the C name '{name}'",
                                "rename one of them in the model")
                continue
            seen[name] = (origin, path)
            if name in type_names:
                owner, what, _ = type_names[name]
                diags.error("E-NAME-07", path,
                            f"process '{pid}': {origin} generates the C variable '{name}', which is also "
                            f"{what} of {owner}", "rename one of them in the model")


__all__ = ["check_model_names", "check_deployment_names", "C_RESERVED", "FIXED_BUILD_TARGETS"]
