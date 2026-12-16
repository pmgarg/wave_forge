"""Shared naming rules and the analysed view of the IR used by the SCA backend.

Everything here is a pure function of the IR.
"""
from __future__ import annotations

import re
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

# SCA simple types of the properties descriptor (properties.4.1.dtd, third-party copy): there
# is no 64-bit integer type. u64 / i64 are declared with the widest integer type there is and
# the limitation is stated in the descriptor and in sca_mapping.md.
PRF_SIMPLE_TYPES = {
    "u8": "octet", "u16": "ushort", "u32": "ulong", "u64": "ulong",
    "i8": "short", "i16": "short", "i32": "long", "i64": "long",
    "bool": "boolean", "f32": "float", "f64": "double", "string": "string",
}
PRF_TYPE_RANGE = {"octet": (0, 255), "ushort": (0, 65535), "ulong": (0, 4294967295),
                  "short": (-32768, 32767), "long": (-2147483648, 2147483647)}


def prf_fits(ptype: str, value) -> bool:
    """True when ``value`` of model type ``ptype`` is in the range of the PRF type it is declared with.

    Only u64 / i64 can fail: they are declared ulong / long (32 bits), the widest SCA 4.1 integer types
    (review 05, S-02). Such a value is never written into a descriptor; the descriptor says why instead."""
    if ptype not in ("u64", "i64") or isinstance(value, bool) or not isinstance(value, int):
        return True
    lo, hi = PRF_TYPE_RANGE[PRF_SIMPLE_TYPES[ptype]]
    return lo <= value <= hi


# Property kinds the properties descriptor can express on a simple / simplesequence element.
PRF_KINDS = ("allocation", "configure", "test", "execparam", "factoryparam")

# The base application interfaces every generated adapter realises through the runtime's
# application manager (runtime/include/wf/wf.h). Order is the order used in every output.
CF_SUPPORTED = (
    ("ComponentIdentifier", "IDL:CF/ComponentIdentifier:1.0"),
    ("LifeCycle", "IDL:CF/LifeCycle:1.0"),
    ("ControllableInterface", "IDL:CF/ControllableInterface:1.0"),
    ("PropertySet", "IDL:CF/PropertySet:1.0"),
    ("TestableInterface", "IDL:CF/TestableInterface:1.0"),
    ("PortAccessor", "IDL:CF/PortAccessor:1.0"),
)
CF_PORT_ACCESSOR = CF_SUPPORTED[5]
# The base device interfaces a component of kind device realises in addition.
CF_DEVICE_SUPPORTED = (
    ("DeviceAttributes", "IDL:CF/DeviceAttributes:1.0"),
    ("AdministratableInterface", "IDL:CF/AdministratableInterface:1.0"),
    ("CapacityManagement", "IDL:CF/CapacityManagement:1.0"),
)
# Declared in IDL and C++ for the shape; every operation fails on this static target.
CF_DEVICE_DECLARED = (
    ("LoadableInterface", "IDL:CF/LoadableInterface:1.0"),
    ("ExecutableInterface", "IDL:CF/ExecutableInterface:1.0"),
)
DRAFT_LABEL = "draft, unverified against the official files"

# SCD componenttype: names of CF::ComponentEnumType, as SCA 4.1 Appendix D-1 section D-1.9.1.2
# lists them (MANAGEABLE_APPLICATION_COMPONENT is in the enumeration and in D-1.9; the generated
# adapters realise the manageable form). Same values as COMPONENT_TYPE in the C++ adapters.
COMPONENT_TYPE = {"application": "MANAGEABLE_APPLICATION_COMPONENT", "device": "DEVICE_COMPONENT",
                  "service": "MANAGEABLE_SERVICE_COMPONENT"}
OS_NAMES = {"linux": "Linux", "freertos": "FreeRTOS", "zephyr": "Zephyr"}
LANGUAGE_NAMES = {"c": "C", "cpp": "C++"}
# Connection class -> SCD porttype. The descriptor knows data, control, responses and test;
# the model's "event" class has no counterpart and is carried as control.
PORT_TYPES = {"data": "data", "control": "control", "event": "control"}

