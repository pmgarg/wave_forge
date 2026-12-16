"""The SCA interfaces as code: IDL, the lightweight C++ mapping, the adapters.

Checks that need a tool (omniidl, g++, cmake) skip cleanly when it is not installed. The
adapters driving real components are in test_sca_integration.py.
"""
from __future__ import annotations

import copy
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from wf.generators.sca import code as sca_code
from wf.generators.sca import common as sca_common
from wf.paths import repo_root

RUNTIME_INCLUDE = repo_root() / "runtime" / "include"
GXX_FLAGS = ["-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra"]
BASE_INTERFACES = ("ComponentIdentifier", "LifeCycle", "ControllableInterface", "PropertySet",
                   "TestableInterface", "PortAccessor")
DEVICE_INTERFACES = ("DeviceAttributes", "AdministratableInterface", "CapacityManagement")
CF_OPERATIONS = {
    "idl/CF_base.idl": {
        "ComponentIdentifier": ["readonly attribute string identifier"],
        "LifeCycle": ["void initialize()", "void releaseObject()", "exception InitializeError",
                      "exception ReleaseError"],
        "ControllableInterface": ["readonly attribute boolean started", "void start()", "void stop()",
                                  "exception StartError", "exception StopError"],
        "PropertySet": ["void configure(in Properties configProperties)",
                        "void query(inout Properties configProperties)",
                        "exception InvalidConfiguration", "exception PartialConfiguration"],
        "TestableInterface": ["void runTest(in unsigned long testid, inout Properties testValues)",
                              "exception UnknownTest"],
        "PortAccessor": ["void connectUsesPorts(in Connections portConnections)",
                         "void disconnectPorts(in Disconnections portDisconnections)",
                         "void getProvidesPorts(inout Connections portConnections)",
                         "struct ConnectionType", "exception InvalidPort", "ConnectionErrorType invalidConnections"],
    },
    "idl/CF_device.idl": {
        "DeviceAttributes": ["readonly attribute OperationalType operationalState"],
        "AdministratableInterface": ["attribute AdminType adminState", "LOCKED", "SHUTTING_DOWN", "UNLOCKED"],
        "CapacityManagement": ["readonly attribute UsageType usageState",
                               "boolean allocateCapacity(in Properties capacities)",
                               "void deallocateCapacity(in Properties capacities)", "exception InvalidCapacity"],
        "LoadableInterface": ["void load(", "void unload(", "exception LoadFail"],
        "ExecutableInterface": ["execute(", "void terminate(", "exception ExecuteFail"],
    },
    "idl/CF_application.idl": {
        "ApplicationManager": ["readonly attribute string name"],
    },
}


def gxx() -> str:
    path = shutil.which("g++")
    if path is None:
        pytest.skip("g++ is not installed")
    if not (RUNTIME_INCLUDE / "wf" / "wf.h").is_file():
        pytest.skip("runtime/include/wf/wf.h is missing")
    return path


def omniidl() -> list[str]:
    """The command that runs omniidl. It is a script for one Python version: run it with that."""
    script = shutil.which("omniidl")
    if script is None:
        pytest.skip("omniidl is not installed")
    first = Path(script).read_text(errors="replace").splitlines()[0]
    match = re.match(r"#!\s*(\S+)", first)
    if match and shutil.which(match.group(1)):
        candidates = [[match.group(1), script]]
    else:
        candidates = [[script]]
    candidates += [[py, script] for py in ("python3.12", "python3") if shutil.which(py)]
    for cmd in candidates:
        probe = subprocess.run([*cmd, "-V"], capture_output=True, text=True, timeout=60)
        if probe.returncode == 0:
            return cmd
    pytest.skip("omniidl is installed but does not run with any Python found")


def strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def strip_strings(text: str) -> str:
    return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', text)


def interface_block(text: str, name: str) -> str:
    start = re.search(rf"\binterface {name}\b[^{{;]*{{", text)
    assert start, f"interface {name} not found"
    depth, pos = 1, start.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[pos], 0)
        pos += 1
    return text[start.start():pos]


def check_idl(files: dict[str, str], tmp_path: Path, helpers) -> int:
    """Run omniidl (validity check, no back-end) on every IDL file of `files`."""
    cmd = omniidl()
    root = helpers.write_tree({n: t for n, t in files.items() if n.endswith(".idl")}, tmp_path)
    sources = sorted(root.rglob("*.idl"))
    includes = [arg for d in sorted({s.parent for s in sources}) for arg in ("-I", str(d))]
    for source in sources:
        result = subprocess.run([*cmd, *includes, "-nf", str(source)], capture_output=True, text=True, timeout=120)
        errors = [line for line in result.stderr.splitlines() if "Warning: No back-ends" not in line]
        assert result.returncode == 0 and not errors, f"{source.name}:\n" + "\n".join(errors)
    return len(sources)


