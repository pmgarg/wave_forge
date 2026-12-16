"""View model of the native backend: everything the templates need, computed from the IR.

Pure functions only. The templates stay free of decisions: naming, sizing, transport
selection and ordering all happen here, so they can be unit tested without rendering.
"""
from __future__ import annotations

import struct

SOFTWARE_KINDS = ("linux", "rtos", "baremetal")   # BAREMETAL: baremetal added
STRICT_PROFILES = ("STATIC_ONLY", "NO_HEAP", "INIT_ONLY")
HOSTED_EXECUTIONS = ("native_process", "freertos_posix_sim", "baremetal_host_sim")   # BAREMETAL

#: Extra event-queue slots on top of the inbound queue depths and the timers of a context.
QUEUE_MARGIN = 8
#: Default ingress poll period when the binding has no "poll_us" config key.
DEFAULT_POLL_US = 200
#: How long a process waits for the peers of its cross-process links.
PEER_WAIT_MS = 10000
#: Messages kept per uses port by the generated component test harness.
TEST_CAPTURE_MAX = 64
#: Queue depth of the capture connections of the test harness.
TEST_QUEUE_DEPTH = 8
#: How long a context may take to drain and stop.
CONTEXT_STOP_TIMEOUT_US = 2000000

WF_TYPES = {"u8": "WF_T_U8", "u16": "WF_T_U16", "u32": "WF_T_U32", "u64": "WF_T_U64",
            "i8": "WF_T_I8", "i16": "WF_T_I16", "i32": "WF_T_I32", "i64": "WF_T_I64",
            "bool": "WF_T_BOOL", "f32": "WF_T_F32", "f64": "WF_T_F64"}
WF_TYPES.update({"string": "WF_T_STRING", "struct": "WF_T_STRUCT", "sequence": "WF_T_SEQUENCE"})
PROPERTY_KIND_FLAGS = {"configure": "WF_PK_CONFIGURE", "query": "WF_PK_QUERY", "allocation": "WF_PK_ALLOCATION",
                       "execparam": "WF_PK_EXECPARAM", "factoryparam": "WF_PK_FACTORYPARAM", "test": "WF_PK_TEST",
                       "event": "WF_PK_EVENT"}
SCALAR_BYTES = {"u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8,
                "bool": 1, "f32": 4, "f64": 8}
INT_RANGES = {"u8": (0, 2**8 - 1), "u16": (0, 2**16 - 1), "u32": (0, 2**32 - 1), "u64": (0, 2**64 - 1),
              "i8": (-2**7, 2**7 - 1), "i16": (-2**15, 2**15 - 1), "i32": (-2**31, 2**31 - 1),
              "i64": (-2**63, 2**63 - 1)}
C_TYPES = {"u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t",
           "i8": "int8_t", "i16": "int16_t", "i32": "int32_t", "i64": "int64_t",
           "bool": "bool", "f32": "float", "f64": "double"}
OVERFLOW = {"return_full": "WF_OVF_RETURN_FULL", "drop_new": "WF_OVF_DROP_NEW",
            "drop_oldest": "WF_OVF_DROP_OLDEST", "keep_latest": "WF_OVF_KEEP_LATEST"}
KINDS = {"application": "WF_KIND_APPLICATION", "device": "WF_KIND_DEVICE", "service": "WF_KIND_SERVICE"}
USER_EXT = {"c": "c", "cpp": "cpp"}
PMR_DEFAULT_BYTES = 16384   # PMR hook (REQ-07): arena per C++ (class API) instance when memory.pmr_bytes is unset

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

FLT_MAX = 3.4028234663852886e38


class NativeGenerationError(ValueError):
    """The model is valid but cannot be expressed as C by this backend."""


def _check_c_name(name: str, what: str) -> None:
    if name in C_RESERVED:
        raise NativeGenerationError(f"{what} '{name}' is a reserved word in C or C++; rename it in the model")
    if name.lower().startswith("wf_"):
        raise NativeGenerationError(f"{what} '{name}' uses the prefix reserved for the runtime (wf_)")


def _unique_names(names: list[tuple[str, str]], scope: str) -> None:
    seen: dict[str, str] = {}
    for name, origin in names:
        if name in seen:
            raise NativeGenerationError(
                f"{scope}: {origin} and {seen[name]} both generate the C name '{name}'; rename one in the model")
        seen[name] = origin


def c_literal(ptype: str, value) -> str:
    """C constant expression for a property value of the given model type."""
    if ptype == "bool":
        return "true" if value else "false"
    if ptype == "f32":
        v = float(value)
        if abs(v) > FLT_MAX:
            raise NativeGenerationError(f"value {value!r} does not fit an f32 property")
        return repr(v) + "f"
    if ptype == "f64":
        return repr(float(value))
    v = int(value)
    if ptype in ("u8", "u16", "u32"):
        return f"{v}u"
    if ptype == "u64":
        return f"UINT64_C({v})"
    if ptype == "i64":
        return "(-INT64_C(9223372036854775807) - 1)" if v == -2**63 else f"INT64_C({v})"
    if ptype == "i32" and v == -2**31:
        return "(-2147483647 - 1)"
    return str(v)


def alternate_value(ptype: str, value, rng: dict | None = None):
    """An in-range value different from `value`, used by the generated property tests.
    Returns `value` itself when the declared range leaves no other choice."""
    rng = rng or {}
    if ptype == "bool":
        return not value
    if ptype in ("f32", "f64"):
        base = float(value)
        for candidate in (base + 1.5, base - 1.5, base + 0.25, base - 0.25, 0.5):
            if abs(candidate) < 1e6 and rng.get("min", candidate) <= candidate <= rng.get("max", candidate) \
                    and candidate != base:
                return candidate
        return base
    lo, hi = INT_RANGES[ptype]
    lo, hi = max(lo, int(rng.get("min", lo))), min(hi, int(rng.get("max", hi)))
    v = int(value)
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v + 1 if v < hi else v - 1 if v > lo else v


def c_string(text: str) -> str:
    """A C string literal. Everything outside a small safe set is written as a three-digit octal
    escape, so no quote, backslash, trigraph or comment marker of the model text reaches the C source."""
    out = []
    for ch in str(text):
        if ch.isascii() and (ch.isalnum() or ch in " _.-"):
            out.append(ch)
        else:
            out.extend(f"\\{byte:03o}" for byte in ch.encode("utf-8"))
    return '"' + "".join(out) + '"'