EXTERNAL_DEVICE_MANAGER_SPD = "EXTERNAL_core_framework_DeviceManager.spd.xml"
EXTERNAL_DOMAIN_MANAGER_NAME = "EXTERNAL_core_framework/DomainManager"

STATUS_LINE = ("SCA 4.1-aligned output: draft, unverified against the official files. The descriptors "
               "validate against the DTD text of the official SCA 4.1 release (Appendix D-1) and the CF IDL "
               "was compared with its Appendix C IDL, both as reconstructed from the release's PDF files; "
               "the output was NOT validated against the official requirement list and has not been assessed.")


IDL_KEYWORDS = {
    "abstract", "any", "attribute", "boolean", "case", "char", "component", "const", "consumes", "context",
    "custom", "default", "double", "emits", "enum", "eventtype", "exception", "factory", "false", "finder",
    "fixed", "float", "getraises", "home", "import", "in", "inout", "interface", "local", "long", "manages",
    "module", "multiple", "native", "object", "octet", "oneway", "out", "primarykey", "private", "provides",
    "public", "publishes", "raises", "readonly", "sequence", "setraises", "short", "string", "struct",
    "supports", "switch", "true", "truncatable", "typedef", "typeid", "typeprefix", "union", "unsigned",
    "uses", "valuebase", "valuetype", "void", "wchar", "wstring",
}


def single_underscores(name: str) -> str:
    """`name` with every run of underscores reduced to one: an identifier with two adjacent
    underscores is reserved in C++, also when it comes from the C++ mapping of an IDL name."""
    return re.sub(r"__+", "_", name)


def idl_escape(name: str) -> str:
    """The IDL identifier of a model id: runs of underscores reduced to one, and an id that
    clashes with a keyword (case-insensitively) escaped with '_'."""
    name = single_underscores(name)
    return "_" + name if name.lower() in IDL_KEYWORDS else name


def dce(*parts: str) -> str:
    """Deterministic DCE-style identifier for a model element."""
    return "DCE:" + str(uuid.uuid5(WF_SCA_NAMESPACE, "/".join(parts)))


def repid_version(version: str | None) -> str:
    """IDL repository ids carry major.minor only; the model's patch number is dropped."""
    parts = (version or "1.0.0").split(".")
    return f"{parts[0]}.{parts[1] if len(parts) > 1 else '0'}"


def property_kinds(prop: dict) -> list[str]:
    """The model's property kinds; the default is the behaviour before kinds existed."""
    kinds = prop.get("kinds")
    if not kinds:
        kinds = ["configure", "query"] if prop["access"] == "readwrite" else ["query"]
    return sorted(kinds)


def is_configurable(prop: dict) -> bool:
    return prop["access"] == "readwrite" and "configure" in property_kinds(prop)


def is_queryable(prop: dict) -> bool:
    return "query" in property_kinds(prop)


def is_allocation(prop: dict) -> bool:
    return "allocation" in property_kinds(prop)


