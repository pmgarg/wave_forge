"""Semantic validation and lowering of a model + deployment into the resolved IR.

The IR is the only input of every generator backend. It is a plain JSON-serialisable
dict; its shape is documented in docs/contracts.md and checked by tests/core/test_compiler.py.
"""
from __future__ import annotations

from wf import __version__
from wf.diagnostics import Diagnostics
from wf.lower import lower_model, run_with_source_paths, source_interfaces_ir
from wf.time_types import TIME_WIRE_BYTES   # WINNF-TIME2: the model type time
from wf.model import canonical_json, digest
from wf.rules_deploy import check_deployment        # review 01 rules, see the two hooks below
from wf.rules_names import check_model_names
from wf.rules_fields import check_field_ranges   # WINNF-XCVR2

IR_VERSION = "0.2.0"

SCALAR_BYTES = {"u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8,
                "bool": 1, "f32": 4, "f64": 8}
C_TYPES = {"u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t",
           "i8": "int8_t", "i16": "int16_t", "i32": "int32_t", "i64": "int64_t",
           "bool": "bool", "f32": "float", "f64": "double"}
INT_RANGES = {"u8": (0, 2**8 - 1), "u16": (0, 2**16 - 1), "u32": (0, 2**32 - 1), "u64": (0, 2**64 - 1),
              "i8": (-2**7, 2**7 - 1), "i16": (-2**15, 2**15 - 1), "i32": (-2**31, 2**31 - 1),
              "i64": (-2**63, 2**63 - 1)}
KIND_ORDER = {"device": 0, "service": 1, "application": 2}
IN_PROCESS_TRANSPORTS = {"direct", "local_queue"}
FPGA_TRANSPORTS = {"axi_lite", "axi_stream"}
# Largest message the AXI4-Lite command mailbox carries (64 argument words); the FPGA backend uses
# the same value (wf.generators.fpga.model.MBOX_MAX_BYTES).
AXI_LITE_MAILBOX_MAX_BYTES = 256
FRAME_HEADER_BYTES = 24


def safe_text(text: str) -> str:
    """Neutralise free text before it enters the IR.

    The schema already rejects these characters; this is the second line of defence, so that no
    backend can be made to emit model text as C, CMake, TCL or HTML even if a caller builds the
    IR from a model that did not go through schema validation.
    """
    text = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in str(text))
    for bad, good in (("*/", "* /"), ("/*", "/ *"), ("<", "("), ("\\", "/"), ("$", "S"), ('"', "'")):
        text = text.replace(bad, good)
    return text


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def message_layout(msg: dict) -> dict:
    """Wire layout: fields in order, little endian, no padding.

    bytes = u16 length + up to max_bytes; array = count * element size.
    """
    fields = []
    max_wire = 0
    c_size = 0
    fixed = True
    for f in msg["fields"]:
        t = f["type"]
        entry = {"id": f["id"], "type": t}
        if "range" in f:
            entry["range"] = dict(f["range"])   # WINNF-XCVR2: enforced by the generated receive shim
        if t in SCALAR_BYTES:
            wire = SCALAR_BYTES[t]
            entry["c_type"] = C_TYPES[t]
            c_size += wire
        elif t == "time":   # WINNF-TIME2: wf_time, i64 ns | u32 uncertainty | u16 timebase | u16 flags
            wire = TIME_WIRE_BYTES
            entry["c_type"] = "wf_time"
            c_size = _align(c_size, 8) + wire
        elif t == "bytes":
            wire = 2 + f["max_bytes"]
            entry["max_bytes"] = f["max_bytes"]
            entry["c_type"] = "uint8_t"
            fixed = False
            c_size += 2 + f["max_bytes"]
        else:  # array
            wire = SCALAR_BYTES[f["elem"]] * f["count"]
            entry["elem"] = f["elem"]
            entry["count"] = f["count"]
            entry["c_type"] = C_TYPES[f["elem"]]
            c_size += wire
        entry["wire_max_bytes"] = wire
        fields.append(entry)
        max_wire += wire
    type_hash = digest({"id": msg["id"], "version": msg["version"], "fields": msg["fields"]})
    return {
        "id": msg["id"],
        "version": msg["version"],
        "description": safe_text(msg.get("description", "")),
        "c_name": msg["id"],
        "fields": fields,
        "max_wire_bytes": max_wire,
        "fixed_size": fixed,
        "struct_bytes_estimate": _align(c_size + 8, 8),
        "type_hash": type_hash,
        "type_hash32": int(type_hash[:8], 16),
    }


def _check_value(ptype: str, value, path: str, diags: Diagnostics) -> bool:
    if ptype == "bool":
        if not isinstance(value, bool):
            diags.error("E-PROP-01", path, f"value {value!r} is not a boolean")
            return False
        return True
    if isinstance(value, bool):
        diags.error("E-PROP-01", path, f"boolean given for property of type {ptype}")
        return False
    if ptype in INT_RANGES:
        lo, hi = INT_RANGES[ptype]
        if not isinstance(value, int) or not lo <= value <= hi:
            diags.error("E-PROP-01", path, f"value {value!r} is outside the range of {ptype}")
            return False
    return True


# --------------------------------------------------------------------------- properties
#
# A property is a scalar (as in v0.1), a bounded string, a flat struct of scalars and strings, or a
# bounded sequence of one scalar type. Everything has a fixed storage size, so property storage
# stays static. Value layout in memory (what configure and query copy):
#   string    char[max_length + 1], NUL terminated
#   struct    the C struct <Component>_<prop>_t, members in model order, natural alignment
#   sequence  struct { uint32_t count; <elem> items[max_count]; } named <Component>_<prop>_t

PROPERTY_KINDS = ("configure", "query", "allocation", "execparam", "factoryparam", "test", "event")
INTEGER_TYPES = tuple(INT_RANGES)
_TEXT_FORBIDDEN = set('"$<\\')


def safe_property_text(text) -> str:
    """Property strings reach C string literals and XML. The schema restricts them to printable
    ASCII without the characters below; this repeats it for an IR built without the schema."""
    out = "".join(ch if " " <= ch <= "~" and ch not in _TEXT_FORBIDDEN else "_" for ch in str(text))
    return out.replace("/*", "/_").replace("*/", "_/")