def _alternate_string(text: str, max_length: int) -> str:
    if len(text) < max_length:
        return text + "x"
    return text[:-1] + ("y" if text[-1] != "y" else "z")


def _range_checks(ptype: str, rng: dict | None, var: str) -> list[str]:
    """C conditions that are true when `var` violates the declared range. A bound equal to the limit
    of the type is left out (the comparison would be always false and a compiler warning)."""
    if not rng or ptype == "bool":
        return []
    checks = []
    if ptype in INT_RANGES:
        lo, hi = INT_RANGES[ptype]
        if "min" in rng and int(rng["min"]) > lo:
            checks.append(f"{var} < {c_literal(ptype, int(rng['min']))}")
        if "max" in rng and int(rng["max"]) < hi:
            checks.append(f"{var} > {c_literal(ptype, int(rng['max']))}")
    else:
        if "min" in rng:
            checks.append(f"{var} < {c_literal(ptype, rng['min'])}")
        if "max" in rng:
            checks.append(f"{var} > {c_literal(ptype, rng['max'])}")
    return checks


def property_shape(comp_id: str, p: dict) -> dict:
    """The C view of one property declaration (an IR property of a component or of an instance)."""
    ptype = p["type"]
    shape = ptype if ptype in ("string", "struct", "sequence") else "scalar"
    out = {
        "shape": shape, "wf_type": WF_TYPES[ptype], "storage_bytes": p.get("storage_bytes", SCALAR_BYTES.get(ptype, 0)),
        "kinds": " | ".join(PROPERTY_KIND_FLAGS[k] for k in PROPERTY_KIND_FLAGS if k in p.get("kinds", []))
                 or "0u",
        "kind_names": list(p.get("kinds", [])), "units": p.get("units", ""), "range": p.get("range"),
        "max_count": 0, "fields": [], "range_checks": [],
        "time": bool(p.get("time")),   # WINNF-TIME2: a time property, C type wf_time
    }
    if shape == "scalar":
        out.update(c_type=C_TYPES[ptype], decl_fmt=f"{C_TYPES[ptype]} %s",
                   range_checks=_range_checks(ptype, p.get("range"), "next"))
    elif shape == "string":
        cap = p["max_length"] + 1
        out.update(c_type="char", decl_fmt=f"char %s[{cap}]", cap=cap, max_length=p["max_length"],
                   macro_max=f"{comp_id.upper()}_{p['id'].upper()}_MAX_LENGTH")
    elif shape == "sequence":
        tname = f"{comp_id}_{p['id']}_t"
        out.update(c_type=tname, decl_fmt=f"{tname} %s", elem=p["elem"], elem_c_type=C_TYPES[p["elem"]],
                   elem_wf_type=WF_TYPES[p["elem"]], elem_bytes=SCALAR_BYTES[p["elem"]],
                   max_count=p["max_count"], items_offset=p["items_offset"],
                   macro_max=f"{comp_id.upper()}_{p['id'].upper()}_MAX_COUNT",
                   range_checks=_range_checks(p["elem"], p.get("range"), "next->items[i]"))
    else:
        tname = f"{comp_id}_{p['id']}_t"
        fields = []
        for f in p["fields"]:
            _check_c_name(f["id"], f"field of property '{p['id']}' of component '{comp_id}'")
            is_string = f["type"] == "string"
            fields.append({"id": f["id"], "type": f["type"], "string": is_string,
                           "c_type": "char" if is_string else C_TYPES[f["type"]],
                           "wf_type": WF_TYPES[f["type"]], "offset": f["offset"], "bytes": f["storage_bytes"],
                           "cap": f["storage_bytes"] if is_string else 0,
                           "max_length": f.get("max_length", 0), "description": f.get("description", ""),
                           "is_float": f["type"] in ("f32", "f64"),
                           "decl": f"char {f['id']}[{f['storage_bytes']}]" if is_string
                                   else f"{C_TYPES[f['type']]} {f['id']}"})
        out.update(c_type=tname, decl_fmt=f"{tname} %s", fields=fields)
    return out


def c_value(p: dict, value) -> str:
    """C initializer for a property value in the shape of its type."""
    ptype = p["type"]
    if ptype == "string":
        return c_string(value)
    if ptype == "sequence":
        items = ", ".join(c_literal(p["elem"], v) for v in value)
        return f"{{.count = {len(value)}u, .items = {{{items}}}}}" if value else "{.count = 0u}"
    if ptype == "struct":
        parts = [f".{f['id']} = " + (c_string(value[f["id"]]) if f["type"] == "string"
                                      else c_literal(f["type"], value[f["id"]])) for f in p["fields"]]
        return "{" + ", ".join(parts) + "}"
    return c_literal(ptype, value)


def alternate_property_value(p: dict, value):
    """A legal value of the property that differs from `value` (for the generated tests)."""
    ptype = p["type"]
    if ptype == "string":
        return _alternate_string(value, p["max_length"])
    if ptype == "sequence":
        if len(value) < p["max_count"]:
            return list(value) + [alternate_value(p["elem"], False if p["elem"] == "bool" else 0, p.get("range"))]
        return [alternate_value(p["elem"], value[0], p.get("range"))] + list(value[1:])
    if ptype == "struct":
        return {f["id"]: (_alternate_string(value[f["id"]], f["max_length"]) if f["type"] == "string"
                          else alternate_value(f["type"], value[f["id"]])) for f in p["fields"]}
    return alternate_value(ptype, value, p.get("range"))


def json_value_bytes(p: dict) -> int:
    """Upper bound of the JSON text of one property value in the WF_RESULT line."""
    ptype = p["type"]
    if ptype == "string":
        return p["max_length"] + 4
    if ptype == "sequence":
        return 4 + 28 * p["max_count"]
    if ptype == "struct":
        return 4 + sum(len(f["id"]) + 8 + (f["max_length"] + 4 if f["type"] == "string" else 28) for f in p["fields"])
    return 28


# --------------------------------------------------------------------------- messages

GOLDEN_MAX_BYTES = 2048        # no golden vector for a message whose example would be longer
_PACK = {"u8": "<B", "u16": "<H", "u32": "<I", "u64": "<Q", "i8": "<b", "i16": "<h", "i32": "<i", "i64": "<q",
         "f32": "<f", "f64": "<d"}


