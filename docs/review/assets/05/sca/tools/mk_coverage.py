#!/usr/bin/env python3
"""Reviewer: build docs/review/assets/05/sca-coverage.csv.
Appendix C rows come from the signature dump of the Appendix C IDL copy (one row per declaration), Appendix D rows from the
element declarations of the Appendix D-1 DTD copy and from the elements actually present in the generated descriptors.
Rows for the main specification, Appendices B, E and F, the OE, security and registration are written by hand from memory
and are marked so. State described: commit 8ed8dc3. argv: ref.sig gen.sig gen.sig <dtd dir> <dir with generated outputs> out.csv"""
import csv, glob, os, re, sys
import xml.etree.ElementTree as ET
REF, G1, G2, DTD, GEN, OUT = sys.argv[1:7]
OBT = "from obtained reference"
MEM = "from memory"
rows = []
def add(section, item, where, src, status, realised, missing, prio, sugg):
    rows.append([section, item, where, src, status, realised, missing, prio, sugg])

# ---------------------------------------------------------------- 1. main specification (from memory)
S = "1 Main specification: components"
W = "SCA 4.1 main document, section 3.1.3 (component definitions)"
add(S, "BaseComponent (common behaviour of every SCA component: identifier, registration, ports, properties as selected by UOFs)", W, MEM, "PARTIAL",
    "gen/sca/include/wf_sca/Resource.hpp (wf_sca::Resource), runtime/src/wf_app.c", "The interface set is fixed (all six interfaces), not selected per unit of functionality; identifier is the model instance id; no object references",
    "P1", "Keep Resource as the base; let the model's standard.profile drive which interfaces are listed in the SCD and inherited by the component IDL")
add(S, "ApplicationComponent (minimal application component: LifeCycle only is mandatory in the lightweight case)", W, MEM, "PARTIAL",
    "Every model component of kind application is generated as a ManageableApplicationComponent (CF::ComponentInfo::MANAGEABLE_APPLICATION_COMPONENT)", "No way to declare a non-manageable component; component type is not model data",
    "P2", "Add an optional component attribute (manageable: true/false) and emit APPLICATION_COMPONENT with the reduced interface set")
add(S, "ManageableApplicationComponent (LifeCycle, ControllableInterface, PropertySet, TestableInterface, PortAccessor, ComponentIdentifier)", W, MEM, "RUNTIME",
    "gen/sca/components/<C>/<C>_sca.hpp/.cpp over wf_app_component_* (runtime/src/wf_app.c); exercised by the reviewer's driver (assets/05/sca_driver/driver2.cpp)",
    "Component-level stop() does not halt the component's execution contexts and timers (finding S-01); runTest has one test that does nothing (S-09); mapping is not the CORBA C++ mapping",
    "P1", "Make wf_app_component_stop quiesce the contexts that belong to the instance, or document that only ApplicationManager::stop stops execution")
add(S, "ApplicationControllerComponent (assembly controller: receives start/stop/configure/query/runTest delegated by the ApplicationManager)", W, MEM, "RUNTIME",
    "SAD assemblycontroller; wf_sca::ApplicationManager(app, assembly_controller) in gen/sca/include/wf_sca/ApplicationManager.hpp; framework::Application",
    "The controller is the first application instance; the model has no field to choose it; delegation of properties is by '<instance>.<property>' routing, a WaveForge convention",
    "P2", "Add assembly.controller to the model; document the routing rule in sca_mapping.md")
add(S, "ApplicationComponentFactoryComponent (CF::ComponentFactory::createComponent for application components)", W, MEM, "PARTIAL",
    "IDL and abstract class only: gen/sca/framework/idl/CF_framework.idl, framework/include/CF/CFFramework.hpp", "No class realises createComponent: components are linked in and static. SAD has no componentfactoryref",
    "P2", "Generate one static factory per process whose createComponent returns the already linked component of a given id; reference it from the SAD (componentfactoryref) so that the one-executable-per-process packaging becomes a legal 4.1 form (finding S-03)")
add(S, "AssemblyComponent / nested applications (assemblyplacement, assemblyinstantiation in the SAD; NESTED_DEPLOYMENT)", W, MEM, "ABSENT", "-",
    "The model has one flat assembly; DMD is written with nested_deployment=\"false\"", "P3", "Out of scope until models can import other models")
add(S, "DeviceComponent (DeviceAttributes, AdministratableInterface, CapacityManagement plus the base interfaces)", W, MEM, "RUNTIME",
    "gen/sca/include/wf_sca/Device.hpp, src/Device.cpp over wf_app_*_state / wf_app_allocate_capacity; idl/CF_device.idl; idl/<Model>.devices.idl",
    "The device SCD lists the three device interfaces since 8ed8dc3; usesdevice is derived from connections (pseudo allocation property wf.instance), not modelled; state change events are not produced; a device in an FPGA domain has no software object (finding S-03)",
    "P1", "Generate a CPU-side device object for an FPGA-domain device (register access through the generated C header) or stop listing software interfaces in its SCD")
add(S, "LoadableDeviceComponent (LoadableInterface::load/unload)", W, MEM, "PARTIAL",
    "wf_sca::Device::load/unload: always LOAD_FAIL (CF_ENOTSUP) / INVALID_FILE_NAME", "Nothing is loaded on a static target; no device kind 'loadable' in the model; FPGA bitstream loading is not modelled",
    "P2", "For FPGA domains model the PL as a loadable device whose load() checks the ID/VERSION registers of the already configured bitstream (static check), and say so")
add(S, "ExecutableDeviceComponent (ExecutableInterface::execute/terminate; the GPP of a node)", W, MEM, "PARTIAL",
    "wf_sca::Device::execute/terminate: always EXECUTE_FAIL / INVALID_PROCESS", "No executable device is generated for any CPU domain; no DCD contains one, so no SAD component has a device to be deployed on (finding S-03); a CPU domain without platform components has no DCD at all",
    "P1", "Generate one ExecutableDevice entry per CPU domain in every DCD (static: execute() returns the id of the already started context set), and a DCD for every domain that hosts application components")
