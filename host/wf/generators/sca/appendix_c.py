"""SCA-FINAL (review 05, S-10): which SCA 4.1 Appendix C declarations this generate run has.

`gen/sca/appendix_c_coverage.md` lists every declaration of the official SCA 4.1 Appendix C
IDL (modules CF and StandardEvent) with its status in the generated tree:

  generated      the generated IDL declares it (tests/sca/test_sca_appendix_c.py checks, where
                 the official IDL and omniidl are available, that it is identical to the official one)
  not generated  with the reason
and, in a section of its own, the WaveForge composites: declarations of module CF that the
generated IDL has and Appendix C has not.

`APPENDIX_C` holds the kind and the scoped name of each official declaration and nothing else
(no signature, value or text of the release). The test compares it with the IDL set it can find
(third_party/sca41-official/idl, else the third-party copy in third_party/sca41) and fails when a
declaration is missing or extra. `declarations()` is a small IDL scanner (no IDL compiler needed)
that the generator and the test share; the test checks it against omniidl where omniidl runs.
"""
from __future__ import annotations

import re

from wf.artifacts import Artifact
from wf.generators.sca.common import STATUS_LINE, View, md_table

BACKEND = "sca"
COVERAGE_FILE = "appendix_c_coverage.md"
MODULES = ("CF", "StandardEvent")
KINDS = ("interface", "operation", "attribute", "struct", "exception", "enum", "typedef", "const")

