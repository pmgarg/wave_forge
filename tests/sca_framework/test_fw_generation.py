"""The framework facade's generated files: which ones, determinism, wording, IDL, C++ syntax."""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from fw_support import (ALWAYS, CASE_IDS, CASES, DEMO, DRAFT_LABEL, LIBRARY, NATIVE_MODEL, NOT_SUPPORTED_LABEL,
                        REF_MODEL, RUNTIME, by_suffix, facade_alone, facade_files, load_ir, plan_files, write_tree)
from wf.generators import sca
from wf.generators.sca import framework

FORBIDDEN = re.compile(r"compliant|conformant|certified", re.I)
# softpkg.4.1.dtd: the values of softpkg/@type and implementation/@aepcompliance. The facade
# writes the negative ones on purpose (an omitted attribute defaults to the positive one).
ALLOWED = ("sca_non_compliant", "aep_non_compliant", "aepcompliance")

INTERFACES = ("ComponentRegistry", "FullComponentRegistry", "DeploymentAttributes", "ReleasableManager",
              "FileSystem", "FileManager", "EventChannelRegistry", "ComponentFactory", "ApplicationFactory",
              "DomainInstallation", "DomainManager")
FACADE_CLASSES = ("Node", "DeviceManager", "Application", "ApplicationFactory", "DomainManager")


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"model": model, "deployment": deployment, "ir": load_ir(model, deployment),
            "files": plan_files(model, deployment)}


@pytest.mark.parametrize("label,model,deployment", CASES, ids=CASE_IDS)
def test_facade_plans_without_the_adapter_layer(label, model, deployment):
    """The sub-package depends on the IR and, optionally, on the backend's SAD and IDL texts."""
    files = facade_alone(model, deployment)
    assert set(ALWAYS) <= set(files)
    assert all(framework.owns("gen/sca/" + rel) for rel in files)
    ir = load_ir(model, deployment)
    if "framework/src/framework_tables.cpp" in files:
        tables = files["framework/src/framework_tables.cpp"]
        for instance in ir["instances"]:
            assert f'{{"{instance["id"]}", "' in tables
    idl = files["framework/idl/CF_framework.idl"]
    assert '#include "CF_base.idl"' in idl and "interface ApplicationManager" in idl


def linux_processes(ir: dict) -> list[dict]:
    return [p for p in ir["processes"] if p["kind"] == "linux"]


# --------------------------------------------------------------------------- which files

def test_expected_files(case):
    mine = facade_files(case["files"])
    ir = case["ir"]
    expected = set(ALWAYS)
    expected |= {f"{ir['board']['id']}.dpd.xml", f"{ir['model_id']}.dmd.xml",
                 f"{ir['board']['id']}_{ir['deployment']}.pdd.xml"}
    if by_suffix(case["files"], ".sad.xml"):
        expected.add(f"{ir['model_id']}.add.xml")
    linux = linux_processes(ir)
    if linux:
        expected |= set(LIBRARY)
    if len(ir["processes"]) == 1 and linux:
        expected |= set(DEMO)
    # B1: wf_<process>_sca, the facade's Linux process under the SCA framework facade.
    mains = {rel for rel in mine if rel.startswith("framework/main/")}
    if linux:
        assert len(mains) == 1 and any(rel == f"framework/main/{p['id']}_sca_main.cpp" for p in ir["processes"]
                                       for rel in mains), mains
        expected |= mains
    from fw_support import SPLIT, has_split_demo   # WP-F
    if has_split_demo(ir):
        expected |= set(SPLIT)
    assert set(mine) == expected


def test_reference_host_linux_has_the_demo():
    files = plan_files(REF_MODEL, "host_linux")
    assert set(DEMO) <= set(files) and set(LIBRARY) <= set(files)
    assert "add_executable(sca_demo" in files["framework/CMakeLists.txt"]
    assert "add_library(wf_sca_framework STATIC" in files["framework/CMakeLists.txt"]


def test_multi_process_deployment_has_no_demo_and_says_why():
    files = plan_files(REF_MODEL, "host_split")
    assert not set(DEMO) & set(files)
    assert "add_executable(sca_demo" not in files.get("framework/CMakeLists.txt", "")
    assert "No `sca_demo` is generated for this deployment" in files["framework/README.md"]


