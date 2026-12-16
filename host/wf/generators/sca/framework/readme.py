"""gen/sca/framework/README.md."""
from __future__ import annotations

from wf.generators.sca.common import md_table
from wf.generators.sca.framework.descriptors import DRAFT
from wf.generators.sca.framework.model import FwView

DESCRIPTIONS = {
    # WP-B: events and logging
    "Events.hpp": "StandardEvent types, CosEventComm PushConsumer/PushSupplier, EventProducer, the facade's log "
                  "records and PRODUCER_LOG_LEVEL over the runtime's event channels and log service",
    "Events.cpp": "Their implementation over `wf_event_*` and `wf_logsvc_*` (static, no heap)",
    "CF_StandardEvent.idl": "Module StandardEvent: state-change and component-change event types (written for WaveForge)",
    "CosEventComm.idl": "The push model interfaces PushConsumer and PushSupplier (written for WaveForge)",
    "sca_demo_events.inc": "The steps of sca_demo for event channels, standard events, log records and PRODUCER_LOG_LEVEL",
    # SCA-REST: event-channel connections of the SAD and DCDs (SCA88, SCA89)
    "EventConnections.hpp": "Event-channel connections of the SAD and DCDs (`domainfinder type=\"eventchannel\"`): "
                            "made by `create()`, broken by `releaseObject()`",
    "EventConnections.cpp": "Their table, read back from the generated SAD and DCDs, and the connect / disconnect code",
    "sca_demo_screst.inc": "The steps of `sca_demo` for the event-channel connections, the platform devices and their "
                           "exec params, the PDD channels and the platform component factory",
    "PlatformDeployment.hpp": "The platform devices of the DCDs (board aggregate, executable devices), started by the "
                              "DeviceManagers with the execute parameters DEVICE_ID, COMPOSITE_DEVICE_IOR and "
                              "COMPONENT_REGISTRY_IOR (SCA442); deployondevice of the model's components",
    "PlatformDeployment.cpp": "Their tables, read back from the generated DCDs, and the deployment and release code",
    "PlatformComponentFactory.hpp": "`pcf::PlatformComponentFactory`: the platform component factory of a DCD, "
                                    "started with COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449); "
                                    "createComponent of a device or service with DEVICE_ID / SERVICE_NAME (SCA438, "
                                    "SCA439, SCA416)",
    "PlatformComponentFactory.cpp": "Its table, read back from the generated DCDs (componentfactoryref), and its code",
    "PlatformComponentFactory.spd.xml": "Software Package Descriptor of the facade's platform component factory",
    "CFFramework.hpp": "SCA 4.1 framework control interfaces as C++ abstract classes (namespace `CF`)",
    "Framework.hpp": "The facade classes: `Node`, `DeviceManager`, `DomainManager`, `ApplicationFactory`, `Application`",
    "Framework.cpp": "Their implementation over the runtime's `wf_app_*` functions",
    "framework_tables.cpp": "This deployment as static tables (the compiled-in domain profile)",
    "sca_demo.cpp": "Program that runs the complete SCA sequence on the generated waveform, through the facade "
                    "and the per-component adapters",
    "CF_framework.idl": "IDL of the framework control interfaces",
    "CMakeLists.txt": "Library `wf_sca_framework` and, for a one-process Linux deployment, executable `sca_demo`",
    "README.md": "This file",
    # WP-E: file services
    "FileServices.hpp": "File services: `CF::File`, `CF::FileSystem`, `CF::FileManager` (read-only domain profile, "
                        "one POSIX directory, the domain's mount table)",
    "FileServices.cpp": "Their implementation: fixed tables of open files and mounts, no heap",
    "framework_files.cpp": "The descriptors of this deployment as constant tables: the file system mounted at `/domain`",
    "sca_demo_files.inc": "The steps of `sca_demo` for the file services: mounts, the SAD read through `fileMgr`, "
                          "file operations and refused escapes",
    "DomainManager.spd.xml": "Software Package Descriptor of the facade's domain manager (referenced by the DMD)",
    "DeviceManager.spd.xml": "Software Package Descriptor of the facade's device manager",
    # WP-F: multi-node control plane (host simulation)
    "RemoteResource.hpp": "`ControlLink` and `RemoteResource`: the components of another CPU domain behind the "
                          "CF interfaces, over the RPMsg-style control link of the runtime (`wf/wf_ctl.h`)",
    "RemoteResource.cpp": "Their implementation: one request per operation, static buffers, no heap",
    "sca_split_demo.cpp": "Program in which the facade drives the RTOS-simulator process over the control link",
    "RemoteControl.hpp": "The components of other processes in the facade's life cycle: attach, start and stop "
                         "across processes, release (no remote process: every function does nothing)",
    "remote_control.cpp": "Its implementation for this deployment: the control links and the proxies, static storage",
    # FIX-SCA S-08
    "sca_demo_ports.inc": "The steps of `sca_demo` for a connection made at run time through `CF::PortAccessor` "
                          "(SCA7): a uses port connected to another provides port of its interface, the refusals "
                          "with the `errorCode` values of SCA 4.1 section 3.1.3.2.1.2.3.6, the model connection again",
    # FIX-SCA S-09
    "sca_demo_tests.inc": "The steps of `sca_demo` for the tests the model declares: `runTest` with the inputs in "
                          "`testValues`, the results read back, and an unknown `testValues` id refused",
}


