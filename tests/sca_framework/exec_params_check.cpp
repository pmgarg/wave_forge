// exec_params_check.cpp - SCA-REST: failure and edge cases of the generated execute parameters
// (wf_sca/ExecParams.hpp: ObjectReferences, ExecParams, applyExecParams; SCA442, SCA458, SCA299,
// SCA241). Compiled by test_fw_platform_deployment.py against the generated PlatformDevice.cpp and
// ExecParams.cpp only (no runtime). Prints one `CHECK <name> OK|FAILED` line per check and a last
// line `EXEC_CHECK_RESULT {"checks": N, "failed": M}`.
#include <cstdio>
#include <cstring>

#include "wf_sca/ExecParams.hpp"

namespace {

unsigned g_checks = 0;
unsigned g_failed = 0;

void check(const char *name, bool ok) {
    g_checks++;
    g_failed += ok ? 0u : 1u;
    std::printf("CHECK %s %s\n", name, ok ? "OK" : "FAILED");
}

// A registry: counts registrations and unregistrations, refuses when told to.
struct Registry {
    bool refuse;
    unsigned registered;
    unsigned unregistered;
    char last[64];
};

bool registerDevice(void *context, wf_sca::PlatformDevice &device) {
    Registry *r = static_cast<Registry *>(context);
    if (r->refuse) {
        return false;
    }
    r->registered++;
    std::snprintf(r->last, sizeof r->last, "%s", device.identifier());
    return true;
}

void unregisterDevice(void *context, const char *identifier) {
    Registry *r = static_cast<Registry *>(context);
    r->unregistered++;
    std::snprintf(r->last, sizeof r->last, "%s", identifier);
}

wf_sca::ExecutableDevice makeDevice(const char *identifier) {
    return wf_sca::ExecutableDevice(identifier, "framework/ExecutableDevice.spd.xml", nullptr, 0);
}

void references() {
    using wf_sca::ObjectReferences;
    using wf_sca::ReferenceKind;
    ObjectReferences::reset();
    int a = 0, b = 0;
    char name[ObjectReferences::NAME_CHARS_MAX + 2];
    std::memset(name, 'n', sizeof name);
    name[ObjectReferences::NAME_CHARS_MAX + 1] = '\0';   // one character too long
    check("bind_null_object_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "x", nullptr));
    check("bind_empty_name_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "", &a));
    check("bind_null_name_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, nullptr, &a));
    check("bind_too_long_name_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, name, &a));
    name[ObjectReferences::NAME_CHARS_MAX] = '\0';   // exactly the limit
    check("bind_longest_name_accepted", ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, name, &a));
    char out[ObjectReferences::REFERENCE_BYTES];
    check("stringify_longest_name_fits", ObjectReferences::stringify(&a, out, sizeof out)
                                             && ObjectReferences::resolve(out, ReferenceKind::AGGREGATE_DEVICE) == &a);
    ObjectReferences::reset();
    check("reset_forgets", ObjectReferences::count() == 0 && ObjectReferences::resolve(out, ReferenceKind::AGGREGATE_DEVICE) == nullptr);

    check("bind", ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "board", &a));
    check("rebind_same_accepted", ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "board", &a)
                                      && ObjectReferences::count() == 1);
    check("rebind_other_kind_refused", !ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "board", &a));
    check("name_taken_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "board", &b));
    check("object_bound_twice_refused", !ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "board2", &a));
    check("stringify_format", ObjectReferences::stringify(&a, out, sizeof out)
                                  && std::strcmp(out, "wfref:AggregateDevice:board") == 0);
    check("stringify_small_buffer_refused", !ObjectReferences::stringify(&a, out, 8));
    check("stringify_unbound_refused", !ObjectReferences::stringify(&b, out, sizeof out));
    check("resolve", ObjectReferences::resolve("wfref:AggregateDevice:board", ReferenceKind::AGGREGATE_DEVICE) == &a);
    check("resolve_other_kind_null",
          ObjectReferences::resolve("wfref:AggregateDevice:board", ReferenceKind::COMPONENT_REGISTRY) == nullptr
              && ObjectReferences::resolve("wfref:ComponentRegistry:board", ReferenceKind::COMPONENT_REGISTRY) == nullptr);
    check("resolve_malformed_null",
          ObjectReferences::resolve(nullptr, ReferenceKind::AGGREGATE_DEVICE) == nullptr
              && ObjectReferences::resolve("", ReferenceKind::AGGREGATE_DEVICE) == nullptr
              && ObjectReferences::resolve("IOR:0000", ReferenceKind::AGGREGATE_DEVICE) == nullptr
              && ObjectReferences::resolve("wfref:AggregateDevice", ReferenceKind::AGGREGATE_DEVICE) == nullptr
              && ObjectReferences::resolve("wfref:AggregateDeviceX:board", ReferenceKind::AGGREGATE_DEVICE) == nullptr
              && ObjectReferences::resolve("wfref:AggregateDevice:boar", ReferenceKind::AGGREGATE_DEVICE) == nullptr);
    ObjectReferences::unbind(&a);
    check("unbind", ObjectReferences::count() == 0
                        && ObjectReferences::resolve("wfref:AggregateDevice:board", ReferenceKind::AGGREGATE_DEVICE) == nullptr);
    ObjectReferences::unbind(&a);   // not bound: no effect
    static int objects[ObjectReferences::CAPACITY + 1];
    bool all = true;
    for (std::size_t i = 0; i < ObjectReferences::CAPACITY; i++) {
        char n[16];
        std::snprintf(n, sizeof n, "o%u", static_cast<unsigned>(i));
        all = all && ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, n, &objects[i]);
    }
    check("capacity_filled", all && ObjectReferences::count() == ObjectReferences::CAPACITY);
    check("capacity_exceeded_refused",
          !ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "extra", &objects[ObjectReferences::CAPACITY]));
    ObjectReferences::unbind(&objects[3]);
    check("unbind_frees_a_slot", ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "extra",
                                                        &objects[ObjectReferences::CAPACITY])
                                     && ObjectReferences::resolve("wfref:ComponentRegistry:o4",
                                                                  wf_sca::ReferenceKind::COMPONENT_REGISTRY) == &objects[4]);
    ObjectReferences::reset();
}