add(S, "AggregateDeviceComponent / composite devices (AggregateDevice, AggregateDeviceAttributes, compositepartofdevice)", W, MEM, "ABSENT", "-",
    "Not in the generated IDL; DeviceComponent is generated without AggregateDeviceAttributes; the DPD has child hardware devices but the DCD has no compositepartofdevice",
    "P3", "Map board -> domain -> device as a composite once device kinds exist in the model")
add(S, "ServiceComponent / ManageableServiceComponent (platform services deployed by the device manager)", W, MEM, "MODEL-ONLY",
    "schemas/model.schema.json component kind 'service'; descriptors.py writes componenttype 'service'; <C>_Service adapter name is reserved (docs/contract-requests/sca-completion.md)",
    "No reference model uses a service, so servicename connections (domainfinder, generator code exists since 8ed8dc3) and PDD servicelist were not seen in any output I checked",
    "P2", "Add a service instance to the showcase model and generate DCD placement + domainfinder type=servicename connections")
add(S, "PlatformComponentFactoryComponent (factory for devices/services in a device manager)", W, MEM, "ABSENT", "-",
    "DCD is written without componentfactoryref; attribute platformcomponentfactorydeployment is not written (the DTD default is \"true\", which claims the capability)",
    "P2", "Write platformcomponentfactorydeployment=\"false\" in the DCD until a factory exists")
add(S, "DomainManagerComponent", W, MEM, "PARTIAL",
    "wf_sca::framework::DomainManager (gen/sca/framework/include/wf_sca/Framework.hpp, src/Framework.cpp); DMD gen/sca/<Model>.dmd.xml; run by sca_demo",
    "Static in-process facade: no profile parsing, no file manager, no event channels, one application, one process; thread safety: none",
    "P2", "Present it as a facade for demonstrations and tests, not as a core framework")
add(S, "DeviceManagerComponent", W, MEM, "PARTIAL",
    "wf_sca::framework::DeviceManager; framework/DeviceManager.spd.xml; the DCD names framework/DeviceManager.spd.xml (8ed8dc3)",
    "DCD devicemanagersoftpkg points at framework/DeviceManager.spd.xml since 8ed8dc3; DCD domainmanager type is the WaveForge value 'in_process' (finding S-06); only CPU domains with platform components get a DCD",
    "P2", "Generate a DCD (device manager node) for every CPU domain, also one that hosts only application components")
add(S, "ApplicationManagerComponent", W, MEM, "RUNTIME",
    "wf_sca::ApplicationManager (gen/sca/src/ApplicationManager.cpp) and framework::Application; idl/CF_application.idl", "getProvidesPorts: no external ports in the model; one application instance per process run",
    "P1", "Add external ports to the model (assembly.external_ports) and return them from getProvidesPorts")
add(S, "ApplicationFactoryComponent", W, MEM, "RUNTIME",
    "wf_sca::framework::ApplicationFactory::create (sca_demo step 7)", "create() initialises linked components; deviceAssignments/executionAffinityAssignments are refused; a released application cannot be created again",
    "P2", "State the single-shot rule in the demo script")
add(S, "ComponentRegistry / FullComponentRegistry (registration of platform components and managers)", W, MEM, "RUNTIME",
    "framework::DeviceManager/DomainManager::registerComponent, unregisterComponent (table insert/remove; sca_demo steps 3, 18-20)", "Components do not register themselves: the facade registers them; no COMPONENT_REGISTRY reference is passed as an exec parameter",
    "P2", "Document as generation-time registration")
add(S, "EventChannelRegistry", W, MEM, "PARTIAL", "framework::DomainManager::registerWithEventChannel / unregisterFromEventChannel return NOT_SUPPORTED", "No event service",
    "P3", "Map model connections of class 'event' onto a static event channel table when an event service is in scope")
S = "1 Main specification: framework services"
W = "SCA 4.1 main document, sections 3.1.3.4-3.1.3.5 (services) and referenced OMG specifications"
add(S, "File service: FileComponent / CF::File", W, MEM, "PARTIAL", "IDL only (framework/idl/CF_framework.idl)", "No implementation", "P3", "Not needed on a static target; keep refusing")
add(S, "File service: FileSystemComponent / CF::FileSystem", W, MEM, "PARTIAL", "framework: every operation returns NOT_SUPPORTED; only forward-declared in idl/CF_device.idl (omniidl warning); sca_corba defines it empty in WFPlaceholders.idl", "No file system", "P3", "-")
add(S, "File service: FileManagerComponent / CF::FileManager (mount table)", W, MEM, "PARTIAL", "framework::DomainManager::fileMgr(): every operation returns NOT_SUPPORTED", "No mounts; DCD filesystemnames never written", "P3", "-")
add(S, "Log service (lightweight log: CosLwLog LogProducer/LogConsumer/LogAdministrator; LOG_CAPABLE / LOG_PRODUCER)", W, MEM, "ABSENT", "runtime has wf_log (runtime/src/wf_core.c), not an SCA log service",
    "No log service interface; DMD log_producer=\"false\" is written, DCD log_capable/log_producer are left to the DTD defaults (\"false\")", "P3", "Offer wf_log behind a LogProducer-shaped adapter if a log UOF is claimed")
add(S, "Event service (CosEventChannelAdmin push channels; Incoming/Outgoing Domain Management channels; StandardEvent types)", W, MEM, "ABSENT", "-",
    "No event channels; StandardEvent IDL (StateChangeEventType, ComponentChangeEventType) not generated; DMD event_channel=\"false\"", "P3", "-")