def test_owns_partitions_the_backend_output(case):
    files = case["files"]
    mine = facade_files(files)
    assert mine and len(mine) < len(files)
    for rel in files:
        owned = framework.owns("gen/sca/" + rel)
        assert owned == (rel.startswith("framework/") or ("/" not in rel and rel.endswith(
            (".dpd.xml", ".dmd.xml", ".pdd.xml", ".add.xml")))), rel
    assert not framework.owns("gen/sca/README.md")
    assert not framework.owns("gen/sca/CMakeLists.txt")
    assert not framework.owns("gen/docs/x.dpd.xml")


def test_nothing_for_a_model_that_is_not_sca():
    ir = load_ir(NATIVE_MODEL, "host_linux")
    assert ir["standard"]["name"] != "sca"
    assert sca.plan(ir) == []


# --------------------------------------------------------------------------- determinism

def test_generation_is_deterministic(case):
    first = plan_files(case["model"], case["deployment"], fresh=True)
    second = plan_files(case["model"], case["deployment"], fresh=True)
    assert list(first) == list(second), "the artifact order changed between two runs"
    assert list(first) == sorted(first)
    for rel in facade_files(first):
        assert first[rel] == second[rel], f"{rel} differs between two runs"


def test_text_is_clean(case):
    for rel, text in facade_files(case["files"]).items():
        assert text.endswith("\n") and not text.endswith("\n\n"), rel
        assert "\r" not in text and "\t" not in text, rel
        for number, line in enumerate(text.splitlines(), 1):
            assert line == line.rstrip(), f"{rel}:{number}: trailing white space"
        assert not re.search(r"@[A-Z_]+@", text), f"{rel}: a template placeholder was not replaced"
        assert "/home/" not in text and "/tmp/" not in text, f"{rel}: a path of the build machine"


# --------------------------------------------------------------------------- the one hook

def test_backend_cmake_adds_the_framework_once(case):
    cmake = case["files"].get("CMakeLists.txt")
    if cmake is None:
        assert not set(LIBRARY) & set(case["files"])
        return
    has_library = "framework/CMakeLists.txt" in case["files"]
    assert cmake.count("add_subdirectory(framework)") == (1 if has_library else 0)
    # The lines the CORBA backend reads from this file are still there, before the hook.
    assert cmake.index("add_library(wf_sca_adapters STATIC") < cmake.index("add_subdirectory(framework)") \
        if has_library else True


def test_ctest_registration_is_opt_in():
    cmake = plan_files(REF_MODEL, "host_linux")["framework/CMakeLists.txt"]
    assert 'option(WF_SCA_DEMO_CTEST' in cmake and " OFF)" in cmake[cmake.index("option(WF_SCA_DEMO_CTEST"):]
    # WP-D: the deployment plan verifier is registered only on request too (WF_SCA_PLAN_CTEST).
    assert 'option(WF_SCA_PLAN_CTEST' in cmake and " OFF)" in cmake[cmake.index("option(WF_SCA_PLAN_CTEST"):]
    plan_head, plan_block = cmake.split("if(WF_SCA_PLAN_CTEST)", 1)
    plan_block, after_plan = plan_block.split("\nendif()\n", 1)
    assert plan_block.count("add_test(") == 1 and "sca_deployment_plan_verifier" in plan_block
    cmake = plan_head + after_plan
    head, tail = cmake.split("if(WF_SCA_DEMO_CTEST)", 1)
    assert "add_test(" not in head and tail.count("add_test(") == 3
    assert "sca_demo_symbols" in tail and "-e wf_sca -e CF::" in tail
    assert "-e _Resource:: -e wf_sca::ApplicationManager::" in tail, "the symbol test also counts the adapters"


