"""Deployment rules of review 01: what the model asks of one board arrangement.

The resolver calls ``check_deployment`` once per deployment, after placements and transport
bindings are resolved and before it builds the IR. Everything here only adds diagnostics; it
never changes the model, the pack or the IR.

Rules
  E-LINK-04  a ``direct`` binding that would let two threads run in the state of one instance
  E-LINK-05  ``direct`` bindings that form a cycle (a handler would run inside its caller's send)
  E-LINK-06  transport config ``poll_us`` that is not a positive integer
  E-DEP-07   two implementations of one component in one process
  W-DEP-01   no instance on a software domain: nothing for ``wf build`` to build
  E-FPGA-01  FPGA instances on a board whose pack does not describe the FPGA bus widths
  E-FPGA-02  FPGA instances spread over several processes
  E-FPGA-03  register map of an FPGA component larger than the AXI4-Lite window of the board
  E-FPGA-04  several connections into one provides port of an FPGA instance
  W-EXEC-01  CPU affinity names a CPU the board pack's domain does not have
  E-NAME-06  process id that collides with a fixed build target (wf.rules_names)
  E-NAME-07  generated variables of one process that collide (wf.rules_names)
  E-XCVR-01  transceiver properties beyond the board's RF front end (wf.rules_xcvr, WINNF-XCVR2)

Why ``direct`` is restricted (E-LINK-04, E-LINK-05). ``local_queue`` hands a message to the
execution context of the receiving port, so everything a component does in one context runs in
one thread, one event after the other. ``direct`` calls the receiving handler from the sender's
thread, inside the sender's send. That keeps the "one context is serialised" rule only when the
receiver has no thread of its own that could run at the same time and exactly one thread can
ever call it, and when the call cannot come back to an instance that is still sending.
"""
from __future__ import annotations

from wf import rules_baremetal   # BAREMETAL hook
from wf import rules_names
from wf import rules_xcvr   # WINNF-XCVR2 hook
from wf.diagnostics import Diagnostics

SOFTWARE_KINDS = ("linux", "rtos", "baremetal")   # BAREMETAL: baremetal added

# Register map of an FPGA component (mirrors wf.generators.fpga.model): four standard registers,
# then one 32-bit word per property, two for the 64-bit types.
_FPGA_PROP_BASE = 0x10
_FPGA_REG_BYTES = 4
_FPGA_WIDE = ("u64", "i64", "f64")
_FPGA_PACK_KEYS = ("axi_lite_addr_bits", "axi_stream_data_bits")


def _binding_paths(dep: dict, dpath: str) -> dict[str, str]:
    paths: dict[str, str] = {}
    for bi, binding in enumerate(dep.get("bindings", [])):
        paths.setdefault(binding.get("connection"), f"{dpath}/bindings/{bi}")
    return paths


def _placement_paths(dep: dict, dpath: str) -> dict[str, str]:
    paths: dict[str, str] = {}
    for pi, placement in enumerate(dep.get("placements", [])):
        paths.setdefault(placement.get("instance"), f"{dpath}/placements/{pi}")
    return paths


# --------------------------------------------------------------------------- direct