def _describe(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".dpd.xml"):
        return f"Device Package Descriptor (DPD) of the board: {DRAFT}"
    if name.endswith(".dmd.xml"):
        return f"Domain Manager Configuration Descriptor (DMD): {DRAFT}"
    if name.endswith(".pdd.xml"):
        return f"Platform Deployment Descriptor (PDD): {DRAFT}"
    if name.endswith(".add.xml"):
        return f"Application Deployment Descriptor (ADD): {DRAFT}"
    from wf.generators.sca.framework import time_service   # WINNF-TIME2 hook
    return DESCRIPTIONS.get(name, time_service.DESCRIPTIONS.get(name, ""))


def readme(fw: FwView, paths: list[str], skipped_idl: list[str], reference: str) -> str:
    ir = fw.ir
    out: list[str] = []
    w = out.append
    w(f"# SCA 4.1-aligned core framework facade for {fw.model} (deployment {fw.deployment})")
    w("")
    w("A static, in-process facade shaped after the SCA 4.1 framework control interfaces, generated from the same "
      "model as the rest of this output. It lets the generated waveform be driven the way an SCA core framework "
      "drives an application (register devices, install, create, configure, start, stop, release) without "
      "any dynamic memory after the freeze point.")
    w("")
    w("Status: SCA 4.1-aligned, not assessed. Nothing here has been checked against the official SCA 4.1 "
      f"specification, DTD or IDL files as published by JTNC. The descriptors of this sub-package are {DRAFT}.")
    w("")
    w(f"- Model `{fw.model}`, digest `{ir['model_digest']}`; deployment `{fw.deployment}` on board `{fw.board}`")
    w(f"- Generator: WaveForge {fw.tool}, IR `{ir['ir_digest']}`")
    if fw.process_id:
        w(f"- The C++ tables are generated for process `{fw.process_id}`"
          + (" (the only process of this deployment)." if fw.single_process else
             f"; the deployment has {len(ir['processes'])} processes."))
    else:
        w("- This deployment has no Linux process: only the descriptors, the IDL and the interface header are generated.")
    w("")
    w("## Files")
    w("")
    rows = [[f"`{p[len('gen/sca/'):]}`", _describe(p)] for p in sorted(paths + ["gen/sca/framework/README.md"])]
    out.extend(md_table(["File (under `gen/sca/`)", "Content"], rows))
    w("")
    w("## What each class maps to in SCA 4.1")
    w("")
    out.extend(md_table(["Class (`wf_sca::framework`)", "SCA 4.1 interfaces (`CF::`)", "What it does here"], [
        ["`Node`", "none (the operating environment of one process)",
         "Wires the static assembly of the process, opens the links to other processes, marks the freeze point"],
        ["`DeviceManager`", "`ComponentIdentifier`, `ComponentRegistry`, `FullComponentRegistry`, "
                            "`DeploymentAttributes`, `ReleasableManager`",
         "Registry of the devices and services of one CPU domain (one DCD). `registerDevice` initialises, configures "
         "and registers one of them; `unregisterComponent` releases it; `shutdown` unregisters all and leaves the "
         "domain; `deviceAttributes` reads operational, usage and admin state"],
        ["`DomainManager`", "`DomainManager`, `DomainInstallation`, `ComponentRegistry`, `FullComponentRegistry`, "
                            "`EventChannelRegistry` (IDM_Channel, ODM_Channel; WP-B)",
         "`managers`, `applications`, `applicationFactories`; `installApplication` / `uninstallApplication` as table "
         "operations; registry of platform components; `findComponent` stands in for the naming service"],
        ["`ApplicationFactory`", "`ApplicationFactory`",
         "`create()`: check the request, allocate device capacity, initialise the application components, configure "
         "them from the assembly's property table, connect in connection-table order, create the execution contexts; "
         "any failure undoes the steps before it"],
        ["`Application`", "`ApplicationManager` (`LifeCycle`, `ControllableInterface`, `PropertySet`, "
                          "`TestableInterface`, `PortAccessor`, attribute `name`), `DeploymentAttributes`",
         "`start`, `stop`, `releaseObject`, `configure`, `query`, `runTest`, `connectUsesPorts`, `disconnectPorts` "
         "(and the one-connection forms `connect`, `disconnect`)"],
        # WP-A: the static application component factories
        ["`ApplicationComponentFactory` (`wf_sca/ComponentFactory.hpp`)",
         "`ComponentFactory`, `LifeCycle`, `ComponentIdentifier` (an ApplicationComponentFactoryComponent)",
         "One per process with application components; the SAD names it with `componentfactoryref`. "
         "`createComponent` hands out a pre-built application component once (a second request, an unknown id or "
         "a platform component is `CREATE_COMPONENT_FAILURE`); `releaseObject` releases everything it handed out"],
    ]))
    w("")
    w("Operation names are those of SCA 4.1 (`registerComponent`, `unregisterComponent`, `installApplication`, "
      "`uninstallApplication`, `create`, `shutdown`, ...). `registerDevice` and `unregisterDevice` are the SCA 2.2.2 "
      "names, kept as the device manager's start-up step for one component; the registration itself is "
      "`registerComponent`.")
    w("")
    out.extend(md_table(["SCA 4.1 operation or attribute", "Facade", "Runtime call"], [
        ["`ComponentRegistry::registerComponent`", "`DeviceManager::registerComponent`, `DomainManager::registerComponent`",
         "none (table insert)"],
        ["`FullComponentRegistry::unregisterComponent`", "`DeviceManager::unregisterComponent`",
         "`wf_app_component_stop` when running, `wf_app_component_release`"],
        ["device start-up of a DCD placement", "`DeviceManager::registerDevice`",
         "`wf_app_component_initialize`, `wf_app_configure` per DCD value"],
        ["`ReleasableManager::shutdown`", "`DeviceManager::shutdown`", "as `unregisterComponent`, for every component"],
        ["`DeviceAttributes::operationalState`, `CapacityManagement::usageState`, `AdministratableInterface::adminState`",
         "`DeviceManager::deviceAttributes`",
         "`wf_app_operational_state`, `wf_app_usage_state`, `wf_app_admin_state`"],
        ["`DomainInstallation::installApplication`", "`DomainManager::installApplication`", "none (table operation)"],
        ["`DomainInstallation::uninstallApplication`", "`DomainManager::uninstallApplication`", "none (table operation)"],
        ["`DomainManager::managers`, `applications`, `applicationFactories`", "same names", "none"],
        ["`ApplicationFactory::create`", "`ApplicationFactory::create`",
         "`wf_app_allocate_capacity`, `wf_app_component_initialize`, `wf_app_configure`, `wf_app_connect`, "
         "the assembly's `wf_assembly_start_contexts`"],
        ["`ControllableInterface::start`", "`Application::start`", "`wf_app_start`, the assembly's `wf_assembly_activate`"],
        ["`ControllableInterface::stop`", "`Application::stop`", "the assembly's `wf_assembly_deactivate`, `wf_app_stop`"],
        ["`LifeCycle::releaseObject`", "`Application::releaseObject`",
         "`wf_app_disconnect`, `wf_app_component_release` in reverse order, `wf_app_deallocate_capacity`"],
        ["`PropertySet::configure` / `query`", "`Application::configure` / `query`", "`wf_app_configure` / `wf_app_query`"],
        ["`TestableInterface::runTest`", "`Application::runTest`", "`wf_app_component_run_test` on the assembly controller"],
        ["`PortAccessor::connectUsesPorts` / `disconnectPorts`", "`Application::connectUsesPorts` / `disconnectPorts`",
         "`wf_app_connect` / `wf_app_disconnect`"],
        ["`DeploymentAttributes::deployedComponents`", "`DeviceManager::deployedComponents`, `Application::deployedComponents`",
         "none"],
        # WP-A
        ["`ComponentFactory::createComponent`", "`ApplicationComponentFactory::createComponent`, called by `create()` "
         "for each application component with a `componentfactoryref`", "none (the component is linked in)"],
        ["`LifeCycle::releaseObject` of a component factory", "`ApplicationComponentFactory::releaseObject`, called by "
         "`Application::releaseObject`", "`wf_app_component_stop` when running, `wf_app_component_release`"],
        ["`create()` `deploymentDependencies` `DEPLOYMENT_CHANNEL`", "`deploymentChannelAccepted`: the first alternative "
         "that is a PDD channel holding every device and service the application uses is used; none is "
         "`CREATE_APPLICATION_REQUEST_ERROR`. Without the property, `addChannel()`: the first such channel in the "
         "ADD's order (SCA-REST, SCA92, SCA95, SCA96)", "none"],
        ["`create()` result `specializedInfo` `COMPONENTS_ID`", "`componentsInfo` / `componentsOf`: the deployed "
         "components", "none"],
        ["install and uninstall notifications (DomainInstallation)", "`setInstallationObserver`, called after a "
         "successful `installApplication` / `uninstallApplication`", "none"],
    ]))
    w("")
    w("### The C++ mapping")
    w("")
    w("The same lightweight mapping as `include/CF/CF.hpp` of the adapter layer: no heap, no exceptions, no RTTI. "
      "An IDL operation that returns a value returns `CF::FrameworkStatus` and delivers the value through a trailing "
      "reference parameter; an IDL exception is a `CF::FrameworkStatus` value with the name of the exception; "
      "`CF::ComponentType::componentObject` is an opaque pointer: a `wf_component` for a device, service or "
      "application component, a `wf_sca::framework::DeviceManager`, `ApplicationFactory` or `Application` for "
      "those types. `DomainManager::applicationFactory()` and `application()` return the typed pointers. "
      "IDL `CF::Components` is named `CF::ComponentSequence` here.")
    w("")
    w("## What is static instead of dynamic, and why")
    w("")
    w("The product rule is zero dynamic memory after start-up and a deployment fixed at generation time. "
      "An SCA core framework is dynamic by design: it parses the domain profile, loads and executes files, looks "
      "objects up by name. Each of those was replaced by something decided at generation time:")
    w("")
    out.extend(md_table(["A dynamic core framework", "This facade", "Why"], [
        ["Parses DMD, DCD, SAD, SPD, PRF at run time", "`src/framework_tables.cpp`: the same data as constant tables, "
         "generated from the same model as the XML", "No parser, no file system, no allocation"],
        ["`installApplication` reads a SAD file", "Marks the compiled-in assembly as installed; any other file name is "
         "`INVALID_FILE_NAME`", "The set of applications is fixed"],
        ["`create()` loads and executes component files on devices", "Components are linked into the process; `create()` "
         "initialises, configures and connects them", "No loader, no process creation after start-up"],
        ["Registries grow as components register", "Fixed-capacity tables sized from the model "
         "(`WF_SCA_FW_MAX_MANAGERS`, `WF_SCA_FW_MAX_COMPONENTS`, `WF_SCA_FW_MAX_ALLOCATIONS`)", "Static storage only"],
        ["Object references, naming service", "Pointers to objects with static storage; `DomainManager::findComponent` "
         "by instance id or registration name", "One process, no ORB"],
        ["Connections made from object references", "The runtime's static connection table; connect and disconnect "
         "switch an entry on and off", "Ports and queues are static storage"],
        ["Several instances of an application", "One instance; a released application is not created again in the same "
         "process run", "Components are static objects with one life cycle"],
        ["Threads created on demand", "`create()` creates the execution contexts once, before the freeze point; "
         "a stopped application is not started again", "Thread creation allocates"],
    ]))
    w("")
    w("The freeze point is `Node::freeze()`, called after `create()`: it freezes the heap guard and marks the calling "
      "thread strict, so any allocation made by the facade or by a strict execution context afterwards is counted "
      "as a violation (when the program is linked with the heap guard, `wf build --strict`).")
    w("")
    w("## Supported with limits, and not supported")
    w("")
    w("These exist in SCA 4.1. Each row says whether it is supported here and within which limits; an operation "
      "that is not supported returns `CF::FrameworkStatus::NOT_SUPPORTED`, which means \"not supported on a static "
      "deployment\", or is absent as stated:")
    w("")
    out.extend(md_table(["SCA 4.1", "Here"], [
        ["`CF::FileSystem`, `CF::FileManager`, `CF::File` (`DomainManager::fileMgr`)",
         "Supported (WP-E, `FileServices.hpp`): `/domain` is the read-only domain profile; a DeviceManager's "
         "`createFileSystem(dir)` adds one POSIX directory at `/<label>`. Not supported: following symbolic links, "
         "names beyond 40 characters, paths beyond 1024, files beyond 4 GiB"],
        ["`CF::EventChannelRegistry` (`registerWithEventChannel`, `unregisterFromEventChannel`)",
         "Supported (WP-B, `Events.hpp`): static in-process channels `IDM_Channel` and `ODM_Channel`, synchronous "
         "push; no CORBA event service, no pull model, at most 16 consumers per channel"],
        ["`CF::LoadableInterface`, `CF::ExecutableInterface` during `create()`", "Not called: nothing is loaded or executed"],
        ["Naming service, CORBA transport", "None. The CORBA transfer mechanism is a separate backend"],
        ["`installApplication` of another profile", "`INVALID_FILE_NAME`"],
        ["`executionAffinityAssignments` of `create()`", "Accepted when equal to the model (SAD `processcollocation` "
         "and `coreaffinity`), else `CREATE_APPLICATION_REQUEST_ERROR`: affinity is fixed by the model (SCA575)"],
        ["External ports of the application (`getProvidesPorts`)", "The model declares none: `INVALID_PORT` for a named port"],
        ["String, struct and sequence properties through the application manager", "Scalar properties only; use the component adapters for the others"],
        ["Several processes", "The facade manages the components of one process; instances elsewhere are in the tables with `local = false`"],
        ["Thread safety", "The facade: call it from one control thread. Each component adapter "
         "(`wf_sca::Resource`) serialises its own operations, so components can be driven from several threads"],
    ]))
    w("")
    w("Device capacity: `create()` allocates one unit of every allocation-kind property of a device for each "
      "application component connected to that device, the amounts of the SPD `usesdevice` propertyrefs and the "
      "SAD `deploymentdependencies`. A `deploymentDependencies` entry named `<property>` or "
      "`<device>.<property>` replaces the amount (SCA69). `releaseObject()` returns the capacity.")
    w("")
    w("Deployment plan (WP-D, `include/wf_sca/DeploymentPlan.hpp`): before it allocates anything, `create()` "
      "matches the `os_name` / `processor_name` dependencies of the software packages against the executable "
      "device of each component's CPU domain (SCA68), refuses a `deviceAssignments` entry whose device provides "
      "none of the component's allocation properties, refuses a device whose capacity is smaller than the "
      "amount asked, with the numbers in the reason (SCA71), and accepts `executionAffinityAssignments` only when "
      "equal to the model (SCA575). The tables it uses are compiled in; `tests/verify_deployment_plan.py` "
      "(the deployment plan verifier) checks that they equal the SAD, DCDs, PDD, ADD and software packages: "
      "`python3 tests/verify_deployment_plan.py --dump <build>/sca/framework/wf_sca_plan_dump --descriptors ..`, "
      "or `cmake -DWF_SCA_PLAN_CTEST=ON` and `ctest -R sca_deployment_plan_verifier`.")
    if fw.capacities:
        w("")
        out.extend(md_table(["Device", "Allocation property", "Amount", "Reason"],
                            [[f"`{c['device']}`", f"`{c['property']}`", c["amount"], c["reason"]] for c in fw.capacities]))
    else:
        w("In this deployment no device used by the application has an allocation-kind property, so nothing is allocated.")
    if fw.skipped_properties:
        w("")
        w("Not applied through `configure` by the facade (the static initialisers of the generated assembly hold "
          "their model values): "
          + ", ".join(f"`{c}.{p}` ({t})" for c, p, t in fw.skipped_properties) + ".")
    w("")
    from wf.generators.sca.framework import time_service   # WINNF-TIME2 hook: the time service section
    out.extend(time_service.readme_lines(fw, paths))
    w("## This deployment")
    w("")
    w(f"Domain `{fw.domain_name}` (`{fw.dmd_name}`), application `{fw.model}` "
      f"(`{fw.application_profile or 'no software assembly'}`), assembly controller "
      f"`{fw.assembly_controller or '-'}`.")
    w("")
    out.extend(md_table(["Instance", "Component", "SCA component type", "Managed by", "In the tables' process"], [
        [f"`{c['identifier']}`", f"`{c['component']}`", f"`{c['type']}`",
         f"DeviceManager `{c['device_manager_label']}`" if c["device_manager"] else "ApplicationFactory / Application",
         "yes" if c["local"] else ("no (FPGA)" if c["fpga"] else f"no (process `{c['process']}`)")]
        for c in fw.components]))
    w("")
    w("## Running sca_demo")
    w("")
    if fw.single_process:
        w(f"`sca_demo` links the same generated assembly and component libraries as `wf_{fw.process_id}` and runs "
          "the SCA sequence: DeviceManager registers the devices, DomainManager installs the application, "
          "`ApplicationFactory::create`, configure, every component through its generated adapter (see below), "
          "start, traffic (counters read through `query`), disconnect and "
          "reconnect of one connection, stop, `releaseObject`, uninstall, `unregisterDevice`, device manager "
          "shutdown. It prints one line per step and exits with 1 when a step failed.")
        w("")
        demo_links_and_calls(fw, w)
        w("```sh")
        w("# from the WaveForge repository, OUT being this output directory")
        w("PYTHONPATH=host python3 -m wf build OUT --strict     # builds build/sca/framework/sca_demo with the heap guard")
        w("OUT/build/sca/framework/sca_demo                      # the complete sequence")
        w("OUT/build/sca/framework/sca_demo --quiet              # steps only")
        fail = fw.application[-1]["identifier"] if fw.application else "INSTANCE"
        w(f"OUT/build/sca/framework/sca_demo --fail-initialize {fail}   # failure path: create() rolls back, exit code 1")
        w("```")
        w("")
        w("Options: `--run-ms N` (wait at most N ms for the application to finish its run, that is to request "
          "stop; default 10000), `--traffic-ms N` (give up waiting for the first traffic, default 3000), "
          "`--connection ID` (the connection to disconnect and reconnect; default: the first one that carried "
          "traffic), `--live-switch`, `--fail-initialize INSTANCE`, `--quiet`. The last line is "
          "`SCA_DEMO_RESULT {...}` with the status, the number of steps, the run verdict the components reported "
          "(`wf_app_report_result`: `ok`, `failed` or `none`; a failed verdict is a failed step), the heap-guard "
          "state and the number of heap violations after the freeze point.")
        w("")
        w("The connection is disconnected and reconnected after the application finished its run: one send is "
          "tried while it is disconnected (refused with `WF_ERR_NOT_CONNECTED`, counted in `wf_conn_stats.refused`) "
          "and one after the reconnect (accepted). With `--live-switch` the same is done while traffic flows; the "
          "messages the sender offers during those 50 ms are refused, so an application that checks its own run "
          "when it is stopped (the reference waveform counts refused sends as errors) then makes the stop step "
          "fail. That is the application's verdict about its data, not a fault of the facade, and the demo "
          "reports it as it is.")
        w("")
        w("`--fail-initialize INSTANCE` replaces the `initialize` operation of that component by one that fails. "
          "`create()` then returns `CREATE_APPLICATION_ERROR`, the components that were initialised before are "
          "released in reverse order, the capacity is returned, and the demo checks that state "
          "(`\"rollback\": \"verified\"` in the result line). The exit code is 1 because a step failed.")
        w("")
        w("`sca_demo` is built by `wf build` together with the SCA adapter library; when that library is not built "
          "(no C++ compiler) neither is the demo. To run it as a ctest test, configure the build tree with "
          "`-DWF_SCA_DEMO_CTEST=ON` and run `ctest -R sca_demo`: three tests, the sequence, the failure path of "
          "`create()` (expected to fail) and `sca_demo_symbols`, which counts the `wf_sca` and `CF::` symbols of "
          "the program (`nm -C sca_demo | grep -c -i -e wf_sca -e CF::`) and the symbols of the adapters "
          "(`nm -C sca_demo | grep -c -e _Resource:: -e wf_sca::ApplicationManager::`); both counts must be above 0.")
    else:
        w(f"No `sca_demo` is generated for this deployment: it has {len(ir['processes'])} process(es) "
          f"({', '.join('`' + p['id'] + '`' for p in ir['processes'])}), and the demo runs the whole waveform in one "
          "Linux process on the build machine. Generate a one-process Linux deployment of the same model to run it."
          + (" The library `wf_sca_framework` is still built." if fw.process_id else ""))
        from wf.generators.sca.framework.split import readme_lines   # WP-F hook: sca_split_demo
        for line in readme_lines(fw):
            w(line)
    w("")
    w("## The descriptors of this sub-package")
    w("")
    w(f"All four are {DRAFT}.")
    w("")
    out.extend(md_table(["File", "Root element", "Content", "Refers to"], [
        [f"`{fw.dpd_name}`", "`devicepkg`", "The board: one `hwdeviceregistration` with a child per execution domain",
         "nothing"],
        [f"`{fw.dmd_name}`", "`domainmanagerconfiguration`", "The domain and what its manager supports",
         f"`{fw.domain_manager_spd}`, `{fw.pdd_name}`"],
        [f"`{fw.pdd_name}`", "`deploymentplatform`",   # SCA-REST hook: several channels
         f"One channel `{fw.channel}`: the devices and services of this deployment" if len(fw.channels) == 1 else
         f"{len(fw.channels)} channels (" + ", ".join(f"`{c['name']}`" for c in fw.channels) + "), each with its devices "
         "and services",
         "`componentinstantiation` ids and usage names of the DCD files"],
        [f"`{fw.add_name}`" if fw.has_application else "(no ADD: no application)", "`deploymentprecedence`",
         "One deployment option for the application",
         (f"channel `{fw.channel}` of the PDD" if len(fw.channels) == 1 else "the PDD channels in precedence order")
         + ", the name of the SAD"],
    ]))
    w("")
    w("How they were checked:")
    w("")
    w("- Element and attribute structure: against the DTD text of the official SCA 4.1 release (Appendix D-1), as "
      "reconstructed from its PDF files by `third_party/import_sca41_official.sh`; the third-party copy "
      f"{reference} has the same declarations (one content model there is corrupted by page text).")
    w("- Meaning: the reading of `channel`, `deploymentoption`, the `domainmanagerconfiguration` attributes and the "
      "hardware registration is WaveForge's and has not been reviewed against the specification text.")
    w("- Each file declares a `DOCTYPE` that names its DTD file (`<name>.4.1.dtd`, not shipped with this output), "
      "like the other descriptors of this directory: a SYSTEM identifier only, after an XML declaration with "
      "`standalone=\"no\"`, as in the example of Appendix D-1 D-1.1 (SCA502); the official text defines no "
      "public identifiers.")
    w("- The other descriptors of this directory point at these files where the DTDs have a place for it: the "
      "software assembly descriptor through `deploymentprefs` (the ADD), the device configuration descriptors "
      "through `devicemanagersoftpkg` (`framework/DeviceManager.spd.xml`), `devicepkgfile` (the DPD) and "
      "`domainmanager` (the name of the DMD's domain).")
    w("")
    w("`idl/CF_framework.idl` holds the framework control interfaces in IDL, written for WaveForge and compared "
      f"with the official Appendix C IDL; it is also {DRAFT}."
      + (f" Left out because the IDL files in `../idl/` already define them: {', '.join('`' + s + '`' for s in skipped_idl)}."
         if skipped_idl else ""))
    w("")
    return "\n".join(out)


