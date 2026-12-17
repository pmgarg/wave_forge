"""WP-C: the platform devices of a deployment and the FPGA device adapters.

Artifacts (all under gen/sca/):

  include/wf_sca/PlatformDevice.hpp, src/PlatformDevice.cpp
      wf_sca::AggregateDevice, wf_sca::PlatformDevice, wf_sca::BoardDevice,
      wf_sca::ExecutableDevice (fixed text, cpp_platform_text.py).
  platform/<board>_platform.hpp, platform/<board>_platform.cpp
      <Board>_Platform: the board-level aggregate device and one executable device per CPU
      domain of the board, with the D-1 Attachment 1 allocation properties os_name,
      processor_name and supported_load_types.
  platform/<C>_fpga_device.hpp, .cpp   (components with an FPGA instance; they need gen/fpga/include)
      <C>_Device: a DeviceComponent over the register map <C>_regs.h of the FPGA backend, so
      that configure writes the property registers and query reads them back.
  platform/BoardDevice.spd.xml, platform/ExecutableDevice.prf.xml
      the software package of the board aggregate and the properties of the executable devices.

`dcd_hook(view, domain, root)` adds the board aggregate, the executable device of the domain
and `compositepartofdevice` to a device configuration descriptor. Everything is a pure
function of the IR.
"""
from __future__ import annotations

import re

from wf.artifacts import Artifact
from wf.generators.sca import cpp_platform_text
from wf.generators.sca.common import OS_NAMES, SCALARS, View, dce
from wf.generators.sca.xmlw import Element

BACKEND = "sca"

# D-1 Attachment 1 common allocation properties (ids are the published DCE identifiers).
OS_NAME_ID = "DCE:80BF17F0-6C7F-11d4-A226-0050DA314CD6"
PROCESSOR_NAME_ID = "DCE:9B445600-6C7F-11d4-A226-0050DA314CD6"
SUPPORTED_LOAD_TYPES_ID = "DCE:15f831a0-371b-11e5-b974-0002a5d5c51b"

BOARD_DEVICE_SPD = "platform/BoardDevice.spd.xml"
EXECUTABLE_DEVICE_PRF = "platform/ExecutableDevice.prf.xml"
EXECUTABLE_DEVICE_SPD = "framework/ExecutableDevice.spd.xml"   # written by the framework facade