def _direct_rules(dpath: str, placed: dict, connections: list[dict], bpaths: dict, diags: Diagnostics,
                  only: str | None = None) -> None:
    direct = [c for c in connections if c["transport"]["id"] == "direct"]
    if not direct:
        return
    edges: dict[str, list[str]] = {}
    for conn in direct:
        targets = edges.setdefault(conn["from"]["instance"], [])
        if conn["to"]["instance"] not in targets:
            targets.append(conn["to"]["instance"])

    def call_chain(start: str, goal: str) -> list[str] | None:
        """Instances from `start` to `goal` along direct connections, or None."""
        chains, queue = {start: [start]}, [start]
        while queue:
            cur = queue.pop(0)
            for nxt in sorted(edges.get(cur, ())):
                if nxt == goal:
                    return chains[cur] + [nxt]
                if nxt not in chains:
                    chains[nxt] = chains[cur] + [nxt]
                    queue.append(nxt)
        return None

    for conn in direct:
        cid = conn["id"]
        if only is not None and cid != only:
            continue
        sender, receiver = conn["from"]["instance"], conn["to"]["instance"]
        to_ep = f"{receiver}.{conn['to']['port']}"
        path = bpaths.get(cid, dpath)
        hint = (f"bind '{cid}' to local_queue: the handler then runs in the execution context of "
                f"'{to_ep}', one event after the other")
        lead = (f"connection '{cid}' is bound to 'direct', which calls the handler of '{to_ep}' in the thread "
                f"of the sender '{sender}', not in the receiver's own execution context")

        r_impl = placed[receiver]["impl"]
        s_impl = placed[sender]["impl"]
        timers = [t["id"] for t in r_impl.get("timers", [])]
        if timers:
            diags.error("E-LINK-04", path,
                        f"{lead}; '{receiver}' also runs its timer{'s' if len(timers) > 1 else ''} "
                        f"{', '.join(repr(t) for t in timers)} in its own context, so two threads would work on "
                        f"the state of '{receiver}' at the same time", hint)
        inputs = [c for c in connections if c["to"]["instance"] == receiver]
        queued = [f"'{c['id']}' ({c['transport']['id']})" for c in inputs if c["transport"]["id"] != "direct"]
        if queued:
            diags.error("E-LINK-04", path,
                        f"{lead}; other inputs of '{receiver}' are queued to its own context "
                        f"({', '.join(queued)}), so two threads would work on the state of '{receiver}' at the "
                        "same time", f"{hint}, or bind every connection into '{receiver}' to direct")
        senders = sorted({c["from"]["instance"] for c in inputs if c["transport"]["id"] == "direct"})
        if len(senders) > 1:
            diags.error("E-LINK-04", path,
                        f"{lead}; '{receiver}' is called this way by {len(senders)} instances "
                        f"({', '.join(senders)}), each from its own thread, so their calls can overlap", hint)
        n_ctx = len(s_impl.get("contexts", []))
        if n_ctx != 1:
            diags.error("E-LINK-04", path,
                        f"{lead}; implementation '{s_impl['id']}' of '{sender}' has {n_ctx} execution contexts, "
                        f"so calls into '{receiver}' can arrive from more than one thread", hint)

        chain = [sender, receiver] if sender == receiver else None
        if chain is None:
            back = call_chain(receiver, sender)
            chain = [sender] + back if back else None
        if chain:
            diags.error("E-LINK-05", path,
                        f"connection '{cid}' is bound to 'direct' and is part of a cycle of direct calls "
                        f"({' -> '.join(chain)}): a handler of '{sender}' would run nested inside a send that "
                        f"'{sender}' has not finished, with the message buffers of that send still on loan",
                        f"bind at least one connection of the cycle to local_queue (for example '{cid}')")


def direct_diagnostics(model: dict, deployment_id: str, transports: dict[str, str] | None = None,
                       only: str | None = None) -> Diagnostics:
    """E-LINK-04 and E-LINK-05 of one deployment, from the model alone (no board pack).

    For callers that judge a binding before the model resolves (the Studio's transport options,
    the agent's checks): `transports` overrides the transport of single connections, so
    ``direct_diagnostics(model, dep, {"c1": "direct"}, only="c1")`` answers "may c1 be direct,
    with every other connection bound as it is". `only` keeps the diagnostics of one connection.
    Placements and bindings that do not resolve are left out; the resolver reports those.
    """
    diags = Diagnostics()
    dep_index = next((i for i, d in enumerate(model.get("deployments", [])) if d.get("id") == deployment_id), None)
    if dep_index is None:
        return diags
    dep = model["deployments"][dep_index]
    dpath = f"/deployments/{dep_index}"
    components = {c["id"]: c for c in model.get("components", [])}
    instances = {i["id"]: i for i in model.get("assembly", {}).get("instances", [])}
    placed: dict[str, dict] = {}
    for placement in dep.get("placements", []):
        comp = components.get(instances.get(placement.get("instance"), {}).get("component"))
        impl = next((i for i in (comp or {}).get("implementations", []) if i["id"] == placement.get("implementation")), None)
        if impl is not None and placement["instance"] not in placed:
            placed[placement["instance"]] = {"impl": impl,
                                             "process": (placement.get("domain"), placement.get("process"))}
    bound = {b.get("connection"): b.get("transport") for b in reversed(dep.get("bindings", []))}
    bound.update(transports or {})
    connections = []
    for conn in model.get("assembly", {}).get("connections", []):
        (f_inst, _, f_port), (t_inst, _, t_port) = conn["from"].partition("."), conn["to"].partition(".")
        if conn["id"] in bound and f_inst in placed and t_inst in placed:
            connections.append({"id": conn["id"], "transport": {"id": bound[conn["id"]]},
                                "from": {"instance": f_inst, "port": f_port}, "to": {"instance": t_inst, "port": t_port}})
    _direct_rules(dpath, placed, connections, _binding_paths(dep, dpath), diags, only)
    return diags