def test_demo_names_the_adapters_of_its_process():
    """sca_demo.cpp includes <process>_sca.hpp and lists one adapter class per instance of the process."""
    files = plan_files(REF_MODEL, "host_linux")
    demo = files["framework/demo/sca_demo.cpp"]
    process = re.search(r"class (\w+)_ScaAssembly final", "\n".join(
        t for rel, t in files.items() if rel.startswith("processes/") and rel.endswith("_sca.hpp"))).group(1)
    assert f'#include "{process}_sca.hpp"' in demo
    # B1: the facade owns the one assembly of adapters (framework_adapters.cpp); the demo uses it.
    assert "g_assembly = &fw::processAssembly(wf_assembly_app);" in demo
    assert f"new (g_storage) {process}_ScaAssembly(app)" in files["framework/src/framework_adapters.cpp"]
    rows = re.findall(r'^    \{"(\w+)", "(\w+)"\},$', demo, re.M)
    assert sorted(i for i, _c in rows) == ["app", "mac", "phy"]
    assert dict(rows) == {"app": "AppSource_Resource", "mac": "MacScheduler_Resource", "phy": "PhyLoopback_Device"}
    for interface in ("CF::ComponentIdentifier &", "CF::PropertySet &", "CF::TestableInterface &",
                      "CF::ControllableInterface &", "CF::PortAccessor &"):
        assert interface in demo, f"sca_demo does not call the adapters through {interface}"
    assert "wf_sca_framework wf_sca_adapters" in files["framework/CMakeLists.txt"]


# --------------------------------------------------------------------------- wording and README

def scrub(text: str) -> str:
    for allowed in ALLOWED:
        text = text.replace(allowed, "")
    return text


def test_wording_rule(case):
    for rel, text in facade_files(case["files"]).items():
        match = FORBIDDEN.search(scrub(text))
        assert match is None, f"{rel}: '{match.group(0)}' near {scrub(text)[max(0, match.start() - 60):match.end() + 60]!r}"


def test_wording_check_is_not_vacuous():
    assert FORBIDDEN.search(scrub("this is SCA compliant"))
    assert FORBIDDEN.search(scrub('type="sca_compliant"'))
    assert not FORBIDDEN.search(scrub('type="sca_non_compliant" aepcompliance="aep_non_compliant"'))


def test_readme_lists_every_file_and_states_the_status(case):
    mine = facade_files(case["files"])
    readme = mine["framework/README.md"]
    assert "SCA 4.1-aligned" in readme
    assert DRAFT_LABEL in readme
    assert NOT_SUPPORTED_LABEL in readme
    for rel in mine:
        name = rel[len("framework/"):] if rel.startswith("framework/") else rel
        assert name in readme, f"README.md does not mention {rel}"
    for heading in ("## Files", "## Running sca_demo", "## Supported with limits, and not supported", "## What is static instead of dynamic"):
        assert any(line.startswith(heading) for line in readme.splitlines()), f"README.md has no '{heading}' section"
    for interface in ("DomainManager", "DomainInstallation", "ApplicationFactory", "ApplicationManager",
                      "ComponentRegistry", "FullComponentRegistry", "DeviceAttributes", "FileManager",
                      "EventChannelRegistry", "ComponentFactory"):
        assert f"`{interface}" in readme or f"`CF::{interface}" in readme, f"README.md does not map CF::{interface}"
    assert "https://github.com/Geontech/sca-jtnc" in readme


def test_readme_tables_are_well_formed(case):
    readme = facade_files(case["files"])["framework/README.md"]
    lines = readme.splitlines()
    in_code = False
    i = 0
    tables = 0
    while i < len(lines):
        if lines[i].startswith("```"):
            in_code = not in_code
        if not in_code and lines[i].startswith("|"):
            start = i
            while i < len(lines) and lines[i].startswith("|"):
                i += 1
            block = lines[start:i]
            assert len(block) >= 3, f"README.md line {start + 1}: a table needs a header, a rule and a row"
            assert re.fullmatch(r"\|( ?:?-+:? ?\|)+", block[1]), f"README.md line {start + 2}: not a table rule"
            cells = [len(re.split(r"(?<!\\)\|", row)) for row in block]
            assert len(set(cells)) == 1, f"README.md line {start + 1}: rows with different numbers of cells {cells}"
            tables += 1
            continue
        i += 1
    assert not in_code, "README.md: a code block is not closed"
    assert tables >= 4


# --------------------------------------------------------------------------- IDL