add(S, "Naming service (CosNaming; optional in 4.1, registration is by ComponentRegistry)", W, MEM, "NOT APPLICABLE",
    "No naming service; since 8ed8dc3 the descriptors no longer refer to one; framework::DomainManager::findComponent stands in for lookups", "Nothing for a push-registration (4.1) design; a CORBA naming service is optional in the sca_corba server (--naming)", "P3", "-")
S = "1 Main specification: behaviour"
W = "SCA 4.1 main document, section 3.1.3 (semantics of the component interfaces)"
add(S, "Component identifier rule (application component identifier formed from the component instantiation id and the application name; uniqueness in the domain)", W, MEM, "PARTIAL",
    "identifier() returns the model instance id; SAD componentinstantiation id is a derived DCE UUID", "Two different identifiers for the same instance (README item 10); not formed per the specification", "P2", "Return '<componentinstantiation id>:<application name>' from identifier() or write the instance id as the componentinstantiation id")
add(S, "Start order / stop order of an application (ApplicationManager delegates to the assembly controller; 4.1 has no startorder element)", W, MEM, "RUNTIME",
    "framework::Application::start -> wf_app_start, wf_assembly_activate (order of the generated assembly: devices first)", "Order is a WaveForge rule, not visible in the SAD", "P3", "Describe in sca_mapping.md")
add(S, "Exec parameters passed to a launched component (COMPONENT_IDENTIFIER, COMPONENT_REGISTRY reference, PROFILE_NAME, DEVICE_ID, COMPOSITE_DEVICE reference, SERVICE_NAME ...)", W, MEM, "ABSENT",
    "-", "Nothing is launched; the generated main takes --duration-ms/--set only; property kind execparam exists in the schema but nothing consumes it", "P2", "Accept the standard exec parameters in the generated wf_main when started by a core framework")
add(S, "configure/query semantics (query with a zero-length sequence returns all; unknown ids -> UnknownProperties; invalid values -> InvalidConfiguration / PartialConfiguration)", W, MEM, "RUNTIME",
    "gen/sca/src/Resource.cpp configure/query; reviewer's driver: 112 checks", "Verified by my driver for scalar properties only; string/struct/sequence are covered by the project's own tests and the generated CORBA client, which I ran but did not write", "P2", "Independent test of string/struct/sequence configure and query")
add(S, "releaseObject semantics (release ports and resources, unregister, component no longer usable)", W, MEM, "RUNTIME", "Resource::releaseObject -> wf_app_component_release; second call RELEASE_ERROR (driver)", "query still answers after release (driver note)", "P3", "Refuse query after release or document")
add(S, "Device state model (admin LOCKED/UNLOCKED/SHUTTING_DOWN, operational ENABLED/DISABLED, usage IDLE/ACTIVE/BUSY) and state change events", W, MEM, "PARTIAL",
    "wf_app_admin_state/operational_state/usage_state through wf_sca::Device", "State change events are not produced (no event service)", "P3", "-")

# ---------------------------------------------------------------- 2. Appendix C, one row per declaration
ref = [l.rstrip("\n") for l in open(REF)]
g1 = set(l.rstrip("\n") for l in open(G1)); g2 = set(l.rstrip("\n") for l in open(G2))
def key(l):
    p = l.split(" ", 2); return (p[0], p[1].rstrip(":"))
