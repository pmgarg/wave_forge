"""IDL of the SCA 4.1 framework control interfaces the facade realises or declares.

The text is a transcription written for WaveForge (formatting and comments are ours). The
names and signatures were compared with a third-party copy of the SCA 4.1 Appendix C IDL
(see REFERENCE in __init__.py); it is draft, unverified against the official SCA 4.1 files.

A definition is left out when the SCA backend's own IDL (gen/sca/idl/*.idl) already declares
the same name in module CF, so the two files can be given to one IDL compiler run.
"""
from __future__ import annotations

import re

# (name, how the facade treats it, IDL text). Order matters: a definition comes after what it uses.
BLOCKS: list[tuple[str, str, str]] = [
    ("InvalidFileName", "type", """
    exception InvalidFileName {
        CF::ErrorNumberType errorNumber;
        string msg;
    };"""),
    ("InvalidObjectReference", "type", """
    exception InvalidObjectReference {
        string msg;
    };"""),
    ("InvalidProfile", "type", """
    exception InvalidProfile {
    };"""),
    ("InvalidState", "type", """
    exception InvalidState {
        string msg;
    };"""),
    ("FileException", "type", """
    exception FileException {
        CF::ErrorNumberType errorNumber;
        string msg;
    };"""),
    ("OctetSequence", "type", """
    // As in SCA 4.1 Appendix C (CFPrimitiveTypes.idl, CFOctetSeq.idl, CFCommonTypes.idl).
    typedef octet OctetType;
    typedef sequence<CF::OctetType> OctetSeq;
    typedef CF::OctetSeq OctetSequence;"""),
    ("ULongSeq", "type", """
    typedef unsigned long ULongType;
    typedef sequence<CF::ULongType> ULongSeq;"""),
    ("PortAccessType", "type", """
    struct PortAccessType {
        string portName;
        Object portReference;
    };"""),
    ("Ports", "type", """
    typedef sequence<PortAccessType> Ports;"""),
    ("ComponentEnumType", "type", """
    enum ComponentEnumType {
        APPLICATION_COMPONENT,
        MANAGEABLE_APPLICATION_COMPONENT,
        DEVICE_COMPONENT,
        LOADABLE_DEVICE_COMPONENT,
        EXECUTABLE_DEVICE_COMPONENT,
        MANAGEABLE_SERVICE_COMPONENT,
        SERVICE_COMPONENT,
        DEVICE_MANAGER_COMPONENT,
        DOMAIN_MANAGER_COMPONENT,
        APPLICATION_MANAGER_COMPONENT,
        APPLICATION_FACTORY_COMPONENT,
        APPLICATION_COMPONENT_FACTORY_COMPONENT,
        PLATFORM_COMPONENT_FACTORY_COMPONENT
    };"""),
    ("ComponentType", "type", """
    struct ComponentType {
        string identifier;
        string profile;
        CF::ComponentEnumType type;
        Object componentObject;
        CF::Ports providesPorts;
        CF::Properties specializedInfo;
    };"""),
    ("Components", "type", """
    typedef sequence<CF::ComponentType> Components;"""),
    # SCA-FINAL (S-10): the specializedInfo id the facade's ApplicationComponentFactory fills (SCA576,
    # C++ CF::COMPONENTS_ID in wf_sca/ComponentFactory.hpp).
    ("COMPONENTS_ID", "type", """
    const string COMPONENTS_ID = "COMPONENTS";"""),
    ("DeviceAssignmentType", "type", """
    struct DeviceAssignmentType {
        string componentId;
        string assignedDeviceId;
    };"""),
    ("DeviceAssignmentSequence", "type", """
    typedef sequence<DeviceAssignmentType> DeviceAssignmentSequence;"""),
    ("ComponentRegistry", "realised", """
    // Realised by DeviceManager and DomainManager of the facade.
    interface ComponentRegistry {
        exception RegisterError {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        void registerComponent(in CF::ComponentType registeringComponent)
            raises (CF::InvalidObjectReference, CF::ComponentRegistry::RegisterError);
    };"""),
    ("FullComponentRegistry", "realised", """
    interface FullComponentRegistry : ComponentRegistry {
        exception UnregisterError {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        void unregisterComponent(in string identifier)
            raises (CF::FullComponentRegistry::UnregisterError);
    };"""),
    ("DeploymentAttributes", "realised", """
    // Realised by DeviceManager and Application of the facade.
    interface DeploymentAttributes {
        readonly attribute CF::Components deployedComponents;
    };"""),
    ("ReleasableManager", "realised", """
    // Realised by DeviceManager of the facade.
    interface ReleasableManager {
        void shutdown();
    };"""),
    ("DeviceAttributes", "lookup", """
    // Read for a registered device by DeviceManager::deviceAttributes of the facade.
    interface DeviceAttributes : ComponentIdentifier {
        enum OperationalType {
            ENABLED,
            DISABLED
        };
        readonly attribute CF::DeviceAttributes::OperationalType operationalState;
    };"""),
    ("AdministratableInterface", "lookup", """
    interface AdministratableInterface {
        enum AdminType {
            LOCKED,
            SHUTTING_DOWN,
            UNLOCKED
        };
        attribute CF::AdministratableInterface::AdminType adminState;
    };"""),
    ("CapacityManagement", "lookup", """
    // allocateCapacity / deallocateCapacity are called by ApplicationFactory::create and
    // Application::releaseObject of the facade for the allocation-kind properties of the model.
    interface CapacityManagement {
        enum UsageType {
            IDLE,
            ACTIVE,
            BUSY
        };
        readonly attribute CF::CapacityManagement::UsageType usageState;
        exception InvalidCapacity {
            string msg;
            CF::Properties capacities;
        };
        boolean allocateCapacity(in CF::Properties capacities)
            raises (CF::CapacityManagement::InvalidCapacity, CF::InvalidState);
        void deallocateCapacity(in CF::Properties capacities)
            raises (CF::CapacityManagement::InvalidCapacity, CF::InvalidState);
    };"""),
    ("File", "realised", """
    // Realised by the files of the facade's file systems (WP-E, wf_sca/FileServices.hpp).
    interface File {
        exception IOException {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        exception InvalidFilePointer {
        };
        readonly attribute string fileName;
        readonly attribute unsigned long filePointer;
        void read(out CF::OctetSequence data, in unsigned long length) raises (CF::File::IOException);
        void write(in CF::OctetSequence data) raises (CF::File::IOException);
        unsigned long sizeOf() raises (CF::FileException);
        void close() raises (CF::FileException);
        void setFilePointer(in unsigned long filePointer)
            raises (CF::File::InvalidFilePointer, CF::FileException);
    };"""),
    ("FileSystem", "realised", """
    // Realised by StaticFileSystem (the domain profile, read-only) and PosixFileSystem (one
    // directory) of the facade (WP-E). Names: at most 40 characters, paths at most 1024 (SCA1).
    interface FileSystem {
        exception UnknownFileSystemProperties {
            CF::Properties invalidProperties;
        };
        const string SIZE = "SIZE";
        const string AVAILABLE_SPACE = "AVAILABLE_SPACE";
        enum FileType {
            PLAIN,
            DIRECTORY,
            FILE_SYSTEM
        };
        struct FileInformationType {
            string name;
            CF::FileSystem::FileType kind;
            unsigned long long size;
            CF::Properties fileProperties;
        };
        typedef sequence<FileInformationType> FileInformationSequence;
        const string CREATED_TIME_ID = "CREATED_TIME";
        const string MODIFIED_TIME_ID = "MODIFIED_TIME";
        const string LAST_ACCESS_TIME_ID = "LAST_ACCESS_TIME";
        void remove(in string fileName) raises (CF::FileException, CF::InvalidFileName);
        void copy(in string sourceFileName, in string destinationFileName)
            raises (CF::InvalidFileName, CF::FileException);
        boolean exists(in string fileName) raises (CF::InvalidFileName);
        CF::FileSystem::FileInformationSequence list(in string pattern)
            raises (CF::FileException, CF::InvalidFileName);
        CF::File create(in string fileName) raises (CF::InvalidFileName, CF::FileException);
        CF::File open(in string fileName, in boolean read_Only)
            raises (CF::InvalidFileName, CF::FileException);
        void mkdir(in string directoryName) raises (CF::InvalidFileName, CF::FileException);
        void rmdir(in string directoryName) raises (CF::InvalidFileName, CF::FileException);
        void query(inout CF::Properties fileSystemProperties)
            raises (CF::FileSystem::UnknownFileSystemProperties);
    };"""),
    ("FileManager", "realised", """
    // Realised by the DomainManager's file manager (fileMgr) of the facade (WP-E).
    interface FileManager : FileSystem {
        struct MountType {
            string mountPoint;
            CF::FileSystem fs;
        };
        typedef sequence<MountType> MountSequence;
        exception NonExistentMount {
        };
        exception InvalidFileSystem {
        };
        exception MountPointAlreadyExists {
        };
        void mount(in string mountPoint, in CF::FileSystem file_System)
            raises (CF::InvalidFileName, CF::FileManager::InvalidFileSystem,
                    CF::FileManager::MountPointAlreadyExists);
        void unmount(in string mountPoint) raises (CF::FileManager::NonExistentMount);
        CF::FileManager::MountSequence getMounts();
    };"""),
    ("EventChannelRegistry", "realised", """
    // Realised by DomainManager of the facade over the static channels IDM_Channel and ODM_Channel
    // (WP-B; the event types are in CF_StandardEvent.idl, the push model in CosEventComm.idl).
    interface EventChannelRegistry {
        exception AlreadyConnected {
        };
        exception InvalidEventChannelName {
        };
        exception NotConnected {
        };
        void registerWithEventChannel(in Object registeringObject, in string registeringId,
                                      in string eventChannelName)
            raises (CF::InvalidObjectReference, CF::EventChannelRegistry::InvalidEventChannelName,
                    CF::EventChannelRegistry::AlreadyConnected);
        void unregisterFromEventChannel(in string unregisteringId, in string eventChannelName)
            raises (CF::EventChannelRegistry::InvalidEventChannelName,
                    CF::EventChannelRegistry::NotConnected);
    };"""),
    ("ComponentFactory", "not_supported", """
    // Declared only: not supported on a static deployment (components are linked in, not created).
    interface ComponentFactory : LifeCycle {
        exception CreateComponentFailure {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        CF::ComponentType createComponent(in string componentId, in CF::Properties qualifiers)
            raises (CF::ComponentFactory::CreateComponentFailure);
    };"""),
    ("ApplicationManager", "realised", """
    // Realised by Application of the facade.
    interface ApplicationManager : LifeCycle, PortAccessor, PropertySet, TestableInterface,
                                   ControllableInterface {
        readonly attribute string name;
    };"""),
    ("ApplicationFactory", "realised", """
    // Realised by ApplicationFactory of the facade.
    interface ApplicationFactory {
        exception CreateApplicationRequestError {
            CF::DeviceAssignmentSequence invalidAssignments;
        };
        exception CreateApplicationError {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        exception InvalidInitConfiguration {
            CF::Properties invalidProperties;
        };
        readonly attribute string name;
        struct ExecutionAffinityType {
            string componentId;
            string processCollocation;
            CF::ULongSeq coreAffinities;
        };
        typedef sequence<ExecutionAffinityType> ExecutionAffinitySequence;
        CF::ComponentType create(in string name, in CF::Properties initConfiguration,
                                 in CF::DeviceAssignmentSequence deviceAssignments,
                                 in CF::Properties deploymentDependencies,
                                 in CF::ApplicationFactory::ExecutionAffinitySequence executionAffinityAssignments)
            raises (CF::ApplicationFactory::CreateApplicationError,
                    CF::ApplicationFactory::CreateApplicationRequestError,
                    CF::ApplicationFactory::InvalidInitConfiguration);
    };"""),
    ("DomainInstallation", "realised", """
    // Realised by DomainManager of the facade.
    interface DomainInstallation {
        exception ApplicationInstallationError {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        exception ApplicationAlreadyInstalled {
        };
        exception InvalidIdentifier {
        };
        exception ApplicationUninstallationError {
            CF::ErrorNumberType errorNumber;
            string msg;
        };
        CF::ComponentType installApplication(in string profileFileName)
            raises (CF::InvalidProfile, CF::InvalidFileName,
                    CF::DomainInstallation::ApplicationInstallationError,
                    CF::DomainInstallation::ApplicationAlreadyInstalled);
        void uninstallApplication(in string identifier)
            raises (CF::DomainInstallation::InvalidIdentifier,
                    CF::DomainInstallation::ApplicationUninstallationError);
    };"""),
    ("DomainManager", "realised", """
    // Realised by DomainManager of the facade.
    interface DomainManager : ComponentIdentifier {
        readonly attribute string domainManagerProfile;
        readonly attribute CF::Components managers;
        readonly attribute CF::Components applications;
        readonly attribute CF::Components applicationFactories;
        readonly attribute CF::FileManager fileMgr;
    };"""),
]

