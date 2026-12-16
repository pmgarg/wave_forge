"""Typed edit operations and the proposal store.

A proposal is a description of a change plus the result of validating it. Creating one
never writes the model or a user file: it writes only ``<project>/.wf/proposals/<id>.json``.
Applying one is a separate, human-approved step (``apply``), which refuses stale proposals,
re-validates with the real compiler, writes atomically and keeps a backup.
"""
from __future__ import annotations

import copy
import difflib
import json
import re
from pathlib import Path

from wf.agent import approvals, checks, sharedstate
from wf.agent.catalogue import Catalogue
from wf.agent import jsonfmt
from wf.agent.project import (MAX_USER_FILE_BYTES, PathRejected, Project, atomic_write, digest, sha256_bytes,
                              sorted_json_lines, validate_model_obj)
from wf.diagnostics import Diagnostics
from wf.lower import operations_of
from wf.model import canonical_json, load_pack
from wf.resolve import FPGA_TRANSPORTS, IN_PROCESS_TRANSPORTS, message_layout

PROPOSAL_ID_RE = re.compile(r"^p[0-9a-f]{12}$")
MAX_PROPOSALS = 500
MAX_OPERATIONS = 200
MAX_DIFF_BYTES = 256 * 1024
# Operations that change which context runs a callback: after them, user state that two callbacks shared on
# one context may be used from two threads (REQ-09c, rule A-CODE-11).
CONTEXT_OPERATIONS = ("add_context", "set_handler_context", "set_timer_context", "remove_context")
# PMR hook (REQ-07): bounds and default of memory.pmr_bytes, as in schemas/model.schema.json and the generator.
PMR_BYTES_MIN, PMR_BYTES_MAX, PMR_DEFAULT_BYTES = 256, 268435456, 16384

TRANSPORT_PREFERENCE = {
    "data": ["local_queue", "shm_ring", "axi_stream", "direct", "unix_socket", "rpmsg", "axi_lite"],
    "control": ["local_queue", "rpmsg", "unix_socket", "axi_lite", "shm_ring", "direct", "axi_stream"],
    "event": ["local_queue", "rpmsg", "unix_socket", "shm_ring", "axi_stream", "direct", "axi_lite"],
}
DOMAIN_KIND_ORDER = {"linux": 0, "rtos": 1, "fpga": 2}


