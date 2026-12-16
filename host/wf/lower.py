"""Lowering of request/reply and multi-operation interfaces to push connections.

A model may declare interfaces of style ``request_reply`` and ``operations`` next to ``push``.
Everything after the loader (semantic rules, resolver, transports, backends) works on push
connections only, so this module rewrites such a model into an equivalent push-only model:

- interface ``I``, operation ``op``: push interfaces ``I__op_req`` and, with a reply, ``I__op_rep``;
- a uses (client) port ``p``: uses port ``p_op`` and provides port ``p_op_reply``;
  a provides (server) port ``p``: provides port ``p_op`` and uses port ``p_op_reply``;
- a connection ``c`` from the client port to the server port: ``c__op`` (client to server) and
  ``c__op_reply`` (server to client), same class, queue depth, overflow and deadline;
- a binding of ``c``: one binding per lowered connection, same transport and config.

``request_reply`` is ``operations`` with the single operation ``call``. Every generated
interface, port and connection carries ``lowered_from``; the lowered model keeps the
declarations as written in the top-level list ``source_interfaces``.

``lower_model`` is pure and deterministic: it never changes its input, a model without such
interfaces is returned as the same object, and a model that is already lowered is checked and
returned as the same object. Rules ``E-IFACE-01`` .. ``E-IFACE-10`` are reported here, with
paths into the model as written. This module imports nothing from the rest of the compiler.
"""
from __future__ import annotations

import copy
import re

from wf.diagnostics import Diagnostics
from wf.streams import lower_streams   # WINNF-XCVR2
from wf.time_types import lower_time_properties   # WINNF-TIME2

LOWERED_STYLES = ("request_reply", "operations")
SINGLE_OPERATION = "call"
MAX_ID_LENGTH = 64
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_STYLE_KEYS = {"push": ("message",), "request_reply": ("request", "reply"), "operations": ("operations",)}
_ALL_STYLE_KEYS = ("message", "request", "reply", "operations")


# --------------------------------------------------------------------------- id scheme

def request_interface_id(interface: str, operation: str) -> str:
    return f"{interface}__{operation}_req"


def reply_interface_id(interface: str, operation: str) -> str:
    return f"{interface}__{operation}_rep"


def request_port_id(port: str, operation: str) -> str:
    return f"{port}_{operation}"


def reply_port_id(port: str, operation: str) -> str:
    return f"{port}_{operation}_reply"


def request_connection_id(connection: str, operation: str) -> str:
    return f"{connection}__{operation}"


def reply_connection_id(connection: str, operation: str) -> str:
    return f"{connection}__{operation}_reply"


def operations_of(interface: dict) -> list[dict]:
    """The operations of a request_reply or operations interface: ``id``, ``request``, ``reply`` (or None)."""
    if interface.get("style") == "request_reply":
        return [{"id": SINGLE_OPERATION, "request": interface.get("request"), "reply": interface.get("reply")}]
    return [{"id": op.get("id"), "request": op.get("request"), "reply": op.get("reply")}
            for op in interface.get("operations", [])]


def is_lowered(model: dict) -> bool:
    """True for the output of ``lower_model`` on a model with request/reply or operations interfaces."""
    return "source_interfaces" in model


def needs_lowering(model: dict) -> bool:
    return any(i.get("style") in LOWERED_STYLES for i in model.get("interfaces", []))


# --------------------------------------------------------------------------- source checks

def _has_lowered_from(model: dict) -> list[str]:
    paths = []
    for ii, iface in enumerate(model.get("interfaces", [])):
        if "lowered_from" in iface:
            paths.append(f"/interfaces/{ii}/lowered_from")
    for ci, comp in enumerate(model.get("components", [])):
        for pi, port in enumerate(comp.get("ports", [])):
            if "lowered_from" in port:
                paths.append(f"/components/{ci}/ports/{pi}/lowered_from")
    for ci, conn in enumerate(model.get("assembly", {}).get("connections", [])):
        if "lowered_from" in conn:
            paths.append(f"/assembly/connections/{ci}/lowered_from")
    return paths


