"""What the framework facade needs from the IR, worked out once. Pure functions of the IR."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from wf.generators.sca.common import View, dce

# Model scalar -> (wf_prop_type enumerator, C++ type).
SCALAR_TYPES = {
    "u8": ("WF_T_U8", "std::uint8_t"), "u16": ("WF_T_U16", "std::uint16_t"),
    "u32": ("WF_T_U32", "std::uint32_t"), "u64": ("WF_T_U64", "std::uint64_t"),
    "i8": ("WF_T_I8", "std::int8_t"), "i16": ("WF_T_I16", "std::int16_t"),
    "i32": ("WF_T_I32", "std::int32_t"), "i64": ("WF_T_I64", "std::int64_t"),
    "bool": ("WF_T_BOOL", "bool"), "f32": ("WF_T_F32", "float"), "f64": ("WF_T_F64", "double"),
}
INTEGER_TYPES = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64")
COMPONENT_ENUM = {
    "application": "MANAGEABLE_APPLICATION_COMPONENT",
    "device": "DEVICE_COMPONENT",
    "service": "MANAGEABLE_SERVICE_COMPONENT",
}


def kinds_of(prop: dict) -> list[str]:
    """Property kinds; models written before kinds existed derive them from the access mode."""
    kinds = prop.get("kinds")
    if kinds:
        return list(kinds)
    return ["configure", "query"] if prop["access"] == "readwrite" else ["query"]


def xml_name(text: str) -> str:
    """A value usable as an XML ID."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", text)
    return name if re.match(r"[A-Za-z_]", name) else "_" + name


# The two static platform objects of the facade that the adapter layer's descriptors refer to
# (review finding S-03): one executable device per CPU domain, in the DCD of that domain, and
# one component factory per process, in the SAD. The names are functions so that the adapter
# layer and the facade cannot disagree.
EXECUTABLE_DEVICE_SPD = "framework/ExecutableDevice.spd.xml"
COMPONENT_FACTORY_SPD = "framework/ComponentFactory.spd.xml"
EXECUTABLE_DEVICE_NAME = "WaveForgeExecutableDevice"
COMPONENT_FACTORY_NAME = "WaveForgeComponentFactory"


def executable_device_id(domain: str) -> str:
    """componentinstantiation id and usagename of the static executable device of a CPU domain."""
    return xml_name(f"{domain}_executable_device")


def component_factory_id(process: str) -> str:
    """componentinstantiation id of the static component factory of a process."""
    return xml_name(f"{process}_component_factory")