g1k = {key(l): l for l in g1}; g2k = {key(l): l for l in g2}
IF = {  # interface -> (status, where realised, missing, priority, suggestion)
 "CF::ComponentIdentifier": ("RUNTIME", "wf_sca::Resource::identifier()", "identifier is the model instance id", "P1", "see identifier rule"),
 "CF::LifeCycle": ("RUNTIME", "wf_sca::Resource::initialize/releaseObject -> wf_app_component_initialize/release", "InitializeError/ReleaseError are status codes, error messages are not carried", "P1", "-"),
 "CF::ControllableInterface": ("RUNTIME", "wf_sca::Resource::start/stop/started -> wf_app_component_start/stop", "component-level stop() does not stop the execution contexts (finding S-01)", "P1", "quiesce contexts in component stop"),
 "CF::PropertySet": ("RUNTIME", "wf_sca::Resource::configure/query -> wf_app_configure/query", "scalar types driven by my driver; string/struct/sequence generate since 8ed8dc3 (sca_showcase) but were only exercised by the project's own tests; 64-bit properties are declared ulong/long in the PRF (finding S-02)", "P1", "diagnose 64-bit values that do not fit the PRF type"),
 "CF::TestableInterface": ("PARTIAL", "wf_sca::Resource::runTest -> wf_component_ops.run_test", "one built-in test (id 0) that checks nothing; no test elements in the PRF (finding S-09)", "P2", "model tests explicitly and write PRF <test>"),
 "CF::PortAccessor": ("RUNTIME", "wf_sca::Resource::connectUsesPorts/disconnectPorts/getProvidesPorts (switches rows of the static connection table)", "no object references; only connections declared in the model can be made; portReference is a wf_component handle", "P1", "document as static PortAccessor"),
 "CF::ResourceComponent": ("GENERATED", "framework/idl/CF_framework.idl", "composite interface from the third-party copy (Component.idl); not known to be part of the official Appendix C", "P3", "-"),
 "CF::ApplicationManager": ("RUNTIME", "wf_sca::ApplicationManager; framework::Application (sca_demo steps 9-16)", "no external ports", "P1", "external ports in the model"),
 "CF::ApplicationFactory": ("RUNTIME", "framework::ApplicationFactory::create (sca_demo step 7)", "static: one instance, assignments refused", "P2", "-"),
 "CF::DomainManager": ("PARTIAL", "framework::DomainManager", "static facade; fileMgr and event channels refuse", "P2", "-"),
 "CF::DomainInstallation": ("PARTIAL", "framework::DomainManager::installApplication/uninstallApplication (table operations)", "only the compiled-in SAD name is accepted", "P2", "-"),
 "CF::ComponentRegistry": ("RUNTIME", "framework::DeviceManager/DomainManager::registerComponent", "table insert, called by the facade", "P2", "-"),
 "CF::FullComponentRegistry": ("RUNTIME", "framework::DeviceManager/DomainManager::unregisterComponent", "-", "P2", "-"),
 "CF::EventChannelRegistry": ("PARTIAL", "framework::DomainManager: NOT_SUPPORTED", "no event service", "P3", "-"),
 "CF::ReleasableManager": ("RUNTIME", "framework::DeviceManager::shutdown", "-", "P2", "-"),
 "CF::DeploymentAttributes": ("RUNTIME", "framework::DeviceManager/Application::deployedComponents", "-", "P2", "-"),
 "CF::ComponentFactory": ("PARTIAL", "IDL and abstract class only", "no realisation", "P2", "static factory per process"),
 "CF::File": ("PARTIAL", "IDL only", "no file service", "P3", "-"),
 "CF::FileSystem": ("PARTIAL", "framework: NOT_SUPPORTED on every operation; the interface is forward-declared only in idl/CF_device.idl (omniidl warning)", "no file service", "P3", "-"),
 "CF::FileManager": ("PARTIAL", "framework::DomainManager::fileMgr(): NOT_SUPPORTED", "no file service", "P3", "-"),
 "CF::DeviceAttributes": ("RUNTIME", "wf_sca::Device::operationalState (wf_app_operational_state)", "listed in the device SCD since 8ed8dc3; no state change events", "P3", "-"),
 "CF::AdministratableInterface": ("RUNTIME", "wf_sca::Device::adminState get/set (wf_app_admin_state / wf_app_set_admin_state)", "listed in the device SCD since 8ed8dc3; SHUTTING_DOWN transition not exercised by me", "P3", "-"),
 "CF::CapacityManagement": ("RUNTIME", "wf_sca::Device::allocateCapacity/deallocateCapacity/usageState (wf_app_allocate_capacity)", "allocation properties need kind 'allocation' in the model (sca_showcase has one; the reference device has none); listed in the device SCD since 8ed8dc3", "P2", "add an allocation property to the reference device"),
 "CF::LoadableInterface": ("PARTIAL", "wf_sca::Device::load/unload always fail (CF_ENOTSUP)", "nothing can be loaded", "P2", "static 'already loaded' check for FPGA devices"),
 "CF::ExecutableInterface": ("PARTIAL", "wf_sca::Device::execute/terminate always fail", "nothing can be executed", "P1", "static executable device per CPU domain"),
 "CF::DeviceComponent": ("GENERATED", "idl/CF_device.idl", "generated without CF::AggregateDeviceAttributes (differs from the copy)", "P3", "-"),
 "CF::ExecutableDeviceComponent": ("GENERATED", "idl/CF_device.idl", "composite interface only", "P3", "-"),
 "CF::AggregateDevice": ("ABSENT", "-", "not generated", "P3", "composite devices"),
 "CF::AggregateDeviceAttributes": ("ABSENT", "-", "not generated", "P3", "composite devices"),
}
S = "2 Appendix C: Core Framework IDL (one row per declaration of the copy)"
for l in ref:
    k = key(l); kind, name = k
    scope = name
    if kind in ("op", "attr"): scope = name.rsplit("::", 1)[0]
    elif kind in ("exception", "struct", "enum", "typedef", "const"):
        parent = name.rsplit("::", 1)[0]
        scope = parent if parent in IF else None
    in1, in2 = k in g1k, k in g2k
    same1, same2 = in1 and g1k[k] == l, in2 and g2k[k] == l
    where = "Appendix C IDL (third-party copy of the JTNC 4.1 files, Geontech/sca-jtnc 9059fc2)"
    if kind in ("op", "attr", "interface"):
        st, real, miss, pr, sg = IF.get(scope, ("ABSENT", "-", "not generated", "P3", "-"))
        if not (in1 or in2): st, real, miss = "ABSENT", "-", "not in the generated IDL at 8ed8dc3"
        elif not (same1 or same2): miss = "generated IDL differs from the copy: " + (g2k.get(k) or g1k.get(k)) + " | " + miss
        if name.endswith("::runTest"): miss = "test 0 only, does nothing (S-09)"
    else:
        if same1 or same2: st, real, miss, pr, sg = "GENERATED", "generated IDL" + ("" if same2 else " (in framework/idl/CF_framework.idl, compiled at b698521; that file does not compile at eaea3ee)"), "-", "P3", "-"
        elif in1 or in2: st, real, miss, pr, sg = "PARTIAL", "generated IDL", "differs from the copy: " + (g2k.get(k) or g1k.get(k)), "P3", "align the typedef with the copy"
        else:
            st, real, miss, pr, sg = "ABSENT", "-", "type not generated", "P3", "-"
            if name.startswith("CF::complex") or "Seq" in name or name.endswith("Type") and kind == "typedef": sg = "primitive/complex sequence types: generate when sequence properties are emitted in IDL"
            if name.startswith("StandardEvent"): sg = "needed only with the event service"
            if name.startswith("PortTypes"): sg = "REDHAWK-era port types in the copy; not part of the base interfaces"
    add(S, l[:300], where, OBT, st, real, miss, pr, sg)

# ---------------------------------------------------------------- 3. Appendix D, per descriptor and per element
DESC = [("softpkg", "spd", "SPD software package descriptor"), ("softwarecomponent", "scd", "SCD software component descriptor"), ("properties", "prf", "PRF properties descriptor"),
        ("softwareassembly", "sad", "SAD software assembly descriptor"), ("deviceconfiguration", "dcd", "DCD device configuration descriptor"),
        ("domainmanagerconfiguration", "dmd", "DMD domain manager configuration descriptor"), ("devicepkg", "dpd", "DPD device package descriptor"),
        ("platformdeployment", "pdd", "PDD platform deployment descriptor"), ("applicationdeployment", "add", "ADD application deployment descriptor")]