_DECL = re.compile(r"^\s*(?:interface|struct|exception|enum)\s+(\w+)\b|^\s*typedef\b[^;]*?\b(\w+)\s*;", re.M)


def declared_names(idl_text: str) -> set[str]:
    """Names defined directly in module CF of an IDL text (nesting depth 1).

    A forward declaration (`interface X;`) is not a definition and is not returned.
    """
    names: set[str] = set()
    depth = 0
    in_cf = False
    for raw in idl_text.splitlines():
        line = raw.split("//", 1)[0]
        if re.match(r"^\s*module\s+CF\b", line):
            in_cf = True
        if in_cf and depth == 1 and not re.match(r"^\s*interface\s+\w+\s*;", line):
            m = _DECL.match(line)
            if m:
                names.add(m.group(1) or m.group(2))
        depth += line.count("{") - line.count("}")
        if in_cf and depth == 0 and "}" in line:
            in_cf = False
    return names


def framework_idl(tool_version: str, reference: str, backend_idl: dict[str, str]) -> tuple[str, list[str]]:
    """Return the IDL text and the names left out because the backend's own IDL defines them.

    `backend_idl` maps artifact paths (gen/sca/idl/<file>.idl) to texts. Every one of those
    files that defines something in module CF is included, CF_base.idl first.
    """
    taken: set[str] = set()
    includes: list[str] = []
    for path in sorted(backend_idl):
        names = declared_names(backend_idl[path])
        if names:
            taken |= names
            includes.append(path.rsplit("/", 1)[-1])
    includes.sort(key=lambda name: (name != "CF_base.idl", name))
    if not includes:
        includes = ["CF_base.idl"]
    skipped = [name for name, _state, _text in BLOCKS if name in taken]
    lines = [
        "// CF_framework.idl - SCA 4.1 framework control interfaces, module CF.",
        "//",
        f"// Generated by WaveForge {tool_version} (SCA backend, framework facade). Do not edit.",
        "//",
        "// STATUS: draft, unverified against the official SCA 4.1 files. Written for WaveForge and",
        "// compared with a third-party copy of the SCA 4.1 Appendix C IDL:",
        f"//   {reference}",
        "// Interface, operation, attribute, exception and enumerator names follow that copy.",
        "// Comments say what the WaveForge facade (include/wf_sca/Framework.hpp) does with each",
        "// interface: realised, read as a lookup, or declared only because it is not supported on a",
        "// static deployment.",
        "//",
        "// The base application interfaces and types (CF::DataType, CF::Properties,",
        "// CF::ErrorNumberType, CF::ComponentIdentifier, CF::LifeCycle, CF::PropertySet, ...) are in",
        "// ../../idl/CF_base.idl; that directory holds the device and application manager interfaces",
        "// too. A definition one of those files already holds is not repeated here.",
    ]
    if skipped:
        lines.append("// Not repeated: " + ", ".join(skipped) + ".")
    lines += [
        "",
        "#ifndef WF_SCA_CF_FRAMEWORK_IDL",
        "#define WF_SCA_CF_FRAMEWORK_IDL",
        "",
        *[f'#include "{name}"' for name in includes],
        "",
        "module CF {",
    ]
    for name, _state, text in BLOCKS:
        if name in taken:
            continue
        lines.append(text.rstrip("\n"))
    lines += ["};", "", "#endif // WF_SCA_CF_FRAMEWORK_IDL", ""]
    return "\n".join(lines), skipped