# (kind, scoped name) of every declaration of the official SCA 4.1 Appendix C IDL. A declaration that
# several files include is listed once; CFSequenceTemplates.idl (template syntax) declares nothing.
APPENDIX_C: tuple[tuple[str, str], ...] = (
    ("interface", "CF::AdministratableInterface"),
    ("attribute", "CF::AdministratableInterface::adminState"),
    ("enum", "CF::AdministratableInterface::AdminType"),
    ("interface", "CF::AggregateDevice"),
    ("operation", "CF::AggregateDevice::addDevice"),
    ("attribute", "CF::AggregateDevice::devices"),
    ("operation", "CF::AggregateDevice::removeDevice"),
    ("interface", "CF::AggregateDeviceAttributes"),
    ("attribute", "CF::AggregateDeviceAttributes::compositeDevice"),
    ("const", "CF::ALLOCATION_PROPS_ID"),
    ("typedef", "CF::AllocationProperties"),
    ("struct", "CF::AllocationPropertyType"),
    ("interface", "CF::ApplicationFactory"),
    ("operation", "CF::ApplicationFactory::create"),
    ("exception", "CF::ApplicationFactory::CreateApplicationError"),
    ("exception", "CF::ApplicationFactory::CreateApplicationRequestError"),
    ("typedef", "CF::ApplicationFactory::ExecutionAffinitySequence"),
    ("struct", "CF::ApplicationFactory::ExecutionAffinityType"),
    ("exception", "CF::ApplicationFactory::InvalidInitConfiguration"),
    ("attribute", "CF::ApplicationFactory::name"),
    ("interface", "CF::ApplicationManager"),
    ("attribute", "CF::ApplicationManager::name"),
    ("typedef", "CF::BooleanSeq"),
    ("typedef", "CF::BooleanType"),
    ("interface", "CF::CapacityManagement"),
    ("operation", "CF::CapacityManagement::allocateCapacity"),
    ("operation", "CF::CapacityManagement::deallocateCapacity"),
    ("exception", "CF::CapacityManagement::InvalidCapacity"),
    ("attribute", "CF::CapacityManagement::usageState"),
    ("enum", "CF::CapacityManagement::UsageType"),
    ("typedef", "CF::CharSeq"),
    ("typedef", "CF::CharType"),
    ("enum", "CF::ComponentEnumType"),
    ("interface", "CF::ComponentFactory"),
    ("operation", "CF::ComponentFactory::createComponent"),
    ("exception", "CF::ComponentFactory::CreateComponentFailure"),
    ("interface", "CF::ComponentIdentifier"),
    ("attribute", "CF::ComponentIdentifier::identifier"),
    ("interface", "CF::ComponentRegistry"),
    ("operation", "CF::ComponentRegistry::registerComponent"),
    ("exception", "CF::ComponentRegistry::RegisterError"),
    ("typedef", "CF::Components"),
    ("const", "CF::COMPONENTS_ID"),
    ("struct", "CF::ComponentType"),
    ("interface", "CF::ControllableInterface"),
    ("operation", "CF::ControllableInterface::start"),
    ("attribute", "CF::ControllableInterface::started"),
    ("exception", "CF::ControllableInterface::StartError"),
    ("operation", "CF::ControllableInterface::stop"),
    ("exception", "CF::ControllableInterface::StopError"),
    ("struct", "CF::DataType"),
    ("interface", "CF::DeploymentAttributes"),
    ("attribute", "CF::DeploymentAttributes::deployedComponents"),
    ("const", "CF::DEVICE_MANAGER_ID"),
    ("typedef", "CF::DeviceAssignmentSequence"),
    ("struct", "CF::DeviceAssignmentType"),
    ("interface", "CF::DeviceAttributes"),
    ("attribute", "CF::DeviceAttributes::operationalState"),
    ("enum", "CF::DeviceAttributes::OperationalType"),
    ("interface", "CF::DomainInstallation"),
    ("exception", "CF::DomainInstallation::ApplicationAlreadyInstalled"),
    ("exception", "CF::DomainInstallation::ApplicationInstallationError"),
    ("exception", "CF::DomainInstallation::ApplicationUninstallationError"),
    ("operation", "CF::DomainInstallation::installApplication"),
    ("exception", "CF::DomainInstallation::InvalidIdentifier"),
    ("operation", "CF::DomainInstallation::uninstallApplication"),
    ("interface", "CF::DomainManager"),
    ("attribute", "CF::DomainManager::applicationFactories"),
    ("attribute", "CF::DomainManager::applications"),
    ("attribute", "CF::DomainManager::domainManagerProfile"),
    ("attribute", "CF::DomainManager::fileMgr"),
    ("attribute", "CF::DomainManager::managers"),
    ("typedef", "CF::DoubleSeq"),
    ("typedef", "CF::DoubleType"),
    ("enum", "CF::ErrorNumberType"),
    ("interface", "CF::EventChannelRegistry"),
    ("exception", "CF::EventChannelRegistry::AlreadyConnected"),
    ("exception", "CF::EventChannelRegistry::InvalidEventChannelName"),
    ("exception", "CF::EventChannelRegistry::NotConnected"),
    ("operation", "CF::EventChannelRegistry::registerWithEventChannel"),
    ("operation", "CF::EventChannelRegistry::unregisterFromEventChannel"),
    ("interface", "CF::ExecutableInterface"),
    ("const", "CF::ExecutableInterface::CORE_AFFINITY_ID"),
    ("const", "CF::ExecutableInterface::ENTRY_POINT_ID"),
    ("const", "CF::ExecutableInterface::EXEC_DEVICE_PROCESS_SPACE"),
    ("operation", "CF::ExecutableInterface::execute"),
    ("exception", "CF::ExecutableInterface::ExecuteFail"),
    ("struct", "CF::ExecutableInterface::ExecutionID_Type"),
    ("exception", "CF::ExecutableInterface::InvalidFunction"),
    ("exception", "CF::ExecutableInterface::InvalidOptions"),
    ("exception", "CF::ExecutableInterface::InvalidParameters"),
    ("exception", "CF::ExecutableInterface::InvalidProcess"),
    ("const", "CF::ExecutableInterface::PRIORITY_ID"),
    ("const", "CF::ExecutableInterface::PROCESS_COLLOCATION_ID"),
    ("const", "CF::ExecutableInterface::STACK_SIZE_ID"),
    ("operation", "CF::ExecutableInterface::terminate"),
    ("const", "CF::EXECUTION_ID"),
    ("interface", "CF::File"),
    ("operation", "CF::File::close"),
    ("attribute", "CF::File::fileName"),
    ("attribute", "CF::File::filePointer"),
    ("exception", "CF::File::InvalidFilePointer"),
    ("exception", "CF::File::IOException"),
    ("operation", "CF::File::read"),
    ("operation", "CF::File::setFilePointer"),
    ("operation", "CF::File::sizeOf"),
    ("operation", "CF::File::write"),
    ("exception", "CF::FileException"),
    ("interface", "CF::FileManager"),
    ("operation", "CF::FileManager::getMounts"),
    ("exception", "CF::FileManager::InvalidFileSystem"),
    ("operation", "CF::FileManager::mount"),
    ("exception", "CF::FileManager::MountPointAlreadyExists"),
    ("typedef", "CF::FileManager::MountSequence"),
    ("struct", "CF::FileManager::MountType"),
    ("exception", "CF::FileManager::NonExistentMount"),
    ("operation", "CF::FileManager::unmount"),
    ("interface", "CF::FileSystem"),
    ("const", "CF::FileSystem::AVAILABLE_SPACE"),
    ("operation", "CF::FileSystem::copy"),
    ("operation", "CF::FileSystem::create"),
    ("const", "CF::FileSystem::CREATED_TIME_ID"),
    ("operation", "CF::FileSystem::exists"),
    ("typedef", "CF::FileSystem::FileInformationSequence"),
    ("struct", "CF::FileSystem::FileInformationType"),
    ("enum", "CF::FileSystem::FileType"),
    ("const", "CF::FileSystem::LAST_ACCESS_TIME_ID"),
    ("operation", "CF::FileSystem::list"),
    ("operation", "CF::FileSystem::mkdir"),
    ("const", "CF::FileSystem::MODIFIED_TIME_ID"),
    ("operation", "CF::FileSystem::open"),
    ("operation", "CF::FileSystem::query"),
    ("operation", "CF::FileSystem::remove"),
    ("operation", "CF::FileSystem::rmdir"),
    ("const", "CF::FileSystem::SIZE"),
    ("exception", "CF::FileSystem::UnknownFileSystemProperties"),
    ("typedef", "CF::FloatSeq"),
    ("typedef", "CF::FloatType"),
    ("interface", "CF::FullComponentRegistry"),
    ("operation", "CF::FullComponentRegistry::unregisterComponent"),
    ("exception", "CF::FullComponentRegistry::UnregisterError"),
    ("const", "CF::IMPLEMENTATION_ID"),
    ("exception", "CF::InvalidFileName"),
    ("exception", "CF::InvalidObjectReference"),
    ("exception", "CF::InvalidProfile"),
    ("exception", "CF::InvalidState"),
    ("interface", "CF::LifeCycle"),
    ("operation", "CF::LifeCycle::initialize"),
    ("exception", "CF::LifeCycle::InitializeError"),
    ("exception", "CF::LifeCycle::ReleaseError"),
    ("operation", "CF::LifeCycle::releaseObject"),
    ("interface", "CF::LoadableInterface"),
    ("exception", "CF::LoadableInterface::InvalidLoadKind"),
    ("operation", "CF::LoadableInterface::load"),
    ("exception", "CF::LoadableInterface::LoadFail"),
    ("enum", "CF::LoadableInterface::LoadType"),
    ("operation", "CF::LoadableInterface::unload"),
    ("typedef", "CF::LongLongSeq"),
    ("typedef", "CF::LongLongType"),
    ("typedef", "CF::LongSeq"),
    ("typedef", "CF::LongType"),
    ("const", "CF::MANAGER_INFO_ID"),
    ("struct", "CF::ManagerInfo"),
    ("typedef", "CF::ObjectSequence"),
    ("typedef", "CF::OctetSeq"),
    ("typedef", "CF::OctetSequence"),
    ("typedef", "CF::OctetType"),
    ("interface", "CF::PortAccessor"),
    ("struct", "CF::PortAccessor::ConnectionErrorType"),
    ("struct", "CF::PortAccessor::ConnectionIdType"),
    ("typedef", "CF::PortAccessor::Connections"),
    ("struct", "CF::PortAccessor::ConnectionType"),
    ("operation", "CF::PortAccessor::connectUsesPorts"),
    ("typedef", "CF::PortAccessor::Disconnections"),
    ("operation", "CF::PortAccessor::disconnectPorts"),
    ("operation", "CF::PortAccessor::getProvidesPorts"),
    ("exception", "CF::PortAccessor::InvalidPort"),
    ("struct", "CF::PortAccessType"),
    ("typedef", "CF::Ports"),
    ("typedef", "CF::Properties"),
    ("enum", "CF::PropertyActionType"),
    ("interface", "CF::PropertySet"),
    ("operation", "CF::PropertySet::configure"),
    ("exception", "CF::PropertySet::InvalidConfiguration"),
    ("exception", "CF::PropertySet::PartialConfiguration"),
    ("operation", "CF::PropertySet::query"),
    ("enum", "CF::PropertyType"),
    ("interface", "CF::ReleasableManager"),
    ("operation", "CF::ReleasableManager::shutdown"),
    ("typedef", "CF::ShortSeq"),
    ("typedef", "CF::ShortType"),
    ("typedef", "CF::StringSeq"),
    ("typedef", "CF::StringSequence"),
    ("typedef", "CF::StringType"),
    ("const", "CF::TARGET_DEVICE_ID"),
    ("interface", "CF::TestableInterface"),
    ("operation", "CF::TestableInterface::runTest"),
    ("exception", "CF::TestableInterface::UnknownTest"),
    ("typedef", "CF::ULongLongSeq"),
    ("typedef", "CF::ULongLongType"),
    ("typedef", "CF::ULongSeq"),
    ("typedef", "CF::ULongType"),
    ("exception", "CF::UnknownProperties"),
    ("const", "CF::USES_DEVICE_ID"),
    ("typedef", "CF::UsesDeviceAssignmentSeq"),
    ("struct", "CF::UsesDeviceAssignmentType"),
    ("typedef", "CF::UShortSeq"),
    ("typedef", "CF::UShortType"),
    ("struct", "StandardEvent::ComponentChangeEventType"),
    ("enum", "StandardEvent::ComponentChangeType"),
    ("enum", "StandardEvent::StateChangeCategoryType"),
    ("struct", "StandardEvent::StateChangeEventType"),
    ("enum", "StandardEvent::StateChangeType"),
)


