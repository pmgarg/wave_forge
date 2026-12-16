"""SCA-REST: the platform component factory (gap row 28; SCA 4.1 3.1.3.5.2.5; SCA416, SCA527, SCA567,
SCA449, SCA438, SCA439).

The DCD of the CPU domain that runs the facade's process places one PlatformComponentFactoryComponent
(`<domain>_platform_component_factory`, framework/PlatformComponentFactory.spd.xml, deployondevice
the executable device of the domain), names it with `componentfactoryref` in the componentinstantiation
of each device and service of that process, and says platformcomponentfactorydeployment="true".

Generated code (read back from the DCDs, like PlatformDeployment):

  framework/include/wf_sca/PlatformComponentFactory.hpp
  framework/src/PlatformComponentFactory.cpp

DeviceManager::registerDevice of a component with a componentfactoryref first deploys the factory with
the execute parameters COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449): it takes its identifier
from the first and registers with the manager the second names (type PLATFORM_COMPONENT_FACTORY_COMPONENT).
Then the manager calls createComponent with the qualifiers of SCA438 (DEVICE_ID) or SCA439
(SERVICE_NAME, "<usagename>\\<type>"). The factory deploys device and service components only (SCA416);
the component is already linked into the process, so createComponent hands out its object once. Then the
manager initialises, configures and registers the component as before. releaseObject of the factory
releases what it created that is still registered, then unregisters the factory (DeviceManager::shutdown
reaches it in reverse registration order).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

FACTORY_SPD = "framework/PlatformComponentFactory.spd.xml"
FILE_ID = "spd.wf.PlatformComponentFactory"


def factory_id(domain: str) -> str:
    return f"{domain}_platform_component_factory"


def facade_process(view) -> dict | None:
    """The Linux process the facade's tables are generated for (as FwView.process)."""
    linux = [p for p in view.ir["processes"] if p["kind"] == "linux"]
    kinds = {i["id"]: i["kind"] for i in view.ir["instances"]}
    if not linux:
        return None
    return max(linux, key=lambda p: sum(1 for i in p["instances"] if kinds.get(i) == "application"))


def deployed_by_factory(view, domain: str) -> list[dict]:
    """Device and service instances of the facade's process placed in the DCD of `domain`."""
    proc = facade_process(view)
    if proc is None or proc["domain"] != domain:
        return []
    return [i for i in view.ir["instances"] if view.placed_in.get(i["id"]) == domain
            and i["kind"] in ("device", "service") and not view.is_fpga(i) and i["process"] == proc["id"]]


def componentfactoryref_hook(view, ci, inst: dict) -> None:
    """componentfactoryref of a device or service the factory deploys (called by descriptors._placement
    after componentproperties: the DTD order is usagename, componentproperties, componentfactoryref,
    coreaffinity)."""
    domain = view.placed_in.get(inst["id"])
    if domain in (None, "sad") or inst not in deployed_by_factory(view, domain):
        return
    ci.comment(f"Deployed through the platform component factory {factory_id(domain)} (SCA438/SCA439): "
               "createComponent hands out this component, which is linked into the process.")
    ci.add("componentfactoryref", [("refid", factory_id(domain))])


def dcd_hook(view, domain: str, root) -> None:
    """The factory's componentfile and componentplacement, after the platform devices of WP-C, and
    platformcomponentfactorydeployment="true" (called by descriptors.dcd after platform_devices.dcd_hook)."""
    from wf.generators.sca import platform_devices
    from wf.generators.sca.xmlw import Element
    if not deployed_by_factory(view, domain) or view.domains[domain]["kind"] == "fpga":
        return
    root.attrs = [(k, "true" if k == "platformcomponentfactorydeployment" else v) for k, v in root.attrs]
    files = next(c for c in root.children if isinstance(c, Element) and c.tag == "componentfiles")
    part = next(c for c in root.children if isinstance(c, Element) and c.tag == "partitioning")
    files.add("componentfile", [("id", FILE_ID), ("type", "SPD")]).add("localfile", [("name", FACTORY_SPD)])
    node = Element("componentplacement")
    node.add("componentfileref", [("refid", FILE_ID)])
    node.add("deployondevice", [("refid", platform_devices.executable_device_id(domain))])
    node.comment("PlatformComponentFactoryComponent of this device manager (SCA 4.1 3.1.3.5.2.5): the device "
                 "manager starts it with COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449), then asks it "
                 "for every component whose componentinstantiation has a componentfactoryref to it.")
    ci = node.add("componentinstantiation", [("id", factory_id(domain))])
    ci.add("usagename", text=factory_id(domain))
    # after the board aggregate and the executable device, before the model's components
    at = 0
    for n, child in enumerate(part.children):
        if isinstance(child, Element) and child.tag == "componentplacement":
            ref = next((c for c in child.children if isinstance(c, Element) and c.tag == "componentfileref"), None)
            if ref is not None and dict(ref.attrs).get("refid") in ("spd.wf.BoardDevice", "spd.wf.ExecutableDevice"):
                at = n + 1
    part.children.insert(at, node)