def _check_style_keys(interfaces: list[dict], base: str, diags: Diagnostics) -> None:
    for ii, iface in enumerate(interfaces):
        style = iface.get("style")
        wanted = _STYLE_KEYS.get(style, ())
        for key in _ALL_STYLE_KEYS:
            if key in iface and key not in wanted:
                diags.error("E-IFACE-01", f"{base}/{ii}/{key}",
                            f"interface '{iface.get('id')}' has style '{style}', which has no '{key}'",
                            f"a {style} interface is described by: {', '.join(wanted)}")
            elif key in wanted and key not in iface:
                diags.error("E-IFACE-01", f"{base}/{ii}",
                            f"interface '{iface.get('id')}' of style '{style}' needs '{key}'")


def _check_generated_id(new_id: str, what: str, origin: str, taken: dict[str, str], path: str,
                        diags: Diagnostics) -> None:
    if len(new_id) > MAX_ID_LENGTH or not _ID.match(new_id):
        diags.error("E-IFACE-05", path,
                    f"the {what} id '{new_id}' generated for {origin} is longer than {MAX_ID_LENGTH} characters",
                    "shorten the interface, operation, port or connection id")
    if new_id in taken:
        diags.error("E-IFACE-04", path,
                    f"the {what} id '{new_id}' generated for {origin} is already used by {taken[new_id]}",
                    "rename one of them")
    else:
        taken[new_id] = f"{origin} (generated)"


def _duplicates(items: list[dict]) -> set[str]:
    seen, dup = set(), set()
    for item in items:
        (dup if item["id"] in seen else seen).add(item["id"])
    return dup


class _Plan:
    """What lowering will generate, computed (and checked) from the model as written."""

    def __init__(self) -> None:
        self.interfaces: dict[str, list[dict]] = {}          # source interface id -> operations
        self.connections: dict[int, tuple] = {}              # connection index -> (interface id, client ep, server ep)


