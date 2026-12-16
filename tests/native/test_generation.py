"""Native backend output: content, determinism and file ownership. No compiler needed."""
from __future__ import annotations

import copy
import json
import re
import shutil

import pytest

from native_support import (REF_MODEL, REF_USER, RELAY_MODEL, RELAY_USER, REPO, SHOW_MODEL, generate, plan_ir,
                            tree_digest, wf)

REF_DEPLOYMENTS = ["host_linux", "host_split", "host_full", "zcu102"]
RELAY_DEPLOYMENTS = ["one", "split", "cpp"]
ALL = [(REF_MODEL, d) for d in REF_DEPLOYMENTS] + [(RELAY_MODEL, d) for d in RELAY_DEPLOYMENTS] \
    + [(SHOW_MODEL, d) for d in ("host_linux", "host_split")]
ALL_IDS = [f"{m.parent.name}-{d}" for m, d in ALL]


def native_plan(model, deployment):
    from wf.generators import native
    ir = plan_ir(model, deployment)
    return ir, native.plan(ir)


# --------------------------------------------------------------------------- the planned artifacts

@pytest.mark.parametrize("model,deployment", ALL, ids=ALL_IDS)
def test_plan_is_pure_and_deterministic(model, deployment):
    from wf.generators import native
    ir = plan_ir(model, deployment)
    before = copy.deepcopy(ir)
    first = native.plan(ir)
    assert ir == before, "plan() changed the IR it was given"
    second = native.plan(copy.deepcopy(ir))
    assert [(a.path, a.ownership, a.content) for a in first] == [(a.path, a.ownership, a.content) for a in second]
    paths = [a.path for a in first]
    assert len(paths) == len(set(paths)), "one path planned twice"
    assert all(a.backend == "native" for a in first)
    assert all(a.path.startswith(("gen/", "user/")) and ".." not in a.path for a in first)
    assert all(a.ownership == ("user" if a.path.startswith("user/") else "generated") for a in first)


@pytest.mark.parametrize("model,deployment", ALL, ids=ALL_IDS)
def test_text_hygiene(model, deployment):
    """Trailing newline, no trailing blanks, no tabs, no timestamps, no host paths, no heap calls."""
    _, artifacts = native_plan(model, deployment)
    stamp = re.compile(r"\b20\d\d-\d\d-\d\d\b|\b\d\d:\d\d:\d\d\b|__DATE__|__TIME__|__TIMESTAMP__")
    heap = re.compile(r"\b(malloc|calloc|realloc|free|strdup|aligned_alloc|alloca)\s*\(|\bnew\s+\w")
    for a in artifacts:
        text = a.content if isinstance(a.content, str) else a.content.decode()
        assert text.endswith("\n") and not text.endswith("\n\n"), f"{a.path}: must end with exactly one newline"
        for number, line in enumerate(text.splitlines(), 1):
            assert line == line.rstrip(), f"{a.path}:{number}: trailing white space"
            assert "\t" not in line, f"{a.path}:{number}: tab"
        assert not stamp.search(text), f"{a.path}: looks like a timestamp: {stamp.search(text).group(0)}"
        for needle in (str(REPO), "/home/", "/tmp/"):
            assert needle not in text, f"{a.path}: host path {needle}"
        if a.path.endswith((".c", ".h", ".cpp")) and a.ownership == "generated":
            code = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            assert not heap.search(code), f"{a.path}: generated code calls the allocator: {heap.search(code).group(0)}"


@pytest.mark.parametrize("model,deployment", ALL, ids=ALL_IDS)
def test_no_compliance_claims(model, deployment):
    """The project words: SCA-targeting. Nothing generated may claim more."""
    _, artifacts = native_plan(model, deployment)
    claim = re.compile(r"\b(compliant|compliance|conformant|conformance|certified|certification)\b", re.I)
    for a in artifacts:
        for line in a.content.splitlines():
            found = claim.search(line)
            if found:
                assert re.search(r"\b(not|no|nothing|never|without)\b", line, re.I), f"{a.path}: {line.strip()}"


