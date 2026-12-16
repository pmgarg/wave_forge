"""The SCA interfaces as code: IDL files, the lightweight C++ mapping and the component adapters."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from wf.paths import repo_root

RUNTIME_INCLUDE = repo_root() / "runtime" / "include"
CPP_DIR = Path(__file__).parent / "cpp"
GXX_FLAGS = ["-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra"]
IDL_TYPES = {"u8": "octet", "u16": "unsigned short", "u32": "unsigned long", "u64": "unsigned long long",
             "i8": "short", "i16": "short", "i32": "long", "i64": "long long", "bool": "boolean",
             "f32": "float", "f64": "double"}
CF_INTERFACES = {
    "ComponentIdentifier": ["readonly attribute string identifier"],
    "LifeCycle": ["void initialize()", "void releaseObject()", "exception InitializeError", "exception ReleaseError"],
    "ControllableInterface": ["void start()", "void stop()", "readonly attribute boolean started",
                              "exception StartError", "exception StopError"],
    "PropertySet": ["void configure(in CF::Properties configProperties)",
                    "void query(inout CF::Properties configProperties)",
                    "exception InvalidConfiguration", "exception PartialConfiguration"],
    "TestableInterface": ["void runTest(in unsigned long testid", "exception UnknownTest"],
    "PortAccessor": ["void connectUsesPorts(in Connections portConnections)",
                     "void disconnectPorts(in Disconnections portDisconnections)",
                     "void getProvidesPorts(inout Connections portConnections)",
                     "struct ConnectionType", "exception InvalidPort"],
}


def gxx() -> str:
    path = shutil.which("g++")
    if path is None:
        pytest.skip("g++ is not installed")
    if not (RUNTIME_INCLUDE / "wf" / "wf.h").is_file():
        pytest.skip("runtime/include/wf/wf.h is missing")
    return path


def strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def assert_balanced(text: str, name: str) -> None:
    depth = {"{": 0, "(": 0, "<": 0}
    closing = {"}": "{", ")": "(", ">": "<"}
    for ch in strip_comments(text):
        if ch in depth:
            depth[ch] += 1
        elif ch in closing:
            depth[closing[ch]] -= 1
            assert depth[closing[ch]] >= 0, f"{name}: unbalanced {ch}"
    assert all(v == 0 for v in depth.values()), f"{name}: unbalanced brackets {depth}"


def interface_block(text: str, name: str) -> str:
    start = re.search(rf"\binterface {name}\b[^{{;]*{{", text)
    assert start, f"interface {name} not found"
    depth, pos = 1, start.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[pos], 0)
        pos += 1
    return text[start.start():pos]


# ------------------------------------------------------------------ IDL
def test_cf_base_idl_has_the_base_application_interfaces(files):
    text = files["idl/CF_base.idl"]
    assert "transcribed from knowledge of SCA 4.1 Appendix C" in text
    assert "NOT yet been checked against the official IDL" in text
    assert_balanced(text, "CF_base.idl")
    body = strip_comments(text)
    assert re.search(r"\bmodule CF\s*{", body)
    assert "struct DataType" in body and "typedef sequence<DataType> Properties;" in body
    assert "exception UnknownProperties" in body
    for iface, needles in CF_INTERFACES.items():
        block = interface_block(body, iface)
        for needle in needles:
            assert needle in block, f"{iface}: missing '{needle}'"
    assert body.count("#ifndef") == body.count("#endif") == 1


def test_one_idl_file_per_interface_with_every_message_field(ir, files):
    idl = sorted(n for n in files if n.startswith("idl/"))
    expected = ["idl/CF_base.idl", f"idl/{ir['model_id']}.components.idl"] + [f"idl/{i['id']}.idl" for i in ir["interfaces"]]
    assert idl == sorted(expected)
    messages = {m["id"]: m for m in ir["messages"]}
    for iface in ir["interfaces"]:
        text = files[f"idl/{iface['id']}.idl"]
        assert_balanced(text, iface["id"])
        body = strip_comments(text)
        assert body.count("#ifndef") == body.count("#endif") == body.count("#define")
        assert re.search(rf"\bmodule {ir['model_id']}\s*{{", body)
        msg = messages[iface["message"]]
        block = interface_block(body, iface["id"])
        assert re.search(rf"\bvoid push\(in {msg['id']} msg\);", block)
        major, minor, _ = iface["version"].split(".")
        assert f"#pragma version {iface['id']} {major}.{minor}" in body
        assert f"IDL:{ir['model_id']}/{iface['id']}:{major}.{minor}" in text
        struct = re.search(rf"\bstruct {msg['id']}\s*{{(.*?)}};", body, re.S)
        assert struct, f"struct {msg['id']} missing"
        members = [m.strip() for m in struct.group(1).split(";") if m.strip()]
        assert len(members) == len(msg["fields"])
        for member, field in zip(members, msg["fields"]):
            mtype, mname = member.rsplit(" ", 1)
            assert mname == field["id"]
            if field["type"] == "bytes":
                assert f"typedef sequence<octet, {field['max_bytes']}> {mtype};" in body
            elif field["type"] == "array":
                assert f"typedef {IDL_TYPES[field['elem']]} {mtype}[{field['count']}];" in body
            else:
                assert mtype == IDL_TYPES[field["type"]]


def test_components_idl_declares_every_component(ir, files):
    text = files[f"idl/{ir['model_id']}.components.idl"]
    assert_balanced(text, "components.idl")
    body = strip_comments(text)
    assert '#include "CF_base.idl"' in body
    for comp in ir["components"]:
        block = interface_block(body, comp["id"])
        for base in ("ComponentIdentifier", "LifeCycle", "ControllableInterface", "PropertySet", "TestableInterface"):
            assert f"CF::{base}" in block
        assert "CF::PortAccessor" not in block


def test_idl_field_types_arrays_and_keywords(helpers):
    ir = helpers.load_ir("host_linux")
    msg = next(m for m in ir["messages"] if m["id"] == "Pdu")
    msg["fields"] = [
        {"id": "a", "type": "i8", "c_type": "int8_t", "wire_max_bytes": 1},
        {"id": "b", "type": "u64", "c_type": "uint64_t", "wire_max_bytes": 8},
        {"id": "flag", "type": "bool", "c_type": "bool", "wire_max_bytes": 1},
        {"id": "gain", "type": "f32", "c_type": "float", "wire_max_bytes": 4},
        {"id": "taps", "type": "array", "elem": "i16", "count": 8, "c_type": "int16_t", "wire_max_bytes": 16},
        {"id": "sequence", "type": "u16", "c_type": "uint16_t", "wire_max_bytes": 2},
        {"id": "payload", "type": "bytes", "max_bytes": 32, "c_type": "uint8_t", "wire_max_bytes": 34},
    ]
    body = strip_comments(helpers.plan_files(ir)["idl/PduPush.idl"])
    assert_balanced(body, "PduPush.idl")
    for line in ("short a;", "unsigned long long b;", "boolean flag;", "float gain;",
                 "typedef short Pdu_taps_array[8];", "Pdu_taps_array taps;",
                 "unsigned short _sequence;",   # IDL keyword, escaped
                 "typedef sequence<octet, 32> Pdu_payload_seq;", "Pdu_payload_seq payload;"):
        assert line in body, line


# ------------------------------------------------------------------ C++
def test_cpp_files_present_and_free_of_heap_and_exceptions(ir, files):
    assert {"include/CF/CF.hpp", "include/wf_sca/Resource.hpp", "src/Resource.cpp", "CMakeLists.txt"} <= set(files)
    software = sorted({i["component"] for i in ir["instances"] if i["target_kind"] != "fpga"})
    adapters = sorted(n.split("/")[1] for n in files if n.startswith("components/") and n.endswith("_sca.hpp"))
    assert adapters == software
    assert "not the standard CORBA C++ mapping" in files["include/CF/CF.hpp"].replace("NOT", "not").replace("\n// ", " ")
    for name, text in files.items():
        if not name.endswith((".hpp", ".cpp")):
            continue
        code = strip_comments(text)
        for banned in ("std::string", "std::vector", "std::map", "std::function", "<string>", "<vector>",
                       "<memory>", "<iostream>", "malloc", "throw", "try {", "catch", "dynamic_cast", "typeid"):
            assert banned not in code, f"{name} uses {banned}"
        assert not re.search(r"\bnew\b|\bdelete\b", code), f"{name} uses new/delete"
    cf = strip_comments(files["include/CF/CF.hpp"])
    for cls in CF_INTERFACES:
        assert re.search(rf"\bclass {cls}\b", cf)
    for op in ("identifier()", "initialize()", "releaseObject()", "start()", "stop()", "started()",
               "configure(Properties &", "query(Properties &", "runTest(std::uint32_t",
               "connectUsesPorts(", "disconnectPorts(", "getProvidesPorts("):
        assert f"virtual" in cf and op in cf, op


def test_adapter_tables_match_the_model(ir, files):
    ifaces = {i["id"]: i for i in ir["interfaces"]}
    for comp in ir["components"]:
        cpp = files.get(f"components/{comp['id']}/{comp['id']}_sca.cpp")
        insts = [i for i in ir["instances"] if i["component"] == comp["id"] and i["target_kind"] != "fpga"]
        if not insts:
            assert cpp is None
            continue
        hpp = files[f"components/{comp['id']}/{comp['id']}_sca.hpp"]
        assert f"class {comp['id']}_Resource final : public wf_sca::Resource" in hpp
        rows = re.findall(r'^\s*\{"(\w+)", (true|false), "([^"]+)"\},$', cpp, re.M)
        expected = []
        for port in comp["ports"]:
            major, minor, _ = ifaces[port["interface"]]["version"].split(".")
            expected.append((port["id"], "true" if port["direction"] == "provides" else "false",
                             f"IDL:{ir['model_id']}/{port['interface']}:{major}.{minor}"))
        assert rows == expected
        assert f"PORT_COUNT = {len(comp['ports'])};" in hpp
        assert f"PROPERTY_COUNT = {len(comp['properties'])};" in hpp
        conn_rows = set(re.findall(r'^\s*\{"(\w+)", "(\w+)", "(\w+)", "([\w.]+)"\},$', cpp, re.M))
        expected_conns = set()
        for conn in ir["connections"]:
            for mine, other in (("from", "to"), ("to", "from")):
                if conn[mine]["instance"] in {i["id"] for i in insts}:
                    expected_conns.add((conn[mine]["instance"], conn[mine]["port"], conn["id"],
                                        f"{conn[other]['instance']}.{conn[other]['port']}"))
        assert conn_rows == expected_conns
        assert f"STATIC_CONNECTION_COUNT = {len(expected_conns)};" in hpp
        for prop in comp["properties"]:
            assert f"query_{prop['id']}(" in hpp
            assert (f"configure_{prop['id']}(" in hpp) == (prop["access"] == "readwrite")


def test_generated_cpp_passes_the_syntax_check(files, helpers, tmp_path):
    compiler = gxx()
    root = helpers.write_tree(files, tmp_path / "gen" / "sca")
    sources = sorted(root.glob("src/*.cpp")) + sorted(root.glob("components/*/*.cpp"))
    assert sources
    for source in sources:
        cmd = [compiler, *GXX_FLAGS, "-Werror", "-fsyntax-only", "-I", str(RUNTIME_INCLUDE),
               "-I", str(root / "include"), "-I", str(source.parent), str(source)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, f"{source.name}:\n{result.stderr}"
    # the headers also stand on their own
    for header in ("CF/CF.hpp", "wf_sca/Resource.hpp"):
        probe = tmp_path / "probe.cpp"
        probe.write_text(f'#include "{header}"\nint main() {{ return 0; }}\n')
        result = subprocess.run([compiler, *GXX_FLAGS, "-Werror", "-fsyntax-only", "-I", str(RUNTIME_INCLUDE),
                                 "-I", str(root / "include"), str(probe)], capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, f"{header}:\n{result.stderr}"


def test_adapter_drives_a_fake_component_through_the_sca_interfaces(helpers, tmp_path):
    """Compile and run tests/sca/cpp/test_resource_adapter.cpp against the generated MacScheduler adapter."""
    compiler = gxx()
    root = helpers.write_tree(helpers.plan_files(helpers.load_ir("host_linux")), tmp_path / "gen" / "sca")
    exe = tmp_path / "test_resource_adapter"
    cmd = [compiler, *GXX_FLAGS, "-Werror", "-I", str(RUNTIME_INCLUDE), "-I", str(root / "include"),
           "-I", str(root / "components" / "MacScheduler"),
           str(CPP_DIR / "test_resource_adapter.cpp"), str(root / "src" / "Resource.cpp"),
           str(root / "components" / "MacScheduler" / "MacScheduler_sca.cpp"), "-o", str(exe)]
    build = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.strip().splitlines()[-1] == "RESULT ok"
    # no runtime library and no allocator were needed to link it
    nm = shutil.which("nm")
    if nm:
        undefined = subprocess.run([nm, "-u", "-C", str(exe)], capture_output=True, text=True, timeout=60).stdout
        assert "wf_" not in undefined
        assert "operator new" not in undefined and "operator delete" not in undefined
        assert "malloc" not in undefined


def test_cmake_builds_the_adapter_library(files, helpers, tmp_path):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("cmake is not installed")
    gxx()
    text = files["CMakeLists.txt"]
    assert "if(NOT TARGET wf_runtime)" in text and "add_library(wf_sca_adapters STATIC" in text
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
    assert result.returncode == 0, result.stdout + result.stderr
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