VALID = {"spd": "valid against the 4.1 DTD copy (25 of 25 files at 8ed8dc3)", "prf": "valid (15 of 15); a u64/i64 property is declared ulong/long and its value is written unchecked (finding S-02)",
         "scd": "valid (15 of 15) since 8ed8dc3; invalid at every earlier commit I checked", "sad": "valid (5 of 5) since 8ed8dc3; invalid at every earlier commit I checked",
         "dcd": "valid (5 of 5) since 8ed8dc3; invalid at every earlier commit I checked", "dmd": "valid (5 of 5)", "dpd": "valid (5 of 5)", "pdd": "valid (5 of 5)", "add": "valid (5 of 5)"}
PRIO_EL = {"maxconnections": "P1", "identifier": "P3", "domainfinder": "P2", "domainmanager": "P1", "componentfactoryref": "P2", "externalports": "P1", "port": "P1", "usesdevice": "P1",
           "test": "P2", "struct": "P1", "simplesequence": "P1", "structsequence": "P2", "enumerations": "P2", "enumeration": "P2", "range": "P2", "units": "P2", "action": "P2",
           "deviceusedbythiscomponentref": "P3", "devicethatloadedthiscomponentref": "P2", "deployondevice": "P2", "devicepkgfile": "P2", "deploymentprefs": "P2", "stacksize": "P2", "priority": "P2",
           "coreaffinity": "P2", "componentsupportedinterface": "P2", "dependency": "P2", "processor": "P2"}
SUGG_EL = {"externalports": "add assembly.external_ports to the model; ApplicationManager::getProvidesPorts returns them", "port": "see externalports", "usesdevice": "-",
           "test": "add component.tests (id, inputs, results) and map to runTest", "struct": "-", "simplesequence": "-",
           "structsequence": "not in the schema (sequence of struct)", "enumerations": "add property.enumerations to the schema", "enumeration": "see enumerations", "range": "-",
           "units": "-", "action": "-",
           "deviceusedbythiscomponentref": "only needed here when this descriptor carries a connection to a device",
           "domainfinder": "generator code exists (README item 7) but no model I generated has a connection to a service: add one to a reference model and validate it", "identifier": "only needed when this descriptor carries connections", "domainmanager": "-",
           "componentfactoryref": "static factory per process", "deploymentprefs": "-", "devicepkgfile": "-",
           "stacksize": "context stack size is in the model (contexts): write it", "priority": "context priority is in the model: write it", "coreaffinity": "write from the deployment placement when a core is pinned",
           "deployondevice": "needed once an executable device per domain exists", "processor": "write the architecture of the domain from the board pack", "dependency": "not modelled"}
REQ = set()
def dtd_elements(path):
    REQ.clear()
    txt = open(path, encoding="utf-8").read(); txt = re.sub(r"<!--.*?-->", " ", txt, flags=re.S)
    els = re.findall(r"<!ELEMENT\s+(\S+)", txt)
    att = {}
    for m in re.finditer(r"<!ATTLIST\s+(\S+)\s+(.*?)>", txt, flags=re.S):
        body = re.sub(r"\([^)]*\)", "ENUM", m.group(2)); toks = body.split()
        names = []; i = 0
        while i < len(toks):
            names.append(toks[i]); i += 2
            if i < len(toks) and toks[i] in ("#REQUIRED", "#IMPLIED"):
                if toks[i] == "#REQUIRED": REQ.add((m.group(1), names[-1]))
                i += 1
            elif i < len(toks) and toks[i] == "#FIXED": i += 2
            elif i < len(toks): i += 1
        att.setdefault(m.group(1), []).extend(names)
    return els, att
S = "3 Appendix D-1: domain profile descriptors (per descriptor and per DTD element)"
for root, ext, title in DESC:
    els, att = dtd_elements(os.path.join(DTD, root + ".4.1.dtd"))
    files = sorted(glob.glob(os.path.join(GEN, "*", "gen", "sca", "**", "*." + ext + ".xml"), recursive=True))
    used, used_att = set(), {}
    for f in files:
        for e in ET.parse(f).iter():
            used.add(e.tag); used_att.setdefault(e.tag, set()).update(e.attrib.keys())
    where = "Appendix D-1 DTD " + root + ".4.1.dtd (third-party copy of the JTNC 4.1 files)"
    gen_where = ("host/wf/generators/sca/descriptors.py" if ext in ("spd", "scd", "prf", "sad", "dcd") else "host/wf/generators/sca/framework/descriptors.py") + " -> gen/sca/*." + ext + ".xml"
    whole = "GENERATED" if "valid (" in VALID[ext] or VALID[ext].startswith("valid against") else "PARTIAL"
    add(S, title + " as a whole", where, OBT, whole, gen_where, VALID[ext], "P1" if whole == "PARTIAL" else "P2", "see findings S-01, S-02 for the corrected forms" if whole == "PARTIAL" else "keep validating in tests/sca with the DTD copy")
    for e in dict.fromkeys(els):
        a_def = att.get(e, []); a_used = sorted(used_att.get(e, set()))
        a_missing = [a for a in a_def if a not in a_used]; a_extra = [a for a in a_used if a not in a_def]
        if e in used:
            st = "GENERATED"; miss = ""
            if a_missing: miss += "attributes of the DTD never written: " + ", ".join(a_missing) + ". "
            if a_extra: miss += "attributes written that the 4.1 DTD does not declare: " + ", ".join(a_extra) + ". "; st = "PARTIAL"
            req_missing = [a for a in a_missing if (e, a) in REQ]
            if req_missing: miss += "REQUIRED attributes missing (file invalid): " + ", ".join(req_missing) + ". "; st = "PARTIAL"
            if ext == "dcd" and e == "deviceconfiguration" and a_missing: miss += "Unwritten attributes take the DTD defaults. "
            if ext == "dcd" and e == "domainmanager": miss += "type is the WaveForge-specific value in_process (finding S-06). "
            pr = "P1" if a_extra or req_missing or st == "PARTIAL" else "P3"
            add(S, f"{ext.upper()} element <{e}>" + (f" (attributes: {', '.join(a_def)})" if a_def else ""), where, OBT, st, gen_where, miss or "-", pr, SUGG_EL.get("maxconnections" if "maxconnections" in a_missing else e, "-"))
        else:
            add(S, f"{ext.upper()} element <{e}>" + (f" (attributes: {', '.join(a_def)})" if a_def else ""), where, OBT, "ABSENT", "-", "not present in any output I generated at 8ed8dc3 (reference model x3 deployments, sca_showcase x2, my all-types model)", PRIO_EL.get(e, "P3"), SUGG_EL.get(e, "-"))
    for e in sorted(used - set(els)):
        add(S, f"{ext.upper()} element <{e}> written by WaveForge but NOT declared in the 4.1 DTD", where, OBT, "PARTIAL", gen_where, "2.2.2-era element; makes the file invalid against 4.1 (finding S-01)", "P1",
            {"corbaversion": "delete", "usagename": "SAD 4.1 componentinstantiation has no usagename (DCD has): delete from the SAD", "findcomponent": "delete (4.1 components register with the component registry)", "namingservice": "delete",
             "findby": "use domainfinder or deviceusedbythiscomponentref", "usesidentifier": "inside connectinterface use <identifier>", "providesidentifier": "inside connectinterface use <identifier>"}.get(e, "remove or rename"))