# ------------------------------------------------------------------------------- tables
def rows(fw, by_path: dict[str, str]) -> list[dict]:
    """The factories of the generated DCDs, each with the components whose componentfactoryref names it."""
    out = []
    for m in fw.device_managers:
        text = by_path.get("gen/sca/" + m["profile"], "")
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except ET.ParseError:
            continue
        files = {f.get("id"): (f.find("localfile").get("name") if f.find("localfile") is not None else None)
                 for f in root.iter("componentfile")}
        found = {}
        for placement in root.iter("componentplacement"):
            ref = placement.find("componentfileref")
            if ref is None or files.get(ref.get("refid")) != FACTORY_SPD:
                continue
            on = placement.find("deployondevice")
            for ci in placement.findall("componentinstantiation"):
                found[ci.get("id")] = {"identifier": ci.get("id"), "manager": m["identifier"], "descriptor": m["profile"],
                                       "on": on.get("refid") if on is not None else None, "components": []}
        for ci in root.iter("componentinstantiation"):
            ref = ci.find("componentfactoryref")
            if ref is not None and ref.get("refid") in found:
                found[ref.get("refid")]["components"].append(ci.get("id"))
        out += list(found.values())
    return out


def capacity(fw) -> int:
    """Factories that can register at most: one per DCD."""
    return len(fw.device_managers)


HEADER = r"""// wf_sca/PlatformComponentFactory.hpp - the platform component factories of the DCDs
// (SCA 4.1 3.1.3.5.2.5 PlatformComponentFactoryComponent; SCA416, SCA527, SCA567, SCA449, SCA438, SCA439).
//
// Generated by WaveForge @TOOL@ (SCA backend, framework facade). Do not edit.
//
// SCA 4.1-aligned, not assessed. A DeviceManager deploys the factory its DCD places with the execute
// parameters COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449); the factory registers with that
// manager. For every componentinstantiation with a componentfactoryref to it, the manager calls
// createComponent with DEVICE_ID (SCA438) or SERVICE_NAME (SCA439) as qualifiers. The factory deploys
// only device and service components (SCA416); they are linked into the process, so createComponent
// hands out the object of one once. Static storage, no heap, no exceptions.
#ifndef WF_SCA_PLATFORM_COMPONENT_FACTORY_HPP
#define WF_SCA_PLATFORM_COMPONENT_FACTORY_HPP

#include <cstddef>

#include "CF/CFFramework.hpp"
#include "wf_sca/Framework.hpp"

namespace wf_sca {
namespace framework {
namespace pcf {

constexpr const char *EXEC_COMPONENT_IDENTIFIER = "COMPONENT_IDENTIFIER";   // SCA449
constexpr const char *EXEC_COMPONENT_REGISTRY_IOR = "COMPONENT_REGISTRY_IOR";
constexpr const char *QUALIFIER_DEVICE_ID = "DEVICE_ID";                     // SCA438
constexpr const char *QUALIFIER_COMPOSITE_DEVICE_IOR = "Composite_DEVICE_IOR";
constexpr const char *QUALIFIER_COMPOSITE_DEVICE_IOR_ALT = "COMPOSITE_DEVICE_IOR";
constexpr const char *QUALIFIER_SERVICE_NAME = "SERVICE_NAME";               // SCA439

// One factory of a DCD and the components whose componentfactoryref names it.
struct FactoryEntry {
    const char *identifier;        // componentinstantiation id
    const char *deviceManager;     // identifier of the DCD's device manager
    const char *descriptor;        // the DCD file
    const char *deployedOn;        // deployondevice refid, or null
    const char *const *components;
    std::size_t componentCount;
};

struct Tables {
    const FactoryEntry *factories;
    std::size_t count;
};

const Tables &tables() noexcept;
const FactoryEntry *findEntry(const char *identifier) noexcept;
// The entry of the factory whose componentfactoryref the DCD gives `component`, or null.
const FactoryEntry *entryOf(const char *component) noexcept;

class PlatformComponentFactory final : public CF::ComponentIdentifier,
                                       public CF::LifeCycle,
                                       public CF::ComponentFactory {
public:
    static constexpr std::size_t IDENTIFIER_BYTES = 64;

    PlatformComponentFactory() noexcept;
    PlatformComponentFactory(const PlatformComponentFactory &) = delete;
    PlatformComponentFactory &operator=(const PlatformComponentFactory &) = delete;

    // The start-up of the factory with its execute parameters (SCA449), in this order:
    // COMPONENT_IDENTIFIER sets identifier; LifeCycle::initialize; COMPONENT_REGISTRY_IOR, when given,
    // names the manager it registers with (type PLATFORM_COMPONENT_FACTORY_COMPONENT).
    // OK; EXECUTE_FAIL when COMPONENT_IDENTIFIER is missing, no string, empty or too long, or the factory
    // was started or released already; INVALID_OBJECT_REFERENCE when the registry does not resolve;
    // INVALID_STATE when the manager refuses the registration (the factory is released again).
    CF::Status execute(const FactoryEntry &entry, Node &node, const CF::Properties &parameters) noexcept;

    // CF::ComponentIdentifier: from COMPONENT_IDENTIFIER; "" before execute.
    const char *identifier() const noexcept override { return identifier_; }
    // CF::LifeCycle. initialize: accepts createComponent from now on (execute calls it).
    // releaseObject: unregisters (and so releases) every component it created that is still
    // registered, in reverse order, then unregisters itself; createComponent is refused afterwards.
    CF::Status initialize() noexcept override;
    CF::Status releaseObject() noexcept override;
    bool initialized() const noexcept { return initialized_; }
    bool released() const noexcept { return released_; }

    // CF::ComponentFactory. CREATE_COMPONENT_FAILURE when: not initialised; `componentId` is an
    // application component (SCA416) or not one this factory's componentfactoryrefs name; a
    // qualifier is missing (DEVICE_ID for a device, SERVICE_NAME "<usagename>\<type>" for a service),
    // does not match, is no string or is not defined (the DCD has no factoryparam); a composite
    // device reference is given (the component has no compositepartofdevice); the component was
    // created already. `component` receives the component's identifier, profile, type and object.
    CF::FrameworkStatus createComponent(const char *componentId, const CF::Properties &qualifiers,
                                        CF::ComponentType &component) noexcept override;

    CF::ComponentSequence createdComponents() const noexcept { return {created_.items, created_.length}; }
    // The device manager could not deploy a component this factory created (initialize, configure
    // or registration failed and it released the component): it may be created again. false: not created.
    bool discard(const char *componentId) noexcept;
    const FactoryEntry *entry() const noexcept { return entry_; }
    DeviceManager *manager() const noexcept { return manager_; }
    CF::ComponentType componentType() noexcept;   // type PLATFORM_COMPONENT_FACTORY_COMPONENT
    const ErrorInfo &lastError() const noexcept { return error_; }

private:
    CF::FrameworkStatus refuse(const char *subject, const char *message) noexcept;

    const FactoryEntry *entry_;
    Node *node_;
    DeviceManager *manager_;
    bool initialized_;
    bool released_;
    char identifier_[IDENTIFIER_BYTES];
    FixedTable<CF::ComponentType, WF_SCA_FW_MAX_COMPONENTS> created_;
    ErrorInfo error_;
};

// The factory object of an entry (static storage), or null.
PlatformComponentFactory *factory(const char *identifier) noexcept;

// DeviceManager hooks.
// Deploys the factory of `entry` for `manager` unless it runs: builds COMPONENT_IDENTIFIER and
// COMPONENT_REGISTRY_IOR and calls execute. `status` is what execute returned.
CF::FrameworkStatus deploy(DeviceManager &manager, Node &node, const FactoryEntry &entry, CF::Status &status) noexcept;
// The execute parameters the factory was started with; null before.
const CF::Properties *execParams(const char *identifier) noexcept;
// The qualifiers of SCA438 / SCA439 for `component` (static storage, valid until the next call).
CF::Properties qualifiers(const ComponentEntry &component) noexcept;
bool belongsTo(const char *deviceManager, const char *identifier) noexcept;
// After the manager removed the registration of a factory: release it if it is not released yet.
bool releaseUnregistered(const char *identifier) noexcept;

}  // namespace pcf
}  // namespace framework
}  // namespace wf_sca

#endif
"""

