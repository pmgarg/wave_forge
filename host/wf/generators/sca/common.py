"""Shared naming rules and the analysed view of the IR used by the SCA backend.

Everything here is a pure function of the IR.
"""
from __future__ import annotations

import uuid

# Fixed namespace for every identifier this backend derives (uuid5, so the same model
# always gets the same identifiers).
WF_SCA_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "urn:waveforge:sca:0.2")

# Model scalar -> (SCA simple property type, IDL type, C++ PropertyType enumerator, C++ value member, C++ type).
# i8 has no direct SCA simple type: `octet` is unsigned and `char` is a character, not an
# integer, so i8 is carried as `short` with a range of -128..127 in the properties descriptor.
SCALARS = {
    "u8": ("octet", "octet", "OCTET", "octet_value", "std::uint8_t"),
    "u16": ("ushort", "unsigned short", "USHORT", "ushort_value", "std::uint16_t"),
    "u32": ("ulong", "unsigned long", "ULONG", "ulong_value", "std::uint32_t"),
    "u64": ("ulonglong", "unsigned long long", "ULONGLONG", "ulonglong_value", "std::uint64_t"),
    "i8": ("short", "short", "INT8", "int8_value", "std::int8_t"),
    "i16": ("short", "short", "SHORT", "short_value", "std::int16_t"),
    "i32": ("long", "long", "LONG", "long_value", "std::int32_t"),
    "i64": ("longlong", "long long", "LONGLONG", "longlong_value", "std::int64_t"),
    "bool": ("boolean", "boolean", "BOOLEAN", "boolean_value", "bool"),
    "f32": ("float", "float", "FLOAT", "float_value", "float"),
    "f64": ("double", "double", "DOUBLE", "double_value", "double"),
}

# The component interfaces the WaveForge runtime realises through wf_component_ops and
# wf_component (runtime/include/wf/wf.h). Order is the order used in every output.
CF_SUPPORTED = (
    ("ComponentIdentifier", "IDL:CF/ComponentIdentifier:1.0"),
    ("LifeCycle", "IDL:CF/LifeCycle:1.0"),
    ("ControllableInterface", "IDL:CF/ControllableInterface:1.0"),
    ("PropertySet", "IDL:CF/PropertySet:1.0"),
    ("TestableInterface", "IDL:CF/TestableInterface:1.0"),
)
# Offered by the generated C++ adapter only; port wiring is static in the runtime.
CF_PORT_ACCESSOR = ("PortAccessor", "IDL:CF/PortAccessor:1.0")

COMPONENT_TYPE = {"application": "resource", "device": "device", "service": "service"}
OS_NAMES = {"linux": "Linux", "freertos": "FreeRTOS", "zephyr": "Zephyr"}
LANGUAGE_NAMES = {"c": "C", "cpp": "C++"}
# Connection class -> SCD porttype. The descriptor knows data, control, responses and test;
# the model's "event" class has no counterpart and is carried as control.
PORT_TYPES = {"data": "data", "control": "control", "event": "control"}

EXTERNAL_DEVICE_MANAGER_SPD = "EXTERNAL_core_framework_DeviceManager.spd.xml"
EXTERNAL_DOMAIN_MANAGER_NAME = "EXTERNAL_core_framework/DomainManager"

STATUS_LINE = ("SCA-targeting output, written from knowledge of the SCA 4.1 specification. "
               "NOT validated against the official SCA 4.1 DTDs, IDL or requirement list, "
               "which could not be obtained when this generator was written.")


def dce(*parts: str) -> str:
    """Deterministic DCE-style identifier for a model element."""
    return "DCE:" + str(uuid.uuid5(WF_SCA_NAMESPACE, "/".join(parts)))


def repid_version(version: str | None) -> str:
    """IDL repository ids carry major.minor only; the model's patch number is dropped."""
    parts = (version or "1.0.0").split(".")
    return f"{parts[0]}.{parts[1] if len(parts) > 1 else '0'}"


def format_value(ptype: str, value) -> str:
    if ptype == "bool":
        return "true" if value else "false"
    if ptype in ("f32", "f64"):
        return repr(float(value))
    return str(int(value))


def md(text) -> str:
    """Text made safe for a Markdown table cell."""
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def md_table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(md(c) if md(c) != "" else "-" for c in row) + " |")
    return lines