# ------------------------------------------------------------------ IDL
def test_cf_idl_has_the_base_application_device_and_application_interfaces(files):
    for name, interfaces in CF_OPERATIONS.items():
        text = strip_comments(files[name])
        assert "module CF" in text
        for interface, members in interfaces.items():
            block = re.sub(r"\s+", " ", interface_block(text, interface))
            block = re.sub(r"\b\w+::", "", block)    # qualified names: only the last part is compared
            for member in members:
                assert member in block, f"{name}: {interface} lacks '{member}'"
        assert "draft, unverified against the official files" in files[name]
    base = strip_comments(files["idl/CF_base.idl"])
    assert re.search(r"interface ResourceComponent\s*:[^{]*LifeCycle", base)
    device = strip_comments(files["idl/CF_device.idl"])
    assert re.search(r"interface DeviceComponent\s*:[^{]*CapacityManagement[^{]*ResourceComponent", device)
    app = strip_comments(files["idl/CF_application.idl"])
    assert re.search(r"interface ApplicationManager\s*:[^{]*LifeCycle[^{]*PortAccessor", app)


def test_all_generated_idl_compiles_with_omniidl(any_ir, helpers, tmp_path):
    """Every IDL file of the output, the framework facade's included, for the reference waveform,
    the showcase and the reviewer's models (review finding F-10)."""
    files = helpers.plan_all_files(any_ir)
    count = check_idl(files, tmp_path, helpers)
    assert count >= 5


def _rename_message(ir: dict, old: str, new: str) -> None:
    for msg in ir["messages"]:
        if msg["id"] == old:
            msg["id"] = new
    for iface in ir["interfaces"]:
        if iface.get("message") == old:
            iface["message"] = new
    for conn in ir["connections"]:
        if conn.get("message") == old:
            conn["message"] = new


def _rename_interface(ir: dict, old: str, new: str) -> None:
    for iface in ir["interfaces"]:
        if iface["id"] == old:
            iface["id"] = new
    for comp in ir["components"]:
        for port in comp["ports"]:
            if port["interface"] == old:
                port["interface"] = new
    for conn in ir["connections"]:
        if conn.get("interface") == old:
            conn["interface"] = new


@pytest.mark.parametrize("message_id,interface_id", [
    ("msg", None), ("Msg", None), ("MSG", None), ("message", None), ("Message", None),   # the parameter names
    ("Pdu", "pdu"), ("Pdu", "PDU"), ("Pdu", "Pdu"),          # interface id equal to a message id
    ("interface", None), ("Struct", None), ("Object", "octet"),   # IDL keywords in any letter case
    ("CF", None), ("Components", "Devices"), ("RefWaveform", None), ("Burst", "refwaveform"),  # scope names
    ("Pdu__v2", "Pdu__push"),                                # adjacent underscores
])
def test_idl_names_cannot_collide(helpers, tmp_path, message_id, interface_id):
    """F-10: IDL identifiers clash case-insensitively. Whatever the ids are, the IDL parses."""
    ir = helpers.load_ir("host_linux")
    first_message = ir["messages"][0]["id"]
    _rename_message(ir, first_message, message_id)
    if interface_id is not None:
        first_interface = next(i["id"] for i in ir["interfaces"] if i["message"] == message_id)
        _rename_interface(ir, first_interface, interface_id)
    files = helpers.plan_files(ir)
    idl = {n: t for n, t in files.items() if n.endswith(".idl")}
    for name, text in idl.items():
        for line in strip_comments(text).splitlines():
            match = re.search(r"\(in (\w+) (\w+)\)", line)
            if match:
                assert match.group(1).lower() != match.group(2).lower(), f"{name}: {line.strip()}"
            for ident in re.findall(r"[A-Za-z_]\w*", line):
                assert "__" not in ident.strip("_") or ident.startswith("WF_SCA_"), f"{name}: {ident}"
    check_idl(idl, tmp_path, helpers)
    # the descriptors name the interface by the repository id of the IDL that was written
    view = sca_common.View(copy.deepcopy(ir))
    for iface in ir["interfaces"]:
        repid = view.interface_repid(iface["id"])
        module, name = repid.split(":")[1].split("/")
        text = strip_comments(idl[f"idl/{iface['id']}.idl"])
        assert re.search(rf"\bmodule {re.escape(module)}\b", text) and re.search(rf"\binterface {re.escape(name)}\b", text)
        assert any(repid in t for n, t in files.items() if n.endswith(".scd.xml"))