def _plan(model: dict, diags: Diagnostics) -> _Plan:
    plan = _Plan()
    for path in _has_lowered_from(model):
        diags.error("E-IFACE-10", path, "'lowered_from' is written by the tool when it lowers an interface",
                    "remove it from the model")
    messages = {m["id"] for m in model["messages"]}

    # interfaces ------------------------------------------------------------
    taken = {i["id"]: f"interface '{i['id']}'" for i in model["interfaces"]}
    dup = _duplicates(model["interfaces"])
    for ii, iface in enumerate(model["interfaces"]):
        if iface["style"] not in LOWERED_STYLES:
            continue
        ipath = f"/interfaces/{ii}"
        if iface["id"] in dup:
            diags.error("E-IFACE-04", ipath, f"interface id '{iface['id']}' is declared more than once")
        ops = [op for op in operations_of(iface) if op["id"] is not None and op["request"] is not None]
        seen_ops: set[str] = set()
        for oi, op in enumerate(ops):
            opath = f"{ipath}/operations/{oi}" if iface["style"] == "operations" else ipath
            origin = f"operation '{op['id']}' of interface '{iface['id']}'"
            if op["id"] in seen_ops:
                diags.error("E-IFACE-03", opath, f"duplicate operation id '{op['id']}' in interface '{iface['id']}'")
                continue
            seen_ops.add(op["id"])
            for key in ("request", "reply"):
                if op[key] is not None and op[key] not in messages:
                    diags.error("E-IFACE-02", f"{opath}/{key}", f"unknown {key} message '{op[key]}' in {origin}")
            _check_generated_id(request_interface_id(iface["id"], op["id"]), "interface", origin, taken, opath, diags)
            if op["reply"] is not None:
                _check_generated_id(reply_interface_id(iface["id"], op["id"]), "interface", origin, taken, opath, diags)
        plan.interfaces.setdefault(iface["id"], ops)

    # ports -----------------------------------------------------------------
    for ci, comp in enumerate(model["components"]):
        taken = {p["id"]: f"port '{p['id']}'" for p in comp["ports"]}
        dup = _duplicates(comp["ports"])
        for pi, port in enumerate(comp["ports"]):
            ops = plan.interfaces.get(port["interface"])
            if ops is None:
                continue
            ppath = f"/components/{ci}/ports/{pi}"
            if port["id"] in dup:
                diags.error("E-IFACE-04", ppath, f"port id '{port['id']}' is declared more than once in component "
                                                  f"'{comp['id']}'")
            seen_ops = set()
            for op in ops:
                if op["id"] in seen_ops:
                    continue
                seen_ops.add(op["id"])
                origin = f"operation '{op['id']}' of port '{comp['id']}.{port['id']}'"
                _check_generated_id(request_port_id(port["id"], op["id"]), "port", origin, taken, ppath, diags)
                if op["reply"] is not None:
                    _check_generated_id(reply_port_id(port["id"], op["id"]), "port", origin, taken, ppath, diags)

    # connections -----------------------------------------------------------
    components: dict[str, dict] = {}
    for comp in model["components"]:
        components.setdefault(comp["id"], comp)
    instances: dict[str, dict] = {}
    for inst in model["assembly"]["instances"]:
        instances.setdefault(inst["id"], inst)

    def port_of(endpoint: str) -> dict | None:
        inst_id, port_id = endpoint.split(".")
        comp = components.get(instances.get(inst_id, {}).get("component"))
        return next((p for p in comp["ports"] if p["id"] == port_id), None) if comp else None

    connections = model["assembly"]["connections"]
    taken = {c["id"]: f"connection '{c['id']}'" for c in connections}
    dup = _duplicates(connections)
    bound: dict[str, str] = {}
    for ci, conn in enumerate(connections):
        cpath = f"/assembly/connections/{ci}"
        f_port, t_port = port_of(conn["from"]), port_of(conn["to"])
        f_ops = plan.interfaces.get(f_port["interface"]) if f_port else None
        t_ops = plan.interfaces.get(t_port["interface"]) if t_port else None
        if f_ops is None and t_ops is None:
            continue                                   # a push connection, or one the normal rules report
        for side, port in (("from", f_port), ("to", t_port)):
            if port is None:
                diags.error("E-REF-05", f"{cpath}/{side}", f"unknown endpoint '{conn[side]}'")
        if f_port is None or t_port is None:
            continue
        if f_ops is None or t_ops is None:
            push_side, rr_port = ("from", t_port) if f_ops is None else ("to", f_port)
            diags.error("E-IFACE-06", cpath,
                        f"connection '{conn['id']}' joins a port of the {_style(model, rr_port)} interface "
                        f"'{rr_port['interface']}' and the push port '{conn[push_side]}'",
                        "both ports of a connection have the same interface")
            continue
        if f_port["direction"] == t_port["direction"]:
            diags.error("E-IFACE-07", cpath,
                        f"both ends of connection '{conn['id']}' are {f_port['direction']} ports",
                        "connect the uses (client) port to the provides (server) port")
            continue
        if f_port["direction"] != "uses":
            diags.error("E-IFACE-07", cpath,
                        f"connection '{conn['id']}' goes from a provides port to a uses port",
                        "write the uses (client) port in 'from' and the provides (server) port in 'to'")
            continue
        if f_port["interface"] != t_port["interface"]:
            diags.error("E-IFACE-08", cpath,
                        f"interface mismatch: '{f_port['interface']}' -> '{t_port['interface']}'",
                        "both ports of a connection have the same interface")
            continue
        if conn["id"] in dup:
            diags.error("E-IFACE-04", cpath, f"connection id '{conn['id']}' is declared more than once")
        has_reply = any(op["reply"] is not None for op in f_ops)
        clash = False
        for endpoint, role, checked in ((conn["from"], "uses (client)", True),
                                        (conn["to"], "provides (server)", has_reply)):
            if checked and endpoint in bound:
                diags.error("E-IFACE-09", cpath,
                            f"{role} port '{endpoint}' is already connected by '{bound[endpoint]}'",
                            "a client port has one server; a server port that replies has one client "
                            "(fan-out needs an explicit splitter component)")
                clash = True
        if clash:
            continue
        bound.setdefault(conn["from"], conn["id"])
        bound.setdefault(conn["to"], conn["id"])
        seen_ops = set()
        for op in f_ops:
            if op["id"] in seen_ops:
                continue
            seen_ops.add(op["id"])
            origin = f"operation '{op['id']}' of connection '{conn['id']}'"
            _check_generated_id(request_connection_id(conn["id"], op["id"]), "connection", origin, taken, cpath, diags)
            if op["reply"] is not None:
                _check_generated_id(reply_connection_id(conn["id"], op["id"]), "connection", origin, taken, cpath, diags)
        plan.connections[ci] = (f_port["interface"], conn["from"], conn["to"])
    return plan


def _style(model: dict, port: dict) -> str:
    return next((i["style"] for i in model["interfaces"] if i["id"] == port["interface"]), "request_reply")


