"""Deployment data of the domain profile (review 06, WP-D), worked out once from the IR.

The SPD (code stacksize / priority, dependency, usesdevice), the SAD (coreaffinity,
deploymentdependencies) and the framework facade's compiled-in plan tables all take their
values from the functions here, so that the descriptors and the tables cannot disagree. The
generated deployment plan verifier checks that they still agree after generation.
"""
from __future__ import annotations

from wf.generators.sca.common import OS_NAMES, View

# Allocation property ids of SCA 4.1 Appendix D-1 Attachment 1 (D-1.6 os_name, D-1.7 processor_name),
# both of action "eq". Only the ids are used here.
OS_NAME_ID = "DCE:80BF17F0-6C7F-11d4-A226-0050DA314CD6"
PROCESSOR_NAME_ID = "DCE:9B445600-6C7F-11d4-A226-0050DA314CD6"
MATCH_NAMES = {OS_NAME_ID: "os_name", PROCESSOR_NAME_ID: "processor_name"}

INTEGER_TYPES = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64")
# Capacity one application component instance asks of each integer allocation property of a device
# it is connected to. The model has no field for it; the amount is the same one the facade
# allocated before the descriptors stated it.
UNITS_PER_USER = 1


def _kinds(prop: dict) -> list[str]:
    kinds = prop.get("kinds")
    if kinds:
        return list(kinds)
    return ["configure", "query"] if prop.get("access") == "readwrite" else ["query"]


def capacity_properties(component: dict) -> list[dict]:
    """Integer allocation-kind properties of a device: the capacities it manages (action external)."""
    return [p for p in component.get("properties", []) if "allocation" in _kinds(p) and p["type"] in INTEGER_TYPES]


# SCA-FINAL (S-06): the runtime's built-in capacity (WF_USERS_CAPACITY_ID in wf/wf.h) of a device without
# an integer allocation property of its own: the distinct component instances connected to the device
# instance. The PRF declares it so that usesdevice can name it; the runtime allocates it.
USERS_CAPACITY_ID = "wf.users"
USERS_CAPACITY = {"id": USERS_CAPACITY_ID, "type": "u32", "access": "readonly", "kinds": ["allocation", "query"],
                  "builtin": True,
                  "description": "Built-in capacity of the device (no integer allocation property of its own): "
                                 "the number of component instances the assembly connects to this device "
                                 "instance. Each connected application component instance asks one unit."}
# SCA-LAST: the amount of the built-in users capacity allocated now. Both are query-only properties of the
# device (readonly, kind configure): query returns the total (wf.users) and what is allocated.
USERS_ALLOCATED = {"id": USERS_CAPACITY_ID + ".allocated", "type": "u32", "access": "readonly",
                   "kinds": ["query"], "builtin": True,
                   "description": "Units of the built-in capacity wf.users allocated now (allocateCapacity minus "
                                  "deallocateCapacity); query only."}


def device_capacities(component: dict) -> list[dict]:
    """The capacities a usesdevice can name: the device's own integer allocation properties, else the
    runtime's built-in users capacity. Empty for anything that is not a device."""
    if component.get("kind") != "device":
        return []
    return capacity_properties(component) or [USERS_CAPACITY]


def users_of(view: View, device_instance: str) -> list[str]:
    """Distinct instances connected to a device instance: the total of its built-in users capacity."""
    out: list[str] = []
    for conn in view.connections:
        for mine, other in (("from", "to"), ("to", "from")):
            peer = conn[other]["instance"]
            if conn[mine]["instance"] == device_instance and peer != device_instance and peer not in out:
                out.append(peer)
    return out


# ----------------------------------------------------------------------------- execution data
def execution(contexts: list[dict] | None) -> dict | None:
    """SPD code stacksize / priority and SAD coreaffinity from the execution contexts of an implementation.

    One component can have several contexts (threads); the SPD has one value of each. stacksize is the
    largest stack, priority the highest priority, cores the union of the contexts' affinity (empty when
    no context is pinned). None when the implementation has no context (FPGA logic)."""
    if not contexts:
        return None
    cores = sorted({int(c) for ctx in contexts for c in (ctx.get("affinity") or [])})
    return {"stacksize": max(int(c["stack_bytes"]) for c in contexts),
            "priority": max(int(c["priority"]) for c in contexts),
            "cores": cores,
            "contexts": [(c["id"], int(c["stack_bytes"]), int(c["priority"]), list(c.get("affinity") or []))
                         for c in contexts]}


def instance_execution(view: View, instance: str) -> dict | None:
    inst = view.instances[instance]
    if view.is_fpga(inst):
        return None
    return execution(inst.get("contexts"))


# ----------------------------------------------------------------------------- matching (SCA68)
def domain_match_values(view: View, domain: str | None) -> list[tuple[str, str]]:
    """(allocation property id, value) an executable device of `domain` provides: os_name, processor_name."""
    dom = view.domains.get(domain) if domain else None
    if not dom or dom["kind"] == "fpga":
        return []
    out = []
    if dom.get("os", "none") != "none":
        out.append((OS_NAME_ID, OS_NAMES.get(dom["os"], dom["os"])))
    arch = dom.get("arch")
    if arch and arch != "host":
        out.append((PROCESSOR_NAME_ID, arch))
    return out


# ----------------------------------------------------------------------------- capacity (SCA71)
def device_requirements(view: View) -> list[dict]:
    """One row per (application instance, device instance it is connected to, capacity property).

    Rows are in a stable order: application instance, device instance, property order of the device."""
    users: dict[tuple[str, str], None] = {}
    for conn in view.connections:
        for mine, other in (("from", "to"), ("to", "from")):
            a = view.instances[conn[mine]["instance"]]
            b = view.instances[conn[other]["instance"]]
            if a["kind"] == "application" and b["kind"] == "device":
                users.setdefault((a["id"], b["id"]), None)
    rows = []
    for app, dev in sorted(users):
        device = view.instances[dev]
        for prop in device_capacities(view.components[device["component"]]):   # SCA-FINAL: or wf.users
            rows.append({"component": app, "app_component": view.instances[app]["component"],
                         "device": dev, "device_component": device["component"], "property": prop["id"],
                         "type": prop["type"], "amount": UNITS_PER_USER, "uses_id": f"uses.{dev}"})
    return rows


def requirements_of_component(view: View, component: str) -> dict[str, list[tuple[str, int]]]:
    """usesdevice propertyrefs of an application component: device instance -> [(property, amount)].

    The amount is per instance; every instance of the component that uses the device asks the same."""
    out: dict[str, list[tuple[str, int]]] = {}
    for row in device_requirements(view):
        if row["app_component"] == component:
            entry = out.setdefault(row["device"], [])
            if (row["property"], row["amount"]) not in entry:
                entry.append((row["property"], row["amount"]))
    return out


def device_has_capacity(view: View, device_instance: str) -> bool:
    inst = view.instances[device_instance]
    return bool(device_capacities(view.components[inst["component"]]))   # SCA-FINAL: every device has one