def test_one_idl_file_per_push_interface_with_every_message_field(ir, files):
    messages = {m["id"]: m for m in ir["messages"]}
    for iface in ir["interfaces"]:
        text = strip_comments(files[f"idl/{iface['id']}.idl"])
        msg = messages[iface["message"]]
        block = interface_block(text, iface["id"])
        assert re.search(rf"\boneway void push\(in {msg['id']} \w+\);", block)   # no reply, no result
        struct = re.search(rf"struct {msg['id']} {{(.*?)}};", text, re.S).group(1)
        for field in msg["fields"]:
            assert re.search(rf"\b_?{field['id']}_*;", struct), f"field {field['id']} missing"


def test_one_idl_interface_per_source_interface_with_its_operations(showcase_ir, showcase_files):
    sources = showcase_ir.get("source_interfaces", [])
    assert {s["id"] for s in sources} == {"RadioControl", "ModemMgmt"}
    for src in sources:
        name = f"idl/{src['id']}.idl"
        text = showcase_files[name]
        block = interface_block(strip_comments(text), src["id"])
        operations = re.findall(r"^\s*(oneway void|\w+) (\w+)\(in (\w+) \w+\);", block, re.M)
        assert [(o[1], o[2]) for o in operations] == [(op["id"], op["request"]) for op in src["operations"]]
        for found, op in zip(operations, src["operations"]):
            assert found[0] == (op["reply"] if op.get("reply") else "oneway void")
            # the mapping to the lowered connections is documented in the file
            assert op["request_interface"] in text
            if op.get("reply_interface"):
                assert op["reply_interface"] in text
    lowered = [i["id"] for i in showcase_ir["interfaces"] if i.get("lowered_from")]
    assert lowered and not [i for i in lowered if f"idl/{i}.idl" in showcase_files]
    pushed = [i["id"] for i in showcase_ir["interfaces"] if not i.get("lowered_from")]
    assert pushed and all(f"idl/{i}.idl" in showcase_files for i in pushed)


def test_component_idl_declares_every_component_with_its_interfaces(any_ir, any_files):
    model = any_ir["model_id"]
    text = strip_comments(any_files[f"idl/{model}.components.idl"])
    devices = [c for c in any_ir["components"] if c["kind"] == "device"]
    for comp in any_ir["components"]:
        block = interface_block(text, comp["id"])
        head = block.split("{")[0]
        for base in BASE_INTERFACES:
            assert f"CF::{base}" in head, f"{comp['id']} lacks CF::{base}"
        assert not [d for d in DEVICE_INTERFACES if f"CF::{d}" in head], "E builds on the six base interfaces"
    name = f"idl/{model}.devices.idl"
    assert (name in any_files) == bool(devices)
    if devices:
        dev_text = strip_comments(any_files[name])
        assert "module Devices" in dev_text
        for comp in devices:
            head = interface_block(dev_text, comp["id"]).split("{")[0]
            for base in DEVICE_INTERFACES:
                assert f"CF::{base}" in head
            assert f"Components::{comp['id']}" in head


# ------------------------------------------------------------------ C++
def software_components(ir: dict) -> list[dict]:
    return [c for c in ir["components"]
            if any(i["component"] == c["id"] and i["target_kind"] != "fpga" for i in ir["instances"])]


def test_cpp_files_present_and_free_of_heap_and_exceptions(any_ir, any_files):
    expected = {"include/CF/CF.hpp", "include/CF/CFDevice.hpp", "include/CF/CFApplication.hpp",
                "include/wf_sca/Resource.hpp", "include/wf_sca/Device.hpp", "include/wf_sca/ApplicationManager.hpp",
                "include/wf_sca/Raising.hpp", "src/Resource.cpp", "src/Device.cpp", "src/ApplicationManager.cpp",
                "CMakeLists.txt"}
    for comp in software_components(any_ir):
        expected |= {f"components/{comp['id']}/{comp['id']}_sca.hpp", f"components/{comp['id']}/{comp['id']}_sca.cpp"}
    assert expected <= set(any_files)
    banned = re.compile(r"\b(new|delete|malloc|calloc|realloc|free|throw|try|catch|dynamic_cast|typeid)\b"
                        r"|std::(string|vector|map|function|shared_ptr|unique_ptr|list|deque)\b"
                        r"|#include <(string|vector|map|memory|iostream|functional|exception|stdexcept)>")
    for name, text in any_files.items():
        if not name.endswith((".hpp", ".cpp")) or name == "include/wf_sca/Raising.hpp":
            continue
        code = strip_strings(strip_comments(text)).replace("= delete", "")
        match = banned.search(code)
        assert match is None, f"{name}: '{match.group(0)}'"
        # E's servants use the token CF for the namespace only
        assert not re.search(r"\b(class|struct|enum|typedef|using)\s+CF\b", code), name
    raising = any_files["include/wf_sca/Raising.hpp"]
    assert "throw CF::PropertySet::InvalidConfiguration" in raising and "#error" in raising


