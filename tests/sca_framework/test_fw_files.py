"""File services of the framework facade (WP-E): CF::File, CF::FileSystem, CF::FileManager.

Generation: which files, the domain profile table, the SCA1 name limits, the IDL and README
wording. Behaviour: tests/sca_framework/fs_check.cpp is compiled with the generated
FileServices.cpp and framework_files.cpp of examples/ref_waveform (host_linux), once with the
POSIX file system confined to a temporary directory (with symbolic links that point outside
it) and once as the RTOS variant (WF_SCA_FS_POSIX=0, the read-only domain profile only). The
checks run after a "freeze" that counts every malloc, calloc and realloc. The sca_demo steps
of the file services are checked in test_fw_demo.py.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from fw_support import CASE_IDS, CASES, REF_MODEL, load_ir, plan_files, write_tree
from wf.generators.sca.framework import files as fs_gen

HERE = Path(__file__).resolve().parent
FS_FILES = ("framework/include/wf_sca/FileServices.hpp", "framework/src/FileServices.cpp",
            "framework/src/framework_files.cpp")


@pytest.fixture(params=CASES, ids=CASE_IDS)
def case(request):
    _label, model, deployment = request.param
    return {"ir": load_ir(model, deployment), "files": plan_files(model, deployment)}


def test_file_services_come_with_the_library(case):
    files = case["files"]
    has_library = "framework/src/Framework.cpp" in files
    for rel in FS_FILES:
        assert (rel in files) == has_library, rel
    if has_library:
        cmake = files["framework/CMakeLists.txt"]
        assert "src/FileServices.cpp" in cmake and "src/framework_files.cpp" in cmake
    assert ("framework/demo/sca_demo_files.inc" in files) == ("framework/demo/sca_demo.cpp" in files)


def test_domain_profile_table_holds_the_descriptors(case):
    files = case["files"]
    table = files.get("framework/src/framework_files.cpp")
    if table is None:
        pytest.skip("no facade library for this deployment")
    descriptors = sorted(rel for rel in files if fs_gen.profile_path(rel) is not None)
    sads = [rel for rel in descriptors if rel.endswith(".sad.xml")]
    dcds = [rel for rel in descriptors if rel.endswith(".dcd.xml")]
    assert sads or dcds
    for rel in sads + dcds + ["framework/DomainManager.spd.xml"]:
        size = len(files[rel].encode("utf-8"))
        assert f'{{"/{rel}", k_file_' in table and f"{size}u}}" in table, f"{rel} is not in the domain profile table"
    # The entries are sorted by path, so the generated text is deterministic.
    paths = re.findall(r'\{"(/[^"]+)", k_file_\d+, \d+u\}', table)
    assert paths == sorted(paths) and len(paths) == len(set(paths))


def test_name_limits_of_the_profile_table():
    assert fs_gen.name_problem("/" + "a" * 40) is None
    assert "40 characters" in fs_gen.name_problem("/" + "a" * 41)
    assert "1024" in fs_gen.name_problem(("/" + "b" * 40) * 26)
    assert fs_gen.name_problem("/a b.xml") is not None
    assert fs_gen.profile_path("components/X/X.spd.xml") is None
    assert fs_gen.profile_path("framework/D.spd.xml") == "/framework/D.spd.xml"
    assert fs_gen.profile_path("README.md") is None


def test_a_descriptor_beyond_the_limits_is_left_out_with_a_comment():
    from wf.generators.sca.common import View
    from wf.generators.sca.framework.model import FwView
    fw = FwView(View(load_ir(REF_MODEL, "host_linux")))
    long_name = "/" + "n" * 41 + ".xml"
    text = fs_gen.table_cpp(fw, [("/ok.xml", "<a/>\n"), (long_name, "<b/>\n")])
    assert '{"/ok.xml", k_file_0, 5u}' in text
    assert f"// {long_name} is left out: name" in text and "k_file_1" not in text


def test_headers_realise_the_file_interfaces(case):
    files = case["files"]
    header = files["framework/include/CF/CFFramework.hpp"]
    for cls in ("File", "FileSystem", "FileManager"):
        assert re.search(rf"^class {cls}\b", header, re.M)
    for status in ("IO_EXCEPTION", "INVALID_FILE_POINTER", "UNKNOWN_FILE_SYSTEM_PROPERTIES", "INVALID_FILE_SYSTEM",
                   "MOUNT_POINT_ALREADY_EXISTS", "NON_EXISTENT_MOUNT"):
        assert f"case FrameworkStatus::{status}: return \"{status}\";" in header
    assert "MAX_FILE_NAME_LENGTH = 40" in header and "MAX_PATH_NAME_LENGTH = 1024" in header
    fs = files.get("framework/include/wf_sca/FileServices.hpp")
    if fs is not None:
        for cls in ("StaticFileSystem", "PosixFileSystem", "MountFileManager", "DomainFileServices", "DeviceFileSystem"):
            assert re.search(rf"^class {cls}\b", fs, re.M), cls
        facade = files["framework/include/wf_sca/Framework.hpp"]
        assert "StaticFileManager" not in facade and "createFileSystem" in facade


def test_idl_and_readme_say_the_file_services_are_realised(case):
    files = case["files"]
    idl = files["framework/idl/CF_framework.idl"]
    for interface in ("File", "FileSystem", "FileManager"):
        block = re.search(rf"(?://[^\n]*\n\s*)+interface {interface}\b", idl)
        if block is None:   # the backend's own IDL defines it
            continue
        assert "Declared only" not in block.group(0)
        assert "Realised" in block.group(0)
    readme = files["framework/README.md"]
    if "framework/src/FileServices.cpp" in files:
        assert "FileServices.hpp" in readme and "framework_files.cpp" in readme
        assert "/domain" in readme


# --------------------------------------------------------------------------- behaviour

def compiler() -> str:
    for name in ("g++", "clang++"):
        if shutil.which(name):
            return name
    pytest.skip("no C++ compiler (g++ or clang++)")


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    files = plan_files(REF_MODEL, "host_linux")
    if "include/CF/CF.hpp" not in files:
        pytest.skip("the backend emits no include/CF/CF.hpp")
    root = tmp_path_factory.mktemp("fs_src")
    write_tree({rel: t for rel, t in files.items() if rel.endswith((".hpp", ".h", ".cpp"))}, root)
    return root


def build(sources: Path, out: Path, *defines: str) -> Path:
    exe = out / "fs_check"
    cmd = [compiler(), "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-O1",
           *defines, f"-I{sources / 'include'}", f"-I{sources / 'framework/include'}",
           str(sources / "framework/src/FileServices.cpp"), str(sources / "framework/src/framework_files.cpp"),
           str(HERE / "fs_check.cpp"), "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return exe


def run(exe: Path, *args: str, cwd: Path) -> tuple[dict, str]:
    proc = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=60, cwd=cwd)
    out = proc.stdout + proc.stderr
    failed = [line for line in out.splitlines() if line.startswith("CHECK ") and line.endswith(" FAILED")]
    assert proc.returncode == 0 and not failed, "\n".join(failed) or out[-3000:]
    result = [line for line in out.splitlines() if line.startswith("FS_CHECK_RESULT ")]
    assert len(result) == 1, out[-3000:]
    return json.loads(result[0][len("FS_CHECK_RESULT "):]), out


def test_posix_file_system_confined_to_its_root(sources, tmp_path):
    exe = build(sources, tmp_path)
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("not for the file system\n", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("next to the root\n", encoding="utf-8")
    (root / "link_dir").symlink_to(outside, target_is_directory=True)
    (root / "link_file").symlink_to(outside / "secret.txt")
    result, out = run(exe, str(root), cwd=tmp_path)
    assert result["failed"] == 0 and result["checks"] >= 80
    assert result["heap_calls"] == 0, "the file services allocated after the freeze"
    for needle in ("list(/) -> the mounts domain and node", "open(/node/../outside.txt) -> INVALID_FILE_NAME",
                   "create(41-character name) -> INVALID_FILE_NAME", "open(a symbolic link to a file outside) -> FILE_EXCEPTION",
                   "a softwareassembly"):
        assert needle in out, needle
    # Nothing was written outside the root, and nothing outside was removed.
    assert sorted(p.name for p in outside.iterdir()) == ["secret.txt"]
    assert (tmp_path / "outside.txt").read_text(encoding="utf-8") == "next to the root\n"
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "not for the file system\n"
    assert sorted(p.name for p in root.iterdir()) == ["link_dir", "link_file"], "the checks clean up after themselves"


def test_rtos_variant_reads_the_domain_profile_only(sources, tmp_path):
    exe = build(sources, tmp_path, "-DWF_SCA_FS_POSIX=0")
    result, out = run(exe, cwd=tmp_path)
    assert result["failed"] == 0 and result["heap_calls"] == 0
    assert "DeviceFileSystem.create without an OS file system -> NOT_SUPPORTED" in out
    assert "a softwareassembly" in out
    assert not (tmp_path / "fs_root").exists(), "the RTOS variant touches no OS file system"


def test_dcd_names_the_mount_point_of_the_device_manager(case):
    """SCA217, SCA218: a Linux domain's DCD names the mount point the DomainManager uses ("/<label>")."""
    files = case["files"]
    found = 0
    for rel, text in files.items():
        if not rel.endswith(".dcd.xml") or "/" in rel:
            continue
        name = re.search(r'<deviceconfiguration[^>]*\bname="([^"]+)"', text).group(1)
        mounts = re.findall(r'<filesystemname mountname="([^"]+)" deviceid="([^"]+)"/>', text)
        if not mounts:
            continue
        found += 1
        assert mounts == [(f"/{name}", mounts[0][1])], rel
        assert re.search(rf'<componentinstantiation id="{re.escape(mounts[0][1])}"', text), \
            f"{rel}: deviceid {mounts[0][1]} is not a component of the DCD"
        assert len(mounts[0][0]) - 1 <= fs_gen.MAX_NAME, "the mount point is a valid SCA file name"
    if "framework/src/Framework.cpp" in files:
        assert 'char point[WF_SCA_FS_MOUNT_BYTES] = "/";' in files["framework/src/Framework.cpp"]
        assert found >= 1, "a deployment with a Linux process has a DCD that names its file system"