def _golden_scalar(elem: str, k: int, i: int = 0):
    """A fixed example value: every wire byte differs and depends on the field (k) and the element (i)."""
    if elem == "bool":
        return (k + i) % 2 == 1
    if elem == "f32":
        return float(k) + 0.5 * i + 0.25           # exact in binary32
    if elem == "f64":
        return -(float(k) + 0.5 * i + 0.125)
    width = SCALAR_BYTES[elem]
    raw = bytes(((0x10 * k + 0x07 * i + j + 1) & 0xFF) for j in range(width))
    if elem.startswith("i"):
        raw = raw[:-1] + bytes([raw[-1] | 0x80])   # negative: the sign byte is on the wire as well
    return int.from_bytes(raw, "little", signed=elem.startswith("i"))


def _pack_scalar(elem: str, value) -> bytes:
    if elem == "bool":
        return b"\x01" if value else b"\x00"
    return struct.pack(_PACK[elem], value)


def golden_vector(msg: dict) -> dict | None:
    """One example message and its exact wire bytes, computed here from the wire format rules
    (docs/contracts.md section 4) and not by the generated encoder: the generated codec test
    compares the two. None when the example would be too long to print."""
    wire = bytearray()
    assigns, checks, bounds, bools, times = [], [], [], [], []
    for k, f in enumerate(msg["fields"], start=1):
        fid, ftype = f["id"], f["type"]
        if ftype == "bytes":
            n = min(f["max_bytes"], 3)
            data = bytes(((0xB0 + 0x10 * k + i) & 0xFF) for i in range(n))
            if f["max_bytes"] < 65535:
                bounds.append({"id": fid, "offset": len(wire), "used": n, "max_bytes": f["max_bytes"]})
            wire += struct.pack("<H", n) + data
            assigns.append(f"m.{fid}_len = {n}u;")
            checks.append(f"m.{fid}_len == {n}u")
            for i, byte in enumerate(data):
                assigns.append(f"m.{fid}[{i}] = 0x{byte:02x}u;")
                checks.append(f"m.{fid}[{i}] == 0x{byte:02x}u")
        elif ftype == "array":
            if SCALAR_BYTES[f["elem"]] * f["count"] > GOLDEN_MAX_BYTES:
                return None
            for i in range(f["count"]):
                value = _golden_scalar(f["elem"], k, i)
                wire += _pack_scalar(f["elem"], value)
                assigns.append(f"m.{fid}[{i}] = {c_literal(f['elem'], value)};")
                checks.append(f"m.{fid}[{i}] == {c_literal(f['elem'], value)}")
        elif ftype == "time":   # WINNF-TIME2: i64 ns | u32 uncertainty_ns | u16 tb | u16 flags
            parts = (("ns", "i64", _golden_scalar("i64", k)), ("uncertainty_ns", "u32", _golden_scalar("u32", k, 1)),
                     ("tb", "u16", 16 + k % 16), ("flags", "u16", _golden_scalar("u16", k, 2)))
            times.append({"id": fid, "offset": len(wire) + 12})
            for member, mtype, value in parts:
                wire += _pack_scalar(mtype, value)
                assigns.append(f"m.{fid}.{member} = {c_literal(mtype, value)};")
                checks.append(f"m.{fid}.{member} == {c_literal(mtype, value)}")
        else:
            value = _golden_scalar(ftype, k)
            if ftype == "bool":
                bools.append({"id": fid, "offset": len(wire)})
            wire += _pack_scalar(ftype, value)
            assigns.append(f"m.{fid} = {c_literal(ftype, value)};")
            checks.append(f"m.{fid} == {c_literal(ftype, value)}")
        if len(wire) > GOLDEN_MAX_BYTES:
            return None
    if not wire:
        return None
    rows = [", ".join(f"0x{b:02x}" for b in wire[i:i + 16]) for i in range(0, len(wire), 16)]
    return {"bytes": len(wire), "rows": rows, "assigns": assigns, "checks": checks, "bounds": bounds, "bools": bools,
            "times": times}


def message_view(msg: dict) -> dict:
    name = msg["c_name"]
    _check_c_name(name, "message")
    members: list[tuple[str, str]] = []
    fields = []
    fixed_bytes = 0
    for f in msg["fields"]:
        fid, ftype = f["id"], f["type"]
        _check_c_name(fid, f"field of message '{name}'")
        entry = {"id": fid, "type": ftype, "c_type": f["c_type"]}
        if ftype == "bytes":
            entry.update(kind="bytes", max_bytes=f["max_bytes"], width=1,
                         check_len=f["max_bytes"] < 65535)
            members += [(f"{fid}_len", f"length of field '{fid}'"), (fid, f"field '{fid}'")]
            fixed_bytes += 2
        elif ftype == "array":
            entry.update(kind="array", elem=f["elem"], count=f["count"], width=SCALAR_BYTES[f["elem"]])
            entry["bulk"] = f["elem"] in ("u8", "i8")
            members.append((fid, f"field '{fid}'"))
            fixed_bytes += entry["width"] * f["count"]
        elif ftype == "time":   # WINNF-TIME2: a wf_time member, 16 bytes on the wire
            entry.update(kind="time", elem="time", width=16)
            members.append((fid, f"field '{fid}'"))
            fixed_bytes += 16
        else:
            entry.update(kind="scalar", elem=ftype, width=SCALAR_BYTES[ftype])
            members.append((fid, f"field '{fid}'"))
            fixed_bytes += entry["width"]
        entry.update(field_range_view(entry, f.get("range")))   # WINNF-XCVR2: generated range checks
        fields.append(entry)
    _unique_names(members, f"message '{name}'")
    elems = {f["elem"] for f in fields if f["kind"] != "bytes"}
    return {
        "id": msg["id"], "name": name, "upper": name.upper(), "version": msg["version"],
        "description": msg.get("description", ""),
        "fields": fields,
        "max_wire_bytes": msg["max_wire_bytes"],
        "fixed_wire_bytes": fixed_bytes,
        "fixed_size": msg["fixed_size"],
        "type_hash": msg["type_hash"],
        "type_hash32": f"0x{msg['type_hash32']:08x}u",
        "uses_f32": "f32" in elems, "uses_f64": "f64" in elems,
        "has_bool": "bool" in elems,
        "has_loop": any(f["kind"] == "array" and not f["bulk"] for f in fields),
        "has_bytes": any(f["kind"] == "bytes" for f in fields),
        "has_time": any(f["kind"] == "time" for f in fields),   # WINNF-TIME2
        "golden": golden_vector(msg),
        "ranged": any(f["range_checks"] for f in fields),   # WINNF-XCVR2
    }