add(S, "Profile descriptor (profile element / CF 'profile' attribute strings naming the SPD/SAD/DCD file)", "SCA 4.1 Appendix D (profile string) - " + MEM, MEM, "PARTIAL", "CF::ComponentType.profile carries the SPD file name (framework tables)", "No profile.dtd in the 4.1 copy; not verified", "P3", "-")
add(S, "DOCTYPE declarations and public identifiers of all descriptors", "Appendix D-1 - " + MEM, MEM, "ABSENT", "No DOCTYPE is written (README item 1)", "A parsing core framework normally expects the DOCTYPE; identifiers are not in the copy either", "P2", "Add once the official identifiers are confirmed")

# ---------------------------------------------------------------- 4. Appendix B (from memory)
S = "4 Appendix B: Application Environment Profiles"
W = "SCA 4.1 Appendix B (AEP, lightweight AEP, ultra-lightweight AEP) - function tables not available here"
add(S, "AEP (full profile): the POSIX/C functions an application component may call (threads, mutexes, condition variables, semaphores, message queues, timers, clocks, signals subset, C library)", W, MEM, "ABSENT",
    "SPD aepcompliance is written as aep_non_compliant on purpose", "No statement or check of which OS functions generated or user code calls", "P2", "Generate a per-process list of external symbols (nm -u) and compare with an AEP allow-list in the agent's code scanner")
add(S, "Lightweight AEP (LwAEP): reduced set for resource-constrained processors (no file system, reduced process and signal support)", W, MEM, "ABSENT",
    "standard.profile 'lightweight' is accepted by the schema and echoed in the DMD oe_profile attribute", "The value does not change any generated code or check; nothing ties the RTOS OSAL (FreeRTOS) to the LwAEP function set", "P2", "Allow-list check as above with the LwAEP table; SPD aepcompliance=lw_aep_compliant only after it passes")
add(S, "Ultra-lightweight AEP (ULwAEP): minimal set for DSP-class targets", W, MEM, "ABSENT", "-", "No target or check", "P3", "-")
add(S, "Constraint on user code: application components use only AEP functions and the transfer mechanism; no direct hardware or OS access outside the profile", W, MEM, "PARTIAL",
    "host/wf/agent/aep.py and rule A-CODE-10 of host/wf/agent/checks.py (added in commit 8ed8dc3): warning for a call outside an AEP function list that the tool itself labels indicative", "The function list is not taken from the official Appendix B; the check is a warning in the agent layer, not part of generate or build; I did not test it; SPDs keep aep_non_compliant", "P2", "Replace the indicative list by the Appendix B tables once obtained; run the check in `wf build`")
add(S, "Constraint on generated code and runtime: runtime/platform/posix and freertos OSAL calls must be inside the claimed AEP", W, MEM, "ABSENT", "runtime/platform/posix/wf_osal_posix.c uses pthreads, clock_nanosleep, shm_open, mmap, unix sockets",
    "shm_open/mmap/sockets are outside the AEP application tables as far as I remember: they would have to be argued as part of the transfer mechanism/OE", "P2", "Document the OSAL as OE-side code, not application code")
add(S, "SPD implementation attribute aepcompliance (aep_compliant | lw_aep_compliant | aep_non_compliant)", "softpkg.4.1.dtd", OBT, "GENERATED", "descriptors.py:107 writes aep_non_compliant", "-", "P3", "-")

# ---------------------------------------------------------------- 5. Appendix E (from memory)
S = "5 Appendix E: platform specific models and transfer mechanisms"
W = "SCA 4.1 Appendix E and sub-appendices (E-1 application IDL profiles, E-2 CORBA PSM, E-3 language mappings) - not available here"
add(S, "IDL profiles for application interfaces (full / lightweight / ultra-lightweight IDL subsets allowed in port interfaces)", W, MEM, "PARTIAL",
    "gen/sca/idl/<Interface>.idl: one struct per message and one or more operations", "No check that the generated IDL stays inside the claimed IDL profile (e.g. any, unions, nested sequences)", "P2", "Add a profile rule to `wf validate` for message field types")