def test_expected_tree_host_linux():
    ir, artifacts = native_plan(REF_MODEL, "host_linux")
    paths = {a.path for a in artifacts}
    expected = {"gen/wf-ir.json", "gen/CMakeLists.txt", "gen/README.md", "gen/common/wf_model.h",
                "gen/common/wf_support.h", "gen/common/wf_support.c", "gen/tests/wf_test.h", "gen/tests/wf_test.c",
                "gen/processes/apu_main/assembly.h", "gen/processes/apu_main/assembly.c",
                "gen/processes/apu_main/wf_main.c"}
    for msg in ir["messages"]:
        expected |= {f"gen/common/{msg['id']}.h", f"gen/common/{msg['id']}_codec.c"}
    for comp in ("AppSource", "MacScheduler", "PhyLoopback"):
        expected |= {f"gen/components/{comp}/{comp}.h", f"gen/components/{comp}/{comp}_gen.c",
                     f"gen/tests/{comp}/test_{comp}_gen.c", f"gen/tests/{comp}/{comp}_harness.h",
                     f"gen/tests/{comp}/{comp}_harness.c",
                     f"user/{comp}/{comp}_linux_c.c", f"user/{comp}/{comp}_state.h", f"user/{comp}/test_{comp}.c"}
    assert expected <= paths, sorted(expected - paths)
    assert not any(p.startswith("gen/target_stubs/") for p in paths), "host transports need no stub"
    saved = json.loads(next(a.content for a in artifacts if a.path == "gen/wf-ir.json"))
    assert saved == ir
    cmake = next(a.content for a in artifacts if a.path == "gen/CMakeLists.txt")
    assert "enable_testing()" in cmake
    for comp in ("AppSource", "MacScheduler", "PhyLoopback"):
        assert f"add_test(NAME test_{comp} COMMAND test_{comp})" in cmake
    assert "add_executable(wf_apu_main" in cmake


def test_readme_describes_this_deployment():
    ir, artifacts = native_plan(REF_MODEL, "host_split")
    readme = next(a.content for a in artifacts if a.path == "gen/README.md")
    assert ir["model_id"] in readme and "host_split" in readme
    for proc in ir["processes"]:
        assert proc["id"] in readme
    for conn in ir["connections"]:
        assert conn["id"] in readme
    for inst in ir["instances"]:
        assert inst["id"] in readme
    for command in ("wf build", "wf run", "wf test"):
        assert command in readme
    assert "SCA-targeting" in readme


def test_remap_changes_assembly_not_component_contract():
    """host_linux and host_split differ in deployment only: the component API a user codes
    against is the same text apart from the banner line that names the deployment."""
    def strip(text: str) -> str:
        return "\n".join(line for line in text.splitlines() if "deployment" not in line)

    _, linux = native_plan(REF_MODEL, "host_linux")
    _, split = native_plan(REF_MODEL, "host_split")
    a = {x.path: x.content for x in linux}
    b = {x.path: x.content for x in split}
    for comp in ("AppSource", "PhyLoopback"):
        for name in (f"{comp}.h", f"{comp}_gen.c"):
            assert strip(a[f"gen/components/{comp}/{name}"]) == strip(b[f"gen/components/{comp}/{name}"])
    # MAC moves to the RTOS implementation; its public header keeps every function a user file calls.
    def api(text):
        return sorted(set(re.findall(r"\bMacScheduler_\w+(?=\()", text)))
    assert api(a["gen/components/MacScheduler/MacScheduler.h"]) == api(b["gen/components/MacScheduler/MacScheduler.h"])
    assert "user/MacScheduler/MacScheduler_rtos_c.c" in b and "user/MacScheduler/MacScheduler_linux_c.c" in a
    assert "gen/processes/rpu_main/assembly.c" in b and "gen/processes/rpu_main/assembly.c" not in a
    assert "WF_CONN_REMOTE" in b["gen/processes/apu_main/assembly.c"]
    assert "WF_CONN_REMOTE" not in a["gen/processes/apu_main/assembly.c"]


def test_rtos_contexts_have_static_stacks_and_strict_heap():
    ir, artifacts = native_plan(REF_MODEL, "host_split")
    text = next(a.content for a in artifacts if a.path == "gen/processes/rpu_main/assembly.c")
    assert re.search(r"static WF_ALIGNAS\(16\) uint8_t stack_\w+\[\d+\];", text)
    assert ".strict_heap = true" in text


def test_target_deployment_gets_transport_stub():
    ir, artifacts = native_plan(REF_MODEL, "zcu102")
    by_path = {a.path: a.content for a in artifacts}
    stub = by_path["gen/target_stubs/wf_target_transports.c"]
    external = sorted({c["transport"]["implementation"] for c in ir["connections"]
                       if c["transport"]["implementation"] not in (None, "posix_shm", "verilated_bridge")})
    assert external, "the zcu102 deployment is expected to use board transports"
    for impl in external:
        assert f"wf_transport_{impl}" in stub
    assert "WF_UNAVAILABLE" in stub
    assert "board support package" in stub
    readme = by_path["gen/README.md"]
    assert "illustrative" in readme and "hardware" in readme