def _text_ok(text: str) -> bool:
    return safe_property_text(text) == text


def property_kinds(prop: dict) -> list[str]:
    """The SCA property kinds, sorted. Default: readwrite -> configure + query, readonly -> query."""
    kinds = prop.get("kinds")
    if not kinds:
        kinds = ["configure", "query"] if prop["access"] == "readwrite" else ["query"]
    return sorted(set(kinds))


def _field_layout(ftype: str, max_length: int | None) -> tuple[int, int]:
    """(bytes, alignment) of one struct member."""
    if ftype == "string":
        return int(max_length or 0) + 1, 1
    return SCALAR_BYTES[ftype], SCALAR_BYTES[ftype]


def property_storage(prop: dict) -> tuple[int, list[int]]:
    """(storage bytes, member offsets) with natural alignment, as every supported C ABI lays it out."""
    ptype = prop["type"]
    if ptype in SCALAR_BYTES:
        return SCALAR_BYTES[ptype], []
    if ptype == "string":
        return prop["max_length"] + 1, []
    if ptype == "sequence":
        elem = SCALAR_BYTES[prop["elem"]]
        align = max(4, elem)
        start = _align(4, elem)
        return _align(start + elem * prop["max_count"], align), [0, start]
    offsets, pos, biggest = [], 0, 1
    for f in prop["fields"]:
        size, align = _field_layout(f["type"], f.get("max_length"))
        pos = _align(pos, align)
        offsets.append(pos)
        pos += size
        biggest = max(biggest, align)
    return _align(pos, biggest), offsets


def _check_scalar_value(ptype: str, value, path: str, diags: Diagnostics) -> bool:
    if not isinstance(value, (bool, int, float)):
        diags.error("E-PROP-01", path, f"value {value!r} is not a {ptype} value")
        return False
    return _check_value(ptype, value, path, diags)


def _check_string_value(value, max_length: int, path: str, diags: Diagnostics) -> bool:
    if not isinstance(value, str):
        diags.error("E-PROP-01", path, f"value {value!r} is not a string")
        return False
    if not _text_ok(value):
        diags.error("E-PROP-01", path, "the string contains characters that are not allowed in a property value",
                    'use printable ASCII without " $ < \\ and without the sequences /* and */')
        return False
    if len(value) > max_length:
        diags.error("E-PROP-01", path, f"the string has {len(value)} characters; max_length is {max_length}")
        return False
    return True


def _check_range(prop: dict, value, path: str, diags: Diagnostics) -> bool:
    rng = prop.get("range")
    if not rng or isinstance(value, bool) or not isinstance(value, (int, float)):
        return True
    if ("min" in rng and value < rng["min"]) or ("max" in rng and value > rng["max"]):
        diags.error("E-PROP-04", path, f"value {value!r} is outside the declared range "
                    f"{rng.get('min', '-inf')}..{rng.get('max', '+inf')} of property '{prop['id']}'")
        return False
    return True


def _check_property_value(prop: dict, value, path: str, diags: Diagnostics) -> bool:
    """Is `value` a legal default or instance override of this (well-formed) property?"""
    ptype = prop["type"]
    if ptype in SCALAR_BYTES:
        return _check_scalar_value(ptype, value, path, diags) and _check_range(prop, value, path, diags)
    if ptype == "string":
        return _check_string_value(value, prop["max_length"], path, diags)
    if ptype == "sequence":
        if not isinstance(value, list):
            diags.error("E-PROP-01", path, f"a sequence property takes a list; got {type(value).__name__}")
            return False
        if len(value) > prop["max_count"]:
            diags.error("E-PROP-01", path, f"the list has {len(value)} elements; max_count is {prop['max_count']}")
            return False
        ok = True
        for i, element in enumerate(value):
            ok = (_check_scalar_value(prop["elem"], element, f"{path}/{i}", diags)
                  and _check_range(prop, element, f"{path}/{i}", diags)) and ok
        return ok
    if not isinstance(value, dict):
        diags.error("E-PROP-01", path, f"a struct property takes an object of field values; got {type(value).__name__}")
        return False
    fields = {f["id"]: f for f in prop["fields"]}
    ok = True
    for fid, fvalue in value.items():
        field = fields.get(fid)
        if field is None:
            diags.error("E-PROP-01", f"{path}/{fid}", f"struct property '{prop['id']}' has no field '{fid}'")
            ok = False
        elif field["type"] == "string":
            ok = _check_string_value(fvalue, field["max_length"], f"{path}/{fid}", diags) and ok
        else:
            ok = _check_scalar_value(field["type"], fvalue, f"{path}/{fid}", diags) and ok
    return ok