class View:
    """The IR plus the placement decisions the SCA output is built on."""

    def __init__(self, ir: dict):
        self.ir = ir
        self.model = ir["model_id"]
        self.deployment = ir["deployment"]
        self.board = ir["board"]["id"]
        self.standard = ir.get("standard", {})
        self.domains = {d["id"]: d for d in ir["domains"]}
        self.domain_order = [d["id"] for d in ir["domains"]]
        self.processes = {p["id"]: p for p in ir["processes"]}
        self.instances = {i["id"]: i for i in ir["instances"]}
        self.components = {c["id"]: c for c in ir["components"]}
        self.interfaces = {i["id"]: i for i in ir["interfaces"]}
        self.messages = {m["id"]: m for m in ir["messages"]}
        self.connections = list(ir["connections"])

        self.host_domain: dict[str, str | None] = {}
        self.host_process: dict[str, str | None] = {}
        for inst in ir["instances"]:
            self.host_domain[inst["id"]], self.host_process[inst["id"]] = self._host_of(inst)

        # Where each instance is placed: "sad" or the id of the CPU domain whose DCD holds it.
        self.placed_in: dict[str, str | None] = {}
        for inst in ir["instances"]:
            if inst["kind"] == "application":
                self.placed_in[inst["id"]] = "sad"
            else:
                self.placed_in[inst["id"]] = self.host_domain[inst["id"]]
        self.sad_instances = [i for i in ir["instances"] if self.placed_in[i["id"]] == "sad"]
        self.dcd_domains = [d for d in self.domain_order
                            if any(self.placed_in[i["id"]] == d for i in ir["instances"])]
        self.unplaced = [i["id"] for i in ir["instances"] if self.placed_in[i["id"]] is None]
        self.has_sad = bool(self.sad_instances)

        # Which descriptor carries each connection.
        self.conn_doc: dict[str, str | None] = {}
        for conn in self.connections:
            f, t = conn["from"]["instance"], conn["to"]["instance"]
            if "sad" in (self.placed_in[f], self.placed_in[t]):
                self.conn_doc[conn["id"]] = "sad"
            else:
                self.conn_doc[conn["id"]] = self.placed_in[f] or self.placed_in[t]

    # -- placement -----------------------------------------------------------
    def is_fpga(self, inst: dict) -> bool:
        return inst["target_kind"] == "fpga"

    def _host_of(self, inst: dict) -> tuple[str | None, str | None]:
        """CPU domain and process that represent an instance towards SCA.

        A software instance is represented where it runs. An FPGA instance is represented
        by a proxy on the first CPU domain (board order) it has a connection with, or on the
        first CPU domain of the board when it has none.
        """
        if not self.is_fpga(inst):
            return inst["domain"], inst["process"]
        peers: list[tuple[str, str]] = []
        for conn in self.connections:
            for mine, other in (("from", "to"), ("to", "from")):
                if conn[mine]["instance"] == inst["id"]:
                    dom = conn[other]["domain"]
                    if self.domains[dom]["kind"] != "fpga":
                        peers.append((dom, conn[other]["process"]))
        cpu_domains = [d for d in self.domain_order if self.domains[d]["kind"] != "fpga"]
        for dom in cpu_domains:
            for peer_dom, peer_proc in peers:
                if peer_dom == dom:
                    return dom, peer_proc
        if cpu_domains:
            procs = self.domains[cpu_domains[0]].get("processes", [])
            return cpu_domains[0], (procs[0] if procs else None)
        return None, None

    # -- names ---------------------------------------------------------------
    def softpkg_id(self, component: str) -> str:
        return dce(self.model, "component", component)

    def implementation_id(self, component: str, impl: str, domain: str, process: str) -> str:
        return dce(self.model, "component", component, "implementation", impl, self.board, domain, process)

    def instance_uuid(self, instance: str) -> str:
        return dce(self.model, "instance", instance)

    def sad_id(self) -> str:
        return dce(self.model, "assembly", self.deployment)

    def dcd_id(self, domain: str) -> str:
        return dce(self.model, "deviceconfiguration", self.deployment, self.board, domain)

    def collocation_id(self, domain: str) -> str:
        return dce(self.model, "hostcollocation", self.deployment, self.board, domain)

    def registration_name(self, instance: str) -> str:
        """Name under which a platform (device or service) instance is looked up."""
        return f"{self.model}/{instance}"

    def interface_repid(self, interface: str) -> str:
        return f"IDL:{self.model}/{interface}:{repid_version(self.interfaces[interface].get('version'))}"

    def component_repid(self, component: str) -> str:
        return f"IDL:{self.model}/Components/{component}:1.0"

    @staticmethod
    def executable(process: str | None) -> str:
        return f"wf_{process}" if process else "UNRESOLVED_no_cpu_side_process"

    def spd_name(self, component: str) -> str:
        return f"{component}.spd.xml"

    def scd_name(self, component: str) -> str:
        return f"{component}.scd.xml"

    def prf_name(self, component: str) -> str:
        return f"{component}.prf.xml"

    def sad_name(self) -> str:
        return f"{self.model}.sad.xml"

    def dcd_name(self, domain: str) -> str:
        return f"{self.board}_{domain}.dcd.xml"

    # -- derived facts -------------------------------------------------------
    def instances_of(self, component: str) -> list[dict]:
        return [i for i in self.ir["instances"] if i["component"] == component]

    def software_components(self) -> list[dict]:
        """Component definitions with at least one instance that runs as software."""
        return [c for c in self.ir["components"]
                if any(not self.is_fpga(i) for i in self.instances_of(c["id"]))]

    def implementations_of(self, component: str) -> list[dict]:
        """One record per distinct (implementation, host domain, host process) in use."""
        seen: dict[tuple, dict] = {}
        for inst in self.instances_of(component):
            dom, proc = self.host_domain[inst["id"]], self.host_process[inst["id"]]
            key = (inst["implementation"], dom, proc)
            rec = seen.setdefault(key, {
                "impl": inst["implementation"], "domain": dom, "process": proc,
                "language": inst["language"], "target_kind": inst["target_kind"],
                "memory_profile": inst["memory_profile"], "fpga_domain": inst["domain"] if self.is_fpga(inst) else None,
                "instances": []})
            rec["instances"].append(inst["id"])
        return list(seen.values())

    def port_types(self, component: str, port: str) -> list[str]:
        classes = set()
        for conn in self.connections:
            for side in ("from", "to"):
                end = conn[side]
                if end["port"] == port and self.instances[end["instance"]]["component"] == component:
                    classes.add(PORT_TYPES.get(conn["class"], "control"))
        return sorted(classes)

    def overrides(self, inst: dict) -> list[dict]:
        """Read-write properties whose instance value differs from the component default."""
        defaults = {p["id"]: p["default"] for p in self.components[inst["component"]]["properties"]}
        return [p for p in inst["properties"]
                if p["access"] == "readwrite" and p["value"] != defaults.get(p["id"])]

    def standard_text(self) -> str:
        std = self.standard
        return (f"{std.get('name', 'not stated')} {std.get('version', '(version not stated)')}, "
                f"profile {std.get('profile', 'not stated')}")