add(S, "CORBA PSM (CORBA/e Compact or Micro profile, RT CORBA features; corba_provider UOF)", W, MEM, "PARTIAL",
    "gen/sca_corba (omniORB 4.3 servants over the adapters, management plane only); built and the generated client's three scenarios run by me at 8ed8dc3; DMD and DCD say corba_provider=\"false\" also when this backend is generated", "No core framework over CORBA, no port object references, no data plane, one ORB only, IIOP without security; descriptors say corba_provider=false while a CORBA server is generated by default", "P2", "Decide which is the statement for the demo: set corba_provider from the selected backends, or explain that the CORBA server is an optional add-on")
add(S, "Transfer mechanism requirement: components communicate through the OE-provided transfer mechanism; 4.1 allows mechanisms other than CORBA", W, MEM, "RUNTIME",
    "runtime transports: in-process queues, shm ring, unix socket; FPGA AXI4-Stream bridge", "Native transports are not a standardised mechanism; no PSM document describes them", "P2", "Write a short PSM note: framing, typing, delivery guarantees")
add(S, "Language mapping of the CF IDL (IDL to C++; 4.1 also references IDL to C++11)", W, MEM, "PARTIAL", "gen/sca/include/CF/CF.hpp: WaveForge lightweight mapping (status codes, no exceptions); wf_sca/Raising.hpp offers exceptions",
    "Not the OMG C++ mapping; not ORB-interoperable", "P2", "Keep the label; Raising.hpp is the bridge for code that expects exceptions")
add(S, "Push interfaces and oneway semantics of data ports", W, MEM, "PARTIAL", "idl/<Interface>.idl: void push(in <Msg> msg), not oneway", "return_full overflow status has no IDL representation", "P3", "Document or add a boolean result")

# ---------------------------------------------------------------- 6. Appendix F (from memory, attribute names from the DTD copy)
S = "6 Appendix F: units of functionality and profiles"
W = "SCA 4.1 Appendix F; attribute names as found in domainmanagerconfiguration.4.1.dtd / deviceconfiguration.4.1.dtd of the copy"
def uof(item, st, real, miss, pr, sg, src=MEM, lw="-"):
    add(S, item + (f" [lightweight profile choice implies: {lw}]" if lw != "-" else ""), W, src, st, real, miss, pr, sg)
uof("Profiles: lightweight / medium / full (oe_profile attribute of DMD and DCD)", "PARTIAL", "schema standard.profile; DMD and DCD oe_profile=\"lightweight\" (8ed8dc3)",
    "The profile is echoed only: it has no effect on generated code, on the interface set of a component or on any check (finding S-05)", "P2", "Make the profile select the UOF attribute values and the interface set, or say that it is informative", OBT, "OE offers LwAEP; no file system, log, event or naming service required")
uof("UOF AEP provider / LwAEP provider (operating environment)", "EXTERNAL", "host OS / FreeRTOS", "not characterised", "P2", "State which AEP the target OS is expected to provide", MEM, "LwAEP")
uof("UOF Management registration (component registration, ComponentRegistry)", "RUNTIME", "framework registries", "static", "P2", "-", MEM, "required")
uof("UOF Interrogable (identifier, query of properties / deployment attributes)", "RUNTIME", "ComponentIdentifier, PropertySet::query, DeploymentAttributes", "-", "P2", "-", MEM, "optional")
uof("UOF Configurable (PropertySet::configure)", "RUNTIME", "Resource::configure", "-", "P1", "-", MEM, "optional per component")
uof("UOF Controllable (ControllableInterface)", "RUNTIME", "Resource::start/stop", "component-level stop does not stop processing (finding S-01)", "P1", "-", MEM, "optional per component")
uof("UOF Testable (TestableInterface)", "PARTIAL", "Resource::runTest", "no real tests", "P2", "let the profile drop TestableInterface when the model has no tests", MEM, "normally omitted")
uof("UOF Connectable (PortAccessor)", "RUNTIME", "Resource::connectUsesPorts/disconnectPorts", "static table", "P1", "-", MEM, "required for components with ports")
uof("UOF Releasable / LifeCycle", "RUNTIME", "Resource::initialize/releaseObject", "-", "P1", "-", MEM, "required")
uof("UOF Deployment (ApplicationFactory, device manager deployment of components)", "PARTIAL", "framework::ApplicationFactory", "static", "P2", "-", MEM, "required")
uof("UOF Application installable (DMD app_installable)", "PARTIAL", "DMD writes \"true\"; DomainManager::installApplication accepts only the compiled-in SAD", "the attribute claims more than the facade does", "P2", "write \"false\" or explain", OBT, "optional")
uof("UOF Application releasable (DMD app_releasable)", "RUNTIME", "DMD \"true\"; Application::releaseObject", "an application cannot be created again after release", "P2", "-", OBT, "optional")
uof("UOF Application backwards compatible (2.2.2 applications; DMD app_backwards_compatible)", "NOT APPLICABLE", "DMD \"false\"", "-", "P3", "-", OBT, "not selected")
uof("UOF Application deployment data (ADD; DMD app_deployment_data)", "GENERATED", "DMD \"true\"; <Model>.add.xml", "SAD does not reference the ADD (deploymentprefs)", "P2", "write deploymentprefs", OBT, "optional")
uof("UOF Channel extension (PDD channels; DMD channel_extension)", "GENERATED", "DMD \"true\"; <Board>_<deployment>.pdd.xml", "meaning of channel is WaveForge's reading", "P2", "-", OBT, "optional")
uof("UOF Nested deployment (DMD nested_deployment)", "NOT APPLICABLE", "DMD \"false\"", "-", "P3", "-", OBT, "not selected")
uof("UOF Application/assembly controller cardinality (DMD accardinality single|multiple)", "GENERATED", "DMD \"single\"", "-", "P3", "-", OBT, "single")
uof("UOF Event channel (DMD event_channel)", "NOT APPLICABLE", "DMD \"false\"", "-", "P3", "-", OBT, "not selected")
uof("UOF Log producer / log capable (DMD log_producer; DCD log_capable, log_producer)", "NOT APPLICABLE", "DMD \"false\"; DCD attributes not written (defaults \"false\")", "-", "P3", "-", OBT, "not selected")
uof("UOF CORBA provider (DMD/DCD corba_provider)", "PARTIAL", "DMD and DCD \"false\" (8ed8dc3); gen/sca_corba is generated by default", "attribute does not follow the selected backends", "P3", "derive from the backends", OBT, "not selected")
uof("UOF Device manager deployment data (DCD devicemgr_deployment_data)", "NOT APPLICABLE", "not written (default \"false\")", "-", "P3", "-", OBT, "not selected")
uof("UOF Platform component factory deployment (DCD platformcomponentfactorydeployment)", "PARTIAL", "not written (default \"true\")", "default claims a capability that does not exist", "P2", "write \"false\"", OBT, "not selected")
uof("UOF Component factory (ApplicationComponentFactoryComponent)", "PARTIAL", "IDL only", "no realisation", "P2", "static factory", MEM, "optional")
uof("UOF Loadable / Executable device", "PARTIAL", "wf_sca::Device load/execute always fail", "no executable device", "P1", "static executable device", MEM, "executable device needed for deployment")
uof("UOF Aggregate (composite) device", "ABSENT", "-", "-", "P3", "-", MEM, "not selected")
uof("Requirement tagging: each UOF is a set of numbered SCA requirements; conformance is claimed per requirement", "PARTIAL", "gen/sca/traceability.csv has an empty official_tag column", "no requirement numbers at all", "P2", "fill official_tag from the Appendix F requirement list once it is available")