def _check_property(prop: dict, path: str, diags: Diagnostics) -> bool:
    """Declaration rules of one property. Returns False when the property cannot be used further."""
    ptype = prop["type"]
    ok = True

    def need(key: str) -> None:
        nonlocal ok
        if key not in prop:
            diags.error("E-PROP-03", path, f"a property of type {ptype} needs '{key}'")
            ok = False

    def forbid(*keys: str) -> None:
        nonlocal ok
        for key in keys:
            if key in prop:
                diags.error("E-PROP-03", f"{path}/{key}", f"'{key}' does not apply to a property of type {ptype}")
                ok = False

    if ptype in SCALAR_BYTES:
        need("default")
        forbid("max_length", "fields", "elem", "max_count")
    elif ptype == "string":
        need("max_length")
        forbid("fields", "elem", "max_count", "range")
    elif ptype == "sequence":
        need("elem")
        need("max_count")
        forbid("max_length", "fields")
    else:
        need("fields")
        forbid("max_length", "elem", "max_count", "range", "units")
        if ok:
            _unique(prop["fields"], f"{path}/fields", "field", diags)
            ok = len({f["id"] for f in prop["fields"]}) == len(prop["fields"])
            for fi, field in enumerate(prop["fields"]):
                fpath = f"{path}/fields/{fi}"
                if field["type"] == "string":
                    if "max_length" not in field:
                        diags.error("E-PROP-03", fpath, "a string field needs 'max_length'")
                        ok = False
                    elif "default" in field:
                        ok = _check_string_value(field["default"], field["max_length"], f"{fpath}/default", diags) and ok
                else:
                    if "max_length" in field:
                        diags.error("E-PROP-03", f"{fpath}/max_length", f"'max_length' does not apply to a {field['type']} field")
                        ok = False
                    if "default" not in field:
                        diags.error("E-PROP-03", fpath, f"a field of type {field['type']} needs 'default'")
                        ok = False
                    else:
                        ok = _check_scalar_value(field["type"], field["default"], f"{fpath}/default", diags) and ok

    rng = prop.get("range")
    if rng is not None and ok:
        numeric = prop.get("elem") if ptype == "sequence" else ptype
        if numeric == "bool":
            diags.error("E-PROP-03", f"{path}/range", "'range' does not apply to a boolean")
            ok = False
        elif "min" in rng and "max" in rng and rng["min"] > rng["max"]:
            diags.error("E-PROP-03", f"{path}/range", f"range min {rng['min']} is above max {rng['max']}")
            ok = False
        elif numeric in INT_RANGES:
            lo, hi = INT_RANGES[numeric]
            for key in ("min", "max"):
                bound = rng.get(key)
                if bound is not None and (isinstance(bound, float) and not bound.is_integer() or not lo <= bound <= hi):
                    diags.error("E-PROP-03", f"{path}/range/{key}", f"range {key} {bound!r} is not a value of {numeric}")
                    ok = False

    kinds = property_kinds(prop)
    if "allocation" in kinds and ptype not in INTEGER_TYPES:
        diags.error("E-PROP-05", f"{path}/kinds", f"kind 'allocation' needs an integer scalar property; '{prop['id']}' is {ptype}",
                    "a capacity is counted: use u8, u16, u32, u64 or a signed integer type")
        ok = False
    if "configure" in kinds and prop["access"] == "readonly":
        diags.error("E-PROP-05", f"{path}/kinds", f"kind 'configure' on read-only property '{prop['id']}'",
                    "make the property readwrite or drop 'configure'")
        ok = False
    if ok and "default" in prop:
        ok = _check_property_value(prop, prop["default"], f"{path}/default", diags)
    return ok


def _well_formed(prop: dict) -> bool:
    """Whether the declaration is complete enough to check values against (errors are reported once,
    at the declaration)."""
    return _check_property(prop, "", Diagnostics())


def property_value(prop: dict, override=None, has_override: bool = False):
    """The resolved value of a property in the shape of its type: the default, with an instance
    override applied (a struct override may name only some of the fields)."""
    ptype = prop["type"]
    if ptype in SCALAR_BYTES:
        return override if has_override else prop["default"]
    if ptype == "string":
        return safe_property_text(override if has_override else prop.get("default", ""))
    if ptype == "sequence":
        return list(override if has_override else prop.get("default", []))
    value = {}
    for field in prop["fields"]:
        fallback = "" if field["type"] == "string" else 0
        value[field["id"]] = field.get("default", fallback)
    for source in (prop.get("default", {}), override if has_override else {}):
        for fid, fvalue in source.items():
            value[fid] = fvalue
    return {fid: safe_property_text(v) if isinstance(v, str) else v for fid, v in value.items()}


def property_ir(component_id: str, prop: dict) -> dict:
    """What the IR adds to a property: kinds, storage and, for the non-scalar types, the C view."""
    ptype = prop["type"]
    storage, offsets = property_storage(prop)
    out: dict = {"kinds": property_kinds(prop), "storage_bytes": storage}
    for key in ("units", "range"):
        if key in prop:
            out[key] = safe_property_text(prop[key]) if key == "units" else dict(prop[key])
    if ptype in SCALAR_BYTES:
        return out
    if ptype == "string":
        out.update(c_type="char", max_length=prop["max_length"])
    elif ptype == "sequence":
        out.update(c_type=f"{component_id}_{prop['id']}_t", elem=prop["elem"], elem_c_type=C_TYPES[prop["elem"]],
                   max_count=prop["max_count"], items_offset=offsets[1])
    else:
        default = property_value(prop)
        fields = []
        for field, offset in zip(prop["fields"], offsets):
            entry = {"id": field["id"], "type": field["type"],
                     "c_type": "char" if field["type"] == "string" else C_TYPES[field["type"]],
                     "default": default[field["id"]], "offset": offset,
                     "storage_bytes": _field_layout(field["type"], field.get("max_length"))[0]}
            if field["type"] == "string":
                entry["max_length"] = field["max_length"]
            if "description" in field:
                entry["description"] = safe_text(field["description"])
            fields.append(entry)
        out.update(c_type=f"{component_id}_{prop['id']}_t", fields=fields)
    return out


def _unique(items: list[dict], path: str, what: str, diags: Diagnostics) -> dict:
    index = {}
    for i, item in enumerate(items):
        if item["id"] in index:
            diags.error("E-REF-01", f"{path}/{i}", f"duplicate {what} id '{item['id']}'")
        else:
            index[item["id"]] = item
    return index