SOURCE = r"""
namespace {

constexpr std::size_t kSlots = sizeof k_factories / sizeof k_factories[0];

alignas(pcf::PlatformComponentFactory) unsigned char g_storage[kSlots][sizeof(pcf::PlatformComponentFactory)];
pcf::PlatformComponentFactory *g_factory[kSlots] = {};
wf_sca::ExecParams g_params[kSlots];
bool g_started[kSlots] = {};

// qualifiers() storage
CF::DataType g_qualifier_items[1];
char g_service_name[2 * pcf::PlatformComponentFactory::IDENTIFIER_BYTES + 2];   // "<usagename>\\<type>"

bool same(const char *a, const char *b) noexcept {
    return a != nullptr && b != nullptr && std::strcmp(a, b) == 0;
}

std::size_t indexOf(const char *identifier) noexcept {
    for (std::size_t i = 0; i < k_tables.count; i++) {
        if (same(k_tables.factories[i].identifier, identifier)) {
            return i;
        }
    }
    return kSlots;
}

// The STRING value of `id`, or null; `bad` set when present but not a string.
const char *stringOf(const CF::Properties &properties, const char *id, bool &bad) noexcept {
    for (std::size_t i = 0; i < properties.length; i++) {
        const CF::DataType &item = properties.items[i];
        if (same(item.id, id)) {
            if (item.type != CF::PropertyType::STRING || item.data == nullptr) {
                bad = true;
                return nullptr;
            }
            return static_cast<const char *>(item.data);
        }
    }
    return nullptr;
}

bool isDevice(CF::ComponentEnumType type) noexcept {
    return type == CF::ComponentEnumType::DEVICE_COMPONENT || type == CF::ComponentEnumType::LOADABLE_DEVICE_COMPONENT
        || type == CF::ComponentEnumType::EXECUTABLE_DEVICE_COMPONENT;
}

bool isService(CF::ComponentEnumType type) noexcept {
    return type == CF::ComponentEnumType::SERVICE_COMPONENT || type == CF::ComponentEnumType::MANAGEABLE_SERVICE_COMPONENT;
}

bool knownQualifier(const char *id) noexcept {
    return same(id, pcf::QUALIFIER_DEVICE_ID) || same(id, pcf::QUALIFIER_SERVICE_NAME)
        || same(id, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR) || same(id, pcf::QUALIFIER_COMPOSITE_DEVICE_IOR_ALT);
}

}  // namespace

namespace wf_sca {
namespace framework {

const pcf::Tables &pcf::tables() noexcept {
    return k_tables;
}

const pcf::FactoryEntry *pcf::findEntry(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    return i < k_tables.count ? &k_tables.factories[i] : nullptr;
}

const pcf::FactoryEntry *pcf::entryOf(const char *component) noexcept {
    for (std::size_t i = 0; i < k_tables.count; i++) {
        for (std::size_t k = 0; k < k_tables.factories[i].componentCount; k++) {
            if (same(k_tables.factories[i].components[k], component)) {
                return &k_tables.factories[i];
            }
        }
    }
    return nullptr;
}

// ============================================================ PlatformComponentFactory
pcf::PlatformComponentFactory::PlatformComponentFactory() noexcept
    : entry_(nullptr), node_(nullptr), manager_(nullptr), initialized_(false), released_(false), identifier_{},
      created_{{}, 0}, error_{nullptr, nullptr, WF_OK, nullptr} {}

CF::FrameworkStatus pcf::PlatformComponentFactory::refuse(const char *subject, const char *message) noexcept {
    error_ = {"createComponent", subject, WF_INVALID, message};
    if (node_ != nullptr) {
        node_->trace("createComponent", subject, WF_INVALID, message);
    }
    return CF::FrameworkStatus::CREATE_COMPONENT_FAILURE;
}

CF::Status pcf::PlatformComponentFactory::execute(const FactoryEntry &entry, Node &node,
                                                  const CF::Properties &parameters) noexcept {
    bool bad = false;
    const char *id = stringOf(parameters, EXEC_COMPONENT_IDENTIFIER, bad);
    const char *registry = stringOf(parameters, EXEC_COMPONENT_REGISTRY_IOR, bad);
    if (bad || id == nullptr || id[0] == '\0' || std::strlen(id) >= IDENTIFIER_BYTES || initialized_ || released_) {
        error_ = {"execute", id != nullptr ? id : EXEC_COMPONENT_IDENTIFIER, WF_INVALID,
                  "COMPONENT_IDENTIFIER missing or unusable, or the factory was started already"};
        return CF::Status::EXECUTE_FAIL;
    }
    DeviceManager *manager = nullptr;
    if (registry != nullptr) {
        manager = platform::managerOfRegistry(registry);
        if (manager == nullptr) {
            error_ = {"execute", registry, WF_INVALID, "COMPONENT_REGISTRY_IOR does not resolve"};
            return CF::Status::INVALID_OBJECT_REFERENCE;
        }
    }
    std::memcpy(identifier_, id, std::strlen(id) + 1);   // SCA449 2.
    entry_ = &entry;
    node_ = &node;
    (void)initialize();
    if (manager != nullptr) {   // SCA449 1.: register with that registry
        manager_ = manager;
        if (manager->registerComponent(componentType()) != CF::FrameworkStatus::OK) {
            error_ = manager->lastError();
            manager_ = nullptr;
            (void)releaseObject();
            return CF::Status::INVALID_STATE;
        }
    }
    return CF::Status::OK;
}

CF::Status pcf::PlatformComponentFactory::initialize() noexcept {
    if (released_ || entry_ == nullptr) {
        return CF::Status::INITIALIZE_ERROR;
    }
    initialized_ = true;
    return CF::Status::OK;
}

CF::Status pcf::PlatformComponentFactory::releaseObject() noexcept {
    if (released_) {
        return CF::Status::OK;
    }
    released_ = true;
    initialized_ = false;
    CF::Status result = CF::Status::OK;
    for (std::size_t i = created_.length; manager_ != nullptr && i-- > 0;) {
        const CF::ComponentSequence deployed = manager_->deployedComponents();
        bool registered = false;
        for (std::size_t k = 0; k < deployed.length; k++) {
            registered = registered || same(deployed.items[k].identifier, created_.items[i].identifier);
        }
        if (registered && manager_->unregisterComponent(created_.items[i].identifier) != CF::FrameworkStatus::OK) {
            result = CF::Status::RELEASE_ERROR;
        }
    }
    created_.length = 0;
    if (manager_ != nullptr) {
        DeviceManager *manager = manager_;
        manager_ = nullptr;
        const CF::ComponentSequence deployed = manager->deployedComponents();
        for (std::size_t k = 0; k < deployed.length; k++) {
            if (same(deployed.items[k].identifier, identifier_)) {
                (void)manager->unregisterComponent(identifier_);
                break;
            }
        }
    }
    if (node_ != nullptr) {
        node_->trace("releaseObject", identifier_, result == CF::Status::OK ? WF_OK : WF_STATE, "platform component factory");
    }
    return result;
}

CF::FrameworkStatus pcf::PlatformComponentFactory::createComponent(const char *componentId,
                                                                   const CF::Properties &qualifiers,
                                                                   CF::ComponentType &component) noexcept {
    component = CF::ComponentType{};
    if (!initialized_ || entry_ == nullptr || node_ == nullptr) {
        return refuse(componentId, "the platform component factory is not initialised");
    }
    const ComponentEntry *target = node_->findComponent(componentId);
    if (target != nullptr && !isDevice(target->type) && !isService(target->type)) {
        return refuse(componentId, "SCA416: a platform component factory deploys only devices and services");
    }
    bool named = false;
    for (std::size_t k = 0; k < entry_->componentCount; k++) {
        named = named || same(entry_->components[k], componentId);
    }
    if (target == nullptr || !named) {
        return refuse(componentId, "not a component of this factory (no componentfactoryref names it)");
    }
    bool bad = false;
    for (std::size_t i = 0; i < qualifiers.length; i++) {
        if (!knownQualifier(qualifiers.items[i].id)) {
            return refuse(qualifiers.items[i].id, "qualifier not defined (the DCD has no factoryparam)");
        }
    }
    const bool device = isDevice(target->type);
    if (device) {   // SCA438
        const char *id = stringOf(qualifiers, QUALIFIER_DEVICE_ID, bad);
        if (bad || id == nullptr || !same(id, componentId)) {
            return refuse(componentId, "DEVICE_ID qualifier missing, no string, or not the componentinstantiation id");
        }
        if (stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR, bad) != nullptr
            || stringOf(qualifiers, QUALIFIER_COMPOSITE_DEVICE_IOR_ALT, bad) != nullptr || bad) {
            return refuse(componentId, "composite device reference given: the DCD has no compositepartofdevice for it");
        }
    } else {   // SCA439
        const char *name = stringOf(qualifiers, QUALIFIER_SERVICE_NAME, bad);
        const std::size_t length = std::strlen(componentId);
        if (bad || name == nullptr || std::strncmp(name, componentId, length) != 0 || name[length] != '\\'
            || name[length + 1] == '\0') {
            return refuse(componentId, "SERVICE_NAME qualifier missing or not \"<usagename>\\<type>\"");
        }
    }
    for (std::size_t i = 0; i < created_.length; i++) {
        if (same(created_.items[i].identifier, componentId)) {
            return refuse(componentId, "created already: the static image holds one instance");
        }
    }
    wf_component *object = node_->runtimeComponent(*target);
    if (target->local && object == nullptr) {
        return refuse(componentId, "the process has no such component");
    }
    component = {target->identifier, target->softwareProfile, target->type, object};
    if (!created_.push(component)) {
        component = CF::ComponentType{};
        return refuse(componentId, "the factory's table is full");
    }
    node_->trace("createComponent", componentId, WF_OK, identifier_);
    return CF::FrameworkStatus::OK;
}

bool pcf::PlatformComponentFactory::discard(const char *componentId) noexcept {
    for (std::size_t i = 0; i < created_.length; i++) {
        if (same(created_.items[i].identifier, componentId)) {
            created_.removeAt(i);
            return true;
        }
    }
    return false;
}

CF::ComponentType pcf::PlatformComponentFactory::componentType() noexcept {
    return {identifier_, "@FACTORY_SPD@", CF::ComponentEnumType::PLATFORM_COMPONENT_FACTORY_COMPONENT, this};
}

// ====================================================================== module functions
pcf::PlatformComponentFactory *pcf::factory(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    if (i >= k_tables.count) {
        return nullptr;
    }
    if (g_factory[i] == nullptr) {
        g_factory[i] = new (g_storage[i]) PlatformComponentFactory();
    }
    return g_factory[i];
}

CF::FrameworkStatus pcf::deploy(DeviceManager &manager, Node &node, const FactoryEntry &entry,
                                CF::Status &status) noexcept {
    status = CF::Status::OK;
    const std::size_t i = indexOf(entry.identifier);
    PlatformComponentFactory *f = factory(entry.identifier);
    if (f == nullptr || !same(entry.deviceManager, manager.identifier())) {
        status = CF::Status::INVALID_OBJECT_REFERENCE;
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    if (f->initialized()) {
        return CF::FrameworkStatus::OK;
    }
    wf_sca::ExecParams &params = g_params[i];
    params.~ExecParams();
    new (&params) wf_sca::ExecParams();
    char reference[wf_sca::ObjectReferences::REFERENCE_BYTES] = {};
    if (!platform::registryReference(manager, reference, sizeof reference)) {
        status = CF::Status::INVALID_OBJECT_REFERENCE;
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    (void)params.add(EXEC_COMPONENT_REGISTRY_IOR, reference);   // SCA449 1.
    (void)params.add(EXEC_COMPONENT_IDENTIFIER, entry.identifier);   // SCA449 2.
    status = f->execute(entry, node, params.properties());
    if (status != CF::Status::OK) {
        return CF::FrameworkStatus::REGISTER_ERROR;
    }
    g_started[i] = true;
    node.trace("execute", entry.identifier, WF_OK, "platform component factory (COMPONENT_IDENTIFIER, COMPONENT_REGISTRY_IOR)");
    return CF::FrameworkStatus::OK;
}

const CF::Properties *pcf::execParams(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    return i < k_tables.count && g_started[i] ? &g_params[i].properties() : nullptr;
}

CF::Properties pcf::qualifiers(const ComponentEntry &component) noexcept {
    CF::DataType &item = g_qualifier_items[0];
    item = CF::DataType{};
    item.type = CF::PropertyType::STRING;
    if (isService(component.type)) {   // SCA439: "<usagename>\<type>"
        (void)std::snprintf(g_service_name, sizeof g_service_name, "%s\\%s", component.identifier,
                            component.componentType != nullptr ? component.componentType : "service");
        item.id = QUALIFIER_SERVICE_NAME;
        item.data = g_service_name;
        item.bytes = std::strlen(g_service_name) + 1;
    } else {   // SCA438: DEVICE_ID; no Composite_DEVICE_IOR (no compositepartofdevice)
        item.id = QUALIFIER_DEVICE_ID;
        item.data = const_cast<char *>(component.identifier);
        item.bytes = std::strlen(component.identifier) + 1;
    }
    return {g_qualifier_items, 1, 1};
}

bool pcf::belongsTo(const char *deviceManager, const char *identifier) noexcept {
    const FactoryEntry *e = findEntry(identifier);
    return e != nullptr && same(e->deviceManager, deviceManager);
}

bool pcf::releaseUnregistered(const char *identifier) noexcept {
    const std::size_t i = indexOf(identifier);
    PlatformComponentFactory *f = i < k_tables.count ? g_factory[i] : nullptr;
    if (f == nullptr || f->released() || !f->initialized()) {
        return false;
    }
    (void)f->releaseObject();
    return true;
}

}  // namespace framework
}  // namespace wf_sca
"""