def _xml_name(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", text)
    return name if re.match(r"[A-Za-z_]", name) else "_" + name


def _c_ident(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", text)
    return name if re.match(r"[A-Za-z_]", name) else "_" + name


def _c_string(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------------------- names
def board_device_id(view: View) -> str:
    """componentinstantiation id and identifier of the board-level aggregate device."""
    return _xml_name(f"{view.board}_board_device")


def executable_device_id(domain: str) -> str:
    """Same rule as the facade (framework/model.py executable_device_id)."""
    return _xml_name(f"{domain}_executable_device")


def platform_class(view: View) -> str:
    return f"{_c_ident(view.board)}_Platform"


def cpu_domains(view: View) -> list[dict]:
    """The CPU domains of the board, in board order: one executable device each."""
    return [view.domains[d] for d in view.domain_order if view.domains[d]["kind"] != "fpga"]


def os_name(domain: dict) -> str:
    return OS_NAMES.get(domain.get("os", "none"), domain.get("os") or "none")


def processor_name(domain: dict) -> str:
    """The board pack's architecture name; "host" for the host simulation (the build machine)."""
    return domain.get("arch") or "not_stated"


def fpga_components(view: View) -> list[dict]:
    """Component definitions with at least one FPGA instance."""
    return [c for c in view.ir["components"] if any(view.is_fpga(i) for i in view.instances_of(c["id"]))]


def fpga_device_class(view: View, comp: dict) -> str:
    """<C>_Device; <C>_PlDevice when the same deployment also has a software <C>_Device."""
    software = any(not view.is_fpga(i) for i in view.instances_of(comp["id"]))
    return f"{comp['id']}_PlDevice" if software and comp["kind"] == "device" else f"{comp['id']}_Device"


def root_domain(view: View) -> str | None:
    """The CPU domain whose device configuration descriptor holds the board aggregate."""
    return view.dcd_domains[0] if view.dcd_domains else None


# ---------------------------------------------------------------------------- DCD hook
def dcd_hook(view: View, domain: str, root: Element) -> None:
    """Add the board aggregate (in the first DCD), the executable device of `domain` with its
    D-1 Attachment 1 values, and compositepartofdevice, to a DCD root built by descriptors.dcd."""
    dom = view.domains[domain]
    if dom["kind"] == "fpga" and domain != root_domain(view):
        return
    files = next((c for c in root.children if isinstance(c, Element) and c.tag == "componentfiles"), None)
    part = next((c for c in root.children if isinstance(c, Element) and c.tag == "partitioning"), None)
    if files is None or part is None:
        # A DCD without the model's platform components: componentfiles and partitioning go right
        # after devicemanagersoftpkg (D-1 element order).
        at = next(n for n, c in enumerate(root.children) if isinstance(c, Element) and c.tag == "devicemanagersoftpkg")
        if files is None:
            files = Element("componentfiles")
            root.children.insert(at + 1, files)
            at += 1
        else:
            at = root.children.index(files)
        if part is None:
            part = Element("partitioning")
            root.children.insert(at + 1, part)
    board_id = board_device_id(view)
    placements = []
    if domain == root_domain(view):
        files.add("componentfile", [("id", "spd.wf.BoardDevice"), ("type", "SPD")]).add(
            "localfile", [("name", BOARD_DEVICE_SPD)])
        node = Element("componentplacement")
        node.add("componentfileref", [("refid", "spd.wf.BoardDevice")])
        node.comment(f"Board-level aggregate device of {view.board} (SCA 4.1 AggregateDevice): its children are the "
                     "executable device of each CPU domain and the FPGA devices (compositepartofdevice). "
                     f"Class wf_sca::BoardDevice in {platform_class(view)} (platform/).")
        ci = node.add("componentinstantiation", [("id", board_id)])
        ci.add("usagename", text=board_id)
        placements.append(node)
    if dom["kind"] != "fpga":
        files.add("componentfile", [("id", "spd.wf.ExecutableDevice"), ("type", "SPD")]).add(
            "localfile", [("name", EXECUTABLE_DEVICE_SPD)])
        node = Element("componentplacement")
        node.add("componentfileref", [("refid", "spd.wf.ExecutableDevice")])
        node.add("compositepartofdevice", [("refid", board_id)])
        node.comment(f"Executable device of CPU domain {domain}: load and execute are not supported (static image). "
                     "The values are the D-1 Attachment 1 allocation properties of this domain.")
        exe = executable_device_id(domain)
        ci = node.add("componentinstantiation", [("id", exe)])
        ci.add("usagename", text=exe)
        props = ci.add("componentproperties")
        props.add("simpleref", [("refid", OS_NAME_ID), ("value", os_name(dom))])
        props.add("simpleref", [("refid", PROCESSOR_NAME_ID), ("value", processor_name(dom))])
        placements.append(node)
    # The aggregate and the executable device come first, the model's platform components after.
    part.children[0:0] = placements


def fpga_placement_hook(view: View, node: Element, inst: dict) -> None:
    """compositepartofdevice of an FPGA instance placed in a DCD (called by descriptors._placement)."""
    if view.is_fpga(inst) and root_domain(view) is not None:
        node.add("compositepartofdevice", [("refid", board_device_id(view))])


def deployondevice_hook(view: View, node: Element, inst: dict) -> None:
    """SCA-REST (D-1.11.1.4.1.2): a platform component of a DCD is deployed on the executable device
    of its CPU domain, placed in the same DCD by dcd_hook. Called by descriptors._placement right
    after componentfileref (the DTD order: deployondevice before compositepartofdevice)."""
    domain = view.placed_in.get(inst["id"])
    if domain is None or domain == "sad" or view.domains[domain]["kind"] == "fpga" or view.is_fpga(inst):
        return   # an FPGA device is part of the board aggregate (compositepartofdevice), not on a CPU
    exe = executable_device_id(domain)
    node.comment(f"deployondevice: linked into the image that executable device {exe} of CPU domain {domain} runs "
                 "(nothing is loaded); the facade's DeviceManager deploys that device first.")
    node.add("deployondevice", [("refid", exe)])


# ---------------------------------------------------------------------------- descriptors
def executable_device_prf(view: View) -> Artifact:
    from wf.generators.sca.descriptors import _art, _header
    root = Element("properties")
    root.add("description", text=(
        "Properties of the executable device of a CPU domain (wf_sca::ExecutableDevice): the SCA 4.1 Appendix "
        "D-1 Attachment 1 allocation properties. The device configuration descriptor of each domain gives "
        "the values; load and execute are not supported, so no load type is listed."))
    for pid, name, what in ((OS_NAME_ID, "os_name", "operating system"),
                            (PROCESSOR_NAME_ID, "processor_name", "processor")):
        node = root.add("simple", [("id", pid), ("type", "string"), ("name", name), ("mode", "readonly")])
        node.add("description", text=f"The {what} of the domain, compared with the os and processor elements of "
                                     "a software package implementation.")
        node.add("kind", [("kindtype", "allocation")])
        node.add("action", [("type", "eq")])
    node = root.add("simplesequence", [("id", SUPPORTED_LOAD_TYPES_ID), ("type", "string"),
                                       ("name", "supported_load_types"), ("mode", "readonly")])
    node.add("description", text="Load types the device can load: none, every component is linked into the "
                                 "image at build time (LoadableInterface::load is not supported).")
    node.add("kind", [("kindtype", "allocation")])
    node.add("action", [("type", "eq")])
    return _art(EXECUTABLE_DEVICE_PRF, root, _header(view, "Properties Descriptor of the executable devices"),
                f"board:{view.board}")


def board_device_spd(view: View) -> Artifact:
    from wf.generators.sca.descriptors import _art, _header
    # The package is the class wf_sca::BoardDevice, the same for every board: its id does not
    # depend on the deployment (the board's hardware is in the DPD).
    root = Element("softpkg", [("id", dce("waveforge", "platform", "BoardDevice")), ("name", "WaveForgeBoardDevice"),
                               ("type", "sca_non_compliant")])
    root.add("title", text=f"Board-level aggregate device of {view.board}")
    root.add("author").add("name", text=f"Generated by WaveForge {view.ir['tool_version']} from board pack "
                                        f"{view.board}")
    root.add("description", text=(
        f"Class wf_sca::BoardDevice in {platform_class(view)} (platform/{_c_ident(view.board)}_platform.hpp): a "
        "DeviceComponent that realises CF::AggregateDevice. Its children are the executable devices of the CPU "
        "domains and the FPGA devices; releaseObject releases them. Linked into the process."))
    impl = root.add("implementation", [("id", dce("waveforge", "platform", "BoardDevice", "implementation")),
                                       ("aepcompliance", "aep_non_compliant")])
    impl.add("description", text="C++17, no heap, no exceptions, no RTTI. Part of the static library "
                                 "wf_sca_adapters.")
    code = impl.add("code", [("type", "Executable")])
    code.add("localfile", [("name", "wf_sca_adapters")])
    impl.add("programminglanguage", [("name", "C++")])
    first = cpu_domains(view)[0] if cpu_domains(view) else {}
    impl.add("os", [("name", os_name(first) if first else "none")])
    return _art(BOARD_DEVICE_SPD, root, _header(view, f"Software Package Descriptor of the {view.board} board device"),
                f"board:{view.board}")


# ---------------------------------------------------------------------------- C++
def _art(path: str, content: str, origin: str) -> Artifact:
    return Artifact(path=f"gen/sca/{path}", content=content, backend=BACKEND, origin=origin)


def platform_code(view: View) -> list[Artifact]:
    cls = platform_class(view)
    base = _c_ident(view.board)
    tool = view.ir["tool_version"]
    doms = cpu_domains(view)
    guard = f"WF_SCA_{base.upper()}_PLATFORM_HPP"
    h = [
        f"// {base}_platform.hpp - the platform devices of board {view.board}, model {view.model}.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        "//",
        f"// {cls} owns the board-level aggregate device ({board_device_id(view)}, wf_sca::BoardDevice)",
        "// and one wf_sca::ExecutableDevice per CPU domain of the board, with the D-1 Attachment 1",
        "// allocation properties os_name, processor_name and supported_load_types. initialize() starts",
        "// the board and then every executable device with the execute parameters DEVICE_ID and",
        "// COMPOSITE_DEVICE_IOR (wf_sca::applyExecParams, SCA442, SCA458, SCA299), so each one adds",
        "// itself to the board; the framework facade does the same through its DeviceManagers, with",
        "// COMPONENT_REGISTRY_IOR as well. board().releaseObject() releases the children (SCA238).",
        "// Static storage only. SCA 4.1-aligned code, not assessed against the SCA requirements.",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <cstddef>",
        "",
        '#include "wf_sca/PlatformDevice.hpp"',
        '#include "wf_sca/ExecParams.hpp"   // SCA-REST: execute parameters of the child devices',
        "",
        f"class {cls} final {{",
        "public:",
        f"    {cls}() noexcept;",
        f"    {cls}(const {cls} &) = delete;",
        f"    {cls} &operator=(const {cls} &) = delete;",
        "",
        f"    static constexpr const char *BOARD = {_c_string(view.board)};",
        f"    static constexpr const char *BOARD_DEVICE_ID = {_c_string(board_device_id(view))};",
        f"    static constexpr std::size_t EXECUTABLE_DEVICE_COUNT = {len(doms)};",
        "",
        "    wf_sca::BoardDevice &board() noexcept { return board_; }",
        "    std::size_t executableDeviceCount() const noexcept { return EXECUTABLE_DEVICE_COUNT; }",
        "    wf_sca::ExecutableDevice &executableDevice(std::size_t index) noexcept { return *executables_[index]; }",
        "    // By identifier (<domain>_executable_device) or by domain id; null when unknown.",
        "    wf_sca::ExecutableDevice *findExecutableDevice(const char *identifierOrDomain) noexcept;",
    ]
    for d in doms:
        h.append(f"    wf_sca::ExecutableDevice &{_c_ident(d['id'])}() noexcept {{ return {_c_ident(d['id'])}_; }}"
                 f"   // {os_name(d)}, {processor_name(d)}")
    h += [
        "",
        "    // Start-up without a DeviceManager: the board with DEVICE_ID, then each executable device",
        "    // with DEVICE_ID and COMPOSITE_DEVICE_IOR (the board's in-process reference), through",
        "    // wf_sca::applyExecParams. OK, or the first failing status.",
        "    CF::Status initialize() noexcept;",
        "",
        "private:",
        "    wf_sca::BoardDevice board_;",
    ]
    for d in doms:
        h.append(f"    wf_sca::ExecutableDevice {_c_ident(d['id'])}_;")
    h += [f"    wf_sca::ExecutableDevice *executables_[{max(len(doms), 1)}];", "};", "", f"#endif  // {guard}", ""]

    c = [
        f"// {base}_platform.cpp - see {base}_platform.hpp.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        f'#include "{base}_platform.hpp"',
        "",
        "#include <cstring>",
        "",
        "namespace {",
        "",
        "// D-1 Attachment 1 allocation properties of each CPU domain (values from the board pack).",
        "// supported_load_types is empty: nothing is loaded, every component is linked in.",
    ]
    for d in doms:
        n = _c_ident(d["id"])
        c += [
            f"const char *const k_{n}_os[] = {{{_c_string(os_name(d))}}};",
            f"const char *const k_{n}_processor[] = {{{_c_string(processor_name(d))}}};",
            f"const wf_sca::PlatformProperty k_{n}_properties[] = {{",
            f"    {{{_c_string(OS_NAME_ID)}, \"os_name\", k_{n}_os, 1, false, true}},",
            f"    {{{_c_string(PROCESSOR_NAME_ID)}, \"processor_name\", k_{n}_processor, 1, false, true}},",
            f"    {{{_c_string(SUPPORTED_LOAD_TYPES_ID)}, \"supported_load_types\", nullptr, 0, true, true}},",
            "};",
        ]
    c += ["", "}  // namespace", "", f"{cls}::{cls}() noexcept"]
    inits = [f"board_(BOARD_DEVICE_ID, {_c_string(BOARD_DEVICE_SPD)})"]
    for d in doms:
        n = _c_ident(d["id"])
        inits.append(f"{n}_({_c_string(executable_device_id(d['id']))}, {_c_string(EXECUTABLE_DEVICE_SPD)}, "
                     f"k_{n}_properties, 3)")
    inits.append("executables_{" + (", ".join(f"&{_c_ident(d['id'])}_" for d in doms) or "nullptr") + "}")
    c.append("    : " + ",\n      ".join(inits) + " {}")
    c += [
        "",
        f"wf_sca::ExecutableDevice *{cls}::findExecutableDevice(const char *identifierOrDomain) noexcept {{",
        "    if (identifierOrDomain == nullptr) {",
        "        return nullptr;",
        "    }",
    ]
    for d in doms:
        n = _c_ident(d["id"])
        c += [f"    if (std::strcmp(identifierOrDomain, {_c_string(d['id'])}) == 0 || "
              f"std::strcmp(identifierOrDomain, {n}_.identifier()) == 0) {{",
              f"        return &{n}_;", "    }"]
    c += [
        "    return nullptr;",
        "}",
        "",
        f"CF::Status {cls}::initialize() noexcept {{",
        "    wf_sca::ExecParams board = {};",
        "    (void)board.add(wf_sca::EXEC_DEVICE_ID, BOARD_DEVICE_ID);",
        "    CF::Status status = wf_sca::applyExecParams(board_, board.properties());",
        "    char parent[wf_sca::ObjectReferences::REFERENCE_BYTES] = {};",
        "    if (status == CF::Status::OK",
        "        && (!wf_sca::ObjectReferences::bind(wf_sca::ReferenceKind::AGGREGATE_DEVICE, board_.identifier(),",
        "                                            static_cast<CF::AggregateDevice *>(&board_))",
        "            || !wf_sca::ObjectReferences::stringify(static_cast<CF::AggregateDevice *>(&board_), parent,",
        "                                                    sizeof parent))) {",
        "        status = CF::Status::INVALID_OBJECT_REFERENCE;",
        "    }",
        "    for (std::size_t i = 0; i < EXECUTABLE_DEVICE_COUNT && status == CF::Status::OK; ++i) {",
        "        wf_sca::ExecParams params = {};",
        "        (void)params.add(wf_sca::EXEC_DEVICE_ID, executables_[i]->identifier());",
        "        (void)params.add(wf_sca::EXEC_COMPOSITE_DEVICE_IOR, parent);",
        "        status = wf_sca::applyExecParams(*executables_[i], params.properties());   // SCA458, SCA299",
        "    }",
        "    return status;",
        "}",
        "",
    ]
    return [_art(f"platform/{base}_platform.hpp", "\n".join(h), f"board:{view.board}"),
            _art(f"platform/{base}_platform.cpp", "\n".join(c), f"board:{view.board}")]


def fpga_device(view: View, comp: dict) -> list[Artifact]:
    """<C>_Device over <C>_regs.h for a component with FPGA instances."""
    cid = comp["id"]
    cls = fpga_device_class(view, comp)
    tool = view.ir["tool_version"]
    props = [p for p in comp["properties"] if p["type"] in SCALARS]
    insts = [i["id"] for i in view.instances_of(cid) if view.is_fpga(i)]
    guard = f"WF_SCA_{cid.upper()}_FPGA_DEVICE_HPP"
    h = [
        f"// {cid}_fpga_device.hpp - DeviceComponent adapter of the FPGA component {cid}, model {view.model}.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        "//",
        f"// {cls} is the software object of an FPGA instance of {cid} ({', '.join(insts)}): a",
        "// wf_sca::PlatformDevice whose CF::PropertySet goes through the register map of the FPGA",
        f"// backend (gen/fpga/include/{cid}_regs.h): configure writes the property registers, query",
        "// reads them back. start / stop set and clear CONTROL.ENABLE; runTest(0) checks the ID",
        "// register; initialize refuses a register window whose ID register does not hold this",
        "// component's constant. The wf_reg_io decides how the registers are reached: memory-mapped",
        "// on a target (wf_reg_io_mmio), an AXI4-Lite master of a Verilated model on the host.",
        "// Load and execute are NOT supported (no bitstream loading). Static storage only.",
        "// SCA 4.1-aligned code, not assessed against the SCA requirements.",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <cstdint>",
        "",
        f'#include "{cid}_regs.h"',
        '#include "wf_sca/PlatformDevice.hpp"',
        "",
        f"class {cls} final : public wf_sca::PlatformDevice {{",
        "public:",
        f"    // `identifier`: the instance id ({', '.join(insts)}); `io` reaches its register window.",
        f"    {cls}(const char *identifier, const wf_reg_io &io) noexcept;",
        "",
        f"    static constexpr const char *COMPONENT_ID = {_c_string(cid)};",
        f"    static constexpr const char *PROFILE = {_c_string(view.spd_name(cid))};",
        f"    static constexpr std::size_t PROPERTY_COUNT = {len(props)};",
        "",
        "    // CF::LifeCycle: initialize checks the ID register; releaseObject clears CONTROL.ENABLE",
        "    // first, then the common device release (SCA237-SCA241).",
        "    CF::Status initialize() noexcept override;",
        "    CF::Status releaseObject() noexcept override;",
        "    // CF::ControllableInterface: CONTROL.ENABLE.",
        "    bool started() const noexcept override;",
        "    CF::Status start() noexcept override;",
        "    CF::Status stop() noexcept override;",
        "    // CF::PropertySet over the property registers. configure: the read-write properties, in",
        "    // the property's own CF::PropertyType; query: every property (an empty request returns all).",
        "    CF::Status configure(CF::Properties &configProperties) noexcept override;",
        "    CF::Status query(CF::Properties &configProperties) noexcept override;",
        "    // CF::TestableInterface: test 0 reads the ID register.",
        "    CF::Status runTest(std::uint32_t testid, CF::Properties &testValues) noexcept override;",
        "",
        "    const wf_reg_io &registers() const noexcept { return io_; }",
    ]
    if props:
        h += ["", "    // Property ids and typed one-property helpers."]
    for p in props:
        ctype = SCALARS[p["type"]][4]
        h.append(f"    static constexpr const char *PROP_{p['id'].upper()} = {_c_string(p['id'])};"
                 f"   // {p['type']}, {p['access']}")
        if p["access"] == "readwrite":
            h.append(f"    CF::Status configure_{p['id']}({ctype} value) noexcept;")
        h.append(f"    CF::Status query_{p['id']}({ctype} &value) noexcept;")
    h += ["", "private:", "    wf_reg_io io_;", "};", "", f"#endif  // {guard}", ""]

    reg = f"{cid}_regs"
    c = [
        f"// {cid}_fpga_device.cpp - see {cid}_fpga_device.hpp.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        f'#include "{cid}_fpga_device.hpp"',
        "",
        "#include <cstring>",
        "",
        "namespace {",
        "",
        "[[maybe_unused]] bool same(const char *a, const char *b) noexcept {",
        "    return a != nullptr && b != nullptr && std::strcmp(a, b) == 0;",
        "}",
        "",
        "}  // namespace",
        "",
        f"{cls}::{cls}(const char *identifier, const wf_reg_io &io) noexcept",
        "    : wf_sca::PlatformDevice(Kind::FPGA, identifier, PROFILE, nullptr, 0), io_(io) {}",
        "",
        f"CF::Status {cls}::initialize() noexcept {{",
        f"    if (!{reg}_id_ok(&io_)) {{",
        "        setOperational(CF::DeviceAttributes::DISABLED);",
        "        return CF::Status::INITIALIZE_ERROR;   // no such core behind this register window",
        "    }",
        "    return wf_sca::PlatformDevice::initialize();",
        "}",
        "",
        f"CF::Status {cls}::releaseObject() noexcept {{",
        "    if (!released()) {",
        f"        {reg}_enable(&io_, false);",
        "    }",
        "    return releaseDevice();",
        "}",
        "",
        f"bool {cls}::started() const noexcept {{",
        f"    return ({reg}_read_control(&io_) & {cid.upper()}_CONTROL_ENABLE_MASK) != 0u;",
        "}",
        "",
        f"CF::Status {cls}::start() noexcept {{",
        "    if (released() || operationalState() != CF::DeviceAttributes::ENABLED) {",
        "        return CF::Status::START_ERROR;",
        "    }",
        f"    {reg}_enable(&io_, true);",
        "    setStarted(true);",
        "    return CF::Status::OK;",
        "}",
        "",
        f"CF::Status {cls}::stop() noexcept {{",
        "    if (released()) {",
        "        return CF::Status::STOP_ERROR;",
        "    }",
        f"    {reg}_enable(&io_, false);",
        "    setStarted(false);",
        "    return CF::Status::OK;",
        "}",
        "",
        f"CF::Status {cls}::configure(CF::Properties &configProperties) noexcept {{",
        "    if (configProperties.length > configProperties.capacity ||",
        "        (configProperties.length > 0 && configProperties.items == nullptr)) {",
        "        return CF::Status::INVALID_CONFIGURATION;",
        "    }",
        "    if (released()) {",
        "        return CF::Status::INVALID_CONFIGURATION;",
        "    }",
        "    std::size_t applied = 0;",
        "    for (std::size_t n = 0; n < configProperties.length; ++n) {",
        "        CF::DataType &entry = configProperties.items[n];",
        "        entry.invalid = true;",
    ]
    for p in props:
        if p["access"] != "readwrite":
            continue
        _sca, _idl, enum, member, _ctype = SCALARS[p["type"]]
        c += [f"        if (same(entry.id, PROP_{p['id'].upper()}) && entry.type == CF::PropertyType::{enum}) {{",
              f"            {reg}_set_{p['id']}(&io_, entry.value.{member});",
              "            entry.invalid = false;", "            ++applied;", "        }"]
    c += [
        "    }",
        "    if (applied == configProperties.length) {",
        "        return CF::Status::OK;",
        "    }",
        "    return applied == 0 ? CF::Status::INVALID_CONFIGURATION : CF::Status::PARTIAL_CONFIGURATION;",
        "}",
        "",
        f"CF::Status {cls}::query(CF::Properties &configProperties) noexcept {{",
        "    if (configProperties.length > configProperties.capacity ||",
        "        (configProperties.capacity > 0 && configProperties.items == nullptr)) {",
        "        return CF::Status::UNKNOWN_PROPERTIES;",
        "    }",
        "    if (configProperties.length == 0) {",
        "        if (PROPERTY_COUNT > configProperties.capacity) {",
        "            return CF::Status::INSUFFICIENT_CAPACITY;",
        "        }",
    ]
    for n, p in enumerate(props):
        c += [f"        configProperties.items[{n}] = CF::DataType{{}};",
              f"        configProperties.items[{n}].id = PROP_{p['id'].upper()};"]
    c += [
        "        configProperties.length = PROPERTY_COUNT;",
        "    }",
        "    bool unknown = false;",
        "    for (std::size_t n = 0; n < configProperties.length; ++n) {",
        "        CF::DataType &entry = configProperties.items[n];",
        "        entry.invalid = true;",
    ]
    for p in props:
        _sca, _idl, enum, member, _ctype = SCALARS[p["type"]]
        c += [f"        if (same(entry.id, PROP_{p['id'].upper()})) {{",
              f"            entry.type = CF::PropertyType::{enum};",
              f"            entry.value.{member} = {reg}_get_{p['id']}(&io_);",
              "            entry.invalid = false;", "        }"]
    c += [
        "        unknown = unknown || entry.invalid;",
        "    }",
        "    return unknown ? CF::Status::UNKNOWN_PROPERTIES : CF::Status::OK;",
        "}",
        "",
        f"CF::Status {cls}::runTest(std::uint32_t testid, CF::Properties &testValues) noexcept {{",
        "    (void)testValues;",
        "    if (testid != 0u) {",
        "        return CF::Status::UNKNOWN_TEST;",
        "    }",
        f"    return {reg}_id_ok(&io_) ? CF::Status::OK : CF::Status::TEST_FAILED;",
        "}",
    ]
    for p in props:
        _sca, _idl, enum, member, ctype = SCALARS[p["type"]]
        const = f"PROP_{p['id'].upper()}"
        if p["access"] == "readwrite":
            c += ["", f"CF::Status {cls}::configure_{p['id']}({ctype} value) noexcept {{",
                  "    CF::DataType item{};", f"    item.id = {const};", f"    item.type = CF::PropertyType::{enum};",
                  f"    item.value.{member} = value;", "    CF::Properties properties{&item, 1, 1};",
                  "    return configure(properties);", "}"]
        c += ["", f"CF::Status {cls}::query_{p['id']}({ctype} &value) noexcept {{",
              "    CF::DataType item{};", f"    item.id = {const};", "    CF::Properties properties{&item, 1, 1};",
              "    const CF::Status status = query(properties);", "    if (status == CF::Status::OK) {",
              f"        value = item.value.{member};", "    }", "    return status;", "}"]
    c.append("")
    return [_art(f"platform/{cid}_fpga_device.hpp", "\n".join(h), f"component:{cid}"),
            _art(f"platform/{cid}_fpga_device.cpp", "\n".join(c), f"component:{cid}")]


def cmake_lines(view: View) -> list[str]:
    """Lines for gen/sca/CMakeLists.txt after add_library(wf_sca_adapters ...)."""
    base = _c_ident(view.board)
    lines = [
        "",
        "# WP-C: the platform devices (board aggregate, executable devices) and, when the FPGA backend",
        "# generated the register maps next to this directory, the FPGA device adapters.",
        "target_sources(wf_sca_adapters PRIVATE src/PlatformDevice.cpp platform/" + base + "_platform.cpp)",
        "target_sources(wf_sca_adapters PRIVATE src/ExecParams.cpp)   # SCA-REST: execute parameters (SCA442)",
        "target_include_directories(wf_sca_adapters PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/platform)",
    ]
    for comp in fpga_components(view):
        cid = comp["id"]
        lines += [
            f"if(EXISTS ${{CMAKE_CURRENT_SOURCE_DIR}}/../fpga/include/{cid}_regs.h)",
            f"  target_sources(wf_sca_adapters PRIVATE platform/{cid}_fpga_device.cpp)",
            "  target_include_directories(wf_sca_adapters PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/../fpga/include)",
            "endif()",
        ]
    return lines


def plan(view: View) -> list[Artifact]:
    tool_text = lambda text: text.replace("@TOOL@", view.ir["tool_version"]).lstrip("\n")  # noqa: E731
    out = [
        _art("include/wf_sca/PlatformDevice.hpp", tool_text(cpp_platform_text.PLATFORM_DEVICE_HPP), "standard:sca"),
        _art("src/PlatformDevice.cpp", tool_text(cpp_platform_text.PLATFORM_DEVICE_CPP), "standard:sca"),
    ]
    from wf.generators.sca import cpp_execparams_text   # SCA-REST hook: execute parameters (SCA442, SCA458)
    out += [_art("include/wf_sca/ExecParams.hpp", tool_text(cpp_execparams_text.EXEC_PARAMS_HPP), "standard:sca"),
            _art("src/ExecParams.cpp", tool_text(cpp_execparams_text.EXEC_PARAMS_CPP), "standard:sca")]
    out += platform_code(view)
    for comp in fpga_components(view):
        out += fpga_device(view, comp)
    out.append(executable_device_prf(view))
    out.append(board_device_spd(view))
    out += demo_files(view)
    return out


__all__ = ["plan", "dcd_hook", "fpga_placement_hook", "cmake_lines", "board_device_id", "executable_device_id",
           "fpga_device_class", "platform_class", "OS_NAME_ID", "PROCESSOR_NAME_ID", "SUPPORTED_LOAD_TYPES_ID"]


# ---------------------------------------------------------------------------- sca_demo steps
def demo_files(view: View) -> list[Artifact]:
    """platform/wf_sca_platform.hpp (included at the top of sca_demo.cpp) and
    platform/sca_demo_platform.inc (included inside its anonymous namespace): the WP-C steps."""
    cls = platform_class(view)
    base = _c_ident(view.board)
    tool = view.ir["tool_version"]
    linux = [p for p in view.ir["processes"] if p["kind"] == "linux"]
    domain = linux[0]["domain"] if linux else (cpu_domains(view)[0]["id"] if cpu_domains(view) else "")
    hpp = "\n".join([
        "// wf_sca_platform.hpp - the platform devices of this deployment's board under a fixed name.",
        "//",
        f"// Generated by WaveForge {tool} (SCA backend) for deployment {view.deployment}. Do not edit.",
        "// SCA 4.1-aligned code, not assessed against the SCA requirements.",
        "#ifndef WF_SCA_PLATFORM_ALIAS_HPP",
        "#define WF_SCA_PLATFORM_ALIAS_HPP",
        "",
        f'#include "{base}_platform.hpp"',
        "",
        f"using WfScaPlatform = {cls};",
        f"#define WF_SCA_PLATFORM_DOMAIN {_c_string(domain)}   // CPU domain of the Linux process",
        "",
        "#endif  // WF_SCA_PLATFORM_ALIAS_HPP",
        "",
    ])
    inc = r"""// sca_demo_platform.inc - the steps of sca_demo for the platform devices (WP-C): the board-level
// aggregate device and its executable devices, and the DeviceComponent releaseObject behaviour.
//
// Generated by WaveForge @TOOL@ (SCA backend). Do not edit.
//
// Included by sca_demo.cpp inside its anonymous namespace, after the step log helpers (step, why)
// and the facade objects (g_assembly, g_managers). The platform object is in static storage.

alignas(WfScaPlatform) unsigned char g_wpc_platform_storage[sizeof(WfScaPlatform)];
WfScaPlatform *g_wpc_platform = nullptr;
bool g_wpc_released = false;

void wpc_unregister(void *context, const char *identifier) {
    (void)static_cast<fw::DeviceManager *>(context)->unregisterComponent(identifier);
}

// WP-B hook: the platform devices publish each state change on IDM_Channel.
void wpc_state_event(const char *producer, unsigned category, unsigned from, unsigned to) {
    (void)wf_event_publish_state(producer, nullptr, static_cast<wf_state_category>(category),
                                 static_cast<wf_state_change>(from), static_cast<wf_state_change>(to));
}

// After the DeviceManagers registered: the board aggregate with one executable device per CPU
// domain (SCA313, SCA458), and the D-1 Attachment 1 properties of this process's domain.
void wpc_platform() {
    wf_sca::PlatformDevice::setStateEventHook(wpc_state_event);
    // SCA-REST hook: when the facade's DeviceManagers deployed the platform devices with their
    // execute parameters (wf_sca/PlatformDeployment.hpp, SCA442), this is that platform object;
    // otherwise the platform starts itself (initialize).
    CF::Status status = CF::Status::OK;
    if (wf_sca::framework::platform::active()) {
        g_wpc_platform = &wf_sca::framework::platform::instance();
    } else {
        g_wpc_platform = new (g_wpc_platform_storage) WfScaPlatform();
        status = g_wpc_platform->initialize();
    }
    WfScaPlatform &platform = *g_wpc_platform;
    const CF::ObjectSequence children = platform.board().devices();
    char names[160] = "";
    for (std::size_t i = 0; i < platform.board().aggregate()->count(); i++) {
        const std::size_t used = std::strlen(names);
        (void)std::snprintf(names + used, sizeof names - used, "%s%s", i ? ", " : "",
                            platform.board().aggregate()->identifierAt(i));
    }
    step(status == CF::Status::OK && children.length == WfScaPlatform::EXECUTABLE_DEVICE_COUNT,
         "AggregateDevice(%s).devices -> %u: %s", platform.board().identifier(),
         static_cast<unsigned>(children.length), names);
    wf_sca::ExecutableDevice *exe = platform.findExecutableDevice(WF_SCA_PLATFORM_DOMAIN);
    if (exe == nullptr) {
        step(false, "ExecutableDevice of domain %s: not found", WF_SCA_PLATFORM_DOMAIN);
        return;
    }
    CF::DataType items[3] = {};
    CF::Properties all = {items, 0, 3};
    const CF::Status queried = exe->query(all);
    const bool names_ok = queried == CF::Status::OK && all.length == 3 && items[0].data != nullptr &&
                          items[1].data != nullptr && items[2].type == CF::PropertyType::SEQUENCE;
    step(names_ok && exe->compositeDevice() == static_cast<CF::AggregateDevice *>(&platform.board()),
         "ExecutableDevice(%s).query -> %s: os_name %s, processor_name %s, supported_load_types %u value(s)",
         exe->identifier(), CF::to_string(queried), names_ok ? static_cast<const char *>(items[0].data) : "?",
         names_ok ? static_cast<const char *>(items[1].data) : "?",
         names_ok ? static_cast<unsigned>(items[2].value.ulong_value) : 0u);
    CF::ExecutableInterface::ExecutionID_Type id = {};
    const CF::Properties none = {nullptr, 0, 0};
    const CF::Status loaded = exe->load(nullptr, "wf_component.so", CF::LoadableInterface::SHARED_LIBRARY);
    const CF::Status executed = exe->execute("wf_component", none, none, id);
    step(loaded == CF::Status::LOAD_FAIL && executed == CF::Status::EXECUTE_FAIL &&
             exe->lastErrorNumber() == CF::CF_ENOTSUP,
         // DEMO-AUDIT: the refusal is the expected answer of a static image; say so in the step.
         "ExecutableDevice(%s).load / execute -> %s / %s (CF_ENOTSUP), as expected: every component is linked in",
         exe->identifier(), CF::to_string(loaded), CF::to_string(executed));
}

// Tear-down, once, before a DeviceManager unregisters its devices: the releaseObject of a device
// adapter sets adminState LOCKED and unregisters the device from its DeviceManager (SCA237, SCA241).
// With two or more devices the last one is left to the explicit unregisterDevice step that
// follows; a manager with a single device has it released here instead.
void wpc_release(fw::DeviceManager &manager) {
    if (g_wpc_released || g_assembly == nullptr) {
        return;
    }
    const CF::ComponentSequence deployed = manager.deployedComponents();
    // SCA-REST hook: only the model's device adapters count (not the platform devices of the DCD).
    std::size_t adapters = 0;
    for (std::size_t i = 0; i < deployed.length; i++) {
        adapters += g_assembly->findDevice(deployed.items[i].identifier) != nullptr ? 1u : 0u;
    }
    const std::size_t candidates = adapters > 1 ? adapters - 1 : adapters;
    for (std::size_t i = 0, seen = 0; i < deployed.length && seen < candidates; i++) {
        const char *instance = deployed.items[i].identifier;
        wf_sca::Device *device = g_assembly->findDevice(instance);
        if (device == nullptr) {
            continue;
        }
        seen++;
        g_wpc_released = true;
        device->setRegistry(wpc_unregister, &manager);
        const CF::AdministratableInterface::AdminType before = device->adminState();
        const CF::Status status = static_cast<CF::LifeCycle &>(device->resource()).releaseObject();
        fw::DeviceAttributes attributes = {};
        const bool known = manager.deviceAttributes(instance, attributes) == CF::FrameworkStatus::OK;
        if (!step(status == CF::Status::OK && device->adminState() == CF::AdministratableInterface::LOCKED &&
                      known && !attributes.registered,
                  "DeviceComponent(%s).releaseObject -> %s: adminState %s -> %s, unregistered from DeviceManager(%s)",
                  instance, CF::to_string(status), CF::to_string(before), CF::to_string(device->adminState()),
                  manager.label())) {
            why(manager.lastError());
        }
        return;
    }
}

// Tear-down, at the end: the board's releaseObject releases its children (SCA238); each one leaves
// the aggregate (SCA239) and is LOCKED (SCA237).
void wpc_board_release() {
    if (g_wpc_platform == nullptr) {
        return;
    }
    WfScaPlatform &platform = *g_wpc_platform;
    // SCA-REST hook: the board's DeviceManager released it in shutdown (SCA152), parent first; the
    // facade recorded that release. Otherwise it is released here.
    const wf_sca::framework::platform::BoardRelease &by_manager = wf_sca::framework::platform::boardRelease();
    const bool released_by_manager = by_manager.done;
    std::size_t children = by_manager.children;
    CF::Status status = by_manager.status;
    wf_event_channel_stats before = {};
    if (!released_by_manager) {
        children = platform.board().aggregate()->count();
        (void)wf_event_channel_get_stats(WF_EVENT_IDM_CHANNEL, &before);
        status = platform.board().releaseObject();
    }
    bool locked = platform.board().adminState() == CF::AdministratableInterface::LOCKED;
    for (std::size_t i = 0; i < platform.executableDeviceCount(); i++) {
        locked = locked && platform.executableDevice(i).adminState() == CF::AdministratableInterface::LOCKED &&
                 platform.executableDevice(i).compositeDevice() == nullptr;
    }
    step(status == CF::Status::OK && platform.board().devices().length == 0 && locked,
         "AggregateDevice(%s).releaseObject -> %s: %u child device(s) released and removed, all LOCKED%s",
         platform.board().identifier(), CF::to_string(status), static_cast<unsigned>(children),
         released_by_manager ? " (by its DeviceManager's shutdown, SCA152)" : "");
    // Each device: adminState UNLOCKED -> LOCKED and operationalState ENABLED -> DISABLED; the
    // board's own operational change comes last.
    wf_event_channel_stats after = {};
    (void)wf_event_channel_get_stats(WF_EVENT_IDM_CHANNEL, &after);
    wf_std_event last = by_manager.last;
    const bool have_last = released_by_manager ? by_manager.lastValid
                                               : wf_event_channel_last(WF_EVENT_IDM_CHANNEL, 0, &last) == WF_OK;
    const bool newest = have_last &&
                        last.kind == WF_EVENT_STATE_CHANGE &&
                        std::strncmp(last.producer_id, platform.board().identifier(), sizeof last.producer_id) == 0 &&
                        last.state_category == WF_SC_OPERATIONAL_STATE_EVENT && last.state_to == WF_SC_DISABLED;
    const unsigned published = released_by_manager ? static_cast<unsigned>(by_manager.idmPublished)
                                                   : static_cast<unsigned>(after.pushed - before.pushed);
    step(newest && published == 2u * static_cast<unsigned>(children + 1),
         "IDM_Channel: %u StateChangeEventType(s) from the platform devices, the last %s %s -> %s",
         published, newest ? last.producer_id : "?", newest ? wf_state_category_str(last.state_category) : "?",
         newest ? wf_state_change_str(last.state_to) : "?");
}
""".replace("@TOOL@", tool)
    return [_art("platform/wf_sca_platform.hpp", hpp, f"board:{view.board}"),
            _art("platform/sca_demo_platform.inc", inc, f"board:{view.board}")]