def field_range_view(entry: dict, rng: dict | None) -> dict:
    """WINNF-XCVR2 (gap row T12): the C view of a message field's declared range.

    range_checks: C conditions, on `m->field` (scalar) or `m->field[i]` (array), true when the
    value is outside the range (a bound equal to the limit of the type is left out);
    range_min / range_max: the bounds as C literals (None when left out), used by the generated
    tests to bring a message into range; outside: a value of the type outside the range, or None;
    nan_fix: for a ranged f32/f64 field, the in-range value a NaN is replaced with by the generated
    tests (a NaN compares false with both bounds, so it gets its own check: it is never in range)."""
    elem = entry.get("elem")
    none = {"range_checks": [], "range_min": None, "range_max": None, "outside": None, "nan_fix": None}
    if not rng or entry["kind"] not in ("scalar", "array") or elem == "bool":
        return none
    var = f"m->{entry['id']}[i]" if entry["kind"] == "array" else f"m->{entry['id']}"
    checks = _range_checks(elem, rng, var)
    if not checks:
        return none
    has_min = any(c.startswith(f"{var} <") for c in checks)
    has_max = any(c.startswith(f"{var} >") for c in checks)
    integer = elem in INT_RANGES
    outside = None
    if integer:
        outside = c_literal(elem, int(rng["min"]) - 1) if has_min else c_literal(elem, int(rng["max"]) + 1)
    else:
        # a step that survives rounding to f32 even for large bounds
        bound = float(rng["min"] if has_min else rng["max"])
        step = max(1.0, abs(bound) * 1e-3)
        outside = c_literal(elem, bound - step if has_min else bound + step)
        checks.append(f"{var} != {var}")   # NaN
    range_min = c_literal(elem, rng["min"]) if has_min else None
    range_max = c_literal(elem, rng["max"]) if has_max else None
    return {"range_checks": checks, "range_min": range_min, "range_max": range_max, "outside": outside,
            "nan_fix": None if integer else (range_min if has_min else range_max)}


# --------------------------------------------------------------------------- components

def software_instances(ir: dict) -> list[dict]:
    return [i for i in ir["instances"] if i["target_kind"] in SOFTWARE_KINDS]


def software_processes(ir: dict) -> list[dict]:
    return [p for p in ir["processes"] if p["kind"] in SOFTWARE_KINDS]


def port_origin(ir: dict, port: dict) -> str:
    """Where a port comes from when the model wrote a request/reply or operations interface
    (the compiler lowers those to push ports before the backends see them); "" for a push port."""
    low = port.get("lowered_from")
    if not low:
        return ""
    source = next((s for s in ir.get("source_interfaces", []) if s["id"] == low["interface"]), {})
    sends = port["direction"] == "uses"
    what = "request" if low["role"] == "request" else "reply"
    if source.get("style") == "request_reply":
        origin = f"request/reply interface `{low['interface']}`"
    else:
        origin = f"operation `{low['operation']}` of interface `{low['interface']}`"
    return f"{'sends' if sends else 'receives'} the {what} of {origin} (port `{low.get('port', port['id'])}` in the model)"