# --------------------------------------------------------------------------- processes

def _process_rules(dep: dict, dpath: str, placed: dict, connections: list[dict], ppaths: dict, bpaths: dict,
                   diags: Diagnostics) -> None:
    by_process: dict[str, list[str]] = {}
    for inst_id, p in placed.items():
        by_process.setdefault(p["process"], []).append(inst_id)

    # E-DEP-07: one process links one implementation of a component (the generated library and the
    # user file of a component define the same function names in every implementation).
    for pid, members in by_process.items():
        chosen: dict[str, tuple[str, str]] = {}
        for inst_id in members:
            comp_id = placed[inst_id].get("component")
            impl_id = placed[inst_id]["impl"]["id"]
            first = chosen.setdefault(comp_id, (impl_id, inst_id))
            if first[0] != impl_id:
                diags.error("E-DEP-07", ppaths.get(inst_id, dpath),
                            f"process '{pid}' would hold implementation '{first[0]}' (instance '{first[1]}') and "
                            f"implementation '{impl_id}' (instance '{inst_id}') of component '{comp_id}'; one "
                            "process can link only one implementation of a component",
                            "use the same implementation for both instances, or place one of them in another "
                            "process with \"process\" in its placement")

    # E-LINK-06: the receiving side polls a link between processes every poll_us microseconds.
    for conn in connections:
        if conn["scope"] == "intra_process":
            continue
        config = conn["transport"].get("config") or {}
        if "poll_us" not in config:
            continue
        ends = (placed[conn["from"]["instance"]], placed[conn["to"]["instance"]])
        if not any(p["domain"]["kind"] in SOFTWARE_KINDS for p in ends):
            continue
        value = config["poll_us"]
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            path = bpaths.get(conn["id"], dpath)
            diags.error("E-LINK-06", f"{path}/config/poll_us" if path != dpath else path,
                        f"transport config 'poll_us' of connection '{conn['id']}' is {value!r}; it is the polling "
                        "period of the receiving side in microseconds and must be a whole number of at least 1")

    # W-DEP-01: an FPGA-only deployment generates RTL and documents but has no software to build.
    if placed and not any(p["domain"]["kind"] in SOFTWARE_KINDS for p in placed.values()):
        diags.warning("W-DEP-01", dpath,
                      f"deployment '{dep['id']}' places no instance on a Linux or RTOS domain: 'wf generate' "
                      "writes the FPGA sources, the register maps and the documents, but there is no software "
                      "process, so 'wf build', 'wf run' and 'wf test' have nothing to build or start",
                      "place at least one software instance in this deployment to build and run it, or use the "
                      "generated files under gen/fpga with your FPGA tools")


# --------------------------------------------------------------------------- FPGA limits

def _fpga_rules(model: dict, dep: dict, dpath: str, pack: dict, placed: dict, connections: list[dict],
                ppaths: dict, bpaths: dict, diags: Diagnostics) -> None:
    fpga_instances = [i for i, p in placed.items() if p["domain"]["kind"] == "fpga"]
    if not fpga_instances:
        return
    fpga = pack.get("fpga") or {}
    missing = [key for key in _FPGA_PACK_KEYS if key not in fpga]
    if missing:
        diags.error("E-FPGA-01", dpath,
                    f"deployment '{dep['id']}' places {len(fpga_instances)} instance(s) on the FPGA of board "
                    f"'{pack['id']}', but the board pack does not define "
                    f"{' and '.join('fpga.' + key for key in missing)}; the FPGA backend needs both to size the "
                    "register blocks and the stream ports", "add the missing value to the board pack")

    processes: dict[str, str] = {}
    for inst_id in fpga_instances:
        processes.setdefault(placed[inst_id]["process"], inst_id)
    if len(processes) > 1:
        first = next(iter(processes))
        for inst_id in fpga_instances:
            if placed[inst_id]["process"] != first:
                diags.error("E-FPGA-02", ppaths.get(inst_id, dpath),
                            f"FPGA instance '{inst_id}' is placed in process '{placed[inst_id]['process']}', but "
                            f"instance '{processes[first]}' is in process '{first}'; one deployment has one "
                            "programmable-logic top level, so every FPGA instance belongs to the same process",
                            f"remove \"process\" from the FPGA placements, or name '{first}' in all of them")

    if "axi_lite_addr_bits" in fpga:
        addr_bits = int(fpga["axi_lite_addr_bits"])
        components = {c["id"]: c for c in model["components"]}
        reported: set[str] = set()
        for inst_id in fpga_instances:
            comp_id = placed[inst_id].get("component")
            comp = components.get(comp_id)
            if comp is None or comp_id in reported:
                continue
            span = _FPGA_PROP_BASE + sum(_FPGA_REG_BYTES * (2 if prop["type"] in _FPGA_WIDE else 1)
                                         for prop in comp["properties"])
            if span > (1 << addr_bits):
                reported.add(comp_id)
                diags.error("E-FPGA-03", ppaths.get(inst_id, dpath),
                            f"component '{comp_id}' has {len(comp['properties'])} properties; its register map "
                            f"needs {span} bytes, but board '{pack['id']}' gives each AXI4-Lite slave "
                            f"{1 << addr_bits} bytes (fpga.axi_lite_addr_bits = {addr_bits})",
                            "remove properties from the component or split it into several components")

    fpga_set = set(fpga_instances)
    into: dict[str, list[str]] = {}
    for conn in connections:
        if conn["to"]["instance"] in fpga_set:
            into.setdefault(f"{conn['to']['instance']}.{conn['to']['port']}", []).append(conn["id"])
    for endpoint, ids in into.items():
        for cid in ids[1:]:
            diags.error("E-FPGA-04", bpaths.get(cid, dpath),
                        f"provides port '{endpoint}' of an FPGA instance has {len(ids)} connections "
                        f"({', '.join(ids)}); an AXI4-Stream input takes one source, and the FPGA backend does "
                        "not generate a stream merger",
                        "add a component that merges the streams, or send them through one software port")