def source(fw, factories: list[dict]) -> str:
    from wf.generators.sca.framework.code import c_string
    lines = [f"// PlatformComponentFactory.cpp - the platform component factories of deployment {fw.deployment} of "
             f"model {fw.model}.",
             "//",
             f"// Generated by WaveForge {fw.tool} (SCA backend, framework facade). Do not edit.",
             "// The tables are read from the generated DCDs (componentplacement of",
             f"// {FACTORY_SPD}, componentfactoryref). SCA 4.1-aligned, not assessed.",
             '#include "wf_sca/PlatformComponentFactory.hpp"', "",
             "#include <cstdio>", "#include <cstring>", "#include <new>", "",
             '#include "wf_sca/ExecParams.hpp"', '#include "wf_sca/PlatformDeployment.hpp"', "",
             "using namespace wf_sca::framework;", "", "namespace {", ""]
    for n, f in enumerate(factories):
        names = ", ".join(c_string(c) for c in f["components"]) or "nullptr"
        lines.append(f"const char *const k_components_{n}[] = {{{names}}};")
    if factories:
        lines.append("const pcf::FactoryEntry k_factories[] = {")
        for n, f in enumerate(factories):
            lines.append(f"    {{{c_string(f['identifier'])}, {c_string(f['manager'])}, {c_string(f['descriptor'])}, "
                         f"{c_string(f['on'])}, k_components_{n}, {len(f['components'])}}},")
        lines.append("};")
        tables = "k_factories, sizeof k_factories / sizeof k_factories[0]"
    else:
        lines += ["// No DCD places a platform component factory: the table is empty.",
                  "const pcf::FactoryEntry k_factories[1] = {{nullptr, nullptr, nullptr, nullptr, nullptr, 0}};"]
        tables = "k_factories, 0"
    lines += [f"const pcf::Tables k_tables = {{{tables}}};", "", "}  // namespace"]
    return "\n".join(lines) + "\n" + SOURCE.replace("@FACTORY_SPD@", FACTORY_SPD)