def _check_components(model: dict, interfaces: dict, diags: Diagnostics) -> dict:
    components = _unique(model["components"], "/components", "component", diags)
    for ci, comp in enumerate(model["components"]):
        cpath = f"/components/{ci}"
        ports = _unique(comp["ports"], f"{cpath}/ports", "port", diags)
        for pi, port in enumerate(comp["ports"]):
            if port["interface"] not in interfaces:
                diags.error("E-REF-03", f"{cpath}/ports/{pi}", f"unknown interface '{port['interface']}'")
        props = _unique(comp["properties"], f"{cpath}/properties", "property", diags)
        for pi, prop in enumerate(comp["properties"]):
            _check_property(prop, f"{cpath}/properties/{pi}", diags)
        _check_tests(comp, props, cpath, diags)   # FIX-SCA S-09
        _unique(comp["implementations"], f"{cpath}/implementations", "implementation", diags)
        for ii, impl in enumerate(comp["implementations"]):
            ipath = f"{cpath}/implementations/{ii}"
            contexts = _unique(impl.get("contexts", []), f"{ipath}/contexts", "context", diags)
            _unique(impl.get("timers", []), f"{ipath}/timers", "timer", diags)
            is_fpga = impl["target_kind"] == "fpga"
            if is_fpga != (impl["language"] == "sv"):
                diags.error("E-EXEC-05", ipath, "language 'sv' and target_kind 'fpga' must be used together")
            # PMR hook (REQ-07): the C++ class API and its arena exist for language cpp only.
            if impl["language"] != "cpp" and ("cpp_api" in impl or "memory" in impl):
                diags.error("E-EXEC-07", ipath, "cpp_api and memory apply to language 'cpp' implementations only",
                            "set language to cpp or remove cpp_api / memory")
            elif "memory" in impl and impl.get("cpp_api", "hooks") != "class":
                diags.error("E-EXEC-07", ipath, "memory (the pmr arena) applies to cpp_api 'class' only",
                            "set cpp_api to class, or remove memory")
            # FPGA-XCVR hook: fpga_time (PL time input and TUSER stamps), FPGA implementations only.
            if "fpga_time" in impl:
                if not is_fpga:
                    diags.error("E-EXEC-08", f"{ipath}/fpga_time", "fpga_time applies to target_kind 'fpga' implementations only",
                                "remove fpga_time or use it on the fpga implementation")
                for si, sp in enumerate(impl["fpga_time"].get("stamp_ports", [])):
                    port = ports.get(sp)
                    if port is None or port["direction"] != "uses" or \
                            interfaces.get(port["interface"], {}).get("style", "push") != "push":
                        diags.error("E-EXEC-08", f"{ipath}/fpga_time/stamp_ports/{si}",
                                    f"'{sp}' is not a uses port of a push interface; only such streams leave the core "
                                    "with a time stamp", "name a uses port of a push interface")
            if is_fpga:
                if impl.get("contexts") or impl.get("timers") or impl.get("handlers"):
                    diags.error("E-EXEC-04", ipath, "an FPGA implementation has no contexts, timers or handlers")
                for prop in comp["properties"]:
                    if prop["type"] not in SCALAR_BYTES:
                        diags.error("E-PROP-06", ipath, f"property '{prop['id']}' is a {prop['type']}; an FPGA implementation "
                                    "maps properties to registers and supports scalar properties only",
                                    "keep the property scalar or give the component software implementations only")
                continue
            if not contexts:
                diags.error("E-EXEC-06", ipath, "a software implementation needs at least one execution context")
            for ti, timer in enumerate(impl.get("timers", [])):
                if timer["context"] not in contexts:
                    diags.error("E-EXEC-01", f"{ipath}/timers/{ti}", f"unknown context '{timer['context']}'")
            handled = set()
            for hi, handler in enumerate(impl.get("handlers", [])):
                hpath = f"{ipath}/handlers/{hi}"
                port = ports.get(handler["port"])
                if port is None:
                    diags.error("E-EXEC-02", hpath, f"unknown port '{handler['port']}'")
                elif port["direction"] != "provides":
                    diags.error("E-EXEC-02", hpath, f"port '{handler['port']}' is not a provides port")
                if handler["context"] not in contexts:
                    diags.error("E-EXEC-01", hpath, f"unknown context '{handler['context']}'")
                if handler["port"] in handled:
                    diags.error("E-EXEC-02", hpath, f"port '{handler['port']}' has more than one handler")
                handled.add(handler["port"])
            for port in comp["ports"]:
                if port["direction"] == "provides" and port["id"] not in handled:
                    diags.error("E-EXEC-03", ipath, f"provides port '{port['id']}' has no handler context",
                                "add an entry to 'handlers'")
    return components


def _check_tests(comp: dict, props: dict, cpath: str, diags: Diagnostics) -> None:
    """FIX-SCA S-09: model-declared tests. Ids and labels are unique; inputs and results name properties of
    the component (an input must be configurable, a result readable through query)."""
    seen_ids: set[int] = set()
    seen_labels: set[str] = set()
    for ti, test in enumerate(comp.get("tests", [])):
        tpath = f"{cpath}/tests/{ti}"
        if test["id"] in seen_ids:
            diags.error("E-TEST-01", tpath, f"test id {test['id']} is declared twice")
        if test["label"] in seen_labels:
            diags.error("E-TEST-01", tpath, f"test label '{test['label']}' is declared twice")
        seen_ids.add(test["id"])
        seen_labels.add(test["label"])
        for role in ("inputs", "results"):
            for name in test.get(role, []):
                prop = props.get(name)
                if prop is None:
                    diags.error("E-TEST-02", f"{tpath}/{role}", f"unknown property '{name}'",
                                "inputs and results of a test are properties of the component")
                elif prop["type"] not in SCALAR_BYTES and prop["type"] != "string":
                    diags.error("E-TEST-02", f"{tpath}/{role}", f"'{name}' is a {prop['type']}: a test input or "
                                "result is a scalar or string property (a PRF `simple`)")
                elif role == "inputs" and "configure" not in property_kinds(prop):
                    diags.error("E-TEST-02", f"{tpath}/{role}", f"input '{name}' is a read-only property")


def _link_transports(pack: dict, dom_a: str, dom_b: str) -> list[dict]:
    for link in pack["links"]:
        if {link["a"], link["b"]} == {dom_a, dom_b}:
            return link["transports"]
    return []


def validate(model: dict, diags: Diagnostics) -> None:
    """Deployment-independent semantic checks."""
    model = lower_model(model, diags)       # nothing to do for a push-only or already lowered model
    if model is not None:
        run_with_source_paths(model, diags, lambda d: _resolve_common(model, d))