# ----------------------------------------------------------------------------- IDL scanner
_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|::|[A-Za-z_]\w*|\d[\w.]*|\S')


def _tokens(text: str) -> list[str]:
    """IDL tokens without comments and preprocessor lines."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    text = re.sub(r"^\s*#[^\n]*", " ", text, flags=re.M)
    return _TOKEN.findall(text)


def _split_top(tokens: list[str], sep: str = ",") -> list[list[str]]:
    """`tokens` split at `sep` outside <...> and (...)."""
    parts, cur, depth = [], [], 0
    for t in tokens:
        if t in "<(":
            depth += 1
        elif t in ">)":
            depth -= 1
        if t == sep and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


def _ident(t: str) -> bool:
    return re.fullmatch(r"[A-Za-z_]\w*", t) is not None


def declarations(text: str) -> list[tuple[str, str]]:
    """(kind, scoped name) of every declaration of an IDL text, in text order.

    Kinds: interface, operation, attribute, struct, exception, enum, union, typedef, const.
    Forward declarations are skipped; comments and preprocessor lines are ignored. Enough IDL for
    the CF files (no valuetype members); a statement it does not know is skipped to its `;`."""
    toks = _tokens(text)
    out: list[tuple[str, str]] = []
    scope: list[tuple[str, str]] = []   # (kind, name) of open modules / interfaces
    i, n = 0, len(toks)

    def qual(name: str) -> str:
        return "::".join([s for _k, s in scope] + [name])

    def skip_block(j: int) -> int:
        """j at '{': index after the matching '}'."""
        depth = 0
        while j < n:
            if toks[j] == "{":
                depth += 1
            elif toks[j] == "}":
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        return j

    def statement_end(j: int) -> int:
        depth = 0
        while j < n:
            t = toks[j]
            if t in "{(<":
                depth += 1
            elif t in "})>":
                depth -= 1
            elif t == ";" and depth == 0:
                return j
            j += 1
        return j

    while i < n:
        t = toks[i]
        if t == "}":
            if scope:
                scope.pop()
            i += 1
            if i < n and toks[i] == ";":
                i += 1
            continue
        if t == ";":
            i += 1
            continue
        if t in ("abstract", "local", "custom"):
            i += 1
            continue
        if t == "module":
            scope.append(("module", toks[i + 1]))
            i += 3   # module X {
            continue
        if t in ("interface", "valuetype"):
            name = toks[i + 1]
            j = i + 2
            while j < n and toks[j] not in ("{", ";"):
                j += 1
            if j < n and toks[j] == ";":   # forward declaration
                i = j + 1
                continue
            out.append(("interface", qual(name)))
            scope.append(("interface", name))
            i = j + 1
            continue
        if t in ("struct", "exception", "enum", "union"):
            name = toks[i + 1]
            j = i + 2
            while j < n and toks[j] not in ("{", ";"):
                j += 1
            if j < n and toks[j] == ";":
                i = j + 1
                continue
            out.append((t, qual(name)))
            j = skip_block(j)
            i = statement_end(j) + 1
            continue
        if t == "typedef":
            end = statement_end(i)
            parts = _split_top(toks[i + 1:end])
            first = [x for x in parts[0] if _ident(x)]
            names = [first[-1]] if first else []
            for part in parts[1:]:
                ids = [x for x in part if _ident(x)]
                if ids:
                    names.append(ids[0])
            for name in names:
                out.append(("typedef", qual(name)))
            i = end + 1
            continue
        if t == "const":
            end = statement_end(i)
            body = toks[i + 1:end]
            eq = body.index("=")
            out.append(("const", qual(body[eq - 1])))
            i = end + 1
            continue
        if t in ("readonly", "attribute"):
            end = statement_end(i)
            body = toks[i:end]
            k = body.index("attribute") + 1
            rest = body[k:]
            for kw in ("raises", "getraises", "setraises"):
                if kw in rest:
                    rest = rest[:rest.index(kw)]
            parts = _split_top(rest)
            ids = [x for x in parts[0] if _ident(x)]
            names = [ids[-1]] if ids else []
            for part in parts[1:]:
                more = [x for x in part if _ident(x)]
                if more:
                    names.append(more[0])
            for name in names:
                out.append(("attribute", qual(name)))
            i = end + 1
            continue
        if t in ("typeprefix", "typeid", "native", "import"):
            i = statement_end(i) + 1
            continue
        if scope and scope[-1][0] == "interface":
            end = statement_end(i)
            body = toks[i:end]
            if "(" in body:
                out.append(("operation", qual(body[body.index("(") - 1])))
            i = end + 1
            continue
        i = statement_end(i) + 1
    return out


def idl_declarations(text: str, modules: tuple[str, ...] = MODULES) -> list[tuple[str, str]]:
    """`declarations()` of the modules given (CF and StandardEvent by default)."""
    return [(kind, name) for kind, name in declarations(text) if name.split("::", 1)[0] in modules]


# ----------------------------------------------------------------------------- reasons
_SPECIALIZED = ("it is an entry of a CF::ComponentType's specializedInfo that the facade does not fill: ")
_PRIMITIVE = ("no generated interface uses it: the WaveForge C++ mapping carries property values in CF::DataType "
              "directly. Only CF::ULongType, CF::OctetType and CF::OctetSeq are generated, the types "
              "CF::ULongSeq and CF::OctetSequence are built on")
_ALLOCATION = (_SPECIALIZED + "allocation properties of a registered platform component (SCA572). The facade "
               "checks capacity and matching against compiled-in tables (framework/include/wf_sca/"
               "DeploymentPlan.hpp) and its registry carries no allocation properties")
_EXECUTED = (_SPECIALIZED + "the deployment data of an application component that was executed through "
             "ExecutableInterface::execute (execution id, chosen SPD implementation, executing device). In a "
             "static image every component is linked in with its one implementation; nothing is loaded")
_USES_DEVICE = (_SPECIALIZED + "the uses-device assignments of an application component. create() checks "
                "deviceAssignments against the compiled-in tables and does not report them back")

NOT_GENERATED: dict[str, str] = {
    "CF::ALLOCATION_PROPS_ID": _ALLOCATION,
    "CF::AllocationProperties": _ALLOCATION,
    "CF::AllocationPropertyType": _ALLOCATION,
    "CF::PropertyActionType": _ALLOCATION,
    "CF::PropertyType": _ALLOCATION + " (the C++ CF::PropertyType of the WaveForge mapping is the type tag of a "
                                      "CF::DataType value, not this enum)",
    "CF::MANAGER_INFO_ID": (_SPECIALIZED + "a DeviceManager's ManagerInfo. The facade gives the same data as C++ "
                            "calls: DeviceManager::deployedComponents() and fileSys()"),
    "CF::ManagerInfo": (_SPECIALIZED + "a DeviceManager's ManagerInfo. The facade gives the same data as C++ calls: "
                        "DeviceManager::deployedComponents() and fileSys()"),
    "CF::DEVICE_MANAGER_ID": (_SPECIALIZED + "the DeviceManager of a platform component registered with the "
                              "domain. The facade's component table names it and DeviceManager::deviceAttributes "
                              "reports it"),
    "CF::EXECUTION_ID": _EXECUTED,
    "CF::IMPLEMENTATION_ID": _EXECUTED,
    "CF::TARGET_DEVICE_ID": _EXECUTED,
    "CF::USES_DEVICE_ID": _USES_DEVICE,
    "CF::UsesDeviceAssignmentType": _USES_DEVICE,
    "CF::UsesDeviceAssignmentSeq": _USES_DEVICE,
}
for _base in ("Boolean", "Char", "Double", "Float", "LongLong", "Long", "Short", "String", "ULongLong", "UShort"):
    NOT_GENERATED[f"CF::{_base}Type"] = _PRIMITIVE
    NOT_GENERATED[f"CF::{_base}Seq"] = _PRIMITIVE
NOT_GENERATED_ELSEWHERE = ("not in the IDL of this generate run: it is declared by framework/idl, the IDL of the "
                           "framework facade, which this deployment does not generate")

# Declarations of module CF the generated IDL has and Appendix C has not.
COMPOSITES: dict[str, str] = {
    "CF::ResourceComponent": ("WaveForge composite of the base application interfaces (idl/CF_base.idl). Not an "
                              "SCA 4.1 type; no component interface inherits it"),
    "CF::DeviceComponent": ("WaveForge composite of the base device interfaces (idl/CF_device.idl). SCA 4.1 "
                            "defines DeviceComponent as a UML component realising the interfaces "
                            "(section 3.1.3.4.2), not as an IDL interface"),
    "CF::ExecutableDeviceComponent": ("WaveForge composite (idl/CF_device.idl): DeviceComponent with "
                                      "LoadableInterface and ExecutableInterface. SCA 4.1 defines it as a UML "
                                      "component (section 3.1.3.4.2), not as an IDL interface"),
}


# ----------------------------------------------------------------------------- the coverage file
def generated_declarations(artifacts: list[Artifact]) -> dict[tuple[str, str], list[str]]:
    """(kind, scoped name) of modules CF and StandardEvent -> the gen/sca IDL files that declare it."""
    found: dict[tuple[str, str], list[str]] = {}
    for art in sorted(artifacts, key=lambda a: a.path):
        if not (art.path.startswith("gen/sca/") and art.path.endswith(".idl")):
            continue
        rel = art.path[len("gen/sca/"):]
        for decl in idl_declarations(art.content if isinstance(art.content, str) else art.content.decode()):
            files = found.setdefault(decl, [])
            if rel not in files:
                files.append(rel)
    return found


def rows(artifacts: list[Artifact]) -> tuple[list[dict], list[dict]]:
    """The official declarations with their status, and the WaveForge composites."""
    generated = generated_declarations(artifacts)
    official = []
    for kind, name in APPENDIX_C:
        files = generated.get((kind, name))
        if files:
            official.append({"kind": kind, "name": name, "status": "generated", "detail": ", ".join(files)})
        else:
            official.append({"kind": kind, "name": name, "status": "not generated",
                             "detail": NOT_GENERATED.get(name, NOT_GENERATED_ELSEWHERE)})
    known = set(APPENDIX_C)
    composites = [{"kind": kind, "name": name, "files": ", ".join(files),
                   "detail": COMPOSITES.get(name, "WaveForge declaration, not in SCA 4.1 Appendix C")}
                  for (kind, name), files in sorted(generated.items())
                  if (kind, name) not in known and name.startswith("CF::")]
    return official, composites


def coverage(view: View, artifacts: list[Artifact]) -> Artifact:
    official, composites = rows(artifacts)
    count = {(kind, status): 0 for kind in KINDS for status in ("generated", "not generated")}
    for row in official:
        count[(row["kind"], row["status"])] += 1
    lines = [
        f"# SCA 4.1 Appendix C declarations in the IDL of {view.model} (deployment {view.deployment})",
        "",
        STATUS_LINE,
        "",
        "Every declaration of the official SCA 4.1 Appendix C IDL (modules `CF` and `StandardEvent`: interfaces, "
        "operations, attributes, structs, exceptions, enums, typedefs and constants; forward declarations are not "
        "counted) with its status in this tree. Only names are listed here, no text of the release.",
        "",
        "- **generated**: an IDL file of this tree declares it (the files are named). WaveForge's tests compare each "
        "generated declaration with the official Appendix C IDL (operations, parameters, raises clauses, members, "
        "values, typedef chains resolved): `tests/sca/test_sca_appendix_c.py` and "
        "`tests/sca_corba/test_sca_corba_reference_idl.py`, which run where the official IDL and omniidl are available.",
        "- **not generated**: the reason is given.",
        "- WaveForge composites, declarations of module `CF` that Appendix C does not have, are listed in the last "
        "section.",
        "",
        "## Summary",
        "",
    ]
    summary = [[kind, count[(kind, "generated")], count[(kind, "not generated")],
                count[(kind, "generated")] + count[(kind, "not generated")]] for kind in KINDS]
    total_gen = sum(r[1] for r in summary)
    total_not = sum(r[2] for r in summary)
    summary.append(["all", total_gen, total_not, total_gen + total_not])
    lines += md_table(["Kind", "Generated", "Not generated", "Appendix C"], summary)
    lines += ["", f"WaveForge composites in module `CF`: {len(composites)}.", "",
              "## Declarations", ""]
    lines += md_table(["Declaration", "Kind", "Status", "File or reason"],
                      [[f"`{r['name']}`", r["kind"], r["status"],
                        f"`{r['detail']}`" if r["status"] == "generated" else r["detail"]] for r in official])
    lines += ["", "## WaveForge composites (not in Appendix C)", ""]
    if composites:
        lines += md_table(["Declaration", "Kind", "File", "Why"],
                          [[f"`{c['name']}`", c["kind"], f"`{c['files']}`", c["detail"]] for c in composites])
    else:
        lines.append("None.")
    return Artifact(path=f"gen/sca/{COVERAGE_FILE}", content="\n".join(lines) + "\n", backend=BACKEND,
                    origin="appendix_c")


def plan(view: View, artifacts: list[Artifact]) -> list[Artifact]:
    """The coverage file, from every IDL artifact of the run (backend and framework IDL)."""
    return [coverage(view, artifacts)]


def parse_coverage(text: str) -> tuple[dict[str, dict], dict[str, dict]]:
    """Read a coverage file back: declaration name -> row, for the official table and the composites."""
    official: dict[str, dict] = {}
    composites: dict[str, dict] = {}
    section = None
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        name = cells[0].strip("`")
        if section == "Declarations":
            official[name] = {"kind": cells[1], "status": cells[2], "detail": cells[3].strip("`")}
        elif section and section.startswith("WaveForge composites"):
            composites[name] = {"kind": cells[1], "files": cells[2].strip("`"), "detail": cells[3]}
    return official, composites