# --------------------------------------------------------------------------- lowering

def _origin(interface: str, operation: str, role: str, **extra: str) -> dict:
    return {"interface": interface, "operation": operation, "role": role, **extra}


def _lower_interface(iface: dict, ops: list[dict]) -> list[dict]:
    out = []
    for op in ops:
        out.append({"id": request_interface_id(iface["id"], op["id"]), "version": iface["version"],
                    "style": "push", "message": op["request"],
                    "lowered_from": _origin(iface["id"], op["id"], "request")})
        if op["reply"] is not None:
            out.append({"id": reply_interface_id(iface["id"], op["id"]), "version": iface["version"],
                        "style": "push", "message": op["reply"],
                        "lowered_from": _origin(iface["id"], op["id"], "reply")})
    return out


def _lower_port(port: dict, ops: list[dict]) -> list[dict]:
    client = port["direction"] == "uses"
    extra = {"optional": port["optional"]} if "optional" in port else {}
    out = []
    for op in ops:
        out.append({"id": request_port_id(port["id"], op["id"]),
                    "direction": "uses" if client else "provides",
                    "interface": request_interface_id(port["interface"], op["id"]), **extra,
                    "lowered_from": _origin(port["interface"], op["id"], "request", port=port["id"])})
        if op["reply"] is not None:
            out.append({"id": reply_port_id(port["id"], op["id"]),
                        "direction": "provides" if client else "uses",
                        "interface": reply_interface_id(port["interface"], op["id"]), **extra,
                        "lowered_from": _origin(port["interface"], op["id"], "reply", port=port["id"])})
    return out


def _lower_connection(conn: dict, interface: str, ops: list[dict]) -> list[dict]:
    (c_inst, c_port), (s_inst, s_port) = conn["from"].split("."), conn["to"].split(".")
    shared = {k: copy.deepcopy(v) for k, v in conn.items() if k not in ("id", "from", "to")}
    out = []
    for op in ops:
        out.append({"id": request_connection_id(conn["id"], op["id"]),
                    "from": f"{c_inst}.{request_port_id(c_port, op['id'])}",
                    "to": f"{s_inst}.{request_port_id(s_port, op['id'])}", **copy.deepcopy(shared),
                    "lowered_from": _origin(interface, op["id"], "request", connection=conn["id"])})
        if op["reply"] is not None:
            out.append({"id": reply_connection_id(conn["id"], op["id"]),
                        "from": f"{s_inst}.{reply_port_id(s_port, op['id'])}",
                        "to": f"{c_inst}.{reply_port_id(c_port, op['id'])}", **copy.deepcopy(shared),
                        "lowered_from": _origin(interface, op["id"], "reply", connection=conn["id"])})
    return out


def lower_model(model: dict, diags: Diagnostics) -> dict | None:
    """Return the push-only form of a schema-valid model, or None when a lowering rule reports an error.

    WINNF-TIME2: properties of type ``time`` are lowered as well, to their struct form
    (wf.time_types, rule E-PROP-07); a model without them is unchanged by that step.
    WINNF-XCVR2: interfaces of style ``stream`` are lowered first, each to a push interface and a
    generated sample block message (wf.streams, rule E-STREAM-01).
    """
    streamed = lower_streams(model, diags)   # WINNF-XCVR2
    if streamed is None:
        return None
    return lower_time_properties(_lower_interfaces(streamed, diags), diags)


