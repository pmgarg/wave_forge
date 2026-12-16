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
  E-BM-03  a connection of a bare-metal process bound to a transport the bare-metal platform does
           not have: unix_socket (needs the socket layer of an operating system) and rpmsg (needs
           OpenAMP with libmetal and an inter-processor-interrupt driver, which the bare-metal port
           layer does not include). It has direct and local_queue inside the process, shm_ring
           between processes and axi_lite / axi_stream to the programmable logic
  E-BM-04  more tasks in a bare-metal process than the executive's static task table holds
           (its contexts plus the generated wf_io poller when the process receives from another)
  I-BM-01  the contexts of a bare-metal process share one stack: their stack_bytes are not
           per-context stacks; the main stack must hold the deepest handler and nested waits
"""
from __future__ import annotations

from wf.diagnostics import Diagnostics

KIND = "baremetal"
SUPPORTED_TRANSPORTS = ("direct", "local_queue", "shm_ring", "axi_lite", "axi_stream")
UNSUPPORTED_WHY = {
    "unix_socket": "needs the socket layer of an operating system",
    "rpmsg": "needs OpenAMP with libmetal and an inter-processor-interrupt driver, which the bare-metal port "
             "layer does not include",
}
#: WF_BM_MAX_TASKS of runtime/platform/baremetal/wf_bm_port.h
MAX_TASKS = 64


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

        # E-BM-04 and I-BM-01 ---------------------------------------------------------------
        contexts = [(inst_id, ctx) for inst_id in members for ctx in bm[inst_id]["impl"].get("contexts", [])]
        receives = any(c["to"]["instance"] in members and c["from"]["instance"] not in members
                       and c["scope"] != "intra_process" for c in connections)
        tasks = len(contexts) + (1 if receives else 0)
        if tasks > MAX_TASKS:
            diags.error("E-BM-04", ppaths.get(members[0], dpath),
                        f"process '{pid}' on bare-metal domain '{domain}' needs {tasks} tasks ({len(contexts)} "
                        f"contexts{' and the wf_io poller of its incoming links' if receives else ''}), but the "
                        f"executive's static task table holds {MAX_TASKS}",
                        "merge contexts (one context per component is usual on bare metal), or split the "
                        "instances over two bare-metal processes or domains")
        if contexts:
            largest = max(ctx["stack_bytes"] for _, ctx in contexts)
            diags.info("I-BM-01", ppaths.get(members[0], dpath),
                       f"process '{pid}' on bare-metal domain '{domain}': its {len(contexts)} context(s) run as "
                       "cooperative run-to-completion tasks on one stack; stack_bytes is not a stack per context. "
                       f"Size the main stack of the image for the largest context ({largest} bytes) plus the "
                       "handlers that run nested in a blocking context's waits")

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
                    f"domain '{bm[inst_id]['domain']['id']}': '{tid}' "
                    f"{UNSUPPORTED_WHY.get(tid, 'is not a transport of the bare-metal platform')} (it has "
                    f"{', '.join(SUPPORTED_TRANSPORTS)})",
                    "bind the connection to shm_ring between processes (axi_stream to the FPGA), or to "
                    "local_queue or direct inside the bare-metal process")


__all__ = ["check", "KIND", "SUPPORTED_TRANSPORTS", "UNSUPPORTED_WHY", "MAX_TASKS"]