def plan(fw, has_code: bool, by_path: dict[str, str], make) -> list:
    if not has_code:
        return []
    return [make("framework/include/wf_sca/PlatformComponentFactory.hpp", HEADER.replace("@TOOL@", fw.tool),
                 "standard:sca"),
            make("framework/src/PlatformComponentFactory.cpp", source(fw, rows(fw, by_path)),
                 f"deployment:{fw.deployment}")]


DEMO_TEXT = r"""
// ---- SCA-REST: the platform component factory of the DCDs (SCA449, SCA438, SCA439, SCA416) ----
namespace screst_pcf {

namespace pcf = wf_sca::framework::pcf;

pcf::PlatformComponentFactory g_probe;   // a second factory object for the refusals of execute
CF::DataType g_items[3];
char g_reference[wf_sca::ObjectReferences::REFERENCE_BYTES];

CF::Properties props(const char *id0, const char *v0, const char *id1 = nullptr, const char *v1 = nullptr) {
    const char *ids[2] = {id0, id1};
    const char *values[2] = {v0, v1};
    std::size_t n = 0;
    for (std::size_t i = 0; i < 2; i++) {
        if (ids[i] == nullptr) {
            continue;
        }
        g_items[n] = CF::DataType{};
        g_items[n].id = ids[i];
        g_items[n].type = CF::PropertyType::STRING;
        g_items[n].data = const_cast<char *>(values[i]);
        g_items[n].bytes = std::strlen(values[i]) + 1;
        n++;
    }
    return {g_items, n, 3};
}

bool refused(pcf::PlatformComponentFactory &f, const char *id, const CF::Properties &q) {
    CF::ComponentType out = {};
    return f.createComponent(id, q, out) == CF::FrameworkStatus::CREATE_COMPONENT_FAILURE && out.componentObject == nullptr;
}

fw::DeviceManager *managerOf(const char *identifier) {
    for (std::size_t m = 0; m < g_manager_count; m++) {
        if (std::strcmp(g_managers[m]->identifier(), identifier) == 0) {
            return g_managers[m];
        }
    }
    return nullptr;
}

}  // namespace screst_pcf

// After the DeviceManagers registered their components: each factory was started with its execute
// parameters, registered, and created the components that name it; then its refusals.
void screst_factories() {
    namespace pcf = wf_sca::framework::pcf;
    using screst_pcf::props;
    using screst_pcf::refused;
    const pcf::Tables &t = pcf::tables();
    if (t.count == 0) {
        step(true, "DCDs: no platform component factory (no device or service of this process)");
        return;
    }
    for (std::size_t i = 0; i < t.count; i++) {
        const pcf::FactoryEntry &e = t.factories[i];
        pcf::PlatformComponentFactory *f = pcf::factory(e.identifier);
        fw::DeviceManager *manager = screst_pcf::managerOf(e.deviceManager);
        const CF::Properties *params = pcf::execParams(e.identifier);
        bool registered = false;
        if (manager != nullptr) {
            const CF::ComponentSequence deployed = manager->deployedComponents();
            for (std::size_t k = 0; k < deployed.length; k++) {
                registered = registered || (std::strcmp(deployed.items[k].identifier, e.identifier) == 0
                    && deployed.items[k].type == CF::ComponentEnumType::PLATFORM_COMPONENT_FACTORY_COMPONENT
                    && deployed.items[k].componentObject == static_cast<void *>(f));
            }
        }
        const bool ok = f != nullptr && manager != nullptr && params != nullptr && params->length == 2 && registered
            && f->initialized() && std::strcmp(f->identifier(), e.identifier) == 0 && f->manager() == manager;
        step(ok, "DeviceManager(%s) deploys PlatformComponentFactory %s with COMPONENT_IDENTIFIER and "
             "COMPONENT_REGISTRY_IOR -> identifier %s, registered as PLATFORM_COMPONENT_FACTORY_COMPONENT",
             manager != nullptr ? manager->label() : "?", e.identifier, f != nullptr ? f->identifier() : "?");
        if (f == nullptr || manager == nullptr) {
            continue;
        }
        char names[160] = "";
        const CF::ComponentSequence created = f->createdComponents();
        for (std::size_t k = 0; k < created.length; k++) {
            const std::size_t used = std::strlen(names);
            (void)std::snprintf(names + used, sizeof names - used, "%s%s", k ? ", " : "", created.items[k].identifier);
        }
        step(created.length == e.componentCount && e.componentCount > 0,
             "PlatformComponentFactory(%s).createComponent during registerDevice: %u of %u component(s) its "
             "componentfactoryrefs name (DEVICE_ID / SERVICE_NAME qualifiers): %s", e.identifier,
             static_cast<unsigned>(created.length), static_cast<unsigned>(e.componentCount), names);

        // createComponent refusals on the running factory
        const char *device = nullptr;
        const char *service = nullptr;
        const char *application = nullptr;
        const fw::Deployment &d = fw::deployment();
        for (std::size_t k = 0; k < d.componentCount; k++) {
            const fw::ComponentEntry &c = d.components[k];
            if (device == nullptr && c.type == CF::ComponentEnumType::DEVICE_COMPONENT && pcf::entryOf(c.identifier) == &e) {
                device = c.identifier;
            }
            if (service == nullptr && c.type != CF::ComponentEnumType::DEVICE_COMPONENT && c.deviceManager != nullptr
                && pcf::entryOf(c.identifier) == &e) {
                service = c.identifier;
            }
            if (application == nullptr && c.deviceManager == nullptr) {
                application = c.identifier;
            }
        }
        if (device != nullptr) {
            const bool sca416 = application == nullptr || refused(*f, application, props(pcf::QUALIFIER_DEVICE_ID, application));
            const bool none = refused(*f, device, props(nullptr, nullptr));
            const bool wrong = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, "not_this_device"));
            const bool undefined = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device, "FACTORY_PARAM_X", "1"));
            const bool composite = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device,
                                                              pcf::QUALIFIER_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:x"));
            const bool twice = refused(*f, device, props(pcf::QUALIFIER_DEVICE_ID, device));
            const bool unknown = refused(*f, "no_such_component", props(pcf::QUALIFIER_DEVICE_ID, "no_such_component"));
            step(sca416 && none && wrong && undefined && composite && twice && unknown
                     && f->createdComponents().length == e.componentCount,
                 "PlatformComponentFactory(%s).createComponent refused (CREATE_COMPONENT_FAILURE): application "
                 "component %s (SCA416), %s without DEVICE_ID, with another DEVICE_ID, with an undefined qualifier, "
                 "with a composite reference, a second time; an unknown id", e.identifier,
                 application != nullptr ? application : "-", device);
        }

        if (service != nullptr) {   // SCA439: SERVICE_NAME "<usagename>\<type>"
            char other[96];
            (void)std::snprintf(other, sizeof other, "not_%s\\type", service);
            const bool none = refused(*f, service, props(nullptr, nullptr));
            const bool plain = refused(*f, service, props(pcf::QUALIFIER_SERVICE_NAME, service));
            const bool wrong = refused(*f, service, props(pcf::QUALIFIER_SERVICE_NAME, other));
            const bool device_id = refused(*f, service, props(pcf::QUALIFIER_DEVICE_ID, service));
            step(none && plain && wrong && device_id && f->createdComponents().length == e.componentCount,
                 "PlatformComponentFactory(%s).createComponent(%s) refused (CREATE_COMPONENT_FAILURE): without "
                 "SERVICE_NAME, SERVICE_NAME without \\<type>, another usagename, DEVICE_ID only (SCA439)",
                 e.identifier, service);
        }

        // execute refusals on a second factory object
        pcf::PlatformComponentFactory &probe = screst_pcf::g_probe;
        const bool before = refused(probe, device != nullptr ? device : "x", props(pcf::QUALIFIER_DEVICE_ID, "x"));
        const bool no_id = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_REGISTRY_IOR, "x"))
            == CF::Status::EXECUTE_FAIL;
        const bool empty_id = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, ""))
            == CF::Status::EXECUTE_FAIL;
        const bool bad_registry = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, "probe_factory",
                                                                 pcf::EXEC_COMPONENT_REGISTRY_IOR,
                                                                 "wfref:ComponentRegistry:nowhere"))
            == CF::Status::INVALID_OBJECT_REFERENCE;
        const bool again = f->execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, e.identifier))
            == CF::Status::EXECUTE_FAIL;
        const bool reference = wf_sca::framework::platform::registryReference(*manager, screst_pcf::g_reference,
                                                                               sizeof screst_pcf::g_reference);
        const CF::Status taken = probe.execute(e, g_node, props(pcf::EXEC_COMPONENT_IDENTIFIER, e.identifier,
                                                                pcf::EXEC_COMPONENT_REGISTRY_IOR, screst_pcf::g_reference));
        step(before && no_id && empty_id && bad_registry && again && reference && taken == CF::Status::INVALID_STATE
                 && probe.released(),
             "PlatformComponentFactory.execute refused: no COMPONENT_IDENTIFIER / empty -> EXECUTE_FAIL, unknown "
             "COMPONENT_REGISTRY_IOR -> INVALID_OBJECT_REFERENCE, started twice -> EXECUTE_FAIL, identifier "
             "registered already -> %s (released again)", CF::to_string(taken));
    }
}

// After DeviceManager::shutdown: every factory was released and unregistered; it creates nothing more.
void screst_factories_released() {
    namespace pcf = wf_sca::framework::pcf;
    const pcf::Tables &t = pcf::tables();
    for (std::size_t i = 0; i < t.count; i++) {
        pcf::PlatformComponentFactory *f = pcf::factory(t.factories[i].identifier);
        CF::ComponentType out = {};
        const bool closed = f != nullptr && f->released() && f->manager() == nullptr
            && f->createdComponents().length == 0
            && f->createComponent(t.factories[i].components[0], screst_pcf::props(pcf::QUALIFIER_DEVICE_ID,
                                                                                  t.factories[i].components[0]), out)
                == CF::FrameworkStatus::CREATE_COMPONENT_FAILURE;
        step(closed, "PlatformComponentFactory(%s) released by DeviceManager shutdown: unregistered, "
             "createComponent refused", t.factories[i].identifier);
    }
}
"""


def library_sources(fw) -> list[str]:
    return ["  src/PlatformComponentFactory.cpp"] if fw.process is not None else []