def test_multi_implementation_layout():
    _, artifacts = native_plan(RELAY_MODEL, "cpp")
    paths = {a.path for a in artifacts}
    for impl in ("linux_c", "linux_cpp"):
        assert f"gen/components/Relay/{impl}/Relay.h" in paths
        assert f"gen/tests/Relay/{impl}/test_Relay_gen.c" in paths
    assert "user/Relay/Relay_linux_cpp.cpp" in paths and "user/Relay/Relay_linux_c.c" in paths
    assert "gen/components/Source/Source.h" in paths, "a component with one implementation keeps the flat layout"
    cpp = next(a.content for a in artifacts if a.path == "user/Relay/Relay_linux_cpp.cpp")
    assert 'extern "C"' in cpp
    _, one = native_plan(RELAY_MODEL, "one")
    assert "gen/components/Relay/Relay.h" in {a.path for a in one}


def test_two_instances_of_one_component_share_code():
    ir, artifacts = native_plan(RELAY_MODEL, "one")
    by_path = {a.path: a.content for a in artifacts}
    assembly = by_path["gen/processes/apu_main/assembly.c"]
    relays = [i["id"] for i in ir["instances"] if i["component"] == "Relay"]
    assert len(relays) == 2
    for iid in relays:
        assert re.search(rf"static Relay inst_{iid}\b", assembly), f"no static instance object for {iid}"
    assert [p for p in by_path if p.endswith("/Relay_gen.c")] == ["gen/components/Relay/Relay_gen.c"]


def test_names_that_cannot_be_c_are_rejected():
    from wf.generators import native
    from wf.generators.native.view import NativeGenerationError
    ir = plan_ir(RELAY_MODEL, "one")
    bad = copy.deepcopy(ir)
    source = next(c for c in bad["components"] if c["id"] == "Source")
    renamed = source["properties"][0]["id"]
    source["properties"][0]["id"] = "switch"
    for inst in bad["instances"]:
        if inst["component"] == "Source":
            for prop in inst["properties"]:
                if prop["id"] == renamed:
                    prop["id"] = "switch"
    with pytest.raises(NativeGenerationError, match="reserved word"):
        native.plan(bad)


# --------------------------------------------------------------------------- written to disk by wf generate

@pytest.mark.parametrize("model,deployment", [(REF_MODEL, "host_linux"), (RELAY_MODEL, "split")], ids=["ref", "relay"])
def test_generate_twice_is_byte_identical(model, deployment, tmp_path):
    generate(model, deployment, tmp_path / "a" / "out", tmp_path / "a" / "user")
    generate(model, deployment, tmp_path / "b" / "out", tmp_path / "b" / "user")
    first, second = tree_digest(tmp_path / "a" / "out" / "gen"), tree_digest(tmp_path / "b" / "out" / "gen")
    assert first.keys() == second.keys()
    assert [p for p in first if first[p] != second[p]] == []
    assert tree_digest(tmp_path / "a" / "user") == tree_digest(tmp_path / "b" / "user")
    # Running it again in place changes nothing either.
    generate(model, deployment, tmp_path / "a" / "out", tmp_path / "a" / "user")
    assert tree_digest(tmp_path / "a" / "out" / "gen") == first


