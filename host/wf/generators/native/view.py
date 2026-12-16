"""View model of the native backend: everything the templates need, computed from the IR.

Pure functions only. The templates stay free of decisions: naming, sizing, transport
selection and ordering all happen here, so they can be unit tested without rendering.
"""
from __future__ import annotations

SOFTWARE_KINDS = ("linux", "rtos")
STRICT_PROFILES = ("STATIC_ONLY", "NO_HEAP", "INIT_ONLY")
HOSTED_EXECUTIONS = ("native_process", "freertos_posix_sim")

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


def alternate_value(ptype: str, value):
    """An in-range value different from `value`, used by the generated property tests."""
    if ptype == "bool":
        return not value
    if ptype in ("f32", "f64"):
        return float(value) + 1.5 if abs(float(value)) < 1e6 else 0.5
    lo, hi = INT_RANGES[ptype]
    return int(value) + 1 if int(value) < hi else int(value) - 1 if int(value) > lo else int(value)


# --------------------------------------------------------------------------- messages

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
        else:
            entry.update(kind="scalar", elem=ftype, width=SCALAR_BYTES[ftype])
            members.append((fid, f"field '{fid}'"))
            fixed_bytes += entry["width"]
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
    }


# --------------------------------------------------------------------------- components

def software_instances(ir: dict) -> list[dict]:
    return [i for i in ir["instances"] if i["target_kind"] in SOFTWARE_KINDS]


def software_processes(ir: dict) -> list[dict]:
    return [p for p in ir["processes"] if p["kind"] in SOFTWARE_KINDS]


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
        ports = first["ports"]
        provides = [{"id": p["id"], "message": p["message"], "context": first["handlers"][p["id"]]}
                    for p in ports if p["direction"] == "provides"]
        uses = [{"id": p["id"], "message": p["message"], "optional": p["optional"],
                 # the test harness keeps the first messages sent on each uses port (about 1 MiB at most)
                 "capture_max": max(4, min(TEST_CAPTURE_MAX, (1 << 20) // message_bytes[p["message"]]))}
                for p in ports if p["direction"] == "uses"]
        timers = [{"id": t["id"], "period_us": t["period_us"], "context": t["context"], "overrun": t["overrun"]}
                  for t in first["timers"]]
        props = []
        for p in first["properties"]:
            _check_c_name(p["id"], f"property of component '{comp_id}'")
            default = defaults[p["id"]]
            props.append({
                "id": p["id"], "index": p["index"], "type": p["type"], "c_type": p["c_type"],
                "wf_type": WF_TYPES[p["type"]], "readonly": p["access"] == "readonly",
                "macro": f"{comp_id.upper()}_PROP_{p['id'].upper()}",
                "description": p.get("description", ""),
                "default": c_literal(p["type"], default),
                "alternate": c_literal(p["type"], alternate_value(p["type"], default)),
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
        names += [(f"{comp_id}_on_timer_{t['id']}", f"timer '{t['id']}'") for t in timers]
        names += [(f"{comp_id}_handle_{p['id']}", f"provides port '{p['id']}'") for p in provides]
        names += [(f"{comp_id}_handle_timer_{t['id']}", f"timer '{t['id']}'") for t in timers]
        for p in uses:
            names += [(f"{comp_id}_{p['id']}_{op}", f"uses port '{p['id']}'") for op in ("loan", "commit", "cancel", "send")]
        for p in props:
            names.append((f"{comp_id}_get_{p['id']}", f"property '{p['id']}'"))
            if p["readonly"]:
                names.append((f"{comp_id}_set_{p['id']}", f"property '{p['id']}'"))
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
            "provides": provides, "uses": uses, "timers": timers, "properties": props,
            "has_rw": any(not p["readonly"] for p in props),
            "messages": messages,
            "contexts": [c["id"] for c in first["contexts"]],
            "dir": f"gen/components/{sub}",
            "cmake_dir": f"components/{sub}",
            "test_dir": f"gen/tests/{sub}",
            "cmake_test_dir": f"tests/{sub}",
            "test_target": f"test_{comp_id}" + (f"_{impl_id}" if multi else ""),
            "user_source": f"{comp_id}/{comp_id}_{impl_id}.{ext}",
            "user_test": f"{comp_id}/test_{comp_id}.c",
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
    if proc["execution"] == "native_process" or (proc["execution"] == "target" and proc["kind"] == "linux"):
        return "wf_platform_posix"
    return None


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
            })
    _unique_names([(t["var"], f"timer '{t['name']}'") for t in timers], f"process '{pid}'")

    # connections ---------------------------------------------------------
    senders, ingresses = [], []
    port_conn: dict[tuple[str, str], str] = {}
    for conn in ir["connections"]:
        cid = conn["id"]
        msg = msgs[conn["message"]]
        src_here = conn["from"]["process"] == pid
        dst_here = conn["to"]["process"] == pid
        if not (src_here or dst_here):
            continue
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
        props = [{"id": p["id"], "type": p["type"], "c_type": p["c_type"], "readonly": p["access"] == "readonly",
                  "literal": c_literal(p["type"], p["value"]),
                  "macro": f"{inst['component'].upper()}_PROP_{p['id'].upper()}"} for p in inst["properties"]]
        inst_views.append({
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
    result_bytes = (512 + 96 * len(inst_views) + 112 * n_props + 320 * (len(senders) + len(ingresses))
                    + 224 * (len(contexts) + 1))
    result_bytes = (result_bytes + 255) // 256 * 256

    return {
        "id": pid, "exe": f"wf_{pid}", "domain": proc["domain"], "kind": proc["kind"], "os": proc["os"],
        "execution": proc["execution"],
        "platform": _platform(proc), "rtos": rtos,
        "contexts": contexts, "io": io, "timers": timers, "senders": senders, "ingresses": ingresses,
        "links": links, "instances": inst_views, "start_order": start_order, "variants": used_variants,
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
    return {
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