def _lower_interfaces(model: dict, diags: Diagnostics) -> dict | None:
    """Return the push-only form of a schema-valid model, or None when a lowering rule reports an error.

    The input is never changed. A model without request_reply or operations interfaces, and a
    model that is already lowered, are returned as the same object.
    """
    local = Diagnostics()
    if is_lowered(model):
        _check_lowered(model, local)
        diags.extend(local)
        return None if local.has_errors else model
    _check_style_keys(model["interfaces"], "/interfaces", local)
    if not needs_lowering(model):
        for path in _has_lowered_from(model):
            local.error("E-IFACE-10", path, "'lowered_from' is written by the tool when it lowers an interface",
                        "remove it from the model")
        diags.extend(local)
        return None if local.has_errors else model
    plan = _plan(model, local) if not local.has_errors else None
    diags.extend(local)
    if local.has_errors or plan is None:
        return None

    out = {key: copy.deepcopy(value) for key, value in model.items()
           if key not in ("interfaces", "components", "assembly", "deployments")}
    out["interfaces"] = []
    for iface in model["interfaces"]:
        if iface["style"] in LOWERED_STYLES:
            out["interfaces"].extend(_lower_interface(iface, plan.interfaces[iface["id"]]))
        else:
            out["interfaces"].append(copy.deepcopy(iface))
    out["components"] = []
    for comp in model["components"]:
        lowered = {k: copy.deepcopy(v) for k, v in comp.items() if k != "ports"}
        lowered["ports"] = []
        for port in comp["ports"]:
            ops = plan.interfaces.get(port["interface"])
            lowered["ports"].extend([copy.deepcopy(port)] if ops is None else _lower_port(port, ops))
        out["components"].append({k: lowered[k] for k in comp})
    expanded: dict[str, list[str]] = {}
    connections = []
    for ci, conn in enumerate(model["assembly"]["connections"]):
        if ci in plan.connections:
            interface = plan.connections[ci][0]
            new = _lower_connection(conn, interface, plan.interfaces[interface])
            expanded[conn["id"]] = [c["id"] for c in new]
            connections.extend(new)
        else:
            connections.append(copy.deepcopy(conn))
    out["assembly"] = {k: (connections if k == "connections" else copy.deepcopy(v))
                       for k, v in model["assembly"].items()}
    out["deployments"] = []
    for dep in model["deployments"]:
        lowered = {k: copy.deepcopy(v) for k, v in dep.items() if k != "bindings"}
        lowered["bindings"] = []
        for binding in dep["bindings"]:
            for cid in expanded.get(binding["connection"], [binding["connection"]]):
                lowered["bindings"].append({**copy.deepcopy(binding), "connection": cid})
        out["deployments"].append({k: lowered[k] for k in dep})
    out = {key: out[key] for key in model}          # keys in the order of the model as written
    out["source_interfaces"] = [copy.deepcopy(i) for i in model["interfaces"] if i["style"] in LOWERED_STYLES]
    return out


# --------------------------------------------------------------------------- lowered models

def _check_lowered(model: dict, diags: Diagnostics) -> None:
    """A model that carries ``source_interfaces`` must be what lowering writes."""
    def bad(path: str, text: str) -> None:
        diags.error("E-IFACE-10", path, text,
                    "'source_interfaces' and 'lowered_from' are written by the tool; remove them from a "
                    "hand-written model")

    sources = model["source_interfaces"]
    _check_style_keys(sources, "/source_interfaces", diags)
    expected: dict[str, dict] = {}
    for si, src in enumerate(sources):
        if src.get("style") not in LOWERED_STYLES:
            bad(f"/source_interfaces/{si}", f"'{src.get('id')}' is not a request_reply or operations interface")
            continue
        ops = [op for op in operations_of(src) if op["id"] is not None and op["request"] is not None]
        for hidden in _lower_interface(src, ops):
            expected[hidden["id"]] = hidden
    if diags.has_errors:
        return
    present = set()
    for ii, iface in enumerate(model["interfaces"]):
        if iface.get("style") in LOWERED_STYLES:
            bad(f"/interfaces/{ii}", f"interface '{iface['id']}' is not lowered but the model has 'source_interfaces'")
        elif "lowered_from" in iface or iface["id"] in expected:
            want = expected.get(iface["id"])
            if want is None or any(iface.get(k) != want[k] for k in ("message", "style", "lowered_from")):
                bad(f"/interfaces/{ii}", f"interface '{iface['id']}' does not match 'source_interfaces'")
            present.add(iface["id"])
    for missing in sorted(set(expected) - present):
        bad("/interfaces", f"the lowered interface '{missing}' is missing")

    def check(item: dict, path: str, what: str, key: str, interface: str | None) -> None:
        origin = item.get("lowered_from")
        if origin is None:
            if interface in expected:
                bad(path, f"{what} '{item['id']}' has a lowered interface but no 'lowered_from'")
            return
        make = request_interface_id if origin["role"] == "request" else reply_interface_id
        hidden = make(origin["interface"], origin["operation"])
        if key not in origin or hidden not in expected or (interface is not None and interface != hidden):
            bad(path, f"'lowered_from' of {what} '{item['id']}' does not match 'source_interfaces'")

    for ci, comp in enumerate(model["components"]):
        for pi, port in enumerate(comp["ports"]):
            check(port, f"/components/{ci}/ports/{pi}", "port", "port", port["interface"])
    for ci, conn in enumerate(model["assembly"]["connections"]):
        check(conn, f"/assembly/connections/{ci}", "connection", "connection", None)