def format_value(ptype: str, value) -> str:
    if ptype == "string":
        return str(value)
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
        # Request/reply and operations interfaces as written in the model (absent for push-only models).
        self.source_interfaces = {s["id"]: s for s in ir.get("source_interfaces", [])}
        self._idl_names: dict[tuple[str, str], str] | None = None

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
        # WP-D (review 06 row 74, S-03): every CPU domain that hosts a component has a DCD, also one that
        # hosts only application components (its device manager and executable device are still there).
        self.dcd_domains = [d for d in self.domain_order
                            if self.domains[d]["kind"] != "fpga"
                            and any(self.host_domain[i["id"]] == d for i in ir["instances"])]
        self.unplaced = [i["id"] for i in ir["instances"] if self.placed_in[i["id"]] is None]
        self.has_sad = bool(self.sad_instances)
        # Set by the backend entry module when the framework facade sub-package adds its files
        # (DeviceManager / DomainManager packages, DPD, DMD, PDD, ADD) to the output.
        self.framework_files = False
        # CPU domains served by the generated CORBA programs (gen/sca_corba) in this generate
        # run; empty when that backend is not selected. Drives corba_provider (review 05 S-05).
        self.corba_domains: set[str] = set()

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
        """The componentinstantiation id of an instance: the instance id itself, so that the
        descriptors, the runtime's component identifiers and CF::ComponentIdentifier agree.
        (The name is historical; until the SCA 4.1 structure it was a derived DCE id.)"""
        return instance

    def sad_id(self) -> str:
        return dce(self.model, "assembly", self.deployment)

    def dcd_id(self, domain: str) -> str:
        return dce(self.model, "deviceconfiguration", self.deployment, self.board, domain)

    def collocation_id(self, domain: str) -> str:
        return dce(self.model, "hostcollocation", self.deployment, self.board, domain)

    def registration_name(self, instance: str) -> str:
        """Name under which a platform (device or service) instance is looked up."""
        return f"{self.model}/{instance}"

    # -- IDL names -------------------------------------------------------------
    def idl_names(self) -> dict[tuple[str, str], str]:
        """IDL identifier of every model element declared in `module <Model>`.

        IDL identifiers collide case-insensitively and may not be keywords. Names are given
        in a fixed order (module, messages, interfaces as written, lowered interfaces,
        components); a later element whose id collides gets a suffix.
        """
        if self._idl_names is None:
            taken = {"cf"}
            names: dict[tuple[str, str], str] = {}

            def give(kind: str, ident: str, suffix: str) -> None:
                name = idl_escape(ident)
                base = single_underscores(ident)
                if name.lower() in taken:
                    name = f"{base}_{suffix}"
                n = 2
                while name.lower() in taken:
                    name = f"{base}_{suffix}{n}"
                    n += 1
                taken.add(name.lower())
                names[(kind, ident)] = name

            give("module", self.model, "Module")
            for sub in ("Components", "Devices"):
                taken.add(sub.lower())
            for msg in self.ir["messages"]:
                give("message", msg["id"], "Msg")
            for src in self.ir.get("source_interfaces", []):
                give("interface", src["id"], "Interface")
            for iface in self.ir["interfaces"]:
                give("interface", iface["id"], "Interface")
            self._idl_names = names
        return self._idl_names

    def idl_module(self) -> str:
        return self.idl_names()[("module", self.model)]

    def idl_message(self, message: str) -> str:
        return self.idl_names()[("message", message)]

    def idl_interface(self, interface: str) -> str:
        return self.idl_names()[("interface", interface)]

    def interface_repid(self, interface: str) -> str:
        """Repository id of a model interface (as written, or a push / lowered one)."""
        src = self.source_interfaces.get(interface) or self.interfaces[interface]
        return f"IDL:{self.idl_module()}/{self.idl_interface(interface)}:{repid_version(src.get('version'))}"

    def port_interface(self, port: dict) -> str:
        """The interface a port has in the SCA view: the one written in the model."""
        low = port.get("lowered_from")
        return low["interface"] if low else port["interface"]

    def port_repid(self, port: dict) -> str:
        return self.interface_repid(self.port_interface(port))

    def component_repid(self, component: str) -> str:
        sub = "Devices" if self.components[component]["kind"] == "device" else "Components"
        return f"IDL:{self.idl_module()}/{sub}/{idl_escape(component)}:1.0"

    # -- the SCA view of ports and connections ----------------------------------
    def sca_ports(self, comp: dict) -> list[dict]:
        """Ports as written in the model: lowered runtime ports are folded back into one port.

        Each entry: id, direction, interface (as written), runtime (the runtime port ids).
        """
        out: list[dict] = []
        index: dict[str, dict] = {}
        for port in comp["ports"]:
            low = port.get("lowered_from")
            if not low:
                out.append({"id": port["id"], "direction": port["direction"], "interface": port["interface"],
                            "runtime": [port["id"]], "lowered": False})
                continue
            entry = index.get(low["port"])
            if entry is None:
                # The client (uses) side sends requests; the server (provides) side receives them.
                provides = (low["role"] == "request") == (port["direction"] == "provides")
                entry = {"id": low["port"], "direction": "provides" if provides else "uses",
                         "interface": low["interface"], "runtime": [], "lowered": True}
                index[low["port"]] = entry
                out.append(entry)
            entry["runtime"].append(port["id"])
        return out

    def source_port(self, instance: str, port: str) -> str:
        """The port as written in the model for a runtime port of an instance."""
        comp = self.components[self.instances[instance]["component"]]
        for p in comp["ports"]:
            if p["id"] == port:
                low = p.get("lowered_from")
                return low["port"] if low else port
        return port

    def sca_connections(self) -> list[dict]:
        """Connections as written in the model.

        A lowered request/reply connection is one entry (client -> server) that lists its
        runtime connections; a push connection is one entry with itself as the runtime
        connection. Each entry: id, from, to (instance, port as written), class, messages,
        transport, runtime (list of IR connections), doc (the descriptor that carries it).
        """
        out: list[dict] = []
        index: dict[str, dict] = {}
        for conn in self.connections:
            low = conn.get("lowered_from")
            if not low:
                out.append({"id": conn["id"], "from": dict(conn["from"]), "to": dict(conn["to"]),
                            "class": conn["class"], "messages": [conn["message"]], "runtime": [conn],
                            "interface": conn["interface"], "lowered": False,
                            "doc": self.conn_doc[conn["id"]]})
                continue
            key = low.get("connection", conn["id"])
            entry = index.get(key)
            if entry is None:
                entry = {"id": key, "from": None, "to": None, "class": conn["class"], "messages": [],
                         "runtime": [], "interface": low["interface"], "lowered": True,
                         "doc": self.conn_doc[conn["id"]]}
                index[key] = entry
                out.append(entry)
            entry["runtime"].append(conn)
            entry["messages"].append(conn["message"])
            # A request travels from the client to the server; a reply the other way.
            client, server = (conn["from"], conn["to"]) if low["role"] == "request" else (conn["to"], conn["from"])
            if entry["from"] is None:
                entry["from"] = {**client, "port": self.source_port(client["instance"], client["port"])}
                entry["to"] = {**server, "port": self.source_port(server["instance"], server["port"])}
        return out

    def xml_ids(self, doc: str) -> dict[tuple[str, str], str]:
        """XML ID values of one assembly descriptor (they share one name space per document).

        Instance ids are used as they are, so that componentinstantiation ids equal the
        runtime's component identifiers. A connection id or the assembly name that collides
        with an earlier id gets a suffix.
        """
        taken: set[str] = set()
        ids: dict[tuple[str, str], str] = {}
        for inst in self.ir["instances"]:
            ids[("instance", inst["id"])] = inst["id"]
            taken.add(inst["id"])
        for conn in self.sca_connections():
            name = conn["id"] if conn["id"] not in taken else f"{conn['id']}.connection"
            ids[("connection", conn["id"])] = name
            taken.add(name)
        name = self.model if self.model not in taken else f"{self.model}.assembly"
        ids[("assembly", self.model)] = name
        return ids

    def service_name(self, instance: str) -> str:
        """Name under which a service instance is found (domainfinder type servicename)."""
        return instance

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

    def port_types(self, component: str, ports: str | list[str]) -> list[str]:
        """SCD port types of a port, given its runtime port id(s)."""
        wanted = {ports} if isinstance(ports, str) else set(ports)
        classes = set()
        for conn in self.connections:
            for side in ("from", "to"):
                end = conn[side]
                if end["port"] in wanted and self.instances[end["instance"]]["component"] == component:
                    classes.add(PORT_TYPES.get(conn["class"], "control"))
        return sorted(classes)

    def assembly_controller(self) -> str | None:
        """The application instance named as assembly controller: the first in start order."""
        return next((i for i in self.ir["start_order"] if self.placed_in.get(i) == "sad"), None)

    def overrides(self, inst: dict) -> list[dict]:
        """Read-write properties whose instance value differs from the component default."""
        defaults = {p["id"]: p["default"] for p in self.components[inst["component"]]["properties"]}
        return [p for p in inst["properties"]
                if p["access"] == "readwrite" and p["value"] != defaults.get(p["id"])]

    def standard_text(self) -> str:
        std = self.standard
        return (f"{std.get('name', 'not stated')} {std.get('version', '(version not stated)')}, "
                f"profile {std.get('profile', 'not stated')}")