def _resolve_common(model: dict, diags: Diagnostics) -> dict | None:
    messages = _unique(model["messages"], "/messages", "message", diags)
    for mi, msg in enumerate(model["messages"]):
        _unique(msg["fields"], f"/messages/{mi}/fields", "field", diags)
    check_field_ranges(model, diags)        # WINNF-XCVR2 hook: E-MSG-01 (wf/rules_fields.py)
    interfaces = _unique(model["interfaces"], "/interfaces", "interface", diags)
    for ii, iface in enumerate(model["interfaces"]):
        if iface["message"] not in messages:
            diags.error("E-REF-02", f"/interfaces/{ii}", f"unknown message '{iface['message']}'")
    components = _check_components(model, interfaces, diags)

    asm = model["assembly"]
    instances = _unique(asm["instances"], "/assembly/instances", "instance", diags)
    for ii, inst in enumerate(asm["instances"]):
        ipath = f"/assembly/instances/{ii}"
        comp = components.get(inst["component"])
        if comp is None:
            diags.error("E-REF-04", ipath, f"unknown component '{inst['component']}'")
            continue
        props = {p["id"]: p for p in comp["properties"]}
        for pid, value in inst.get("properties", {}).items():
            prop = props.get(pid)
            if prop is None:
                diags.error("E-PROP-02", f"{ipath}/properties/{pid}", f"component '{comp['id']}' has no property '{pid}'")
            elif prop["access"] != "readwrite":
                diags.error("E-PROP-02", f"{ipath}/properties/{pid}", "a readonly property cannot be overridden")
            elif _well_formed(prop):
                _check_property_value(prop, value, f"{ipath}/properties/{pid}", diags)

    connections = _unique(asm["connections"], "/assembly/connections", "connection", diags)
    uses_bound: dict[str, str] = {}
    provides_bound: set[str] = set()
    resolved_ends: dict[str, tuple] = {}
    for ci, conn in enumerate(asm["connections"]):
        cpath = f"/assembly/connections/{ci}"
        ends = []
        for side in ("from", "to"):
            inst_id, port_id = conn[side].split(".")
            inst = instances.get(inst_id)
            comp = components.get(inst["component"]) if inst else None
            port = next((p for p in comp["ports"] if p["id"] == port_id), None) if comp else None
            if port is None:
                diags.error("E-REF-05", f"{cpath}/{side}", f"unknown endpoint '{conn[side]}'")
            ends.append((inst_id, port))
        (f_inst, f_port), (t_inst, t_port) = ends
        if f_port is None or t_port is None:
            continue
        if f_port["direction"] != "uses" or t_port["direction"] != "provides":
            diags.error("E-PORT-01", cpath, "a connection goes from a uses port to a provides port")
            continue
        if conn.get("event_channel") and conn["class"] != "event":   # SCA-REST: SAD event connections
            diags.error("E-PORT-05", f"{cpath}/event_channel", "'event_channel' needs a connection of class 'event'",
                        "set class 'event' or remove 'event_channel'")
            continue
        if f_port["interface"] != t_port["interface"]:
            diags.error("E-PORT-02", cpath,
                        f"interface mismatch: '{f_port['interface']}' -> '{t_port['interface']}'")
            continue
        if conn["from"] in uses_bound:
            diags.error("E-PORT-03", cpath,
                        f"uses port '{conn['from']}' is already connected by '{uses_bound[conn['from']]}'",
                        "fan-out needs an explicit splitter component")
            continue
        uses_bound[conn["from"]] = conn["id"]
        provides_bound.add(conn["to"])
        resolved_ends[conn["id"]] = (f_inst, f_port, t_inst, t_port)

    for ii, inst in enumerate(asm["instances"]):
        comp = components.get(inst["component"])
        if comp is None:
            continue
        for port in comp["ports"]:
            ep = f"{inst['id']}.{port['id']}"
            if port.get("optional"):
                continue
            if port["direction"] == "uses" and ep not in uses_bound:
                diags.error("E-PORT-04", f"/assembly/instances/{ii}", f"required uses port '{ep}' is not connected")
            if port["direction"] == "provides" and ep not in provides_bound:
                diags.warning("W-PORT-01", f"/assembly/instances/{ii}", f"provides port '{ep}' has no connection")

    _unique(model["deployments"], "/deployments", "deployment", diags)
    check_model_names(model, diags)         # HOOK review 01: E-NAME-01..05, E-VALUE-01/02 (wf/rules_names.py)
    if diags.has_errors:
        return None
    return {"messages": messages, "interfaces": interfaces, "components": components,
            "instances": instances, "connections": connections, "ends": resolved_ends}


def resolve(model: dict, deployment_id: str, pack: dict, diags: Diagnostics) -> dict | None:
    """Return the resolved IR for one deployment, or None when there are errors.

    The loader hands in a lowered model. A model that still has request/reply or operations
    interfaces (a caller that parsed it itself) is lowered here; a push-only or already lowered
    model is used as it is. Diagnostics always carry paths into the model as written.
    """
    model = lower_model(model, diags)
    if model is None:
        return None
    return run_with_source_paths(model, diags, lambda d: _resolve_lowered(model, deployment_id, pack, d))