def test_adapter_classes_and_tables_match_the_model(any_ir, any_files):
    insts = any_ir["instances"]
    for comp in software_components(any_ir):
        cid = comp["id"]
        hpp = any_files[f"components/{cid}/{cid}_sca.hpp"]
        cpp = any_files[f"components/{cid}/{cid}_sca.cpp"]
        cls = sca_code.cpp_single_underscores(cid)
        assert re.search(rf"\b{cls}_Resource\(wf_app &app, const char \*identifier\) noexcept;", hpp)
        assert (f"class {cls}_Device final : public {cls}_Resource, public wf_sca::Device" in hpp) == (comp["kind"] == "device")
        assert (f"class {cls}_Service final : public {cls}_Resource" in hpp) == (comp["kind"] == "service")
        assert (f"class {cls}_Resource final : public wf_sca::Resource" in hpp) == (comp["kind"] == "application")
        assert f'COMPONENT_ID = "{cid}"' in hpp and f'PROFILE = "{cid}.spd.xml"' in hpp
        assert f"PORT_COUNT = {len(comp['ports'])};" in hpp
        assert f"PROPERTY_COUNT = {len(comp['properties'])};" in hpp
        for port in comp["ports"]:
            assert f'"{port["id"]}"' in hpp and f'"{port["id"]}"' in cpp
        software = [i["id"] for i in insts if i["component"] == cid and i["target_kind"] != "fpga"]
        rows = sum(1 for c in any_ir["connections"] for end in (c["from"], c["to"]) if end["instance"] in software)
        assert f"STATIC_CONNECTION_COUNT = {rows};" in hpp
        for conn in any_ir["connections"]:
            if conn["from"]["instance"] in software or conn["to"]["instance"] in software:
                assert f'"{conn["id"]}"' in cpp
        for prop in comp["properties"]:
            kinds = prop.get("kinds") or (["configure", "query"] if prop["access"] == "readwrite" else ["query"])
            assert f'"{prop["id"]}"' in hpp
            assert (f"configure_{prop['id']}(" in hpp) == ("configure" in kinds and prop["access"] == "readwrite")
            assert (f"query_{prop['id']}(" in hpp) == ("query" in kinds)
            assert (f"allocate_{prop['id']}(" in hpp) == ("allocation" in kinds and comp["kind"] == "device")
            if prop["type"] in ("struct", "sequence"):
                assert f"struct {prop['id']}_t {{" in hpp
                assert f"sizeof({cls}_Resource::{prop['id']}_t) == {prop['storage_bytes']}" in cpp.replace("\n", " ")


def test_cpp_identifiers_have_no_adjacent_underscores(showcase_files):
    """Lowered ids (c_radio__call, RadioControl__call_req) stay exact in strings and never
    reach a C++ identifier, where two adjacent underscores are reserved."""
    seen_in_strings = False
    for name, text in showcase_files.items():
        if not name.endswith((".hpp", ".cpp")):
            continue
        seen_in_strings = seen_in_strings or bool(re.search(r'"\w+__\w+"', text))
        code = strip_strings(strip_comments(text))
        for ident in re.findall(r"[A-Za-z_]\w*", code):
            if "__" in ident:
                assert ident.startswith("__") or ident in ("_CPPUNWIND",), f"{name}: {ident}"
    assert seen_in_strings, "the showcase has lowered connection ids; they must be in the tables"
    assert sca_code.cpp_single_underscores('class A__b { int x__y = f("p__q"); };  // A__b') == \
        'class A_b { int x_y = f("p__q"); };  // A__b'
    assert sca_code.cpp_single_underscores('#include "A__b_sca.hpp"') == '#include "A__b_sca.hpp"'
    assert sca_common.idl_escape("I__op_req") == "I_op_req" and sca_common.idl_escape("Object") == "_Object"