def instantiations(xml_text: str) -> list[dict]:
    """The componentinstantiation elements of a DCD or SAD text, in document order:
    id, usagename, the local file of their component file, the refid of a componentfactoryref."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    files = {f.get("id"): (f.find("localfile").get("name") if f.find("localfile") is not None else None)
             for f in root.iter("componentfile")}
    found = []
    for placement in root.iter("componentplacement"):
        ref = placement.find("componentfileref")
        spd = files.get(ref.get("refid")) if ref is not None else None
        for inst in placement.findall("componentinstantiation"):
            factory = inst.find("componentfactoryref")
            found.append({"id": inst.get("id"), "usagename": inst.findtext("usagename"), "spd": spd,
                          "factory": factory.get("refid") if factory is not None else None})
    return found


class FwView:
    """The deployment as the facade sees it: one domain, its device managers, one application."""

    def __init__(self, view: View, sad_text: str | None = None, dcd_texts: dict[str, str] | None = None):
        self.view = view
        ir = view.ir
        self.ir = ir
        self.model = view.model
        self.deployment = view.deployment
        self.board = view.board
        self.tool = ir["tool_version"]

        # -- names of the documents
        self.domain_name = f"{self.model}_{self.deployment}"
        self.domain_id = dce(self.model, "domainmanagerconfiguration", self.deployment, self.board)
        self.dmd_name = f"{self.model}.dmd.xml"
        self.dpd_name = f"{self.board}.dpd.xml"
        self.dpd_id = dce("board", self.board, "devicepkg")
        self.pdd_name = f"{self.board}_{self.deployment}.pdd.xml"
        self.add_name = f"{self.model}.add.xml"
        self.channel = xml_name(f"ch_{self.deployment}")
        self.domain_manager_spd = "framework/DomainManager.spd.xml"
        self.device_manager_spd = "framework/DeviceManager.spd.xml"

        # -- the process the C++ tables are generated for
        linux = [p for p in ir["processes"] if p["kind"] == "linux"]
        kinds = {i["id"]: i["kind"] for i in ir["instances"]}

        def weight(proc: dict) -> int:
            return sum(1 for i in proc["instances"] if kinds.get(i) == "application")
        self.process = max(linux, key=weight) if linux else None   # max keeps the first of equals
        self.process_id = self.process["id"] if self.process else None
        software = [p for p in ir["processes"] if p["kind"] != "fpga"]
        # The demo runs the whole waveform in one Linux process on the build machine.
        self.single_process = (len(ir["processes"]) == 1 and len(software) == 1 and self.process is not None
                               and self.process["execution"] == "native_process")

        # -- device managers: one per CPU domain that has a DCD
        self.device_managers = [
            {"identifier": view.dcd_id(d), "label": f"{self.board}_{d}", "profile": view.dcd_name(d), "domain": d}
            for d in view.dcd_domains]
        manager_of = {m["domain"]: m for m in self.device_managers}

        # -- components in the runtime's start order: devices, services, application components
        order = {iid: n for n, iid in enumerate(ir.get("start_order") or [])}
        rank = {"device": 0, "service": 1, "application": 2}
        instances = [i for i in ir["instances"] if view.placed_in[i["id"]] is not None]
        instances.sort(key=lambda i: (0 if view.placed_in[i["id"]] != "sad" else 1, rank.get(i["kind"], 2),
                                      order.get(i["id"], len(order)), i["id"]))
        self.components = []
        for inst in instances:
            placed = view.placed_in[inst["id"]]
            platform = placed != "sad"
            self.components.append({
                "identifier": inst["id"],
                "instantiation_id": view.instance_uuid(inst["id"]),
                "component": inst["component"],
                "kind": inst["kind"],
                "profile": view.spd_name(inst["component"]),
                "type": COMPONENT_ENUM.get(inst["kind"], "APPLICATION_COMPONENT"),
                "device_manager": manager_of[placed]["identifier"] if platform else None,
                "device_manager_label": manager_of[placed]["label"] if platform else None,
                "registration_name": view.registration_name(inst["id"]) if platform else None,
                "local": (not view.is_fpga(inst)) and inst["process"] == self.process_id,
                "fpga": view.is_fpga(inst),
                "process": inst["process"], "domain": inst["domain"],
                "inst": inst,
            })
        self.by_id = {c["identifier"]: c for c in self.components}
        self.platform = [c for c in self.components if c["device_manager"]]
        self.application = [c for c in self.components if not c["device_manager"]]

        # -- SCA-REST hook: the PDD channels in ADD precedence order (SCA92-SCA96). Without a declaration,
        # one channel ch_<deployment> with every device and service. `hosts`: the channel holds every
        # device and service an application component is connected to; `lacks`: those it does not hold.
        from wf.resolve import sca_channels_used
        used = [u for u in sca_channels_used(ir) if u in self.by_id]
        declared = ir.get("sca_channels") or [{"name": self.channel, "devices": [c["identifier"] for c in self.platform]}]
        self.channels = []
        for ch in declared:
            members = [self.by_id[d] for d in ch["devices"] if d in self.by_id and self.by_id[d]["device_manager"]]
            lacks = [u for u in used if u not in ch["devices"]]
            self.channels.append({"name": ch["name"], "description": ch.get("description", ""), "members": members,
                                  "hosts": not lacks, "lacks": lacks})
        self.channel = self.channels[0]["name"]   # the ADD's first preference

        # -- what the adapter layer's descriptors say (they are read, never assumed)
        self.dcd_instantiations = {name: instantiations(text) for name, text in sorted((dcd_texts or {}).items())}
        sad_instantiations = instantiations(sad_text) if sad_text else []
        in_dcd = {i["id"] for found in self.dcd_instantiations.values() for i in found
                  if i["spd"] == EXECUTABLE_DEVICE_SPD}
        in_sad = {i["id"] for i in sad_instantiations if i["spd"] == COMPONENT_FACTORY_SPD}
        factory_refs = {i["id"]: i["factory"] for i in sad_instantiations if i["factory"]}

        # -- static executable devices: one per CPU domain that has a device manager
        process_domain = self.process["domain"] if self.process else None
        self.executable_devices = [
            {"identifier": executable_device_id(m["domain"]), "domain": m["domain"],
             "device_manager": m["identifier"], "device_manager_label": m["label"], "profile": m["profile"],
             "registration_name": f"{self.model}/{executable_device_id(m['domain'])}",
             "local": m["domain"] == process_domain,
             "in_dcd": executable_device_id(m["domain"]) in in_dcd}
            for m in self.device_managers]

        # -- static component factories: one per software process that hosts an application component
        self.component_factories = []
        for proc in ir["processes"]:
            hosted = [c["identifier"] for c in self.application if c["process"] == proc["id"] and not c["fpga"]]
            if proc["kind"] == "fpga" or not hosted:
                continue
            ident = component_factory_id(proc["id"])
            self.component_factories.append({
                "identifier": ident, "process": proc["id"], "domain": proc["domain"], "components": hosted,
                "local": proc["id"] == self.process_id, "in_sad": ident in in_sad,
                "referenced_by": sorted(i for i, ref in factory_refs.items() if ref == ident)})
        factory_of = {c: f["identifier"] for f in self.component_factories for c in f["components"]}
        for comp in self.components:
            comp["component_factory"] = factory_of.get(comp["identifier"])

        # -- the application (SAD)
        self.has_application = view.has_sad
        self.application_id = view.sad_id() if view.has_sad else None
        self.application_profile = view.sad_name() if view.has_sad else None
        self.assembly_controller = self._assembly_controller(sad_text)

        # -- scalar property values applied through configure (non-scalar values stay as the
        #    static initialisers of the generated assembly set them)
        self.properties = []
        self.skipped_properties = []
        for comp in self.components:
            if not comp["local"]:
                continue
            for prop in comp["inst"]["properties"]:
                if "configure" not in kinds_of(prop) or prop["access"] != "readwrite":
                    continue
                if prop["type"] not in SCALAR_TYPES:
                    self.skipped_properties.append((comp["identifier"], prop["id"], prop["type"]))
                    continue
                self.properties.append({"component": comp["identifier"], "id": prop["id"], "type": prop["type"],
                                        "value": prop["value"]})

        # -- connections in table order
        self.connections = []
        for conn in view.connections:
            f, t = conn["from"], conn["to"]
            self.connections.append({
                "id": conn["id"], "uses_component": f["instance"], "uses_port": f["port"],
                "provides_component": t["instance"], "provides_port": t["port"],
                "local": self.process_id is not None and self.process_id in (f.get("process"), t.get("process")),
            })

        # -- capacity requests: one unit of every allocation-kind property of a device per
        #    application component connected to that device
        self.capacities = []
        for comp in self.platform:
            if not comp["local"]:
                continue
            users = []
            for conn in view.connections:
                for mine, other in (("from", "to"), ("to", "from")):
                    if conn[mine]["instance"] == comp["identifier"]:
                        peer = self.by_id.get(conn[other]["instance"])
                        if peer and not peer["device_manager"] and peer["identifier"] not in users:
                            users.append(peer["identifier"])
            if not users:
                continue
            for prop in comp["inst"]["properties"]:
                if "allocation" in kinds_of(prop) and prop["type"] in INTEGER_TYPES:
                    self.capacities.append({
                        "device": comp["identifier"], "property": prop["id"], "amount": len(users),
                        "total": prop.get("value"),
                        "reason": "one unit per application component connected to the device: " + ", ".join(users)})
            if comp["kind"] == "device" and not any("allocation" in kinds_of(p) and p["type"] in INTEGER_TYPES
                                                    for p in comp["inst"]["properties"]):
                # SCA-FINAL (S-06): the runtime's built-in users capacity (WF_USERS_CAPACITY_ID)
                from wf.generators.sca import deployment_data
                self.capacities.append({
                    "device": comp["identifier"], "property": deployment_data.USERS_CAPACITY_ID, "amount": len(users),
                    "total": len(deployment_data.users_of(view, comp["identifier"])),
                    "reason": "one unit per application component connected to the device: " + ", ".join(users)})

    def _assembly_controller(self, sad_text: str | None) -> str | None:
        """The instance the SAD names as assembly controller; the first application instance otherwise."""
        if not self.application:
            return None
        if sad_text:
            try:
                root = ET.fromstring(sad_text.encode("utf-8"))
            except ET.ParseError:
                root = None
            ref = root.find("assemblycontroller/componentinstantiationref") if root is not None else None
            if ref is not None:
                for comp in self.application:
                    if comp["instantiation_id"] == ref.get("refid") or comp["identifier"] == ref.get("refid"):
                        return comp["identifier"]
        return self.application[0]["identifier"]

    def process_component_targets(self) -> list[str]:
        """CMake targets of the component libraries of the framework process (native backend names)."""
        targets: list[str] = []
        for iid in (self.process or {}).get("instances", []):
            inst = self.view.instances[iid]
            target = f"wf_component_{inst['component']}_{inst['implementation']}"
            if target not in targets:
                targets.append(target)
        return targets