void params() {
    wf_sca::ExecParams p;
    check("params_empty", p.length() == 0 && p.find(wf_sca::EXEC_DEVICE_ID) == nullptr);
    check("params_empty_id_refused", !p.add("", "x") && !p.add(nullptr, "x"));
    check("params_null_value_refused", !p.add(wf_sca::EXEC_DEVICE_ID, nullptr));
    char longest[wf_sca::ExecParams::VALUE_BYTES + 1];
    std::memset(longest, 'v', sizeof longest);
    longest[wf_sca::ExecParams::VALUE_BYTES] = '\0';
    check("params_too_long_value_refused", !p.add(wf_sca::EXEC_DEVICE_ID, longest));
    longest[wf_sca::ExecParams::VALUE_BYTES - 1] = '\0';
    check("params_longest_value_accepted", p.add(wf_sca::EXEC_DEVICE_ID, longest) && p.length() == 1);
    char value[8] = "abc";
    wf_sca::ExecParams q;
    (void)q.add(wf_sca::EXEC_DEVICE_ID, value);
    value[0] = 'X';   // the value was copied
    const CF::DataType &item = q.properties().items[0];
    check("params_value_copied_as_string", std::strcmp(q.find(wf_sca::EXEC_DEVICE_ID), "abc") == 0
                                               && item.type == CF::PropertyType::STRING && item.bytes == 4);
    bool all = true;
    for (std::size_t i = 1; i < wf_sca::ExecParams::CAPACITY; i++) {
        all = all && p.add("P", "v");
    }
    check("params_capacity", all && p.length() == wf_sca::ExecParams::CAPACITY && !p.add("P", "v"));
}