def _resolve_lowered(model: dict, deployment_id: str, pack: dict, diags: Diagnostics) -> dict | None:
    common = _resolve_common(model, diags)
    if common is None:
        return None
    messages, interfaces = common["messages"], common["interfaces"]
    components, instances = common["components"], common["instances"]

    dep_index = next((i for i, d in enumerate(model["deployments"]) if d["id"] == deployment_id), None)
    if dep_index is None:
        diags.error("E-DEP-01", "/deployments", f"unknown deployment '{deployment_id}'")
        return None
    dep = model["deployments"][dep_index]
    dpath = f"/deployments/{dep_index}"
    if pack["id"] != dep["board"]:
        diags.error("E-DEP-01", dpath, f"deployment targets board '{dep['board']}' but pack '{pack['id']}' was given")
        return None
    domains = {d["id"]: d for d in pack["domains"]}

    # --- placements -------------------------------------------------------
    placed: dict[str, dict] = {}
    for pi, pl in enumerate(dep["placements"]):
        ppath = f"{dpath}/placements/{pi}"
        inst = instances.get(pl["instance"])
        if inst is None:
            diags.error("E-DEP-02", ppath, f"unknown instance '{pl['instance']}'")
            continue
        if pl["instance"] in placed:
            diags.error("E-DEP-02", ppath, f"instance '{pl['instance']}' is placed more than once")
            continue
        domain = domains.get(pl["domain"])
        if domain is None:
            diags.error("E-DEP-03", ppath, f"board '{pack['id']}' has no domain '{pl['domain']}'")
            continue
        comp = components[inst["component"]]
        impl = next((i for i in comp["implementations"] if i["id"] == pl["implementation"]), None)
        if impl is None:
            diags.error("E-DEP-04", ppath, f"component '{comp['id']}' has no implementation '{pl['implementation']}'")
            continue
        if impl["target_kind"] != domain["kind"]:
            diags.error("E-DEP-04", ppath,
                        f"implementation '{impl['id']}' targets {impl['target_kind']} but domain "
                        f"'{domain['id']}' is {domain['kind']}")
            continue
        if domain["kind"] != "fpga":
            default_proc = f"{domain['id']}_main"
        elif domain.get("execution") == "verilated_process":
            default_proc = f"{domain['id']}_sim"
        else:
            default_proc = f"{domain['id']}_top"
        placed[pl["instance"]] = {"domain": domain, "impl": impl, "process": pl.get("process", default_proc)}
    for inst_id in instances:
        if inst_id not in placed and not diags.has_errors:
            diags.error("E-DEP-02", dpath, f"instance '{inst_id}' has no placement")
    if diags.has_errors:
        return None

    # --- bindings ---------------------------------------------------------
    bindings: dict[str, dict] = {}
    for bi, b in enumerate(dep["bindings"]):
        bpath = f"{dpath}/bindings/{bi}"
        if b["connection"] not in common["connections"]:
            diags.error("E-DEP-05", bpath, f"unknown connection '{b['connection']}'")
        elif b["connection"] in bindings:
            diags.error("E-DEP-05", bpath, f"connection '{b['connection']}' is bound more than once")
        else:
            bindings[b["connection"]] = b

    ir_connections = []
    port_conns: dict[str, list[str]] = {}
    for conn in model["assembly"]["connections"]:
        cid = conn["id"]
        f_inst, f_port, t_inst, t_port = common["ends"][cid]
        binding = bindings.get(cid)
        if binding is None:
            diags.error("E-DEP-05", dpath, f"connection '{cid}' has no transport binding")
            continue
        bpath = f"{dpath}/bindings/{dep['bindings'].index(binding)}"
        fp, tp = placed[f_inst], placed[t_inst]
        f_dom, t_dom = fp["domain"], tp["domain"]
        if f_dom["id"] != t_dom["id"]:
            scope = "inter_domain"
        elif fp["process"] != tp["process"]:
            scope = "inter_process"
        else:
            scope = "intra_process"
        message = messages[interfaces[f_port["interface"]]["message"]]
        layout = message_layout(message)
        tid = binding["transport"]
        offered = next((t for t in _link_transports(pack, f_dom["id"], t_dom["id"]) if t["id"] == tid), None)
        if offered is None:
            names = sorted(t["id"] for t in _link_transports(pack, f_dom["id"], t_dom["id"]))
            diags.error("E-LINK-01", bpath,
                        f"board '{pack['id']}' offers no '{tid}' transport between '{f_dom['id']}' and "
                        f"'{t_dom['id']}'", f"available: {', '.join(names) or 'none'}")
            continue
        if conn["class"] not in offered["classes"]:
            diags.error("E-LINK-01", bpath,
                        f"transport '{tid}' between '{f_dom['id']}' and '{t_dom['id']}' does not carry "
                        f"{conn['class']} links", f"it carries: {', '.join(offered['classes'])}")
            continue
        if tid in IN_PROCESS_TRANSPORTS and scope != "intra_process":
            diags.error("E-LINK-02", bpath, f"transport '{tid}' only works inside one process; this link is {scope}")
            continue
        if tid not in IN_PROCESS_TRANSPORTS and tid not in FPGA_TRANSPORTS and scope == "intra_process":
            diags.error("E-LINK-02", bpath, f"transport '{tid}' is for links between processes or domains",
                        "use local_queue or direct inside one process")
            continue
        fpga_sides = (f_dom["kind"] == "fpga") + (t_dom["kind"] == "fpga")
        if (tid in FPGA_TRANSPORTS) != (fpga_sides > 0):
            diags.error("E-LINK-02", bpath, "AXI transports are used exactly when an endpoint is on the FPGA")
            continue
        # FPGA-XCVR: an axi_lite binding is carried by the AXI4-Lite command mailbox of the FPGA
        # component (hdl/wf_cmd_mailbox.sv); only a message too large for its registers falls back
        # to an AXI4-Stream packet.
        if tid == "axi_lite" and layout["max_wire_bytes"] > AXI_LITE_MAILBOX_MAX_BYTES:
            diags.warning("W-LINK-02", bpath,
                          f"message '{message['id']}' needs up to {layout['max_wire_bytes']} bytes, more than the "
                          f"AXI4-Lite command mailbox carries ({AXI_LITE_MAILBOX_MAX_BYTES}): this connection is "
                          "carried as an AXI4-Stream packet",
                          "bind large messages to axi_stream; keep axi_lite for small control messages")
        limit = offered.get("max_payload_bytes")
        # Links between processes carry the 24-byte frame header in front of the encoded message;
        # in-process links and AXI streams carry the message alone.
        framed = scope != "intra_process" and tid not in FPGA_TRANSPORTS
        needed = layout["max_wire_bytes"] + (FRAME_HEADER_BYTES if framed else 0)
        if limit is not None and needed > limit:
            diags.error("E-LINK-03", bpath,
                        f"message '{message['id']}' needs up to {needed} bytes"
                        f"{' including the frame header' if framed else ''} but "
                        f"'{tid}' carries at most {limit}")
            continue
        # WINNF-TIME W-TIME-01: a deadline between domains needs a clock both can read. Only checked
        # when the pack declares its timebases; without them nothing is known either way.
        if conn.get("deadline_us") and f_dom["id"] != t_dom["id"] and pack.get("timebases") and not any(
                f_dom["id"] in tb["readable_from"] and t_dom["id"] in tb["readable_from"] for tb in pack["timebases"]):
            diags.warning("W-TIME-01", bpath,
                          f"connection '{cid}' has a deadline between domains '{f_dom['id']}' and '{t_dom['id']}', "
                          f"but board '{pack['id']}' declares no timebase both can read: the deadline is checked "
                          "against two unrelated clocks",
                          "declare a shared timebase in the pack's timebases[], or drop the deadline")
        if tid == "rpmsg" and conn["class"] == "data":
            diags.warning("W-LINK-01", bpath, "RPMsg is a control channel; its latency varies too much for data links",
                          "bind data links to shm_ring")
        if offered["qualification"] == "illustrative":
            diags.info("I-QUAL-01", bpath, f"transport '{tid}' is illustrative on board '{pack['id']}': "
                                           "generated code is not evidence of a working link")
        to_ctx = next((h["context"] for h in tp["impl"].get("handlers", []) if h["port"] == t_port["id"]), None)
        ir_connections.append({
            "id": cid,
            "class": conn["class"],
            "queue_depth": conn["queue_depth"],
            "overflow": conn["overflow"],
            "deadline_us": conn.get("deadline_us"),
            **({"event_channel": conn["event_channel"]} if conn.get("event_channel") else {}),   # SCA-REST
            "interface": f_port["interface"],
            "message": message["id"],
            "scope": scope,
            "from": {"instance": f_inst, "port": f_port["id"], "domain": f_dom["id"], "process": fp["process"]},
            "to": {"instance": t_inst, "port": t_port["id"], "domain": t_dom["id"], "process": tp["process"],
                   "context": to_ctx},
            "transport": {"id": tid, "config": binding.get("config", {}),
                          "qualification": offered["qualification"],
                          "implementation": offered.get("implementation"),
                          "max_payload_bytes": limit},
            **({"lowered_from": dict(conn["lowered_from"])} if "lowered_from" in conn else {}),
        })
        port_conns.setdefault(f"{f_inst}.{f_port['id']}", []).append(cid)
        port_conns.setdefault(f"{t_inst}.{t_port['id']}", []).append(cid)
    # HOOK review 01: direct transport, FPGA limits, process and variable names (wf/rules_deploy.py)
    check_deployment(model, dep, dpath, pack, placed, ir_connections, diags)
    if diags.has_errors:
        return None

    # --- instances --------------------------------------------------------
    ir_instances = []
    ledger = []
    for inst in model["assembly"]["instances"]:
        comp = components[inst["component"]]
        p = placed[inst["id"]]
        impl = p["impl"]
        overrides = inst.get("properties", {})
        props = [{"id": prop["id"], "index": i, "type": prop["type"], "c_type": C_TYPES.get(prop["type"]),
                  "access": prop["access"],
                  "value": property_value(prop, overrides.get(prop["id"]), prop["id"] in overrides),
                  "description": safe_text(prop.get("description", "")),
                  **property_ir(comp["id"], prop)}
                 for i, prop in enumerate(comp["properties"])]
        ports = [{"id": port["id"], "direction": port["direction"], "interface": port["interface"],
                  "message": interfaces[port["interface"]]["message"], "optional": port.get("optional", False),
                  "connections": port_conns.get(f"{inst['id']}.{port['id']}", []),
                  **({"lowered_from": dict(port["lowered_from"])} if "lowered_from" in port else {})}
                 for port in comp["ports"]]
        contexts = [{"id": c["id"], "priority": c["priority"], "stack_bytes": c["stack_bytes"],
                     "affinity": c.get("affinity", [])} for c in impl.get("contexts", [])]
        ir_instances.append({
            "id": inst["id"], "component": comp["id"], "kind": comp["kind"],
            "description": safe_text(comp.get("description", "")),
            "implementation": impl["id"], "target_kind": impl["target_kind"], "language": impl["language"],
            "memory_profile": impl["memory_profile"],
            "domain": p["domain"]["id"], "process": p["process"],
            "properties": props, "ports": ports, "contexts": contexts,
            "timers": [dict(t) for t in impl.get("timers", [])],
            "handlers": {h["port"]: h["context"] for h in impl.get("handlers", [])},
            # PMR hook (REQ-07): C++ class API and its static arena; only when the model sets them,
            # so the IR of every other model is unchanged.
            **({"cpp_api": impl["cpp_api"]} if "cpp_api" in impl else {}),
            **({"memory": dict(impl["memory"])} if "memory" in impl else {}),
            # FPGA-XCVR hook: PL time input and TUSER stamps of an FPGA implementation.
            **({"fpga_time": {"input": bool(impl["fpga_time"].get("input", False)),
                              "stamp_ports": list(impl["fpga_time"].get("stamp_ports", []))}}
               if "fpga_time" in impl else {}),
        })
        stack = sum(c["stack_bytes"] for c in contexts)
        pools = 0
        for conn in ir_connections:
            if conn["to"]["instance"] == inst["id"]:
                block = _align(message_layout(messages[conn["message"]])["struct_bytes_estimate"] + 16, 16)
                pools += conn["queue_depth"] * block
        ledger.append({"instance": inst["id"], "stack_bytes": stack, "message_pool_bytes": pools,
                       "total_bytes_estimate": stack + pools,
                       "note": "estimate from the model; the build reports measured sizes"})

    # --- processes and domains -------------------------------------------
    processes: dict[str, dict] = {}
    for inst in ir_instances:
        dom = domains[inst["domain"]]
        proc = processes.setdefault(inst["process"], {
            "id": inst["process"], "domain": dom["id"], "kind": dom["kind"], "os": dom["os"],
            "execution": dom.get("execution", "target"), "instances": []})
        if proc["domain"] != dom["id"]:
            diags.error("E-DEP-06", dpath, f"process '{inst['process']}' spans domains '{proc['domain']}' and '{dom['id']}'")
        proc["instances"].append(inst["id"])
    # WINNF-TIME2: one time table for the processes of the deployment, in host shared memory.
    time_ir = None
    if dep.get("time", {}).get("shared"):
        soft = sorted((p for p in processes.values() if p["kind"] != "fpga"), key=lambda p: p["id"])
        foreign = [p["id"] for p in soft if p["execution"] not in ("native_process", "freertos_posix_sim",
                                                                    "baremetal_host_sim")]   # BAREMETAL
        if foreign:
            diags.error("E-TIME-02", f"{dpath}/time/shared",
                        f"a shared time table exists only in host simulation; process(es) {', '.join(foreign)} "
                        "run on a target", "on a board every domain reads the PL time counter (hardware); "
                        "remove time.shared from this deployment")
        elif soft:
            owner = next((p for p in soft if p["kind"] == "linux"), soft[0])
            time_ir = {"shared": True, "owner_process": owner["id"]}
    channels_ir = sca_channels_ir(dep, dpath, ir_instances, ir_connections, diags)   # SCA-REST: several PDD channels (SCA96)
    if diags.has_errors:
        return None
    ir_domains = []
    for dom in pack["domains"]:
        procs = [p["id"] for p in processes.values() if p["domain"] == dom["id"]]
        ir_domains.append({**dom, "toolchain": dom.get("toolchain", {}), "processes": procs})

    used_components = sorted({i["component"] for i in ir_instances})
    used_messages = [m for m in model["messages"]
                     if any(interfaces[p["interface"]]["message"] == m["id"]
                            for c in used_components for p in components[c]["ports"])]
    start_order = [i["id"] for i in sorted(ir_instances, key=lambda i: (KIND_ORDER[i["kind"]], i["id"]))]

    ir = {
        "ir_version": IR_VERSION,
        "tool_version": __version__,
        "model_id": model["id"],
        "model_description": safe_text(model.get("description", "")),
        "model_digest": digest(model),
        "pack_digest": digest(pack),
        "deployment": dep["id"],
        "deployment_description": safe_text(dep.get("description", "")),
        "standard": dict(model["standard"]),
        "board": {"id": pack["id"], "name": pack["name"], "soc_family": pack["soc_family"],
                  "qualification": pack["qualification"], "fpga": pack.get("fpga", {}),
                  "memory_regions": pack.get("memory_regions", []),
                  # WINNF-TIME: the clocks of the board, when the pack declares them
                  **({"timebases": [dict(t) for t in pack["timebases"]]} if pack.get("timebases") else {})},
        "messages": [message_layout(m) for m in used_messages],
        "interfaces": [dict(i) for i in model["interfaces"]
                       if any(p["interface"] == i["id"] for c in used_components for p in components[c]["ports"])],
        "components": [{"id": c, "kind": components[c]["kind"], "description": safe_text(components[c].get("description", "")),
                        "ports": [dict(p) for p in components[c]["ports"]],
                        "properties": [{**p, "index": i, **({} if p["type"] in SCALAR_BYTES else
                                                              {"default": property_value(p)}),
                                        **property_ir(c, p)}
                                       for i, p in enumerate(components[c]["properties"])],
                        # FIX-SCA S-09: model-declared tests (absent when none: the IR of other models is unchanged)
                        **({"tests": [dict(t) for t in components[c]["tests"]]} if components[c].get("tests") else {})}
                       for c in used_components],
        "domains": ir_domains,
        "processes": list(processes.values()),
        "instances": ir_instances,
        "connections": ir_connections,
        "start_order": start_order,
        "memory_ledger": ledger,
    }
    if pack["qualification"] == "illustrative":
        diags.info("I-QUAL-02", dpath, f"board pack '{pack['id']}' is illustrative: it has not been run on hardware")
    source_interfaces = source_interfaces_ir(model, {i["id"] for i in ir["interfaces"]})
    if source_interfaces:                   # absent for push-only models: their IR is unchanged
        ir["source_interfaces"] = source_interfaces
    if time_ir is not None:                 # WINNF-TIME2: absent unless the deployment asks for it
        ir["time"] = time_ir
    if channels_ir is not None:             # SCA-REST: absent unless the deployment declares channels
        ir["sca_channels"] = channels_ir
    ir["ir_digest"] = digest(ir)
    return ir