class OpError(Exception):
    """A typed edit could not be carried out (bad reference, duplicate id, ...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Transport evaluation: the real compiler is the oracle
# ---------------------------------------------------------------------------

def _find(items: list[dict], key: str, value) -> tuple[int, dict | None]:
    for i, item in enumerate(items):
        if item.get(key) == value:
            return i, item
    return -1, None


def _operation_message_sizes(model: dict, conn: dict) -> dict[str, int]:
    """Wire sizes of the request and reply messages of a connection between request/reply or operations ports."""
    inst_id, _, port_id = str(conn.get("from", "")).partition(".")
    _, inst = _find(model.get("assembly", {}).get("instances", []), "id", inst_id)
    _, comp = _find(model.get("components", []), "id", (inst or {}).get("component"))
    _, port = _find((comp or {}).get("ports", []), "id", port_id)
    _, iface = _find(model.get("interfaces", []), "id", (port or {}).get("interface"))
    if not iface or iface.get("style") not in ("request_reply", "operations"):
        return {}
    sizes: dict[str, int] = {}
    for op in operations_of(iface):
        for key in ("request", "reply"):
            _, msg = _find(model.get("messages", []), "id", op.get(key))
            if msg:
                try:
                    sizes[msg["id"]] = message_layout(msg)["max_wire_bytes"]
                except (KeyError, TypeError, ValueError):
                    pass
    return sizes


def evaluate_transports(model: dict, deployment_id: str, connection_id: str,
                        pack_dirs: list[Path] | None = None) -> dict:
    """Which transports the board offers for a connection and whether each compiles.

    Each candidate is tried by binding it in a copy of the model and running the compiler;
    a candidate is valid when the compiler reports no error for that binding.
    """
    di, dep = _find(model.get("deployments", []), "id", deployment_id)
    if dep is None:
        raise OpError("not_found", f"unknown deployment '{deployment_id}'")
    _, conn = _find(model["assembly"]["connections"], "id", connection_id)
    if conn is None:
        raise OpError("not_found", f"unknown connection '{connection_id}'")
    pack = load_pack(dep["board"], Diagnostics(), pack_dirs)
    view = checks.build_view(model, dep, pack)
    vc = next(c for c in view["conns"] if c["id"] == connection_id)
    current = (vc["binding"] or {}).get("transport")
    info = {
        "deployment": deployment_id, "connection": connection_id, "class": conn["class"],
        "from": conn["from"], "to": conn["to"],
        "from_domain": (vc["from"] or {}).get("domain_id"), "to_domain": (vc["to"] or {}).get("domain_id"),
        "scope": vc["scope"], "message": (vc["layout"] or {}).get("id"),
        "message_max_wire_bytes": (vc["layout"] or {}).get("max_wire_bytes"),
        "current": current, "recommended": None, "candidates": [],
    }
    if vc["layout"] is None:
        # A request/reply or operations connection carries several messages (it is lowered to one push
        # connection per request and reply, all with this binding): report them and the largest.
        sizes = _operation_message_sizes(model, conn)
        if sizes:
            info["messages"] = sorted(sizes)
            info["message_max_wire_bytes"] = max(sizes.values())
    bi, _ = _find(dep["bindings"], "connection", connection_id)
    for offered in vc["candidates"]:
        trial = copy.deepcopy(model)
        tdep = trial["deployments"][di]
        if bi == -1:
            tdep["bindings"].append({"connection": connection_id, "transport": offered["id"]})
            index = len(tdep["bindings"]) - 1
        else:
            tdep["bindings"][bi] = {"connection": connection_id, "transport": offered["id"]}
            index = bi
        irs, diags = validate_model_obj(trial, deployment_id, pack_dirs)
        items = diags.to_list()
        bpath = f"/deployments/{di}/bindings/{index}"
        mine = [d for d in items if d["path"] == bpath]
        errors = [d for d in mine if d["severity"] == "error"]
        warnings = [d for d in mine if d["severity"] == "warning"]
        reached = irs.get(deployment_id) is not None or any(
            d["rule_id"].startswith("E-LINK") or d["rule_id"] in ("E-DEP-05", "E-DEP-06") for d in items)
        valid = None if (not errors and not reached) else not errors
        info["candidates"].append({
            "id": offered["id"], "valid": valid, "classes": offered.get("classes", []),
            "qualification": offered.get("qualification"), "max_payload_bytes": offered.get("max_payload_bytes"),
            "implementation": offered.get("implementation"),
            "reasons": [f"{d['rule_id']}: {d['message']}" for d in errors + warnings]
                       or (["not evaluated: the deployment has errors before the binding stage"] if valid is None else []),
            "warnings": len(warnings),
        })
    order = TRANSPORT_PREFERENCE.get(conn["class"], [])

    def rank(c: dict) -> tuple:
        return (c["warnings"], order.index(c["id"]) if c["id"] in order else 99, c["id"])

    usable = sorted((c for c in info["candidates"] if c["valid"]), key=rank)
    info["recommendation_basis"] = "compiler"
    if not usable and vc["scope"] and all(c["valid"] is None for c in info["candidates"]):
        # The deployment does not resolve yet (an edit is in progress), so the compiler could not
        # judge the binding. Offer a provisional default by link class and scope; the compiler still
        # has the last word when the edited model is validated.
        fpga_end = "fpga" in (((vc["from"] or {}).get("domain") or {}).get("kind"),
                              ((vc["to"] or {}).get("domain") or {}).get("kind"))
        usable = sorted((c for c in info["candidates"]
                         if conn["class"] in c["classes"]
                         and (c["id"] in IN_PROCESS_TRANSPORTS) == (vc["scope"] == "intra_process" and not fpga_end)
                         and (c["id"] in FPGA_TRANSPORTS) == fpga_end), key=rank)
        info["recommendation_basis"] = "provisional"
    if usable:
        info["recommended"] = usable[0]["id"]
    for cand in info["candidates"]:
        cand["recommended"] = cand["id"] == info["recommended"]
        cand.pop("warnings")
    return info


# ---------------------------------------------------------------------------
# Typed model operations
# ---------------------------------------------------------------------------

class Editor:
    """Applies typed operations to a working copy of the model."""

    def __init__(self, model: dict, catalogue: Catalogue, pack_dirs: list[Path] | None = None) -> None:
        self.model = model
        self.catalogue = catalogue
        self.pack_dirs = pack_dirs

    # -- lookups -------------------------------------------------------------
    def _instances(self) -> list[dict]:
        return self.model["assembly"]["instances"]

    def _connections(self) -> list[dict]:
        return self.model["assembly"]["connections"]

    def _component(self, comp_id: str) -> dict:
        _, comp = _find(self.model["components"], "id", comp_id)
        if comp is None:
            raise OpError("not_found", f"the model has no component '{comp_id}' "
                                       "(use catalogue_search, then add_component_from_library)")
        return comp

    def _instance(self, inst_id: str) -> dict:
        _, inst = _find(self._instances(), "id", inst_id)
        if inst is None:
            raise OpError("not_found", f"unknown instance '{inst_id}'")
        return inst

    def _connection(self, conn_id: str) -> dict:
        _, conn = _find(self._connections(), "id", conn_id)
        if conn is None:
            raise OpError("not_found", f"unknown connection '{conn_id}'")
        return conn

    def _deployment(self, dep_id: str) -> dict:
        _, dep = _find(self.model["deployments"], "id", dep_id)
        if dep is None:
            raise OpError("not_found", f"unknown deployment '{dep_id}'")
        return dep

    def _pack(self, board: str) -> dict:
        pack = load_pack(board, Diagnostics(), self.pack_dirs)
        if pack is None:
            raise OpError("not_found", f"board pack '{board}' not found or invalid (see catalogue_search kind=board)")
        return pack

    # -- helpers -------------------------------------------------------------
    def _auto_place(self, dep: dict, inst: dict, notes: list[str]) -> None:
        comp = self._component(inst["component"])
        pack = self._pack(dep["board"])
        kinds = {i["target_kind"]: i for i in reversed(comp["implementations"])}
        domains = sorted(pack["domains"], key=lambda d: DOMAIN_KIND_ORDER.get(d["kind"], 9))
        for dom in domains:
            if dom["kind"] in kinds:
                dep["placements"].append({"instance": inst["id"], "domain": dom["id"],
                                          "implementation": kinds[dom["kind"]]["id"]})
                notes.append(f"{dep['id']}: placed '{inst['id']}' on domain '{dom['id']}' with implementation "
                             f"'{kinds[dom['kind']]['id']}' (first matching domain kind)")
                return
        notes.append(f"{dep['id']}: no domain of board '{dep['board']}' matches an implementation of "
                     f"'{comp['id']}'; the instance is left unplaced")

    def _auto_bind(self, dep: dict, conn_id: str, notes: list[str], only_if_invalid: bool = False) -> None:
        info = evaluate_transports(self.model, dep["id"], conn_id, self.pack_dirs)
        if only_if_invalid:
            cur = next((c for c in info["candidates"] if c["id"] == info["current"]), None)
            if cur is not None and cur["valid"] is not False:
                return
        provisional = info.get("recommendation_basis") == "provisional"
        choice = info["recommended"]
        bi, _ = _find(dep["bindings"], "connection", conn_id)
        if choice is None:
            notes.append(f"{dep['id']}: no valid transport found for '{conn_id}'"
                         + ("; the old binding is kept" if bi != -1 else "; it is left unbound"))
            return
        if bi == -1:
            dep["bindings"].append({"connection": conn_id, "transport": choice})
        elif dep["bindings"][bi]["transport"] != choice:
            dep["bindings"][bi] = {"connection": conn_id, "transport": choice}
        else:
            return
        notes.append(f"{dep['id']}: bound '{conn_id}' to '{choice}' (default for a {info['class']} link, {info['scope']}"
                     + ("; provisional, the deployment does not resolve yet)" if provisional else ")"))

    # -- operations ----------------------------------------------------------
    def add_instance(self, instance_id: str, component: str, properties: dict | None = None,
                     placements: list[dict] | None = None, auto_place: bool = True) -> list[str]:
        notes: list[str] = []
        if _find(self._instances(), "id", instance_id)[1] is not None:
            raise OpError("conflict", f"instance '{instance_id}' already exists")
        self._component(component)
        inst = {"id": instance_id, "component": component}
        if properties:
            inst["properties"] = dict(properties)
        self._instances().append(inst)
        given = {p["deployment"]: p for p in (placements or [])}
        for dep_id in given:
            self._deployment(dep_id)
        for dep in self.model["deployments"]:
            p = given.get(dep["id"])
            if p:
                entry = {"instance": instance_id, "domain": p["domain"], "implementation": p["implementation"]}
                if p.get("process"):
                    entry["process"] = p["process"]
                dep["placements"].append(entry)
            elif auto_place:
                self._auto_place(dep, inst, notes)
        return notes

    def remove_instance(self, instance_id: str) -> list[str]:
        self._instance(instance_id)
        removed = [c["id"] for c in self._connections()
                   if instance_id in (c["from"].split(".")[0], c["to"].split(".")[0])]
        self.model["assembly"]["instances"] = [i for i in self._instances() if i["id"] != instance_id]
        self.model["assembly"]["connections"] = [c for c in self._connections() if c["id"] not in removed]
        for dep in self.model["deployments"]:
            dep["placements"] = [p for p in dep["placements"] if p["instance"] != instance_id]
            dep["bindings"] = [b for b in dep["bindings"] if b["connection"] not in removed]
        notes = [f"removed {len(removed)} connection(s) with their bindings: {', '.join(removed) or 'none'}"]
        if not self._instances():
            notes.append("the assembly is now empty, which the schema does not allow")
        return notes

    def connect_ports(self, from_: str, to: str, connection_id: str | None = None, class_: str = "data",
                      queue_depth: int = 16, overflow: str = "return_full", deadline_us: int | None = None,
                      transports: dict | None = None, auto_bind: bool = True) -> list[str]:
        notes: list[str] = []
        f_inst, t_inst = from_.split(".")[0], to.split(".")[0]
        if connection_id is None:
            base = f"c_{f_inst}_{t_inst}"
            connection_id, n = base, 2
            while _find(self._connections(), "id", connection_id)[1] is not None:
                connection_id, n = f"{base}_{n}", n + 1
            notes.append(f"connection id '{connection_id}' was chosen")
        elif _find(self._connections(), "id", connection_id)[1] is not None:
            raise OpError("conflict", f"connection '{connection_id}' already exists")
        conn = {"id": connection_id, "from": from_, "to": to, "class": class_, "queue_depth": queue_depth,
                "overflow": overflow}
        if deadline_us is not None:
            conn["deadline_us"] = deadline_us
        self._connections().append(conn)
        for dep_id in (transports or {}):
            self._deployment(dep_id)
        for dep in self.model["deployments"]:
            tid = (transports or {}).get(dep["id"])
            if tid:
                dep["bindings"].append({"connection": connection_id, "transport": tid})
            elif auto_bind:
                self._auto_bind(dep, connection_id, notes)
        return notes

    def disconnect(self, connection_id: str) -> list[str]:
        self._connection(connection_id)
        self.model["assembly"]["connections"] = [c for c in self._connections() if c["id"] != connection_id]
        n = 0
        for dep in self.model["deployments"]:
            before = len(dep["bindings"])
            dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != connection_id]
            n += before - len(dep["bindings"])
        return [f"removed {n} binding(s) of '{connection_id}'"]

    def set_property(self, instance_id: str, property_: str, value) -> list[str]:
        inst = self._instance(instance_id)
        props = inst.setdefault("properties", {})
        if value is None:
            if property_ not in props:
                raise OpError("not_found", f"instance '{instance_id}' does not override '{property_}'")
            del props[property_]
            if not props:
                del inst["properties"]
            return [f"override of '{property_}' removed; the component default applies"]
        props[property_] = value
        return []

    def set_connection_qos(self, connection_id: str, **changes) -> list[str]:
        conn = self._connection(connection_id)
        notes = []
        if not changes:
            raise OpError("invalid_input", "give at least one of queue_depth, overflow, deadline_us, class")
        for key, value in changes.items():
            if key == "deadline_us" and value is None:
                if conn.pop("deadline_us", None) is not None:
                    notes.append("deadline removed")
                continue
            conn[key] = value
        return notes

    def place_instance(self, deployment: str, instance_id: str, domain: str, implementation: str,
                       process: str | None = None, rebind: bool = True) -> list[str]:
        notes: list[str] = []
        dep = self._deployment(deployment)
        self._instance(instance_id)
        entry = {"instance": instance_id, "domain": domain, "implementation": implementation}
        if process:
            entry["process"] = process
        pi, _ = _find(dep["placements"], "instance", instance_id)
        if pi == -1:
            dep["placements"].append(entry)
        else:
            dep["placements"][pi] = entry
        if rebind:
            for conn in self._connections():
                if instance_id in (conn["from"].split(".")[0], conn["to"].split(".")[0]):
                    self._auto_bind(dep, conn["id"], notes, only_if_invalid=True)
        return notes

    def bind_transport(self, deployment: str, connection_id: str, transport: str,
                       config: dict | None = None) -> list[str]:
        dep = self._deployment(deployment)
        self._connection(connection_id)
        entry = {"connection": connection_id, "transport": transport}
        if config:
            entry["config"] = dict(config)
        bi, _ = _find(dep["bindings"], "connection", connection_id)
        if bi == -1:
            dep["bindings"].append(entry)
        else:
            dep["bindings"][bi] = entry
        return []

    def add_component_from_library(self, library_id: str, instance_id: str | None = None) -> list[str]:
        notes: list[str] = []
        entry_id = self.catalogue.resolve_component(library_id)
        pkg = self.catalogue.package(entry_id) if entry_id else None
        if pkg is None:
            raise OpError("not_found", f"no catalogue component '{library_id}' (use catalogue_search)")
        comp = pkg["component"]
        for kind, key, items in (("message", "messages", pkg["messages"]), ("interface", "interfaces", pkg["interfaces"])):
            for item in items:
                _, have = _find(self.model[key], "id", item["id"])
                if have is None:
                    self.model[key].append(copy.deepcopy(item))
                    notes.append(f"added {kind} '{item['id']}'")
                elif canonical_json(have) != canonical_json(item):
                    raise OpError("conflict", f"{kind} '{item['id']}' already exists in the model with a different "
                                              f"definition than '{entry_id}' needs")
        _, have = _find(self.model["components"], "id", comp["id"])
        # FIX-TOOLS n6: a copy from library/components records the entry's name, version and hash.
        from wf.library import same_definition, with_record
        record = pkg.get("library_record")
        if have is None:
            self.model["components"].append(copy.deepcopy(with_record(comp, record) if record else comp))
            notes.append(f"added component '{comp['id']}' from {entry_id}"
                         + (f" (library {record['name']} {record['version']})" if record else ""))
        elif not same_definition(have, comp):
            raise OpError("conflict", f"component '{comp['id']}' already exists in the model with a different definition")
        else:
            notes.append(f"component '{comp['id']}' is already in the model; nothing copied")
        if instance_id:
            notes.extend(self.add_instance(instance_id, comp["id"]))
        return notes

    def add_deployment(self, deployment_id: str, board: str, description: str | None = None,
                       copy_from: str | None = None, placements: list[dict] | None = None,
                       bindings: list[dict] | None = None, auto_bind: bool = True) -> list[str]:
        notes: list[str] = []
        if _find(self.model["deployments"], "id", deployment_id)[1] is not None:
            raise OpError("conflict", f"deployment '{deployment_id}' already exists")
        self._pack(board)
        dep = {"id": deployment_id, "board": board, "placements": [], "bindings": []}
        if description:
            dep["description"] = description
        dep = {k: dep[k] for k in ("id", "description", "board", "placements", "bindings") if k in dep}
        source = self._deployment(copy_from) if copy_from else None
        self.model["deployments"].append(dep)
        if placements:
            dep["placements"] = [copy.deepcopy(p) for p in placements]
        elif source:
            dep["placements"] = copy.deepcopy(source["placements"])
            notes.append(f"placements copied from '{copy_from}'")
        else:
            for inst in self._instances():
                self._auto_place(dep, inst, notes)
        if bindings:
            dep["bindings"] = [copy.deepcopy(b) for b in bindings]
        elif source:
            dep["bindings"] = copy.deepcopy(source["bindings"])
        if auto_bind:
            for conn in self._connections():
                self._auto_bind(dep, conn["id"], notes, only_if_invalid=True)
        return notes


    # -- execution structure of one implementation ---------------------------
    def _implementation(self, component: str, implementation: str) -> tuple[dict, dict]:
        comp = self._component(component)
        _, impl = _find(comp.get("implementations", []), "id", implementation)
        if impl is None:
            have = ", ".join(i.get("id", "?") for i in comp.get("implementations", [])) or "none"
            raise OpError("not_found", f"component '{component}' has no implementation '{implementation}' (it has: {have})")
        if impl.get("target_kind") == "fpga":
            raise OpError("conflict", f"'{component}/{implementation}' is an FPGA implementation: it has no contexts, "
                                      "timers or handlers to edit")
        return comp, impl

    def _scope_note(self, component: str, implementation: str) -> str:
        """Who is affected: the edit is on the component definition, not on one instance."""
        instances = sorted(i["id"] for i in self._instances() if i.get("component") == component)
        used = sorted({f"{d['id']}:{pl['instance']}" for d in self.model.get("deployments", [])
                       for pl in d.get("placements", [])
                       if pl.get("instance") in instances and pl.get("implementation") == implementation})
        return (f"this changes implementation '{implementation}' of component '{component}', so it applies to every "
                f"instance placed with it ({', '.join(used) if used else 'none at present'})")

    def _need_context(self, impl: dict, component: str, implementation: str, context: str, create: dict | None,
                      notes: list[str]) -> None:
        contexts = impl.setdefault("contexts", [])
        if _find(contexts, "id", context)[1] is not None:
            if create:
                notes.append(f"context '{context}' already exists; create_context was not used")
            return
        if not create:
            have = ", ".join(c.get("id", "?") for c in contexts) or "none"
            raise OpError("not_found", f"'{component}/{implementation}' has no context '{context}' (it has: {have}); "
                                       "create it with add_context, or pass create_context with priority and stack_bytes")
        entry = {"id": context, "priority": create["priority"], "stack_bytes": create["stack_bytes"]}
        if create.get("affinity") is not None:
            entry["affinity"] = list(create["affinity"])
        contexts.append(entry)
        notes.append(f"added context '{context}' (priority {entry['priority']}, stack {entry['stack_bytes']} bytes)")

    def add_context(self, component: str, implementation: str, context_id: str, priority: int, stack_bytes: int,
                    affinity: list[int] | None = None) -> list[str]:
        _, impl = self._implementation(component, implementation)
        contexts = impl.setdefault("contexts", [])
        if _find(contexts, "id", context_id)[1] is not None:
            raise OpError("conflict", f"'{component}/{implementation}' already has a context '{context_id}'")
        entry = {"id": context_id, "priority": priority, "stack_bytes": stack_bytes}
        if affinity is not None:
            entry["affinity"] = list(affinity)
        contexts.append(entry)
        return [self._scope_note(component, implementation),
                f"context '{context_id}' has no handler or timer yet; assign one with set_handler_context or "
                "set_timer_context"]

    def set_handler_context(self, component: str, implementation: str, port: str, context: str,
                            create_context: dict | None = None) -> list[str]:
        _, impl = self._implementation(component, implementation)
        notes = [self._scope_note(component, implementation)]
        self._need_context(impl, component, implementation, context, create_context, notes)
        handlers = impl.setdefault("handlers", [])
        _, handler = _find(handlers, "port", port)
        if handler is None:
            handlers.append({"port": port, "context": context})
            notes.append(f"port '{port}' had no handler; one was added on context '{context}'")
        elif handler.get("context") == context:
            notes.append(f"the handler of port '{port}' is already on context '{context}'")
        else:
            notes.append(f"handler of port '{port}' moved from context '{handler.get('context')}' to '{context}'")
            handler["context"] = context
        notes.append("handlers and timers on different contexts of one component run concurrently: state they share "
                     "in user code needs protection")
        return notes

    def set_timer_context(self, component: str, implementation: str, timer: str, context: str,
                          create_context: dict | None = None) -> list[str]:
        _, impl = self._implementation(component, implementation)
        _, entry = _find(impl.get("timers", []), "id", timer)
        if entry is None:
            have = ", ".join(t.get("id", "?") for t in impl.get("timers", [])) or "none"
            raise OpError("not_found", f"'{component}/{implementation}' has no timer '{timer}' (it has: {have}); timers "
                                       "cannot be added or removed with the proposal tools")
        notes = [self._scope_note(component, implementation)]
        self._need_context(impl, component, implementation, context, create_context, notes)
        if entry.get("context") == context:
            notes.append(f"timer '{timer}' is already on context '{context}'")
        else:
            notes.append(f"timer '{timer}' moved from context '{entry.get('context')}' to '{context}'")
            entry["context"] = context
        notes.append("handlers and timers on different contexts of one component run concurrently: state they share "
                     "in user code needs protection")
        return notes

    def remove_context(self, component: str, implementation: str, context_id: str) -> list[str]:
        _, impl = self._implementation(component, implementation)
        contexts = impl.get("contexts", [])
        index, _ = _find(contexts, "id", context_id)
        if index == -1:
            have = ", ".join(c.get("id", "?") for c in contexts) or "none"
            raise OpError("not_found", f"'{component}/{implementation}' has no context '{context_id}' (it has: {have})")
        users = ([f"handler of port '{h.get('port')}'" for h in impl.get("handlers", []) if h.get("context") == context_id]
                 + [f"timer '{t.get('id')}'" for t in impl.get("timers", []) if t.get("context") == context_id])
        if users:
            raise OpError("conflict", f"context '{context_id}' is still used by {', '.join(users)}; move them with "
                                      "set_handler_context or set_timer_context first")
        del contexts[index]
        return [self._scope_note(component, implementation)]

    # -- PMR hook (REQ-07): C++ API and pmr arena of one implementation ------
    def set_cpp_memory(self, component: str, implementation: str, changes: dict) -> list[str]:
        """Set ``cpp_api`` and ``memory`` (pmr_bytes, pmr_resource) of a language 'cpp' implementation. A key
        given as None is removed (its default applies); a key not given is left as it is."""
        comp = self._component(component)
        _, impl = _find(comp.get("implementations", []), "id", implementation)
        if impl is None:
            have = ", ".join(i.get("id", "?") for i in comp.get("implementations", [])) or "none"
            raise OpError("not_found", f"component '{component}' has no implementation '{implementation}' (it has: {have})")
        if not changes:
            raise OpError("invalid_input", "give at least one of cpp_api, pmr_bytes and pmr_resource")
        if impl.get("language") != "cpp":
            raise OpError("conflict", f"'{component}/{implementation}' is a language '{impl.get('language')}' "
                                      "implementation: cpp_api and memory apply to language 'cpp' only, and the "
                                      "language of an implementation cannot be changed with the proposal tools")
        api, size, kind = changes.get("cpp_api"), changes.get("pmr_bytes"), changes.get("pmr_resource")
        if api not in (None, "hooks", "class"):
            raise OpError("invalid_input", f"cpp_api must be 'hooks' or 'class', not {api!r}")
        if size is not None and (isinstance(size, bool) or not isinstance(size, int)
                                 or not PMR_BYTES_MIN <= size <= PMR_BYTES_MAX):
            raise OpError("invalid_input", f"pmr_bytes must be an integer from {PMR_BYTES_MIN} to {PMR_BYTES_MAX}, "
                                           f"not {size!r}")
        if kind not in (None, "pool", "monotonic"):
            raise OpError("invalid_input", f"pmr_resource must be 'pool' or 'monotonic', not {kind!r}")
        notes = [self._scope_note(component, implementation)]
        before = impl.get("cpp_api", "hooks")
        if "cpp_api" in changes:
            if api is None:
                impl.pop("cpp_api", None)
            else:
                impl["cpp_api"] = api
        after = impl.get("cpp_api", "hooks")
        memory = dict(impl.get("memory") or {})
        for key in ("pmr_bytes", "pmr_resource"):
            if key in changes:
                if changes[key] is None:
                    memory.pop(key, None)
                else:
                    memory[key] = changes[key]
        if after != "class":
            if size is not None or kind is not None:
                raise OpError("conflict", "memory (pmr_bytes, pmr_resource) applies to cpp_api 'class' only: "
                                          f"'{component}/{implementation}' would use cpp_api '{after}'; pass "
                                          "cpp_api 'class' in the same step")
            if memory:
                notes.append("cpp_api 'hooks' has no pmr arena: memory ("
                             + ", ".join(f"{k} {v}" for k, v in sorted(memory.items())) + ") was removed")
            memory = {}
        if memory:
            impl["memory"] = memory
        else:
            impl.pop("memory", None)
        if before != after:
            notes.append(f"cpp_api changes from '{before}' to '{after}': the user code of '{component}/"
                         f"{implementation}' must be rewritten to match ("
                         + ("a class deriving from the generated wf_gen::" + component + "_base, registered with "
                            + component + "_COMPONENT" if after == "class" else "extern \"C\" hook functions")
                         + "); `wf generate` writes a new skeleton only for files that do not exist yet")
        if after == "class":
            notes.append(f"pmr arena: {memory.get('pmr_bytes', PMR_DEFAULT_BYTES)} bytes of static memory per "
                         f"instance, {memory.get('pmr_resource', 'pool')} resource")
        return notes


def apply_operation(model: dict, op: str, args: dict, catalogue: Catalogue,
                    pack_dirs: list[Path] | None = None) -> list[str]:
    """Apply one typed operation to ``model`` in place; returns notes about defaults that were chosen."""
    ed = Editor(model, catalogue, pack_dirs)
    a = dict(args)
    try:
        if op == "add_instance":
            return ed.add_instance(a["instance_id"], a["component"], a.get("properties"), a.get("placements"),
                                   a.get("auto_place", True))
        if op == "remove_instance":
            return ed.remove_instance(a["instance_id"])
        if op == "connect_ports":
            return ed.connect_ports(a["from"], a["to"], a.get("connection_id"), a.get("class", "data"),
                                    a.get("queue_depth", 16), a.get("overflow", "return_full"), a.get("deadline_us"),
                                    a.get("transports"), a.get("auto_bind", True))
        if op == "disconnect":
            return ed.disconnect(a["connection_id"])
        if op == "set_property":
            return ed.set_property(a["instance_id"], a["property"], a.get("value"))
        if op == "set_connection_qos":
            changes = {k: a[k] for k in ("queue_depth", "overflow", "deadline_us", "class") if k in a}
            return ed.set_connection_qos(a["connection_id"], **changes)
        if op == "place_instance":
            return ed.place_instance(a["deployment"], a["instance_id"], a["domain"], a["implementation"],
                                     a.get("process"), a.get("rebind", True))
        if op == "bind_transport":
            return ed.bind_transport(a["deployment"], a["connection_id"], a["transport"], a.get("config"))
        if op == "add_component_from_library":
            return ed.add_component_from_library(a["library_id"], a.get("instance_id"))
        if op == "add_deployment":
            return ed.add_deployment(a["deployment_id"], a["board"], a.get("description"), a.get("copy_from"),
                                     a.get("placements"), a.get("bindings"), a.get("auto_bind", True))
        if op == "add_context":
            return ed.add_context(a["component"], a["implementation"], a["id"], a["priority"], a["stack_bytes"],
                                  a.get("affinity"))
        if op == "set_handler_context":
            return ed.set_handler_context(a["component"], a["implementation"], a["port"], a["context"],
                                          a.get("create_context"))
        if op == "set_timer_context":
            return ed.set_timer_context(a["component"], a["implementation"], a["timer"], a["context"],
                                        a.get("create_context"))
        if op == "remove_context":
            return ed.remove_context(a["component"], a["implementation"], a["id"])
        if op == "set_cpp_memory":   # PMR hook (REQ-07)
            return ed.set_cpp_memory(a["component"], a["implementation"],
                                     {k: a[k] for k in ("cpp_api", "pmr_bytes", "pmr_resource") if k in a})
    except (KeyError, TypeError, AttributeError, StopIteration) as exc:
        raise OpError("invalid_model", "the model is not well-formed enough to edit; fix its schema errors first "
                                       f"({type(exc).__name__}: {exc})") from exc
    raise OpError("unknown_operation", f"unknown operation '{op}'")


MODEL_OPERATIONS = ("add_instance", "remove_instance", "connect_ports", "disconnect", "set_property",
                    "set_connection_qos", "place_instance", "bind_transport", "add_component_from_library",
                    "add_deployment", "add_context", "set_handler_context", "set_timer_context", "remove_context",
                    "set_cpp_memory")   # PMR hook (REQ-07): set_cpp_memory


# ---------------------------------------------------------------------------
# Unified diffs
# ---------------------------------------------------------------------------

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def apply_unified_diff(old_text: str, diff_text: str) -> str:
    """Apply a unified diff to ``old_text``. Context and removed lines must match exactly."""
    old = old_text.split("\n") if old_text else []
    trailing_newline = old_text.endswith("\n")
    if trailing_newline:
        old.pop()
    hunks: list[tuple[int, list[str]]] = []
    current: list[str] | None = None
    diff_lines = diff_text.split("\n")
    if diff_lines and diff_lines[-1] == "":
        diff_lines.pop()      # the final newline of the diff text is not a context line
    for raw in diff_lines:
        line = raw.rstrip("\r")
        match = _HUNK_RE.match(line)
        if match:
            current = []
            hunks.append((int(match.group(1)), current))
            continue
        if current is None:
            continue          # file headers before the first hunk
        if line.startswith("\\"):
            continue          # "\ No newline at end of file"
        if line[:1] in (" ", "+", "-"):
            current.append(line)
        elif line == "":
            current.append(" ")   # a blank context line whose leading space was stripped
        else:
            raise OpError("bad_diff", f"unexpected line in hunk: {line[:60]!r}")
    if not hunks:
        raise OpError("bad_diff", "no hunk found (expected '@@ -a,b +c,d @@' headers)")
    result: list[str] = []
    cursor = 0
    for start, body in hunks:
        want = [b[1:] for b in body if b[:1] in (" ", "-")]
        guess = max(0, start - 1) if want else min(len(old), max(0, start))
        pos = _locate(old, want, guess, cursor)
        if pos is None:
            raise OpError("bad_diff", f"hunk at line {start} does not match the file (context or removed lines differ)")
        result.extend(old[cursor:pos])
        idx = pos
        for b in body:
            if b[0] == " ":
                result.append(old[idx])
                idx += 1
            elif b[0] == "-":
                idx += 1
            else:
                result.append(b[1:])
        cursor = idx
    result.extend(old[cursor:])
    text = "\n".join(result)
    return text + "\n" if (trailing_newline or not old_text) and result else text


def _locate(old: list[str], want: list[str], guess: int, floor: int) -> int | None:
    if not want:
        return max(floor, min(guess, len(old)))
    if guess >= floor and old[guess:guess + len(want)] == want:
        return guess
    hits = [i for i in range(floor, len(old) - len(want) + 1) if old[i:i + len(want)] == want]
    return hits[0] if len(hits) == 1 else None


def unified(old_lines: list[str], new_lines: list[str], name: str) -> str:
    text = "\n".join(difflib.unified_diff(old_lines, new_lines, f"a/{name}", f"b/{name}", lineterm="", n=3))
    if len(text.encode("utf-8")) > MAX_DIFF_BYTES:
        text = text.encode("utf-8")[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore") + "\n... diff truncated ...\n"
    return text


# ---------------------------------------------------------------------------
# Proposal store
# ---------------------------------------------------------------------------

def shared_state_delta(before_model: dict, after_model: dict, user_dir: Path, operations: list[dict]) -> list[dict]:
    """State in user code that callbacks of one implementation share and that ``after_model`` puts on two or more
    contexts while ``before_model`` did not (rule A-CODE-11), for the implementations the operations touch."""
    targets = sorted({(o["args"].get("component"), o["args"].get("implementation")) for o in operations
                      if o.get("op") in CONTEXT_OPERATIONS and isinstance(o.get("args"), dict)},
                     key=lambda t: (str(t[0]), str(t[1])))
    out: list[dict] = []
    for comp, impl in targets:
        if not isinstance(comp, str) or not isinstance(impl, str):
            continue
        try:
            before = {s.key: s for s in sharedstate.shared_state(before_model, user_dir, comp, impl)}
            after = sharedstate.shared_state(after_model, user_dir, comp, impl)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        for sh in after:
            old = before.get(sh.key)
            if old is not None and sorted(old.contexts) == sorted(sh.contexts):
                continue
            out.append({"rule_id": "A-CODE-11", "severity": "warning", "component": comp, "implementation": impl,
                        "message": sharedstate.describe(sh, comp, impl), **sh.to_dict()})
    return out


_SHARED_STATE_NOTE = ("this proposal moves callbacks that share state in user code onto different contexts; they will "
                      "run concurrently. Protect the state (a lock, atomics, or a message between the contexts) or keep "
                      "the callbacks on one context")


def _diag_key(d: dict) -> tuple:
    return (d.get("rule_id"), d.get("severity"), d.get("message"))


def _delta(before: list[dict], after: list[dict]) -> tuple[list[dict], list[dict]]:
    before_keys = {_diag_key(d) for d in before}
    after_keys = {_diag_key(d) for d in after}
    return ([d for d in after if _diag_key(d) not in before_keys],
            [d for d in before if _diag_key(d) not in after_keys])


class ProposalStore:
    def __init__(self, project: Project, catalogue_factory) -> None:
        self.project = project
        self._catalogue_factory = catalogue_factory     # model dict -> Catalogue

    # -- storage -------------------------------------------------------------
    def _path(self, proposal_id: str) -> Path:
        if not isinstance(proposal_id, str) or not PROPOSAL_ID_RE.match(proposal_id):
            raise OpError("invalid_input", "malformed proposal id")
        return self.project.proposals_dir / f"{proposal_id}.json"

    def load(self, proposal_id: str) -> dict:
        path = self._path(proposal_id)
        if path.is_symlink() or not path.is_file():
            raise OpError("not_found", f"no proposal '{proposal_id}'")
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, proposal: dict) -> None:
        atomic_write(self._path(proposal["id"]), (json.dumps(proposal, indent=1, sort_keys=False) + "\n").encode("utf-8"))

    def list(self) -> list[dict]:
        directory = self.project.proposals_dir
        if not directory.is_dir():
            return []
        out = []
        for path in sorted(directory.glob("p*.json"))[:MAX_PROPOSALS]:
            if path.is_symlink():
                continue
            try:
                p = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"id": p.get("id"), "kind": p.get("kind"), "status": p.get("status"),
                        "target": p.get("target"), "operations": [o.get("op") for o in p.get("operations", [])],
                        "new_errors": len(p.get("new_errors", [])), "base_model_digest": p.get("base_model_digest"),
                        "revision": p.get("revision", 1)})
        return out

    def _new_id(self, seed: dict) -> str:
        directory = self.project.proposals_dir
        n = len(list(directory.glob("p*.json"))) if directory.is_dir() else 0
        if n >= MAX_PROPOSALS:
            raise OpError("limit", f"more than {MAX_PROPOSALS} proposals stored; remove old files under .wf/proposals")
        while True:
            pid = "p" + digest({"seed": seed, "n": n})[:12]
            if not self._path(pid).exists():
                return pid
            n += 1

    # -- model edits ---------------------------------------------------------
    def propose_model_edit(self, op: str, args: dict, proposal_id: str | None = None, caller: str = "") -> dict:
        current = self.project.load_raw()
        current_digest = digest(current)
        if proposal_id:
            proposal = self.load(proposal_id)
            if proposal.get("kind") != "model_edit":
                raise OpError("conflict", "that proposal is not a model edit; it cannot be extended with a model operation")
            if proposal.get("status") != "pending":
                raise OpError("conflict", f"proposal '{proposal_id}' is {proposal.get('status')}, not pending")
            if proposal["base_model_digest"] != current_digest:
                proposal["status"] = "stale"
                self.save(proposal)
                raise OpError("stale_proposal", f"proposal '{proposal_id}' was made against another version of the model")
            if len(proposal["operations"]) >= MAX_OPERATIONS:
                raise OpError("limit", f"a proposal holds at most {MAX_OPERATIONS} operations")
            working = copy.deepcopy(proposal["resulting_model"])
        else:
            proposal = None
            working = copy.deepcopy(current)
        clean_args = {k: v for k, v in args.items() if k != "proposal_id"}
        notes = apply_operation(working, op, clean_args, self._catalogue_factory(working), self.project.pack_dirs)
        _, before = validate_model_obj(current, None, self.project.pack_dirs)
        _, after = validate_model_obj(working, None, self.project.pack_dirs)
        before_list, after_list = before.to_list(), after.to_list()
        new, resolved = _delta(before_list, after_list)
        record = {"op": op, "args": clean_args, "notes": notes}
        if proposal is None:
            proposal = {"id": self._new_id({"base": current_digest, "op": record}), "kind": "model_edit",
                        "target": self.project.model_path.name, "base_model_digest": current_digest,
                        "operations": [], "revision": 0, "created_by": caller}
        proposal["operations"].append(record)
        shared = shared_state_delta(current, working, self.project.user_dir, proposal["operations"])
        if shared:
            proposal["shared_state"] = shared
            proposal["needs_acknowledgement"] = "shared_state"
            if op in CONTEXT_OPERATIONS:
                record["notes"].append("WARNING " + _SHARED_STATE_NOTE + ": " + "; ".join(
                    d["what"] for d in shared[:6]) + ". Applying it needs an explicit acknowledgement "
                    "(`wf agent apply ... --approve --accept-shared-state`)")
        else:
            proposal.pop("shared_state", None)
            proposal.pop("needs_acknowledgement", None)
        proposal["revision"] = proposal.get("revision", 0) + 1
        proposal.update({
            "resulting_model": working,
            "resulting_model_digest": digest(working),
            "diff": unified(sorted_json_lines(current), sorted_json_lines(working), self.project.model_path.name),
            "diagnostics_before": before_list,
            "diagnostics_after": after_list,
            "new_diagnostics": new,
            "resolved_diagnostics": resolved,
            "new_errors": [d for d in new if d["severity"] == "error"],
            "status": "pending",
        })
        self.save(proposal)
        return proposal

    # -- user patches --------------------------------------------------------
    def propose_user_patch(self, component: str, file: str, unified_diff: str, caller: str = "") -> dict:
        path = self.project.user_path(component, file)
        if path.exists() and (path.is_symlink() or not path.is_file()):
            raise OpError("path_rejected", "the target is not a regular file")
        if path.exists() and path.stat().st_size > MAX_USER_FILE_BYTES:
            raise OpError("limit", f"the file is larger than {MAX_USER_FILE_BYTES} bytes")
        old_bytes = path.read_bytes() if path.exists() else b""
        old_text = old_bytes.decode("utf-8", errors="replace")
        new_text = apply_unified_diff(old_text, unified_diff)
        if len(new_text.encode("utf-8")) > MAX_USER_FILE_BYTES:
            raise OpError("limit", f"the patched file would exceed {MAX_USER_FILE_BYTES} bytes")
        if new_text == old_text:
            raise OpError("bad_diff", "the patch changes nothing")
        try:
            model = self.project.load_raw()
        except (OSError, ValueError):
            model = None
        label = f"user/{component}/{file}"
        ctx = checks.file_context(model, component, Path(file).name)
        before = [f.to_dict() for f in checks.scan_source(old_text, label, ctx)[0]]
        after = [f.to_dict() for f in checks.scan_source(new_text, label, ctx)[0]]
        new, resolved = _delta(before, after)
        current_digest = digest(model) if model is not None else ""
        record = {"op": "propose_user_patch", "args": {"component": component, "file": file}, "notes": []}
        proposal = {
            "id": self._new_id({"base": sha256_bytes(old_bytes), "target": label, "new": sha256_bytes(new_text.encode())}),
            "kind": "user_patch", "target": label, "base_model_digest": current_digest,
            "base_file_sha256": sha256_bytes(old_bytes) if path.exists() else None,
            "operations": [record], "revision": 1, "created_by": caller,
            "resulting_content": new_text,
            "diff": unified(old_text.splitlines(), new_text.splitlines(), label),
            "diagnostics_before": before, "diagnostics_after": after,
            "new_diagnostics": new, "resolved_diagnostics": resolved,
            "new_errors": [d for d in new if d["severity"] == "error"],
            "status": "pending",
        }
        self.save(proposal)
        return proposal

    # -- apply ---------------------------------------------------------------
    def apply(self, proposal_id: str, approved_by: str, accept_new_errors: bool = False, *,
              approval_source: str | None = None, accept_shared_state: bool = False) -> dict:
        """Apply a pending proposal.

        ``approval_source`` names the front end in which a person approved ("cli" or "studio"); it is set by
        that front end, not by whoever asked for the change. ``approved_by`` is the name kept for the record.
        A model edit that puts callbacks sharing user state on different contexts (rule A-CODE-11, judged again
        against the user files as they are now) is refused unless ``accept_shared_state`` is given.
        """
        if approval_source not in ("cli", "studio"):
            raise OpError("not_permitted", "a proposal is applied only from the command line (`wf agent apply MODEL ID "
                                           "--approve`) or the Studio, where a person approves it")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise OpError("not_permitted", "approved_by must name the person who approved the change")
        proposal = self.load(proposal_id)
        if proposal.get("status") != "pending":
            raise OpError("conflict", f"proposal '{proposal_id}' is {proposal.get('status')}, not pending")
        try:        # WF-SEC-06: a human approval bound to this exact content, created by a person's front end
            approval = approvals.require(self.project, proposal)
        except approvals.ApprovalError as err:
            raise OpError(err.code, err.message) from None
        if proposal["kind"] == "model_edit":
            current_bytes = self.project.read_model_bytes()
            current = self.project.load_raw()
            if digest(current) != proposal["base_model_digest"]:
                proposal["status"] = "stale"
                self.save(proposal)
                raise OpError("stale_proposal", "the model changed since the proposal was made; it was not applied")
            result = proposal["resulting_model"]
            if digest(result) != proposal.get("resulting_model_digest"):
                raise OpError("conflict", "the stored proposal was modified after it was created; it was not applied")
            _, before = validate_model_obj(current, None, self.project.pack_dirs)
            _, after = validate_model_obj(result, None, self.project.pack_dirs)
            new, _ = _delta(before.to_list(), after.to_list())
            new_errors = [d for d in new if d["severity"] == "error"]
            if new_errors and not accept_new_errors:
                raise OpError("validation_failed",
                              f"re-validation found {len(new_errors)} new error(s), first: {new_errors[0]['rule_id']} "
                              f"{new_errors[0]['message']}; repair the proposal or pass accept_new_errors")
            shared = shared_state_delta(current, result, self.project.user_dir, proposal.get("operations", []))
            if shared and not accept_shared_state:
                raise OpError("needs_acknowledgement",
                              f"{_SHARED_STATE_NOTE}. First: {shared[0]['message']}. Nothing was applied; change the "
                              "user code first, or apply with accept_shared_state (command line: --accept-shared-state) "
                              "to take responsibility for it")
            backup = self.project.backups_dir / f"{self.project.model_path.stem}.{proposal['base_model_digest'][:12]}.json"
            atomic_write(backup, current_bytes)
            # Keep the file as its author laid it out: unchanged values are copied as written, objects keep
            # their key order, and only what the proposal changed is rewritten (see jsonfmt).
            new_text, layout_kept = jsonfmt.rewrite(current_bytes, result)
            if digest(json.loads(new_text.lstrip("\ufeff"))) != digest(result):
                raise OpError("internal", "the rewritten model does not match the proposal; nothing was written")
            atomic_write(self.project.model_path, new_text.encode("utf-8"))
            summary = {"target": self.project.model_path.name, "model_digest_before": proposal["base_model_digest"],
                       "layout_kept": layout_kept,
                       "lines_changed": jsonfmt.changed_lines(current_bytes.decode("utf-8", "replace"), new_text),
                       "model_digest_after": digest(result), "new_errors": new_errors,
                       "shared_state_accepted": shared,
                       "errors_after": sum(d["severity"] == "error" for d in after.to_list())}
        elif proposal["kind"] == "user_patch":
            op_args = proposal["operations"][0]["args"]
            path = self.project.user_path(op_args["component"], op_args["file"])
            exists = path.exists()
            if exists and (path.is_symlink() or not path.is_file()):
                raise OpError("path_rejected", "the target is not a regular file")
            old_bytes = path.read_bytes() if exists else b""
            if (sha256_bytes(old_bytes) if exists else None) != proposal.get("base_file_sha256"):
                proposal["status"] = "stale"
                self.save(proposal)
                raise OpError("stale_proposal", "the user file changed since the proposal was made; it was not applied")
            new_bytes = proposal["resulting_content"].encode("utf-8")
            if exists:
                backup = self.project.backups_dir / f"{op_args['component']}.{Path(op_args['file']).name}.{sha256_bytes(old_bytes)[:12]}"
                atomic_write(backup, old_bytes)
            else:
                backup = None
            atomic_write(path, new_bytes)
            summary = {"target": proposal["target"], "file_sha256_before": proposal.get("base_file_sha256"),
                       "file_sha256_after": sha256_bytes(new_bytes), "new_errors": proposal.get("new_errors", []),
                       "errors_after": sum(d["severity"] == "error" for d in proposal.get("diagnostics_after", []))}
        else:
            raise OpError("conflict", f"unknown proposal kind '{proposal.get('kind')}'")
        proposal["status"] = "applied"
        proposal["approved_by"] = approved_by.strip()[:200]
        proposal["approval_source"] = approval_source
        proposal["approval"] = {"content_sha256": approval["content_sha256"], "approved_by": approval["approved_by"],
                                "source": approval["source"], "ts": approval.get("ts")}
        self.save(proposal)
        try:
            approvals.consume(self.project, proposal_id)
        except (OSError, PathRejected):
            pass        # the proposal is applied, so the approval cannot be used again anyway
        return {"id": proposal_id, "status": "applied", "approved_by": proposal["approved_by"],
                "approval_source": approval_source,
                "backup": self.project.relative(backup) if backup else None, **summary}


__all__ = ["OpError", "ProposalStore", "Editor", "apply_operation", "evaluate_transports", "apply_unified_diff",
           "unified", "MODEL_OPERATIONS", "PROPOSAL_ID_RE"]
