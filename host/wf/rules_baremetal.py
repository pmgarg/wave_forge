"""Deployment rules for bare-metal domains (review finding M6, plan item REQ-02).

A process on a domain of kind ``baremetal`` runs on the bare-metal executive of the runtime
(runtime/platform/baremetal): one core, no operating system, no threads. Its execution contexts
are cooperative run-to-completion tasks of one superloop, picked by priority, and they share one
stack. ``check_deployment`` in wf.rules_deploy calls ``check`` once per deployment; everything
here only adds diagnostics.

Rules
  E-BM-01  more than one context of a bare-metal process needs blocking (``"blocking": true``):
           with one stack, a wait inside a handler runs the other tasks nested above it, and a
           second waiting context could only resume after the first one's wait returned
  E-BM-02  CPU affinity of a bare-metal process that spans more than one core: the executive
           runs on exactly one core
  E-BM-03  a connection of a bare-metal process bound to a transport the bare-metal runtime does
           not have (it has direct and local_queue inside the process and shm_ring between
           processes; no sockets, no RPMsg/OpenAMP, no AXI bridge)
"""
from __future__ import annotations

from wf.diagnostics import Diagnostics

KIND = "baremetal"
SUPPORTED_TRANSPORTS = ("direct", "local_queue", "shm_ring")


def _paths(dep: dict, dpath: str, key: str, field: str) -> dict[str, str]:
    paths: dict[str, str] = {}
    for index, item in enumerate(dep.get(key, [])):
        paths.setdefault(item.get(field), f"{dpath}/{key}/{index}")
    return paths


def check(dep: dict, dpath: str, placed: dict, connections: list[dict], diags: Diagnostics) -> None:
    bm = {inst_id: p for inst_id, p in placed.items() if p["domain"]["kind"] == KIND}
    if not bm:
        return
    ppaths = _paths(dep, dpath, "placements", "instance")
    bpaths = _paths(dep, dpath, "bindings", "connection")
    by_process: dict[str, list[str]] = {}
    for inst_id, p in bm.items():
        by_process.setdefault(p["process"], []).append(inst_id)

    for pid, members in sorted(by_process.items()):
        members.sort()
        domain = bm[members[0]]["domain"]["id"]

        # E-BM-01 -------------------------------------------------------------------------
        blocking = [(inst_id, ctx["id"]) for inst_id in members
                    for ctx in bm[inst_id]["impl"].get("contexts", []) if ctx.get("blocking") is True]
        if len(blocking) > 1:
            names = ", ".join(f"'{i}.{c}'" for i, c in blocking)
            for inst_id, ctx_id in blocking[1:]:
                diags.error("E-BM-01", ppaths.get(inst_id, dpath),
                            f"process '{pid}' on bare-metal domain '{domain}' has {len(blocking)} contexts that need "
                            f"blocking ({names}); the bare-metal executive has one stack and no threads, so only one "
                            f"context may wait inside a handler: context '{inst_id}.{ctx_id}' could not resume until "
                            "the other wait returned",
                            "keep \"blocking\": true on one context and make the others run to completion (no "
                            "wf_sleep_us, no busy wait in their handlers), or place the instance on an rtos or "
                            "linux domain")

        # E-BM-02 -------------------------------------------------------------------------
        cpus: dict[int, str] = {}
        for inst_id in members:
            for ctx in bm[inst_id]["impl"].get("contexts", []):
                for cpu in ctx.get("affinity", []):
                    if isinstance(cpu, int) and not isinstance(cpu, bool):
                        cpus.setdefault(cpu, f"{inst_id}.{ctx['id']}")
        if len(cpus) > 1:
            listed = ", ".join(f"CPU {cpu} ('{where}')" for cpu, where in sorted(cpus.items()))
            for inst_id in members:
                spans = [ctx["id"] for ctx in bm[inst_id]["impl"].get("contexts", []) if ctx.get("affinity")]
                if not spans:
                    continue
                diags.error("E-BM-02", ppaths.get(inst_id, dpath),
                            f"process '{pid}' on bare-metal domain '{domain}' asks for an affinity across cores "
                            f"({listed}); the bare-metal executive is one superloop on one core and cannot spread "
                            "contexts over CPUs",
                            f"remove 'affinity' from the contexts of implementation '{bm[inst_id]['impl']['id']}', "
                            "or name one CPU only; use one bare-metal domain (and process) per core")

    # E-BM-03 -----------------------------------------------------------------------------
    for conn in connections:
        ends = [conn["from"]["instance"], conn["to"]["instance"]]
        here = [i for i in ends if i in bm]
        tid = conn["transport"]["id"]
        if not here or tid in SUPPORTED_TRANSPORTS:
            continue
        inst_id = here[0]
        diags.error("E-BM-03", bpaths.get(conn["id"], dpath),
                    f"connection '{conn['id']}' is bound to '{tid}', but instance '{inst_id}' runs on bare-metal "
                    f"domain '{bm[inst_id]['domain']['id']}', whose runtime has no '{tid}' transport (it has "
                    f"{', '.join(SUPPORTED_TRANSPORTS)})",
                    "bind the connection to shm_ring between processes, or to local_queue or direct inside "
                    "the bare-metal process")


__all__ = ["check", "KIND", "SUPPORTED_TRANSPORTS"]
