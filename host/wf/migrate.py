"""Model migration: schema 0.1.x to the current model schema (review 04, note n1; WF-MODEL-07).

The v0.1 schema file (``contracts/system.schema.json`` of baseline v0.1) is not part of this
repository. The v0.1 shape accepted here is the one baseline v0.2 documents in
``05-Metamodel.md`` section 6 ("Mapping of v0.1 concepts to v0.2") and
``00-Changes-from-v0.1.md`` section 4 ("Model and schema"):

    {
      "schema_version": "0.1.0",                       0.1 or 0.1.<n>
      "system": {"id", "description"?, "profile"?},   or id / description / profile at the top
      "messages":   [{"id", "version"?, "description"?, "fields": [{"id", "type", "max_bytes"?}]}],
      "targets":    [{"id", "kind": host-linux|linux|rtos|fpga|baremetal, "pack", "domain"?, "regions"?}],
      "components": [{"id", "kind"?, "description"?, "target", "language"?,
                      "execution": passive|active|event_loop|rtos_task|clocked,
                      "priority"?, "stack_bytes"?, "memory_profile"?, "static_bytes"?,
                      "ports":  [{"id", "message", "kind": in|out, "required"?}],
                      "timers": [{"id", "period_us", "overrun"?}],
                      "properties"?: [...v0.2 property definitions...]}],
      "connections": [{"id", "from": "<component>.<port>", "to": "...", "plugin"?, "class"?,
                       "queue_depth", "overflow", "deadline_us"?}]
    }

A v0.1 component was definition and instance at once, so each becomes a component definition, one
implementation for the kind of its target, and one instance. Ids are kept: the definition and the
instance keep the v0.1 component id, so connection endpoints do not change. The targets become one
deployment on the board pack they name (all targets must name the same pack).

The migration is a pure function of the v0.1 document and the board packs it names: it does not
read the clock or the environment, never edits its input, and returns the same output for the same
input. Every change it makes is reported as one line. Anything it cannot map without guessing
(bare-metal targets, several boards, unknown keys or values) stops it with an error instead.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from wf.diagnostics import Diagnostics

V01_RE = re.compile(r"^0\.1(\.[0-9]+)?$")

_TOP_KEYS = {"schema_version", "system", "id", "description", "profile", "standard", "messages", "targets",
             "components", "connections", "layout"}
_SYSTEM_KEYS = {"id", "description", "profile"}
_TARGET_KEYS = {"id", "kind", "pack", "board", "domain", "regions", "description"}
_COMP_KEYS = {"id", "kind", "description", "target", "language", "execution", "priority", "stack_bytes",
              "memory_profile", "static_bytes", "ports", "timers", "properties"}
_PORT_KEYS = {"id", "message", "kind", "direction", "required"}
_TIMER_KEYS = {"id", "period_us", "overrun"}
_CONN_KEYS = {"id", "from", "to", "plugin", "class", "queue_depth", "overflow", "deadline_us"}

_TARGET_KIND = {"host-linux": "linux", "linux": "linux", "rtos": "rtos", "fpga": "fpga"}
_PORT_KIND = {"in": "provides", "input": "provides", "provides": "provides",
              "out": "uses", "output": "uses", "uses": "uses"}
_OVERFLOW = {"return_full": "return_full", "block": "return_full", "drop_new": "drop_new", "drop": "drop_new",
             "drop_oldest": "drop_oldest", "keep_latest": "keep_latest", "latest": "keep_latest"}
_TRANSPORTS = ("direct", "local_queue", "shm_ring", "unix_socket", "rpmsg", "axi_lite", "axi_stream")
_PLUGIN = {**{t: t for t in _TRANSPORTS}, "queue": "local_queue", "inproc_queue": "local_queue",
           "shm": "shm_ring", "unix": "unix_socket", "socket": "unix_socket"}
_EXECUTIONS = ("passive", "active", "event_loop", "rtos_task", "clocked")
_DEFAULTS = {"linux": {"priority": 20, "stack_bytes": 65536}, "rtos": {"priority": 2, "stack_bytes": 4096}}
_PROFILES = ("lightweight", "medium", "full")


class MigrationError(ValueError):
    """The model cannot be migrated without guessing; the message says what to change."""


def current_schema_version() -> str:
    from wf.model import _schema
    return _schema("model.schema.json")["properties"]["schema_version"]["const"]


def needs_migration(model: object) -> bool:
    return isinstance(model, dict) and isinstance(model.get("schema_version"), str) \
        and bool(V01_RE.match(model["schema_version"]))


def _check_keys(obj: object, allowed: set[str], where: str) -> dict:
    if not isinstance(obj, dict):
        raise MigrationError(f"{where}: expected an object")
    extra = sorted(set(obj) - allowed)
    if extra:
        raise MigrationError(f"{where}: unknown v0.1 key(s) {', '.join(extra)}; remove or rename them first "
                             "(the migration does not drop data it does not understand)")
    return obj


def _list(obj: dict, key: str, where: str) -> list:
    value = obj.get(key, [])
    if not isinstance(value, list):
        raise MigrationError(f"{where}/{key}: expected an array")
    return value


def _find_domain(pack: dict, kind: str, target: dict, where: str) -> str:
    if "domain" in target:
        dom = next((d for d in pack["domains"] if d["id"] == target["domain"]), None)
        if dom is None:
            raise MigrationError(f"{where}: board pack '{pack['id']}' has no domain '{target['domain']}'")
        if dom["kind"] != kind:
            raise MigrationError(f"{where}: domain '{dom['id']}' is of kind {dom['kind']}, the target is {kind}")
        return dom["id"]
    matches = [d["id"] for d in pack["domains"] if d["kind"] == kind]
    if not matches:
        raise MigrationError(f"{where}: board pack '{pack['id']}' has no {kind} domain")
    return matches[0]


def _default_transport(pack: dict, domains: tuple[str, str], same_target: bool, passive_receiver: bool,
                       conn_class: str) -> str | None:
    """The transport for a v0.1 connection that named no plugin, from the pack's link between the domains.

    Same target (one process): 'direct' into a passive receiver (05-Metamodel section 6), else
    'local_queue'. Different targets (different processes): the first transport of the link, in pack
    order, that carries the class and is not limited to one process. None when the pack has none.
    """
    link = next((lk for lk in pack.get("links", []) if {lk["a"], lk["b"]} == set(domains)), None)
    offered = [t for t in (link or {}).get("transports", []) if conn_class in t.get("classes", [])]
    if same_target:
        wanted = "direct" if passive_receiver else "local_queue"
        if any(t["id"] == wanted for t in offered):
            return wanted
        return offered[0]["id"] if offered else None
    remote = [t["id"] for t in offered if t.get("scope") != "same_process"]
    return remote[0] if remote else None


def migrate_model(old: dict, pack_dirs: list[Path] | None = None) -> tuple[dict, list[str]]:
    """(model in the current schema, one line per change). Raises MigrationError.

    `old` is not modified. The result is not validated here; see migrate_and_validate().
    """
    from wf.model import load_pack

    if not needs_migration(old):
        version = old.get("schema_version") if isinstance(old, dict) else None
        raise MigrationError(f"schema_version {version!r} is not a 0.1.x model; nothing to migrate from")
    src = copy.deepcopy(old)
    _check_keys(src, _TOP_KEYS, "/")
    target_version = current_schema_version()
    changes: list[str] = [f"/schema_version: {src['schema_version']} -> {target_version}"]

    # -- system -> id, description, standard ---------------------------------------------------
    system = _check_keys(src.get("system", {}), _SYSTEM_KEYS, "/system")
    if system and any(k in src for k in ("id", "profile")):
        raise MigrationError("/: give the id and profile either in 'system' or at the top level, not both")
    model_id = system.get("id", src.get("id"))
    if not isinstance(model_id, str):
        raise MigrationError("/system/id: the model has no id")
    out: dict = {"schema_version": target_version, "id": model_id}
    if system:
        changes.append("/system: split into /id, /description and /standard")
    description = system.get("description", src.get("description"))
    if description is not None:
        out["description"] = description
    profile = system.get("profile", src.get("profile"))
    if "standard" in src:
        out["standard"] = src["standard"]
    elif profile is None:
        out["standard"] = {"name": "native"}
        changes.append("/standard: added {name: native} (the v0.1 model named no profile)")
    elif profile in _PROFILES:
        out["standard"] = {"name": "sca", "version": "4.1", "profile": profile}
        changes.append(f"/standard: profile '{profile}' -> {{name: sca, version: 4.1, profile: {profile}}}")
    else:
        raise MigrationError(f"/system/profile: unknown profile {profile!r} (expected one of {', '.join(_PROFILES)})")

    # -- messages ------------------------------------------------------------------------------
    messages = []
    for mi, msg in enumerate(_list(src, "messages", "/")):
        msg = copy.deepcopy(_check_keys(msg, {"id", "version", "description", "fields"}, f"/messages/{mi}"))
        if "version" not in msg:
            msg["version"] = "1.0.0"
            changes.append(f"/messages/{mi} ({msg.get('id')}): version 1.0.0 added (required since 0.2)")
        messages.append({k: msg[k] for k in ("id", "version", "description", "fields") if k in msg})
    out["messages"] = messages
    msg_version = {m["id"]: m["version"] for m in messages}

    # -- targets -> board pack and domains -----------------------------------------------------
    targets: dict[str, dict] = {}
    boards: set[str] = set()
    for ti, tgt in enumerate(_list(src, "targets", "/")):
        tgt = _check_keys(tgt, _TARGET_KEYS, f"/targets/{ti}")
        where = f"/targets/{ti} ({tgt.get('id')})"
        kind = tgt.get("kind")
        if kind == "baremetal":
            raise MigrationError(f"{where}: bare-metal targets are not part of schema {target_version}; "
                                 "change the target to rtos or linux first")
        if kind not in _TARGET_KIND:
            raise MigrationError(f"{where}: unknown target kind {kind!r}")
        board = tgt.get("pack", tgt.get("board"))
        if not isinstance(board, str):
            raise MigrationError(f"{where}: the target names no board pack ('pack')")
        boards.add(board)
        targets[tgt["id"]] = {"kind": _TARGET_KIND[kind], "board": board, "src": tgt, "where": where}
        if "regions" in tgt:
            changes.append(f"{where}: regions removed (memory regions come from board pack '{board}')")
    if not targets:
        raise MigrationError("/targets: a v0.1 model needs at least one target to become a deployment")
    if len(boards) != 1:
        raise MigrationError(f"/targets: the targets name several board packs ({', '.join(sorted(boards))}); "
                             "a migrated model gets one deployment, so give them one pack first")
    board = boards.pop()
    pack_diags = Diagnostics()
    pack = load_pack(board, pack_diags, pack_dirs)
    if pack is None:
        problems = "; ".join(d.message for d in pack_diags.items) or "cannot be loaded"
        raise MigrationError(f"/targets: board pack '{board}': {problems}")
    for tid, tgt in sorted(targets.items()):
        tgt["domain"] = _find_domain(pack, tgt["kind"], tgt["src"], tgt["where"])
        changes.append(f"{tgt['where']}: target -> domain '{tgt['domain']}' of board pack '{board}'")

    # -- components -> definition + implementation + instance -----------------------------------
    interfaces: dict[str, dict] = {}
    components, instances, placements = [], [], []
    comp_target: dict[str, str] = {}
    passive: set[str] = set()
    ports_of: dict[str, dict[str, str]] = {}
    for ci, comp in enumerate(_list(src, "components", "/")):
        comp = _check_keys(comp, _COMP_KEYS, f"/components/{ci}")
        cid = comp.get("id")
        where = f"/components/{ci} ({cid})"
        if comp.get("target") not in targets:
            raise MigrationError(f"{where}: target {comp.get('target')!r} is not one of the model's targets")
        tgt = targets[comp["target"]]
        tkind = tgt["kind"]
        execution = comp.get("execution")
        if execution not in _EXECUTIONS:
            raise MigrationError(f"{where}: unknown execution {execution!r} (expected one of {', '.join(_EXECUTIONS)})")
        if (execution == "clocked") != (tkind == "fpga"):
            raise MigrationError(f"{where}: execution '{execution}' does not fit a {tkind} target")
        definition: dict = {"id": cid}
        if "kind" in comp:
            definition["kind"] = comp["kind"]
        else:
            definition["kind"] = "application"
            changes.append(f"{where}: kind 'application' added (required since 0.2)")
        if "description" in comp:
            definition["description"] = comp["description"]
        ports = []
        ports_of[cid] = {}
        for pi, port in enumerate(_list(comp, "ports", where)):
            port = _check_keys(port, _PORT_KEYS, f"{where}/ports/{pi}")
            pkind = port.get("direction", port.get("kind"))
            if pkind not in _PORT_KIND:
                raise MigrationError(f"{where}/ports/{pi}: unknown port kind {pkind!r} (expected in or out)")
            mid = port.get("message")
            if mid not in msg_version:
                raise MigrationError(f"{where}/ports/{pi}: message {mid!r} is not defined in /messages")
            iid = f"{mid}Push"
            if iid not in interfaces:
                interfaces[iid] = {"id": iid, "version": msg_version[mid], "style": "push", "message": mid}
                changes.append(f"/interfaces: push interface '{iid}' added for message '{mid}'")
            new_port = {"id": port["id"], "direction": _PORT_KIND[pkind], "interface": iid}
            if port.get("required") is False:
                new_port["optional"] = True
            ports.append(new_port)
            ports_of[cid][port["id"]] = new_port["direction"]
            changes.append(f"{where}/ports/{pi} ({port['id']}): message '{mid}', kind {pkind} -> "
                           f"interface '{iid}', direction {new_port['direction']}")
        definition["ports"] = ports
        definition["properties"] = copy.deepcopy(comp.get("properties", []))
        if "properties" not in comp:
            changes.append(f"{where}: properties [] added")

        language = comp.get("language", "sv" if tkind == "fpga" else "c")
        impl: dict = {"id": f"{tkind}_{language}", "target_kind": tkind, "language": language}
        if "memory_profile" in comp:
            impl["memory_profile"] = comp["memory_profile"]
        else:
            impl["memory_profile"] = "STATIC_ONLY"
            changes.append(f"{where}: memory_profile STATIC_ONLY inserted (the v0.1 component had none); review it")
        if tkind == "fpga":
            for key in ("priority", "stack_bytes", "timers"):
                if comp.get(key):
                    raise MigrationError(f"{where}: a clocked FPGA component has no {key} in schema {target_version}")
        else:
            context = {"id": "main"}
            for key in ("priority", "stack_bytes"):
                if key in comp:
                    context[key] = comp[key]
                else:
                    context[key] = _DEFAULTS[tkind][key]
                    changes.append(f"{where}: context {key} {context[key]} inserted (the v0.1 component had none)")
            impl["contexts"] = [context]
            timers = []
            for mi_, timer in enumerate(_list(comp, "timers", where)):
                timer = _check_keys(timer, _TIMER_KEYS, f"{where}/timers/{mi_}")
                new_timer = {"id": timer["id"], "period_us": timer["period_us"],
                             "overrun": timer.get("overrun", "skip"), "context": "main"}
                if "overrun" not in timer:
                    changes.append(f"{where}/timers/{mi_} ({timer['id']}): overrun 'skip' inserted")
                timers.append(new_timer)
            impl["timers"] = timers
            impl["handlers"] = [{"port": p["id"], "context": "main"} for p in ports if p["direction"] == "provides"]
            changes.append(f"{where}: execution '{execution}' -> implementation '{impl['id']}' with context 'main'"
                           f" ({len(impl['timers'])} timer(s), {len(impl['handlers'])} handler(s))")
            if execution == "passive":
                passive.add(cid)
        if "static_bytes" in comp:
            changes.append(f"{where}: static_bytes removed (the compiler computes the memory ledger)")
        definition["implementations"] = [impl]
        components.append(definition)
        instances.append({"id": cid, "component": cid})
        changes.append(f"{where}: instance '{cid}' added (a v0.1 component was its own instance)")
        placements.append({"instance": cid, "domain": tgt["domain"], "implementation": impl["id"]})
        comp_target[cid] = comp["target"]
    out["interfaces"] = [interfaces[k] for k in sorted(interfaces)]
    out["components"] = components

    # -- connections -> logical connection + deployment binding ---------------------------------
    connections, bindings = [], []
    for ki, conn in enumerate(_list(src, "connections", "/")):
        conn = _check_keys(conn, _CONN_KEYS, f"/connections/{ki}")
        where = f"/connections/{ki} ({conn.get('id')})"
        ends = []
        for side in ("from", "to"):
            inst, _, port = str(conn.get(side, "")).partition(".")
            if inst not in comp_target or port not in ports_of[inst]:
                raise MigrationError(f"{where}/{side}: {conn.get(side)!r} is not <component>.<port> of this model")
            ends.append(inst)
        new_conn = {"id": conn["id"], "from": conn["from"], "to": conn["to"]}
        if "class" in conn:
            new_conn["class"] = conn["class"]
        else:
            new_conn["class"] = "data"
            changes.append(f"{where}: class 'data' inserted")
        if "queue_depth" not in conn:
            raise MigrationError(f"{where}: queue_depth is missing (it was required in 0.1 too)")
        new_conn["queue_depth"] = conn["queue_depth"]
        overflow = conn.get("overflow")
        if overflow not in _OVERFLOW:
            raise MigrationError(f"{where}: unknown overflow policy {overflow!r}")
        new_conn["overflow"] = _OVERFLOW[overflow]
        if _OVERFLOW[overflow] != overflow:
            changes.append(f"{where}: overflow '{overflow}' -> '{_OVERFLOW[overflow]}'")
        if "deadline_us" in conn:
            new_conn["deadline_us"] = conn["deadline_us"]
        connections.append(new_conn)
        same_target = comp_target[ends[0]] == comp_target[ends[1]]
        plugin = conn.get("plugin")
        if plugin is None:
            domains = (targets[comp_target[ends[0]]]["domain"], targets[comp_target[ends[1]]]["domain"])
            transport = _default_transport(pack, domains, same_target, ends[1] in passive, new_conn["class"])
            if transport is None:
                raise MigrationError(f"{where}: no plugin named, and board pack '{board}' offers no transport "
                                     f"for a {new_conn['class']} connection between {domains[0]} and {domains[1]}; "
                                     "name one with 'plugin'")
            changes.append(f"{where}: no plugin named; transport '{transport}' chosen from board pack '{board}' "
                           f"({'same target' if same_target else f'{domains[0]} to {domains[1]}'})")
        elif plugin in _PLUGIN:
            transport = _PLUGIN[plugin]
            changes.append(f"{where}: plugin '{plugin}' -> deployment binding, transport '{transport}'")
        else:
            raise MigrationError(f"{where}: unknown plugin {plugin!r} (transports of schema {target_version}: "
                                 f"{', '.join(_TRANSPORTS)})")
        bindings.append({"connection": conn["id"], "transport": transport})
    out["assembly"] = {"instances": instances, "connections": connections}
    out["deployments"] = [{"id": "main", "description": f"Migrated from the v0.1 targets of {model_id}.",
                           "board": board, "placements": placements, "bindings": bindings}]
    changes.append(f"/deployments: deployment 'main' on board '{board}' added "
                   f"({len(placements)} placement(s), {len(bindings)} binding(s))")
    if "layout" in src:
        changes.append("/layout: removed (the layout lives in the <model>.layout.json sidecar)")
    return out, changes


def migrate_and_validate(old: dict, pack_dirs: list[Path] | None = None) -> tuple[dict, list[str], Diagnostics]:
    """Migrate, then validate the result as `wf validate` would (schema, rules, every deployment)."""
    import json
    import tempfile

    from wf import compiler
    model, changes = migrate_model(old, pack_dirs)
    with tempfile.TemporaryDirectory(prefix="wf-migrate-") as tmp:
        path = Path(tmp) / "model.json"
        path.write_text(json.dumps(model))
        _, diags = compiler.validate_model_file(path, None, pack_dirs)
    return model, changes, diags


__all__ = ["MigrationError", "V01_RE", "current_schema_version", "migrate_and_validate", "migrate_model",
           "needs_migration"]