def component_variants(ir: dict) -> dict[tuple[str, str], dict]:
    """One entry per (component, implementation) deployed in software, keyed in sorted order."""
    by_key: dict[tuple[str, str], list[dict]] = {}
    for inst in software_instances(ir):
        by_key.setdefault((inst["component"], inst["implementation"]), []).append(inst)
    impls_per_component: dict[str, set[str]] = {}
    for comp, impl in by_key:
        impls_per_component.setdefault(comp, set()).add(impl)
    message_names = {m["c_name"] for m in ir["messages"]}
    message_bytes = {m["id"]: m["struct_bytes_estimate"] for m in ir["messages"]}
    ranged_messages = {m["id"] for m in ir["messages"] if message_view(m)["ranged"]}   # WINNF-XCVR2
    processes = {p["id"]: p for p in ir["processes"]}

    variants = {}
    for key in sorted(by_key):
        comp_id, impl_id = key
        insts = by_key[key]
        first = insts[0]
        _check_c_name(comp_id, "component")
        if comp_id in message_names:
            raise NativeGenerationError(f"component '{comp_id}' and message '{comp_id}' would share a C type name")
        if first["language"] not in USER_EXT:
            raise NativeGenerationError(f"component '{comp_id}': language '{first['language']}' is not a software language")
        definition = next(c for c in ir["components"] if c["id"] == comp_id)
        defaults = {d["id"]: d["default"] for d in definition["properties"]}
        time_props = {d["id"] for d in definition["properties"] if d.get("time")}   # WINNF-TIME2
        ports = first["ports"]
        provides = [{"id": p["id"], "message": p["message"], "context": first["handlers"][p["id"]],
                     "origin": port_origin(ir, p),
                     # WINNF-XCVR2: the message declares field ranges; the receive shim checks them
                     "ranged": p["message"] in ranged_messages}
                    for p in ports if p["direction"] == "provides"]
        uses = [{"id": p["id"], "message": p["message"], "optional": p["optional"], "origin": port_origin(ir, p),
                 # the test harness keeps the first messages sent on each uses port (about 1 MiB at most)
                 "capture_max": max(4, min(TEST_CAPTURE_MAX, (1 << 20) // message_bytes[p["message"]]))}
                for p in ports if p["direction"] == "uses"]
        timers = [{"id": t["id"], "period_us": t["period_us"], "context": t["context"], "overrun": t["overrun"],
                   # WINNF-TIME: one-shot / absolute timers. time_api only when the model uses the keys,
                   # so a model without them generates byte-identical output.
                   "mode": t.get("mode", "periodic"), "timebase": t.get("timebase", "monotonic"),
                   "time_api": "mode" in t or "timebase" in t}
                  for t in first["timers"]]
        props = []
        for p in first["properties"]:
            _check_c_name(p["id"], f"property of component '{comp_id}'")
            default = defaults[p["id"]]
            shape = property_shape(comp_id, {**p, "time": True} if p["id"] in time_props else p)
            alternate = alternate_property_value(p, default)
            props.append({
                **shape,
                "id": p["id"], "index": p["index"], "type": p["type"],
                "readonly": p["access"] == "readonly",
                # the application manager applies the model value through configure at start-up
                "configured": p["access"] != "readonly" and "configure" in p.get("kinds", ["configure"]),
                "macro": f"{comp_id.upper()}_PROP_{p['id'].upper()}",
                "description": p.get("description", ""),
                "default": c_value(p, default),
                "alternate": c_value(p, alternate),
                "has_alternate": alternate != default,
                "is_float": p["type"] in ("f32", "f64"),
            })
        for p in ports:
            _check_c_name(p["id"], f"port of component '{comp_id}'")
        names = [(f"{comp_id}_state_of", "the state accessor"), (f"{comp_id}_instance_id", "the instance id accessor"),
                 (f"{comp_id}_request_stop", "the stop request"), (f"{comp_id}_ops", "the operations table"),
                 (f"{comp_id}_properties", "the property table"), (f"{comp_id}_state", "the user state type")]
        names += [(f"{comp_id}_on_{h}", f"lifecycle hook '{h}'")
                  for h in ("initialize", "start", "stop", "release", "configure")]
        names += [(f"{comp_id}_on_{p['id']}", f"provides port '{p['id']}'") for p in provides]
        names += [(f"{comp_id}_on_{p['id']}_out_of_range", f"provides port '{p['id']}'")
                  for p in provides if p["ranged"]]   # WINNF-XCVR2
        names += [(f"{comp_id}_on_timer_{t['id']}", f"timer '{t['id']}'") for t in timers]
        names += [(f"{comp_id}_handle_{p['id']}", f"provides port '{p['id']}'") for p in provides]
        names += [(f"{comp_id}_handle_timer_{t['id']}", f"timer '{t['id']}'") for t in timers]
        for p in uses:
            names += [(f"{comp_id}_{p['id']}_{op}", f"uses port '{p['id']}'") for op in ("loan", "commit", "cancel", "send")]
        for p in props:
            names.append((f"{comp_id}_get_{p['id']}", f"property '{p['id']}'"))
            if p["readonly"]:
                names.append((f"{comp_id}_set_{p['id']}", f"property '{p['id']}'"))
            if p["shape"] in ("struct", "sequence"):
                names.append((p["c_type"], f"the value type of property '{p['id']}'"))
        _unique_names(names, f"component '{comp_id}'")
        _unique_names([(p["macro"], f"property '{p['id']}'") for p in props]
                      + [(f"{comp_id.upper()}_PROPERTY_COUNT", "the property count")], f"component '{comp_id}'")

        messages = []
        for p in ports:
            if p["message"] not in messages:
                messages.append(p["message"])
        multi = len(impls_per_component[comp_id]) > 1
        sub = f"{comp_id}/{impl_id}" if multi else comp_id
        ext = USER_EXT[first["language"]]
        proc = processes[first["process"]]
        variants[key] = {
            "id": comp_id, "upper": comp_id.upper(), "impl": impl_id, "kind": first["kind"],
            "wf_kind": KINDS[first["kind"]], "description": first.get("description", ""),
            "language": first["language"], "target_kind": first["target_kind"],
            "memory_profile": first["memory_profile"],
            "strict": first["memory_profile"] in STRICT_PROFILES,
            # PMR hook (REQ-07): C++ class API over the C glue, one static pmr arena per instance.
            "cpp_class": first["language"] == "cpp" and first.get("cpp_api") == "class",
            "pmr_bytes": int(first.get("memory", {}).get("pmr_bytes", PMR_DEFAULT_BYTES)),
            "pmr_resource": first.get("memory", {}).get("pmr_resource", "pool"),
            "provides": provides, "uses": uses, "timers": timers, "properties": props,
            "has_rw": any(not p["readonly"] for p in props),
            "has_ranged": any(p["ranged"] for p in provides),   # WINNF-XCVR2
            # Every hook the generated half calls: the component tests count the calls (linker --wrap).
            "hook_symbols": [f"{comp_id}_on_{h}" for h in ("initialize", "start", "stop", "release")]
                            + ([f"{comp_id}_on_configure"] if any(not p["readonly"] for p in props) else [])
                            + [f"{comp_id}_on_{p['id']}" for p in provides]
                            + [f"{comp_id}_on_{p['id']}_out_of_range" for p in provides if p["ranged"]]   # WINNF-XCVR2
                            + [f"{comp_id}_on_timer_{t['id']}" for t in timers]
                            + ([f"{comp_id}_test"] if definition.get("tests") else []),   # FIX-SCA S-09
            # FIX-SCA S-09: model-declared tests; runTest(id) calls the user hook <C>_test(self, id).
            "tests": [{"id": t["id"], "label": t["label"], "inputs": list(t.get("inputs", [])),
                       "results": list(t.get("results", []))} for t in definition.get("tests", [])],
            "undeclared_test": next(n for n in range(2, 70000) if n not in {t["id"] for t in definition.get("tests", [])}),
            "has_nonscalar": any(p["shape"] != "scalar" for p in props),
            "needs_text_ok": any(not p["readonly"] and (p["shape"] == "string" or any(f["string"] for f in p["fields"]))
                                 for p in props),
            "needs_bool_ok": any(not p["readonly"] and (any(f["type"] == "bool" for f in p["fields"])
                                                        or (p["shape"] == "sequence" and p["elem"] == "bool"))
                                 for p in props),
            "messages": messages,
            "contexts": [c["id"] for c in first["contexts"]],
            "dir": f"gen/components/{sub}",
            "cmake_dir": f"components/{sub}",
            "test_dir": f"gen/tests/{sub}",
            "cmake_test_dir": f"tests/{sub}",
            "test_target": f"test_{comp_id}" + (f"_{impl_id}" if multi else ""),
            "user_source": f"{comp_id}/{comp_id}_{impl_id}.{ext}",
            # PMR hook (REQ-07): C++ class implementations have their own test file, written in C++
            "user_test": f"{comp_id}/test_{comp_id}."
                         + ("cpp" if first["language"] == "cpp" and first.get("cpp_api") == "class" else "c"),
            "user_ext": ext,
            "instances": sorted(i["id"] for i in insts),
            "domain": first["domain"],
            "platform": _platform(proc),
            # Component tests run on the host; only variants deployed to a hosted process have them.
            "testable": proc["execution"] in HOSTED_EXECUTIONS,
        }
    return variants


# --------------------------------------------------------------------------- transports

def transport_symbol(conn: dict) -> tuple[str, bool]:
    """(C symbol of the wf_transport_v1 for a remote connection, True when it is a board-support extern)."""
    tid = conn["transport"]["id"]
    impl = conn["transport"].get("implementation")
    if impl == "verilated_bridge":
        return "wf_transport_shm_ring", False
    if impl in (None, "posix_shm"):
        if tid == "shm_ring":
            return "wf_transport_shm_ring", False
        if tid == "unix_socket":
            return "wf_transport_unix_socket", False
        return f"wf_transport_{tid}", True
    return f"wf_transport_{impl}", True


def target_transports(ir: dict) -> list[dict]:
    """Board-support transports referenced by the software processes of this deployment."""
    sw = {p["id"] for p in software_processes(ir)}
    found: dict[str, list[str]] = {}
    for conn in ir["connections"]:
        if conn["scope"] == "intra_process":
            continue
        if conn["from"]["process"] not in sw and conn["to"]["process"] not in sw:
            continue
        symbol, external = transport_symbol(conn)
        if external:
            found.setdefault(symbol, []).append(conn["id"])
    return [{"symbol": s, "name": s[len("wf_transport_"):], "connections": sorted(c)} for s, c in sorted(found.items())]


# --------------------------------------------------------------------------- processes

def _platform(proc: dict) -> str | None:
    if proc["execution"] == "freertos_posix_sim":
        return "wf_platform_freertos_sim"
    if proc["execution"] == "baremetal_host_sim":       # BAREMETAL: superloop executive, host build
        return "wf_platform_baremetal_sim"
    if proc["execution"] == "native_process" or (proc["execution"] == "target" and proc["kind"] == "linux"):
        return "wf_platform_posix"
    return None


def _port_table(local: list[dict], msgs: dict, senders: list[dict], port_conn: dict, ctx_var: dict,
                by_var: dict) -> list[dict]:
    """FIX-SCA S-08: wf_app.ports, every port of the instances of this process.

    A uses port with a local queued connection can be pointed at run time at any provides port of
    the same interface here (wf_app_connect_ports). Its queue then posts into that port's context,
    so every context gets the depth of each such connection that could be pointed into it as
    extra event-queue capacity: the bound of the context queue holds for every destination.
    """
    by_conn = {s["var"]: s for s in senders}
    ports = []
    for inst in local:
        for p in inst["ports"]:
            entry = {"instance": inst["id"], "port": p["id"], "provides": p["direction"] == "provides",
                     "interface": p["interface"], "message": msgs[p["message"]]["c_name"],
                     "conn": None, "kind": "WF_CONN_DIRECT", "ctx": None, "handler": None, "dst_instance": None}
            if entry["provides"]:
                handler_ctx = inst["handlers"].get(p["id"])
                entry.update(ctx=ctx_var.get((inst["id"], handler_ctx)) if handler_ctx else None,
                             handler=f"{inst['component']}_handle_{p['id']}", dst_instance=f"inst_{inst['id']}")
            else:
                conn = port_conn.get((inst["id"], p["id"]))
                if conn is not None:
                    entry.update(conn=conn, kind=by_conn[conn]["kind"])
            ports.append(entry)
    for s in senders:
        if s["kind"] != "WF_CONN_LOCAL_QUEUE":
            continue
        src = next((e for e in ports if e["conn"] == s["var"]), None)
        if src is None:
            continue
        reached = set()
        for e in ports:
            if (e["provides"] and e["interface"] == src["interface"] and e["ctx"] is not None
                    and e["ctx"] != s["dst_ctx"] and e["ctx"] not in reached):
                reached.add(e["ctx"])
                by_var[e["ctx"]]["inbound"].append((f"{s['id']} at run time", s["queue_depth"]))
    return ports


def process_view(ir: dict, proc: dict, variants: dict) -> dict:
    pid = proc["id"]
    instances = {i["id"]: i for i in ir["instances"]}
    local = [instances[i] for i in proc["instances"]]
    msgs = {m["id"]: m for m in ir["messages"]}
    rtos = proc["kind"] == "rtos"

    seen_component: dict[str, str] = {}
    for inst in local:
        other = seen_component.setdefault(inst["component"], inst["implementation"])
        if other != inst["implementation"]:
            raise NativeGenerationError(
                f"process '{pid}' uses implementations '{other}' and '{inst['implementation']}' of component "
                f"'{inst['component']}'; one process can link only one implementation of a component")

    # contexts ------------------------------------------------------------
    contexts = []
    ctx_var: dict[tuple[str, str], str] = {}
    for inst in local:
        strict = inst["memory_profile"] in STRICT_PROFILES
        for c in inst["contexts"]:
            var = f"ctx_{inst['id']}_{c['id']}"
            ctx_var[(inst["id"], c["id"])] = var
            contexts.append({
                "var": var, "name": f"{inst['id']}.{c['id']}", "instance": inst["id"], "id": c["id"],
                "priority": c["priority"], "stack_bytes": c["stack_bytes"], "static_stack": rtos,
                "affinity": list(c["affinity"]), "strict": strict, "inbound": [], "timers": 0,
                "memory_profile": inst["memory_profile"],
            })
    _unique_names([(c["var"], f"context '{c['name']}'") for c in contexts], f"process '{pid}'")
    by_var = {c["var"]: c for c in contexts}

    # timers --------------------------------------------------------------
    timers = []
    for inst in local:
        for t in inst["timers"]:
            var = ctx_var[(inst["id"], t["context"])]
            by_var[var]["timers"] += 1
            timers.append({
                "var": f"timer_{inst['id']}_{t['id']}", "name": f"{inst['id']}.{t['id']}",
                "period_us": t["period_us"],
                "overrun": "WF_OVERRUN_COALESCE" if t["overrun"] == "coalesce" else "WF_OVERRUN_SKIP",
                "handler": f"{inst['component']}_handle_timer_{t['id']}",
                "instance_var": f"inst_{inst['id']}", "ctx_var": var,
                "oneshot": t.get("mode") == "oneshot",   # WINNF-TIME: armed by user code, not at start
            })
    _unique_names([(t["var"], f"timer '{t['name']}'") for t in timers], f"process '{pid}'")

    # connections ---------------------------------------------------------
    senders, ingresses = [], []
    table = []          # the wf_connection table of this process: every connection with an end here
    port_conn: dict[tuple[str, str], str] = {}
    for conn in ir["connections"]:
        cid = conn["id"]
        msg = msgs[conn["message"]]
        src_here = conn["from"]["process"] == pid
        dst_here = conn["to"]["process"] == pid
        if not (src_here or dst_here):
            continue
        low = conn.get("lowered_from")
        table.append({"origin": (f"{low['role']} of operation `{low['operation']}` of interface `{low['interface']}`, "
                                 f"connection `{low.get('connection', cid)}` in the model") if low else "",
                      "id": cid, "from_instance": conn["from"]["instance"], "from_port": conn["from"]["port"],
                      "to_instance": conn["to"]["instance"], "to_port": conn["to"]["port"],
                      "conn": f"conn_{cid}" if src_here else None,
                      "lowered_from": conn.get("lowered_from")})
        base = {
            "id": cid, "message": msg["c_name"], "message_upper": msg["c_name"].upper(),
            "queue_depth": conn["queue_depth"], "overflow": OVERFLOW[conn["overflow"]],
            "deadline_us": conn["deadline_us"] or 0, "scope": conn["scope"],
            "transport_id": conn["transport"]["id"],
            "from": f"{conn['from']['instance']}.{conn['from']['port']}",
            "to": f"{conn['to']['instance']}.{conn['to']['port']}",
            "endpoint": f"{ir['model_id']}.{cid}",
        }
        dst_inst = instances[conn["to"]["instance"]]
        if conn["scope"] == "intra_process":
            dst_ctx = ctx_var[(dst_inst["id"], conn["to"]["context"])]
            direct = conn["transport"]["id"] == "direct"
            if not direct:
                by_var[dst_ctx]["inbound"].append((cid, conn["queue_depth"]))
            senders.append({**base, "var": f"conn_{cid}", "remote": False, "role": "local",
                            "kind": "WF_CONN_DIRECT" if direct else "WF_CONN_LOCAL_QUEUE",
                            "dst_ctx": None if direct else dst_ctx,
                            "dst_handler": f"{dst_inst['component']}_handle_{conn['to']['port']}",
                            "dst_instance": f"inst_{dst_inst['id']}"})
            port_conn[(conn["from"]["instance"], conn["from"]["port"])] = f"conn_{cid}"
            continue
        symbol, external = transport_symbol(conn)
        remote = {**base, "transport": symbol, "transport_external": external,
                  "transport_impl": conn["transport"].get("implementation"),
                  "poll_us": conn["transport"]["config"].get("poll_us", DEFAULT_POLL_US)}
        if not isinstance(remote["poll_us"], int) or isinstance(remote["poll_us"], bool) or remote["poll_us"] < 1:
            raise NativeGenerationError(f"connection '{cid}': transport config 'poll_us' must be a positive integer")
        if src_here:
            senders.append({**remote, "var": f"conn_{cid}", "remote": True, "kind": "WF_CONN_REMOTE", "role": "tx",
                            "link_var": f"link_{cid}_tx", "peer": conn["to"]["process"]})
            port_conn[(conn["from"]["instance"], conn["from"]["port"])] = f"conn_{cid}"
        if dst_here:
            dst_ctx = ctx_var[(dst_inst["id"], conn["to"]["context"])]
            by_var[dst_ctx]["inbound"].append((cid, conn["queue_depth"]))
            ingresses.append({**remote, "var": f"ingress_{cid}", "link_var": f"link_{cid}_rx", "role": "rx",
                              "peer": conn["from"]["process"], "dst_ctx": dst_ctx,
                              "dst_handler": f"{dst_inst['component']}_handle_{conn['to']['port']}",
                              "dst_instance": f"inst_{dst_inst['id']}"})

    ports = _port_table(local, msgs, senders, port_conn, ctx_var, by_var)   # FIX-SCA S-08

    for c in contexts:
        c["queue_capacity"] = sum(d for _, d in c["inbound"]) + c["timers"] + QUEUE_MARGIN
        c["queue_note"] = " + ".join([f"{d} ({cid})" for cid, d in c["inbound"]]
                                     + ([f"{c['timers']} timer(s)"] if c["timers"] else [])
                                     + [f"{QUEUE_MARGIN} margin"])

    links = []
    for s in senders:
        if s["remote"]:
            links.append({"var": s["link_var"], "id": s["id"], "transport": s["transport"], "sender": True,
                          "endpoint": s["endpoint"], "message_upper": s["message_upper"],
                          "queue_depth": s["queue_depth"], "peer": s["peer"], "role": "sends to"})
    for g in ingresses:
        links.append({"var": g["link_var"], "id": g["id"], "transport": g["transport"], "sender": False,
                      "endpoint": g["endpoint"], "message_upper": g["message_upper"],
                      "queue_depth": g["queue_depth"], "peer": g["peer"], "role": "receives from"})

    io = None
    if ingresses:
        io = {
            "var": "ctx_wf_io", "name": "wf_io",
            "priority": min(99, max([c["priority"] for c in contexts] + [0]) + 1),
            "stack_bytes": max([c["stack_bytes"] for c in contexts] + [4096]),
            "static_stack": rtos, "queue_capacity": 1 + QUEUE_MARGIN,
            "period_us": min(g["poll_us"] for g in ingresses),
        }

    # instances and components -------------------------------------------
    inst_views = []
    for inst in local:
        variant = variants[(inst["component"], inst["implementation"])]
        uses = [{"id": p["id"], "conn": port_conn.get((inst["id"], p["id"]))}
                for p in inst["ports"] if p["direction"] == "uses"]
        props = [{**property_shape(inst["component"], p),
                  "id": p["id"], "type": p["type"], "readonly": p["access"] == "readonly",
                  "configured": p["access"] != "readonly" and "configure" in p.get("kinds", ["configure"]),
                  "literal": c_value(p, p["value"]),
                  "macro": f"{inst['component'].upper()}_PROP_{p['id'].upper()}"} for p in inst["properties"]]
        # WINNF-TIME: timers whose wf_timer the instance can reach (<Comp>_<timer>_start_at)
        timer_api = [{"id": t["id"], "var": f"timer_{inst['id']}_{t['id']}"} for t in inst["timers"]
                     if "mode" in t or "timebase" in t]
        inst_views.append({
            "timer_api": timer_api,
            "id": inst["id"], "var": f"inst_{inst['id']}", "comp_var": f"comp_{inst['id']}",
            "component": inst["component"], "upper": inst["component"].upper(),
            "implementation": inst["implementation"], "kind": inst["kind"], "wf_kind": KINDS[inst["kind"]],
            "memory_profile": inst["memory_profile"], "uses": uses, "properties": props,
            "variant": variant,
        })
    by_id = {i["id"]: i for i in inst_views}
    start_order = [by_id[i] for i in ir["start_order"] if i in by_id]

    used_variants = []
    for inst in inst_views:
        if inst["variant"] not in used_variants:
            used_variants.append(inst["variant"])
    used_variants.sort(key=lambda v: (v["id"], v["impl"]))
    messages = sorted({s["message"] for s in senders} | {g["message"] for g in ingresses}
                      | {m for v in used_variants for m in v["messages"]})
    externals = sorted({l["transport"] for l in links
                        if l["transport"] not in ("wf_transport_shm_ring", "wf_transport_unix_socket")})

    n_props = sum(len(i["properties"]) for i in inst_views)
    extra_json = sum(json_value_bytes(p) for i in local for p in i["properties"] if p["type"] not in SCALAR_BYTES)
    # STOP-BUG: + 96 per instance (stops_refused, stop_drain_timeouts) and + 448 for failed_detail
    result_bytes = (1280 + 448 + (160 + 96) * len(inst_views) + 112 * n_props + extra_json
                    + 384 * (len(senders) + len(ingresses))
                    + 544 * (len(contexts) + 1))     # counters plus the scheduling line of each context
    result_bytes = (result_bytes + 255) // 256 * 256

    return {
        "id": pid, "exe": f"wf_{pid}", "domain": proc["domain"], "kind": proc["kind"], "os": proc["os"],
        "execution": proc["execution"],
        "platform": _platform(proc), "rtos": rtos,
        "contexts": contexts, "io": io, "timers": timers, "senders": senders, "ingresses": ingresses,
        "has_oneshot": any(t["oneshot"] for t in timers),   # WINNF-TIME
        # WINNF-TIME: rate uncertainty of the terminal clock this domain reads, from the board pack
        "time_rate_ppb": next((tb["rate_uncertainty_ppb"] for tb in ir["board"].get("timebases", [])
                               if tb["kind"] == "terminal" and proc["domain"] in tb["readable_from"]
                               and tb.get("rate_uncertainty_ppb") is not None), None),
        # WINNF-TIME2: the deployment's shared time table; None, "owner" or "peer"
        "time_shared": (None if not ir.get("time", {}).get("shared") else
                        "owner" if ir["time"]["owner_process"] == pid else "peer"),
        "ports": ports,   # FIX-SCA S-08
        "links": links, "connections": table, "instances": inst_views, "start_order": start_order, "variants": used_variants,
        "messages": messages, "external_transports": externals,
        "strict_any": any(c["strict"] for c in contexts),
        "result_bytes": result_bytes,
        "other_instances": sorted(i["id"] for i in ir["instances"] if i["id"] not in by_id),
        "dir": f"gen/processes/{pid}",
        "cmake_dir": f"processes/{pid}",
        "uses_cpp": any(v["language"] == "cpp" for v in used_variants),
    }


def build(ir: dict) -> dict:
    """The complete view model of one deployment."""
    variants = component_variants(ir)
    processes = [process_view(ir, p, variants) for p in sorted(software_processes(ir), key=lambda p: p["id"])]
    _unique_names([(p["exe"], f"process '{p['id']}'") for p in processes], "deployment")
    messages = [message_view(m) for m in ir["messages"]]
    # Shapes of the non-scalar properties, for the generic --set parser and report writer.
    shapes = []
    for comp in ir["components"]:
        entries = [{**property_shape(comp["id"], q), "id": q["id"], "index": q["index"]}
                   for q in comp["properties"] if q["type"] not in SCALAR_BYTES]
        if entries:
            shapes.append({"id": comp["id"], "properties": entries})
    property_bytes_max = max([16] + [q.get("storage_bytes", 8) for comp in ir["components"] for q in comp["properties"]])
    lowered = []
    for src in ir.get("source_interfaces", []):
        ops = []
        for op in src.get("operations", []):
            ops.append({"id": op["id"], "request": op["request"], "reply": op.get("reply"),
                        "request_interface": op.get("request_interface"), "reply_interface": op.get("reply_interface")})
        lowered.append({"id": src["id"], "style": src["style"], "operations": ops})
    return {
        "lowered": lowered,
        "has_nonscalar": bool(shapes),
        "shapes": shapes, "property_bytes_max": (property_bytes_max + 15) // 16 * 16,
        "model_id": ir["model_id"], "deployment": ir["deployment"],
        "deployment_description": ir.get("deployment_description", ""),
        "model_description": ir.get("model_description", ""),
        "model_digest": ir["model_digest"], "ir_digest": ir["ir_digest"], "pack_digest": ir["pack_digest"],
        "tool_version": ir["tool_version"], "board": ir["board"], "standard": ir.get("standard", {}),
        "messages": messages,
        "messages_by_name": {m["name"]: m for m in messages},
        "variants": [variants[k] for k in sorted(variants)],
        "processes": processes,
        "target_transports": target_transports(ir),
        "instances": [{"id": i["id"], "upper": i["id"].upper(), "component": i["component"],
                       "process": i["process"], "target_kind": i["target_kind"],
                       "implementation": i["implementation"]} for i in ir["instances"]],
        "connections": [{"id": c["id"], "upper": c["id"].upper(), "scope": c["scope"],
                         "transport": c["transport"]["id"],
                         "from": f"{c['from']['instance']}.{c['from']['port']}",
                         "to": f"{c['to']['instance']}.{c['to']['port']}",
                         "endpoint": f"{ir['model_id']}.{c['id']}"} for c in ir["connections"]],
        "fpga_processes": [p["id"] for p in ir["processes"] if p["kind"] == "fpga"],
        "uses_cpp": any(v["language"] == "cpp" for v in variants.values()),
        "uses_freertos_sim": any(_platform(p) == "wf_platform_freertos_sim" for p in ir["processes"]),
        "peer_wait_ms": PEER_WAIT_MS,
        "test_queue_depth": TEST_QUEUE_DEPTH,
        "context_stop_timeout_us": CONTEXT_STOP_TIMEOUT_US,
    }