def source_interfaces_ir(model: dict, used_interfaces: set[str]) -> list[dict]:
    """The IR list ``source_interfaces`` of a lowered model.

    One entry per request_reply or operations interface with at least one lowered push interface
    in ``used_interfaces``: the declaration as written plus the normalised list ``operations``
    (``id``, ``request``, ``reply``, ``request_interface``, ``reply_interface``).
    """
    out = []
    for src in model.get("source_interfaces", []):
        ops = []
        for op in operations_of(src):
            with_reply = op["reply"] is not None
            ops.append({"id": op["id"], "request": op["request"], "reply": op["reply"],
                        "request_interface": request_interface_id(src["id"], op["id"]),
                        "reply_interface": reply_interface_id(src["id"], op["id"]) if with_reply else None})
        if not any(op["request_interface"] in used_interfaces for op in ops):
            continue
        entry = {"id": src["id"], "version": src["version"], "style": src["style"],
                 "description": src.get("description", "")}
        if src["style"] == "request_reply":
            entry.update(request=src["request"], reply=src["reply"])
        entry["operations"] = ops
        out.append(entry)
    return out


# --------------------------------------------------------------------------- diagnostics paths

def _source_indices(items: list[dict], key) -> list[int]:
    """Index in the model as written of every element of a lowered list (``key(item)`` is its source id or None)."""
    out, index, previous = [], -1, None
    for item in items:
        source = key(item)
        if source is None or source != previous:
            index += 1
        previous = source
        out.append(index)
    return out


def source_path(model: dict, path: str) -> str:
    """Map a diagnostic path in a lowered model to the same element of the model as written.

    Lowering replaces one interface, port, connection or binding by several; the rules that run
    after it report positions in the lowered lists. Other paths are returned unchanged.
    """
    if not is_lowered(model):
        return path
    parts = path.split("/")

    def remap(position: int, items: list[dict], key) -> None:
        if position < len(parts) and parts[position].isdigit() and int(parts[position]) < len(items):
            parts[position] = str(_source_indices(items, key)[int(parts[position])])

    try:
        if parts[1:2] == ["interfaces"]:
            remap(2, model["interfaces"], lambda i: (i.get("lowered_from") or {}).get("interface"))
        elif parts[1:2] == ["components"] and parts[3:4] == ["ports"]:
            remap(4, model["components"][int(parts[2])]["ports"], lambda p: (p.get("lowered_from") or {}).get("port"))
        elif parts[1:3] == ["assembly", "connections"]:
            remap(3, model["assembly"]["connections"], lambda c: (c.get("lowered_from") or {}).get("connection"))
        elif parts[1:2] == ["deployments"] and parts[3:4] == ["bindings"]:
            origin = {c["id"]: c["lowered_from"]["connection"] for c in model["assembly"]["connections"]
                      if "lowered_from" in c}
            remap(4, model["deployments"][int(parts[2])]["bindings"], lambda b: origin.get(b["connection"]))
    except (IndexError, KeyError, ValueError):
        return path
    return "/".join(parts)


def run_with_source_paths(model: dict, diags: Diagnostics, rules):
    """Run ``rules(diagnostics)`` on a lowered model and report with paths into the model as written.

    For a model that is not lowered this is ``rules(diags)``. Earlier diagnostics stay visible to
    the rules, so an earlier error stops them exactly as it does for a push-only model.
    """
    if not is_lowered(model):
        return rules(diags)
    local = Diagnostics()
    local.extend(diags)
    result = rules(local)
    earlier = set(diags.items)
    for d in local.items:
        if d not in earlier:
            getattr(diags, d.severity)(d.rule_id, source_path(model, d.path), d.message, d.hint)
    return result


__all__ = ["lower_model", "is_lowered", "needs_lowering", "operations_of", "source_interfaces_ir", "source_path",
           "run_with_source_paths", "request_interface_id", "reply_interface_id", "request_port_id",
           "reply_port_id", "request_connection_id", "reply_connection_id", "LOWERED_STYLES", "SINGLE_OPERATION"]