def test_user_files_are_created_once_and_then_kept(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    generate(REF_MODEL, "host_linux", out, user)
    logic = user / "AppSource" / "AppSource_linux_c.c"
    state = user / "AppSource" / "AppSource_state.h"
    test_file = user / "AppSource" / "test_AppSource.c"
    assert logic.is_file() and state.is_file() and test_file.is_file()
    assert "DO NOT EDIT" not in logic.read_text(), "a user file must not carry the generated banner"
    assert not (out / "user").exists(), "user files go to the user directory, not into the output"

    logic.write_text(logic.read_text() + "\n/* my edit */\n")
    state.write_text("/* replaced by hand */\n")
    edited = tree_digest(user)
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert tree_digest(user) == edited, "wf generate rewrote a user file"
    assert "kept" in proc.stdout

    # A different deployment adds the template of the new implementation and touches nothing else.
    generate(REF_MODEL, "host_split", tmp_path / "out_split", user)
    after = tree_digest(user)
    assert {p: after[p] for p in edited} == edited
    assert set(after) - set(edited) == {"MacScheduler/MacScheduler_rtos_c.c"}


def test_reference_user_code_is_left_alone(tmp_path):
    user = tmp_path / "user"
    shutil.copytree(REF_USER, user)
    before = tree_digest(user)
    for deployment in ("host_linux", "host_split"):
        generate(REF_MODEL, deployment, tmp_path / deployment, user)
    assert tree_digest(user) == before, "the reference user code already covers both deployments"


def test_edited_generated_file_is_a_conflict(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    generate(REF_MODEL, "host_linux", out, user)
    target = out / "gen" / "components" / "AppSource" / "AppSource_gen.c"
    original = target.read_text()
    target.write_text(original + "/* hand edit */\n")
    args = ("generate", REF_MODEL, "--deployment", "host_linux", "--out", out, "--user-dir", user, "--backends", "native")
    proc = wf(*args)
    assert proc.returncode == 4, proc.stdout + proc.stderr
    assert "AppSource_gen.c" in proc.stdout + proc.stderr
    assert target.read_text().endswith("/* hand edit */\n"), "the conflicting file must be left as the user had it"
    forced = wf(*args, "--force")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert target.read_text() == original


def test_stale_generated_files_are_removed_on_remap(tmp_path):
    """Regenerating the same output directory for another deployment leaves no orphan sources."""
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    generate(RELAY_MODEL, "split", out, user)
    assert (out / "gen" / "processes" / "apu_aux" / "assembly.c").is_file()
    generate(RELAY_MODEL, "one", out, user)
    assert not (out / "gen" / "processes" / "apu_aux").exists() or not any((out / "gen" / "processes" / "apu_aux").iterdir())
    manifest = json.loads((out / "wf-manifest.json").read_text())
    assert manifest["deployment"] == "one"
    listed = {f["path"] for f in manifest["files"] if f["path"].startswith("gen/")}
    on_disk = {f"gen/{p}" for p in tree_digest(out / "gen")}
    assert on_disk == listed


def test_process_lifecycle_order():
    """Threads exist before the heap is frozen; handlers run only between on_start and on_stop."""
    _, artifacts = native_plan(REF_MODEL, "host_split")
    for process in ("apu_main", "rpu_main"):
        main = next(a.content for a in artifacts if a.path == f"gen/processes/{process}/wf_main.c")
        body = main[main.index("int wf_main("):]
        order = ["wf_runtime_init()", "wf_assembly_wire()", "wf_assembly_link_up(", "wf_app_initialize(",
                 "wf_assembly_configure()", "apply_overrides(", "wf_assembly_start_contexts()", "wf_heap_freeze()",
                 "wf_app_start(", "wf_assembly_activate()", "wf_app_wait(", "wf_assembly_deactivate()", "wf_app_stop(",
                 "wf_app_release(", "wf_assembly_unlink()", "wf_runtime_shutdown()"]
        positions = [body.index(call) for call in order]
        assert positions == sorted(positions), f"{process}: lifecycle calls out of order"


def test_readme_names_the_c_library_calls_of_rtos_targets():
    """Review 02 R24: the generated README of a deployment with an RTOS target names every C
    library function that the generated code of that process and the runtime core call, and says
    which of them may allocate in newlib."""
    from wf.generators.native import view as native_view

    ir, artifacts = native_plan(REF_MODEL, "zcu102")
    files = {a.path: a.content for a in artifacts}
    readme = files["gen/README.md"]
    rtos = [p for p in native_view.build(ir)["processes"] if not p.get("platform")]
    assert rtos, "zcu102 is expected to have an RTOS target process"
    libc = re.compile(r"\b(strto\w+|ato[fil]|v?s?n?printf|fprintf|puts|getenv|sscanf|mem(?:cpy|set|chr|cmp|move)"
                      r"|str(?:cmp|ncmp|chr|rchr|len|cpy|ncpy|cat))\s*\(")
    sources = [text for path, text in files.items()
               if path.endswith(".c") and (path.startswith("gen/common/")
                                           or any(path.startswith(f"gen/{p['cmake_dir']}/") for p in rtos)
                                           or "/components/" in path)]
    sources += [p.read_text() for p in sorted((REPO / "runtime" / "src").glob("*.c")) if p.name != "wf_heap_guard.c"]
    called = set()
    for text in sources:
        code = re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"", "", text, flags=re.S)
        called |= {m.group(1) for m in libc.finditer(code)}
    assert {"strtod", "snprintf", "vsnprintf"} <= called, called
    missing = sorted(name for name in called if f"`{name}`" not in readme)
    assert not missing, f"the README does not name {missing}"
    assert "_Balloc" in readme and "freeze point" in readme
    host_only = {a.path: a.content for a in native_plan(REF_MODEL, "host_linux")[1]}["gen/README.md"]
    assert "_Balloc" not in host_only, "only deployments with an RTOS target get the paragraph"