def sca_channels_ir(dep: dict, dpath: str, ir_instances: list[dict], ir_connections: list[dict],
                    diags) -> list[dict] | None:
    """SCA-REST: the declared SCA channels of a deployment (PDD channels in ADD precedence order).

    Each channel lists device and service instances of the deployment (all of them when `devices` is
    omitted). E-CHAN-01: a name used twice. E-CHAN-02: an entry that is not a device or service
    instance of this deployment. E-CHAN-03: no channel holds every device and service that an
    application component is connected to, so create() could never allocate the application."""
    declared = dep.get("sca_channels")
    if not declared:
        return None
    kinds = {i["id"]: i["kind"] for i in ir_instances}
    platform = [i["id"] for i in ir_instances if i["kind"] in ("device", "service")]
    out, seen = [], set()
    for n, ch in enumerate(declared):
        cpath = f"{dpath}/sca_channels/{n}"
        if ch["name"] in seen:
            diags.error("E-CHAN-01", f"{cpath}/name", f"channel '{ch['name']}' is declared twice",
                        "give every channel of the deployment its own name")
        seen.add(ch["name"])
        devices = ch.get("devices")
        for k, ident in enumerate(devices or []):
            if kinds.get(ident) not in ("device", "service"):
                what = "an application component" if ident in kinds else "not an instance of this deployment"
                diags.error("E-CHAN-02", f"{cpath}/devices/{k}",
                            f"channel '{ch['name']}' lists '{ident}', which is {what}",
                            "a channel holds device and service instances only")
        entry = {"name": ch["name"], "devices": list(devices) if devices is not None else list(platform)}
        if ch.get("description"):
            entry["description"] = safe_text(ch["description"])
        out.append(entry)
    used = sca_channels_used({"instances": ir_instances, "connections": ir_connections})
    if not diags.has_errors and not any(set(used) <= set(c["devices"]) for c in out):
        diags.error("E-CHAN-03", f"{dpath}/sca_channels",
                    f"no channel holds every device and service the application uses ({', '.join(used)})",
                    "list all of them in at least one channel, or omit 'devices' for it")
    return out


def sca_channels_used(ir: dict) -> list[str]:
    """SCA-REST: the device and service instances an application component is connected to."""
    kinds = {i["id"]: i["kind"] for i in ir["instances"]}
    used = set()
    for conn in ir["connections"]:
        ends = (conn["from"]["instance"], conn["to"]["instance"])
        if any(kinds.get(e) == "application" for e in ends):
            used.update(e for e in ends if kinds.get(e) in ("device", "service"))
    return sorted(used)


def ir_to_json(ir: dict) -> str:
    """Stable, human-readable serialisation of the IR."""
    import json
    return json.dumps(ir, indent=2, sort_keys=False) + "\n"


__all__ = ["resolve", "validate", "message_layout", "ir_to_json", "canonical_json", "IR_VERSION",
           "SCALAR_BYTES", "C_TYPES", "PROPERTY_KINDS", "property_kinds", "property_storage", "property_value",
           "property_ir", "safe_property_text"]