# --------------------------------------------------------------------------- affinity

def _affinity_rules(pack: dict, placed: dict, ppaths: dict, dpath: str, diags: Diagnostics) -> None:
    for inst_id, p in placed.items():
        domain = p["domain"]
        cores = domain.get("cores")
        if domain["kind"] not in SOFTWARE_KINDS or not isinstance(cores, int) or isinstance(cores, bool) or cores < 1:
            continue                    # the pack does not say how many CPUs the domain has
        for ctx in p["impl"].get("contexts", []):
            bad = sorted({cpu for cpu in ctx.get("affinity", []) if isinstance(cpu, int) and cpu >= cores})
            if bad:
                have = "CPU 0 only" if cores == 1 else f"CPUs 0 to {cores - 1}"
                diags.warning("W-EXEC-01", ppaths.get(inst_id, dpath),
                              f"context '{ctx['id']}' of instance '{inst_id}' asks for CPU "
                              f"{', '.join(str(cpu) for cpu in bad)}, but domain '{domain['id']}' of board "
                              f"'{pack['id']}' has {have}; the runtime sets affinity as best effort, so the "
                              "thread would run without the requested pinning",
                              f"use CPU numbers below {cores} in 'affinity' of implementation '{p['impl']['id']}'")


# --------------------------------------------------------------------------- entry point

def check_deployment(model: dict, dep: dict, dpath: str, pack: dict, placed: dict, connections: list[dict],
                     diags: Diagnostics) -> None:
    """Rules of one deployment. `placed` maps instance id to {"domain", "impl", "process"} as the
    resolver built it; `connections` are the resolved connections of the IR (those whose binding
    was accepted so far)."""
    instances = {i["id"]: i for i in model["assembly"]["instances"]}
    placed = {inst_id: {**p, "component": instances.get(inst_id, {}).get("component")}
              for inst_id, p in placed.items()}
    connections = [c for c in connections
                   if c["from"]["instance"] in placed and c["to"]["instance"] in placed]
    bpaths = _binding_paths(dep, dpath)
    ppaths = _placement_paths(dep, dpath)
    _direct_rules(dpath, placed, connections, bpaths, diags)
    _process_rules(dep, dpath, placed, connections, ppaths, bpaths, diags)
    _fpga_rules(model, dep, dpath, pack, placed, connections, ppaths, bpaths, diags)
    _affinity_rules(pack, placed, ppaths, dpath, diags)
    rules_names.check_deployment_names(model, dep, dpath, placed, connections, ppaths, diags)
    rules_baremetal.check(dep, dpath, placed, connections, diags)   # BAREMETAL hook: E-BM-01..03
    rules_xcvr.check(model, dep, dpath, pack, placed, ppaths, diags)   # WINNF-XCVR2 hook: E-XCVR-01, I-XCVR-01


__all__ = ["check_deployment", "direct_diagnostics"]