# ---------------------------------------------------------------- 7. OE, security, naming/registration (from memory)
S = "7 Operating environment, security, naming and registration"
W = "SCA 4.1 main document (operating environment, registration) - " + MEM
add(S, "OE: operating system providing the AEP; real-time behaviour", W, MEM, "EXTERNAL", "Linux host, FreeRTOS POSIX simulator; board packs", "no AEP statement per board pack", "P2", "add an 'aep' field to the board pack and write SPD os/processor from it")
add(S, "OE: transfer mechanism provided by the platform", W, MEM, "RUNTIME", "runtime/transports", "see Appendix E rows", "P2", "-")
add(S, "OE: core framework (domain manager, device managers, factories) provided by the platform", W, MEM, "PARTIAL", "static facade gen/sca/framework", "not a core framework", "P2", "-")
add(S, "OE: SPD implementation selection by os / processor / dependency matching against device properties", W, MEM, "PARTIAL", "SPD writes <os name=...>; no processor element; devices have no allocation properties for os/processor",
    "matching cannot work: no executable device publishes os_name/processor_name", "P2", "write processor from the board pack; give the generated executable device those allocation properties")
add(S, "Security: push registration instead of naming-service lookups (4.1 least-privilege change)", W, MEM, "PARTIAL", "facade registers components itself; descriptors no longer name a naming service (8ed8dc3)", "registration is a table operation inside one process, not a call on a registry object reference", "P2", "-")
add(S, "Security: components receive only the references they need (connections made by the framework); no global lookup", W, MEM, "RUNTIME", "static connection table; PortAccessor switches rows", "DomainManager::findComponent is a global lookup helper", "P3", "keep it out of component code")
add(S, "Security: file access control, domain separation (red/black), cryptographic subsystem interfaces", W, MEM, "ABSENT", "-", "out of scope of the current product; no security supplement in 4.1 as far as I remember", "P3", "-")
add(S, "Security of the generated artefacts: integrity of descriptors and binaries (signing, load authentication)", W, MEM, "ABSENT", "-", "not addressed", "P3", "-")
add(S, "Registration: componentinstantiation ids, usagename (DCD), deployed component names (ADD deployedname)", "deviceconfiguration.4.1.dtd, applicationdeployment.4.1.dtd", OBT, "GENERATED", "DCD usagename = instance id; ADD deployedname = model name", "-", "P3", "-")
add(S, "Registration: DCD <domainmanager name type> tells the device manager how to find the domain's registry", "deviceconfiguration.4.1.dtd", OBT, "PARTIAL", "DCD writes <domainmanager name=\"<model>_<deployment>\" type=\"in_process\"/> (8ed8dc3)", "type value is WaveForge-specific; a core framework would not know it (finding S-06)", "P3", "document, or use the value the target core framework expects")
add(S, "Naming: repository ids of interfaces (IDL:<module>/<Interface>:1.0) and supportsinterface names", "softwarecomponent.4.1.dtd", OBT, "GENERATED", "SCD repid attributes; ids checked with omniidl against the generated IDL", "componentrepid is a WaveForge-defined id", "P3", "-")
add(S, "Naming: DCE UUID identifiers for softpkg, implementation, deviceconfiguration, domainmanagerconfiguration", "softpkg.4.1.dtd (id ID #REQUIRED)", OBT, "GENERATED", "uuid5-derived 'DCE:' ids (common.py dce())", "stable across generations; not random UUIDs", "P3", "-")

with open(OUT, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["section", "sca_item", "where_defined", "source_of_definition", "waveforge_status", "where_realised_in_repo", "what_is_missing", "priority", "suggestion"])
    w.writerows(rows)
from collections import Counter
print(len(rows), "rows;", dict(Counter(r[4] for r in rows)), dict(Counter(r[7] for r in rows)), dict(Counter(r[3] for r in rows)))
for s, n in Counter(r[0] for r in rows).items(): print("  ", n, s)