void apply() {
    using wf_sca::ObjectReferences;
    using wf_sca::ReferenceKind;
    ObjectReferences::reset();
    wf_sca::BoardDevice board("board", "platform/BoardDevice.spd.xml");
    (void)board.initialize();
    CF::AggregateDevice *parent = &board;
    check("apply_bind_board", ObjectReferences::bind(ReferenceKind::AGGREGATE_DEVICE, "board", parent));
    Registry accepting = {false, 0, 0, ""};
    Registry refusing = {true, 0, 0, ""};
    wf_sca::DeviceRegistrar accept = {registerDevice, unregisterDevice, &accepting};
    wf_sca::DeviceRegistrar refuse = {registerDevice, unregisterDevice, &refusing};
    wf_sca::DeviceRegistrar broken = {nullptr, unregisterDevice, &accepting};
    check("apply_bind_registries", ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "dm", &accept)
                                       && ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "dm_refusing", &refuse)
                                       && ObjectReferences::bind(ReferenceKind::COMPONENT_REGISTRY, "dm_broken", &broken));

    {   // no DEVICE_ID: nothing happens
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:board");
        check("apply_missing_device_id", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::EXECUTE_FAIL
                                             && board.aggregate()->count() == 0 && dev.compositeDevice() == nullptr
                                             && std::strcmp(dev.identifier(), "initial") == 0);
    }
    {   // DEVICE_ID that cannot be an identifier: empty, too long
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        CF::DataType items[1] = {};
        items[0].id = wf_sca::EXEC_DEVICE_ID;
        items[0].type = CF::PropertyType::STRING;
        char empty[1] = "";
        items[0].data = empty;
        CF::Properties p = {items, 1, 1};
        check("apply_empty_device_id", wf_sca::applyExecParams(dev, p) == CF::Status::EXECUTE_FAIL);
        char tooLong[wf_sca::PlatformDevice::IDENTIFIER_BYTES + 1];
        std::memset(tooLong, 'i', sizeof tooLong);
        tooLong[wf_sca::PlatformDevice::IDENTIFIER_BYTES] = '\0';
        items[0].data = tooLong;
        check("apply_too_long_device_id", wf_sca::applyExecParams(dev, p) == CF::Status::EXECUTE_FAIL
                                              && std::strcmp(dev.identifier(), "initial") == 0);
    }
    {   // a parameter that is no STRING
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        CF::DataType items[2] = {};
        items[0].id = wf_sca::EXEC_DEVICE_ID;
        items[0].type = CF::PropertyType::ULONG;
        CF::Properties p = {items, 1, 2};
        check("apply_device_id_not_a_string", wf_sca::applyExecParams(dev, p) == CF::Status::EXECUTE_FAIL);
        char id[] = "child";
        items[0].type = CF::PropertyType::STRING;
        items[0].data = id;
        items[1].id = wf_sca::EXEC_COMPOSITE_DEVICE_IOR;
        items[1].type = CF::PropertyType::LONG;
        p.length = 2;
        check("apply_composite_not_a_string", wf_sca::applyExecParams(dev, p) == CF::Status::EXECUTE_FAIL
                                                  && board.aggregate()->count() == 0);
        items[1].id = wf_sca::EXEC_COMPONENT_REGISTRY_IOR;
        check("apply_registry_not_a_string", wf_sca::applyExecParams(dev, p) == CF::Status::EXECUTE_FAIL);
    }
    {   // references that do not resolve, or name an object of the other kind
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_DEVICE_ID, "child");
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:nowhere");
        check("apply_unknown_parent", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::INVALID_OBJECT_REFERENCE
                                          && std::strcmp(dev.identifier(), "initial") == 0
                                          && dev.adminState() != CF::AdministratableInterface::UNLOCKED);
        wf_sca::ExecParams q;
        (void)q.add(wf_sca::EXEC_DEVICE_ID, "child");
        (void)q.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:ComponentRegistry:dm");
        check("apply_parent_of_wrong_kind", wf_sca::applyExecParams(dev, q.properties()) == CF::Status::INVALID_OBJECT_REFERENCE);
        wf_sca::ExecParams r;
        (void)r.add(wf_sca::EXEC_DEVICE_ID, "child");
        (void)r.add(wf_sca::EXEC_COMPONENT_REGISTRY_IOR, "wfref:AggregateDevice:board");
        check("apply_registry_of_wrong_kind", wf_sca::applyExecParams(dev, r.properties()) == CF::Status::INVALID_OBJECT_REFERENCE);
        wf_sca::ExecParams s;
        (void)s.add(wf_sca::EXEC_DEVICE_ID, "child");
        (void)s.add(wf_sca::EXEC_COMPONENT_REGISTRY_IOR, "wfref:ComponentRegistry:dm_broken");
        check("apply_registry_without_register_operation",
              wf_sca::applyExecParams(dev, s.properties()) == CF::Status::INVALID_OBJECT_REFERENCE
                  && accepting.registered == 0 && board.aggregate()->count() == 0);
    }
    {   // the other spelling of the composite parameter; identifier set from DEVICE_ID
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_DEVICE_ID, "alt_child");
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR_ALT, "wfref:AggregateDevice:board");
        const CF::Status status = wf_sca::applyExecParams(dev, p.properties());
        check("apply_alternative_composite_spelling",
              status == CF::Status::OK && dev.compositeDevice() == parent && board.aggregate()->count() == 1
                  && std::strcmp(dev.identifier(), "alt_child") == 0
                  && std::strcmp(board.aggregate()->identifierAt(0), "alt_child") == 0
                  && dev.adminState() == CF::AdministratableInterface::UNLOCKED && !dev.registered());
        check("apply_again_after_join_refused", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::EXECUTE_FAIL
                                                    && board.aggregate()->count() == 1);
        check("set_identifier_after_join_refused", !dev.setIdentifier("renamed")
                                                       && std::strcmp(dev.identifier(), "alt_child") == 0);
        (void)dev.releaseObject();
        check("release_leaves_the_parent", board.aggregate()->count() == 0 && dev.compositeDevice() == nullptr);
        check("apply_to_released_device_refused", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::EXECUTE_FAIL);
    }
    {   // a registry that refuses: the device is released again, outside its parent
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_COMPONENT_REGISTRY_IOR, "wfref:ComponentRegistry:dm_refusing");
        (void)p.add(wf_sca::EXEC_DEVICE_ID, "refused_child");
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:board");
        check("apply_registry_refuses", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::INVALID_STATE
                                            && dev.released() && !dev.registered() && board.aggregate()->count() == 0
                                            && dev.adminState() == CF::AdministratableInterface::LOCKED
                                            && refusing.unregistered == 0);
    }
    {   // the complete set, in any order: identifier, parent, registry; releaseObject unregisters
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_COMPONENT_REGISTRY_IOR, "wfref:ComponentRegistry:dm");
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:board");
        (void)p.add(wf_sca::EXEC_DEVICE_ID, "full_child");
        check("apply_all_three", wf_sca::applyExecParams(dev, p.properties()) == CF::Status::OK && dev.registered()
                                     && accepting.registered == 1 && std::strcmp(accepting.last, "full_child") == 0
                                     && dev.compositeDevice() == parent && board.aggregate()->count() == 1);
        check("set_identifier_while_registered_refused", !dev.setIdentifier("renamed"));
        (void)board.releaseObject();   // SCA238: the parent releases its children
        check("parent_release_releases_and_unregisters_child",
              dev.released() && !dev.registered() && accepting.unregistered == 1
                  && std::strcmp(accepting.last, "full_child") == 0 && board.aggregate()->count() == 0);
    }
    {   // a released parent: initialize refuses, so does the join
        wf_sca::ExecutableDevice dev = makeDevice("initial");
        wf_sca::ExecParams p;
        (void)p.add(wf_sca::EXEC_DEVICE_ID, "late_child");
        (void)p.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, "wfref:AggregateDevice:board");
        const CF::Status status = wf_sca::applyExecParams(dev, p.properties());
        check("apply_join_released_parent_refused", status != CF::Status::OK && dev.released()
                                                        && board.aggregate()->count() == 0);
        check("released_parent_initialize_error", board.initialize() == CF::Status::INITIALIZE_ERROR);
    }
    ObjectReferences::reset();
}

}  // namespace

int main() {
    references();
    params();
    apply();
    std::printf("EXEC_CHECK_RESULT {\"checks\": %u, \"failed\": %u}\n", g_checks, g_failed);
    return g_failed == 0 ? 0 : 1;
}