def strip_idl(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def idl_names(text: str) -> list[str]:
    """Names defined at the top level of `module CF` (interfaces, exceptions, structs, enums, typedefs)."""
    names, depth = [], 0
    for line in strip_idl(text).splitlines():
        if depth == 1:
            m = re.match(r"\s*(?:interface|exception|struct|enum)\s+(\w+)", line)
            if m and not line.strip().endswith(";") or (m and "{" in line):
                names.append(m.group(1))
            m = re.match(r"\s*typedef\s+.*?(\w+)\s*;", line)
            if m:
                names.append(m.group(1))
        depth += line.count("{") - line.count("}")
    return names


def test_idl_declares_the_framework_interfaces(case):
    files = case["files"]
    text = files["framework/idl/CF_framework.idl"]
    assert DRAFT_LABEL in text
    body = strip_idl(text)
    assert body.count("{") == body.count("}") and body.count("(") == body.count(")")
    assert re.search(r"^module CF \{", body, re.M)
    backend = "\n".join(strip_idl(t) for rel, t in files.items() if rel.startswith("idl/"))
    for interface in INTERFACES + ("ApplicationManager", "DeviceAttributes", "CapacityManagement", "File"):
        assert re.search(rf"\binterface {interface}\b", body) or re.search(rf"\binterface {interface}\b", backend), \
            f"interface CF::{interface} is declared nowhere"
    for operation in ("registerComponent", "unregisterComponent", "installApplication", "uninstallApplication",
                      "create", "createComponent", "shutdown", "registerWithEventChannel", "mount", "open"):
        # SCA-LAST: CF::File and CF::FileSystem (open, mount's parameter) are in the backend's CF_file.idl
        assert re.search(rf"\b{operation}\s*\(", body) or re.search(rf"\b{operation}\s*\(", backend), \
            f"operation {operation} is missing"
    for attribute in ("deployedComponents", "applicationFactories", "applications", "managers", "fileMgr",
                      "domainManagerProfile"):
        assert re.search(rf"attribute\s+[\w:<> ]+\b{attribute}\b", body), f"attribute {attribute} is missing"


def test_idl_repeats_nothing_of_the_backend_idl(case):
    files = case["files"]
    mine = idl_names(files["framework/idl/CF_framework.idl"])
    assert len(mine) == len(set(mine)), sorted(n for n in mine if mine.count(n) > 1)
    theirs: set[str] = set()
    for rel, text in files.items():
        if rel.startswith("idl/") and re.search(r"^module CF \{", strip_idl(text), re.M):
            theirs |= set(idl_names(text))
    assert not set(mine) & theirs, f"defined twice in module CF: {sorted(set(mine) & theirs)}"


def omniidl_command() -> list[str] | None:
    exe = shutil.which("omniidl")
    if exe is None:
        return None
    for command in ([exe], ["python3.12", exe]):
        if shutil.which(command[0]) is None:
            continue
        try:
            if subprocess.run([*command, "-V"], capture_output=True, text=True, timeout=30).returncode == 0:
                return command
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def test_idl_compiles_with_omniidl(tmp_path):
    command = omniidl_command()
    if command is None:
        pytest.skip("omniidl is not installed (or does not start)")
    files = plan_files(REF_MODEL, "host_linux")
    if "idl/CF_base.idl" not in files:
        pytest.skip("the backend emits no idl/CF_base.idl")
    root = write_tree({rel: t for rel, t in files.items() if rel.endswith(".idl")}, tmp_path / "sca")
    out = tmp_path / "stubs"
    out.mkdir()
    proc = subprocess.run([*command, "-bcxx", f"-C{out}", f"-I{root / 'idl'}", str(root / "framework/idl/CF_framework.idl")],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (out / "CF_framework.hh").is_file()


# --------------------------------------------------------------------------- C++

def test_headers_declare_the_interfaces_and_the_facade(case):
    files = case["files"]
    header = files["framework/include/CF/CFFramework.hpp"]
    assert NOT_SUPPORTED_LABEL in header
    for interface in INTERFACES:
        assert re.search(rf"^class {interface}\b", header, re.M), f"class CF::{interface} is missing"
    assert "NOT_SUPPORTED" in header and "enum class FrameworkStatus" in header
    for word in ("throw", "try", "catch", "new ", "malloc", "std::string", "std::vector", "std::map", "<iostream>"):
        assert not re.search(rf"(?<![\w\"]){re.escape(word)}(?![\w\"])", re.sub(r"//.*", "", header)), \
            f"CFFramework.hpp uses '{word.strip()}'"
    if "framework/include/wf_sca/Framework.hpp" not in files:
        return
    facade = files["framework/include/wf_sca/Framework.hpp"]
    for name in FACADE_CLASSES:
        assert re.search(rf"^class {name}\b", facade, re.M), f"class wf_sca::framework::{name} is missing"
    for operation in ("registerDevice", "unregisterDevice", "registerComponent", "unregisterComponent", "shutdown",
                      "installApplication", "uninstallApplication", "create", "start", "stop", "releaseObject",
                      "configure", "query", "connect", "disconnect", "deviceAttributes"):
        assert re.search(rf"\b{operation}\s*\(", facade), f"operation {operation} is missing in Framework.hpp"
    source = re.sub(r"//.*", "", files["framework/src/Framework.cpp"])
    for word in ("throw", "try", "catch", "malloc", "calloc", "realloc", "free", "std::string", "std::vector"):
        assert not re.search(rf"(?<![\w\"]){re.escape(word)}(?![\w\"])", source), f"Framework.cpp uses '{word}'"
    assert not re.search(r"(?<![\w\"])new\s+[A-Za-z_]", source), "Framework.cpp allocates with new"
    assert not re.search(r"(?<![\w\"])delete\b(?!\s*;)", re.sub(r"=\s*delete", "", source))


def test_the_token_CF_is_only_the_namespace(case):
    """The CORBA backend compiles the adapter sources with -DCF=WFCF: CF must only be `CF::` or `namespace CF`."""
    for rel, text in facade_files(case["files"]).items():
        if not rel.endswith((".hpp", ".cpp")):
            continue
        code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', re.sub(r"//.*", "", text))
        for match in re.finditer(r"(?<![\w/])CF(?![\w/])", code):
            around = code[max(0, match.start() - 12):match.end() + 3]
            assert code[match.end():match.end() + 2] == "::" or code[max(0, match.start() - 10):match.start()].endswith(
                "namespace "), f"{rel}: token CF used as something else: {around!r}"


def test_tables_follow_the_model(case):
    files, ir = case["files"], case["ir"]
    if "framework/src/framework_tables.cpp" not in files:
        return
    tables = files["framework/src/framework_tables.cpp"]
    for instance in ir["instances"]:
        assert f'{{"{instance["id"]}", "' in tables, f"instance {instance['id']} is not in the component table"
    for connection in ir["connections"]:
        assert f'{{"{connection["id"]}", ' in tables, f"connection {connection['id']} is not in the connection table"
    order = [tables.index(f'{{"{c["id"]}", ') for c in ir["connections"]]
    assert order == sorted(order), "the connection table is not in the order of the model's connections"
    assert f'"{ir["model_id"]}", "{ir["deployment"]}"' in tables


@pytest.mark.parametrize("compiler_name", ["g++", "clang++"])
def test_cpp_compiles_without_warnings(case, tmp_path, compiler_name):
    files = case["files"]
    if "framework/src/Framework.cpp" not in files:
        pytest.skip("this deployment has no Linux process: no facade library")
    compiler_exe = shutil.which(compiler_name)
    if compiler_exe is None:
        pytest.skip(f"{compiler_name} is not installed")
    if "include/CF/CF.hpp" not in files:
        pytest.skip("the backend emits no include/CF/CF.hpp")
    root = write_tree({rel: t for rel, t in files.items() if rel.endswith((".hpp", ".h", ".cpp"))}, tmp_path / "sca")
    # The demo program includes the native backend's assembly.h: it is compiled in test_fw_demo.py.
    for rel in ("framework/src/Framework.cpp", "framework/src/framework_tables.cpp",
                "framework/src/ComponentFactory.cpp"):   # WP-A
        proc = subprocess.run(
            [compiler_exe, "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic", "-Werror",
             "-fsyntax-only", f"-I{root / 'include'}", f"-I{root / 'framework/include'}", f"-I{RUNTIME / 'include'}",
             str(root / rel)], capture_output=True, text=True, timeout=180)
        assert proc.returncode == 0, f"{rel}:\n{proc.stdout}{proc.stderr}"