def _compile(compiler: str, flags: list[str], root: Path, source: Path) -> None:
    includes = ["-I", str(RUNTIME_INCLUDE), "-I", str(root / "include")]
    for directory in sorted(root.glob("components/*")) + sorted(root.glob("processes/*")):
        includes += ["-I", str(directory)]
    cmd = [compiler, *flags, "-Werror", "-fsyntax-only", *includes, "-I", str(source.parent), str(source)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, f"{source.name}:\n{result.stderr[-4000:]}"


def test_generated_cpp_passes_the_syntax_check(any_ir, any_files, helpers, tmp_path):
    compiler = gxx()
    root = helpers.write_tree(any_files, tmp_path / "gen" / "sca")
    sources = sorted(root.glob("src/*.cpp")) + sorted(root.glob("components/*/*.cpp")) + sorted(root.glob("processes/*/*.cpp"))
    assert len(sources) >= 3
    for source in sources:
        _compile(compiler, GXX_FLAGS, root, source)
    # every header stands on its own; Raising.hpp needs exceptions and says so without them
    for header in sorted(n for n in any_files if n.startswith("include/") and n.endswith(".hpp")):
        probe = tmp_path / "probe.cpp"
        probe.write_text(f'#include "{header[len("include/"):]}"\nint main() {{ return 0; }}\n')
        if header.endswith("Raising.hpp"):
            _compile(compiler, ["-std=c++17", "-Wall", "-Wextra"], root, probe)
            result = subprocess.run([compiler, *GXX_FLAGS, "-fsyntax-only", "-I", str(RUNTIME_INCLUDE),
                                     "-I", str(root / "include"), str(probe)], capture_output=True, text=True, timeout=120)
            assert result.returncode != 0 and "needs C++ exceptions" in result.stderr
        else:
            _compile(compiler, GXX_FLAGS, root, probe)


def test_the_readme_example_compiles(any_ir, any_files, helpers, tmp_path):
    """The usage example of README.md is compiled as it is printed, against the generated headers."""
    compiler = gxx()
    readme = any_files["README.md"]
    blocks = re.findall(r"```cpp\n(.*?)```", readme, re.S)
    if not software_components(any_ir):
        assert not blocks
        return
    assert len(blocks) == 1
    root = helpers.write_tree(any_files, tmp_path / "gen" / "sca")
    stub = tmp_path / "stub"
    stub.mkdir()
    # what the native backend's assembly.h declares, as far as the example uses it
    (stub / "assembly.h").write_text('#include "wf/wf.h"\nextern wf_app wf_assembly_app;\nwf_status wf_assembly_wire(void);\n')
    source = stub / "readme_example.cpp"
    source.write_text(blocks[0] + "\nint main() { drive(); return 0; }\n")
    _compile(compiler, GXX_FLAGS, root, source)
    for call in ("application.initialize()", "application.start()", "application.stop()",
                 "application.releaseObject()"):
        assert call in blocks[0]
    if any(c["kind"] == "device" for c in software_components(any_ir)):
        assert "usageState()" in blocks[0]


def test_cmake_builds_the_adapter_library(files, helpers, tmp_path):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    gxx()
    text = files["CMakeLists.txt"]
    # the textual form the sca_corba backend reads
    assert "if(NOT TARGET wf_runtime)" in text and "add_library(wf_sca_adapters STATIC\n" in text
    assert "target_include_directories(wf_sca_adapters PUBLIC\n" in text
    for name in files:
        if name.endswith(".cpp"):
            assert name in text, f"{name} is not built by CMakeLists.txt"
    src = tmp_path / "project"
    helpers.write_tree(files, src / "gen" / "sca")
    (src / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(wf_sca_adapter_check C)\n"
        "add_library(wf_runtime INTERFACE)\n"
        f'target_include_directories(wf_runtime INTERFACE "{RUNTIME_INCLUDE.as_posix()}")\n'
        "add_subdirectory(gen/sca)\n")
    build = tmp_path / "build"
    configure = subprocess.run([cmake, "-S", str(src), "-B", str(build)], capture_output=True, text=True, timeout=300)
    assert configure.returncode == 0, configure.stdout + configure.stderr
    result = subprocess.run([cmake, "--build", str(build), "--target", "wf_sca_adapters"],
                            capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    assert list(build.rglob("libwf_sca_adapters.a"))

    # without wf_runtime the directory is skipped instead of failing the configure step
    alone = tmp_path / "alone"
    helpers.write_tree(files, alone / "gen" / "sca")
    (alone / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\nproject(no_runtime C)\nadd_subdirectory(gen/sca)\n")
    configure = subprocess.run([cmake, "-S", str(alone), "-B", str(tmp_path / "build2")],
                               capture_output=True, text=True, timeout=300)
    assert configure.returncode == 0, configure.stdout + configure.stderr
    assert "SCA adapters are not built" in configure.stdout + configure.stderr