def demo_links_and_calls(fw: FwView, w) -> None:
    """What sca_demo links and which interfaces it calls: the facade and the per-component adapters."""
    from wf.generators.sca.framework.code import adapter_names
    process = fw.process_id
    names = adapter_names(fw)
    w("### What sca_demo links and calls")
    w("")
    out_rows = [
        ["`wf_sca::framework::Node`, `DeviceManager`, `DomainManager`, `ApplicationFactory`, `Application`",
         "`wf_sca_framework` (`framework/src/`)",
         "The SCA sequence. These classes call the runtime's `wf_app_*` functions themselves (table above); "
         "they do not go through the adapters"],
        [f"`{process}_ScaAssembly`, `wf_sca::ApplicationManager`",
         f"`wf_sca_adapters` (`processes/{process}/`, `src/ApplicationManager.cpp`)",
         "Built in static storage after `Node::boot`, before the freeze point. `getComponents` and `adapter` "
         "list the components; the application manager's own life-cycle, property and port operations are "
         "not called by `sca_demo`"],
        [", ".join(f"`{cls}`" for _instance, cls in names) or "-",
         "`wf_sca_adapters` (`components/<C>/`, `src/Resource.cpp`, `src/Device.cpp`)",
         "Every component of the process, called only through the CF base classes; see the list below"],
        ["the generated assembly and the component libraries", f"`processes/{process}/assembly.c` and the "
         "component targets, as for the process executable", "the waveform itself"],
    ]
    w("| Part | Linked from | Used by `sca_demo` for |")
    w("|---|---|---|")
    for row in out_rows:
        w("| " + " | ".join(row) + " |")
    w("")
    w("Between `ApplicationFactory::create` and `ApplicationManager.start`, after the freeze point, each adapter "
      "is called through its CF base class and each call is one numbered step:")
    w("")
    w("- `CF::ComponentIdentifier::identifier` of every component (an application component must report "
      "`<componentinstantiation id>:<application name>`, SCA77; a device its instance id);")
    w("- `CF::PropertySet::query` of all its properties (an empty request; string, struct and sequence values "
      "get caller storage after the first answer, `INSUFFICIENT_CAPACITY`, as the C++ mapping defines);")
    w("- `CF::PropertySet::configure` of one property of kind configure with its current value, read back "
      "through `query` (a property that is not also an allocation property when there is one);")
    w("- `CF::TestableInterface::runTest(1)`, the generated self check that the PRF declares (test 0 is the "
      "presence check), and `runTest(99)`, which must be `UNKNOWN_TEST`; a component with no test operation "
      "is reported as such;")
    w("- `CF::ControllableInterface` `start`, `stop`, `start` of one component that is not the assembly "
      "controller (an application component when there is one);")
    w("- `CF::PortAccessor::disconnectPorts` and `connectUsesPorts` of one connection whose sending end is that "
      "component (else the first component with one): a send is refused while it is disconnected and accepted "
      "again afterwards.")
    w("")
    w("After the application finished its run, one more step checks that the restarted component is still "
      "started and that messages went over its connections during the run.")
    w("")
    w("The start, stop and start of that component happen before the application start, while the timers of "
      "the process are not armed yet. A generated component drops the messages delivered to it while it is "
      "stopped, and the components of the example waveforms judge their run when they are stopped (the "
      "reference waveform counts a lost PDU as an error; the showcase modem refuses to stop before every frame "
      "came back), so a stop under traffic would make the stop or the run verdict fail. `ApplicationManager.start` of the facade then starts the other components and "
      "leaves this one running (`wf_app_start` skips a running component), and the whole run goes through it.")
    w("")
    w("The adapters and the facade drive the same runtime application manager (`wf_app`): what one of them "
      "changes (life-cycle state, connection state) the other sees. The facade itself still calls `wf_app_*` "
      "directly; it is not rebuilt over the adapters.")
    w("")
