"""PMR (REQ-07): the proposal tool set_cpp_memory sets the C++ API (cpp_api) and the pmr arena (memory.pmr_bytes,
memory.pmr_resource) of a language 'cpp' implementation.

The tests work on a copy of examples/cpp_pmr_demo/model.json: Stats has two cpp implementations with the class
API (linux_cpp: 16384 bytes, pool; rtos_cpp: 8192 bytes, monotonic) and Sensor two C implementations.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from agent_support import approve, impl_of, load

from wf import cli
from wf.agent import proposals, tools
from wf.agent.catalogue import Catalogue
from wf.agent.proposals import OpError, apply_operation
from wf.agent.tools import EDIT_SCOPE, SAFE_EFFECTS, ToolError, ToolKernel
from wf.paths import repo_root

DEMO = repo_root() / "examples" / "cpp_pmr_demo" / "model.json"
STATS = {"component": "Stats", "implementation": "linux_cpp"}


@pytest.fixture()
def demo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    shutil.copyfile(DEMO, root / "model.json")
    return root / "model.json"


@pytest.fixture()
def make_demo_kernel(demo: Path):
    def factory(**kwargs) -> ToolKernel:
        kwargs.setdefault("cppcheck", "off")
        if kwargs.get("allow_apply"):
            kwargs.setdefault("approval_source", "cli")
        return ToolKernel(demo, **kwargs)
    return factory


def refused(kernel: ToolKernel, args: dict) -> ToolError:
    with pytest.raises(ToolError) as err:
        kernel.call("set_cpp_memory", args)
    return err.value


def resulting(kernel: ToolKernel, proposal: dict, impl: str = "linux_cpp") -> dict:
    return impl_of(kernel.proposals.load(proposal["id"])["resulting_model"], "Stats", impl)


def test_set_cpp_memory_changes_the_arena_and_is_applied_with_approval(make_demo_kernel, demo: Path) -> None:
    kernel = make_demo_kernel(allow_apply=True)
    before = demo.read_bytes()
    p = kernel.call("set_cpp_memory", {**STATS, "pmr_bytes": 4096, "pmr_resource": "monotonic"})
    assert p["ok"] is True and p["new_errors"] == [] and p["kind"] == "model_edit" and p["status"] == "pending"
    assert demo.read_bytes() == before, "a proposal never writes the model"
    impl = resulting(kernel, p)
    assert impl["cpp_api"] == "class" and impl["memory"] == {"pmr_bytes": 4096, "pmr_resource": "monotonic"}
    notes = p["operations"][0]["notes"]
    assert "applies to every instance placed with it (host_linux:stats)" in notes[0]
    assert "pmr arena: 4096 bytes of static memory per instance, monotonic resource" in notes
    assert not any("rewritten" in n for n in notes), "the API does not change"
    assert '"pmr_bytes": 4096' in p["diff"] and '"pmr_resource": "monotonic"' in p["diff"]
    approve(kernel, p["id"])
    result = kernel.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    assert result["layout_kept"] is True and result["lines_changed"] == {"removed": 1, "added": 1}
    assert impl_of(load(demo), "Stats", "linux_cpp")["memory"] == {"pmr_bytes": 4096, "pmr_resource": "monotonic"}
    assert impl_of(load(demo), "Stats", "rtos_cpp")["memory"]["pmr_bytes"] == 8192, "other implementations keep theirs"
    assert kernel.call("validate", {"deployment": "host_linux"})["ok"] is True


def test_null_removes_a_setting_and_an_empty_memory_goes(make_demo_kernel) -> None:
    kernel = make_demo_kernel()
    p = kernel.call("set_cpp_memory", {**STATS, "pmr_resource": None})
    assert p["ok"] is True and resulting(kernel, p)["memory"] == {"pmr_bytes": 16384}
    p = kernel.call("set_cpp_memory", {**STATS, "pmr_bytes": None, "proposal_id": p["id"]})
    impl = resulting(kernel, p)
    assert "memory" not in impl and impl["cpp_api"] == "class"
    assert "pmr arena: 16384 bytes of static memory per instance, pool resource" in p["operations"][1]["notes"]
    assert p["ok"] is True, "a class implementation without memory uses the defaults"


def test_hooks_drops_the_arena_and_says_that_user_code_changes(make_demo_kernel) -> None:
    kernel = make_demo_kernel()
    p = kernel.call("set_cpp_memory", {**STATS, "cpp_api": "hooks"})
    assert p["ok"] is True and p["new_errors"] == []
    impl = resulting(kernel, p)
    assert impl["cpp_api"] == "hooks" and "memory" not in impl
    notes = " ".join(p["operations"][0]["notes"])
    assert "has no pmr arena: memory (pmr_bytes 16384, pmr_resource pool) was removed" in notes
    assert "cpp_api changes from 'class' to 'hooks'" in notes and "extern \"C\" hook functions" in notes
    assert "static memory per instance" not in notes
    # Back to the class API in the same proposal: the arena takes the given size.
    again = kernel.call("set_cpp_memory", {**STATS, "cpp_api": "class", "pmr_bytes": 2048, "proposal_id": p["id"]})
    impl = resulting(kernel, again)
    assert impl["cpp_api"] == "class" and impl["memory"] == {"pmr_bytes": 2048}
    notes = " ".join(again["operations"][1]["notes"])
    assert "from 'hooks' to 'class'" in notes and "wf_gen::Stats_base" in notes and "Stats_COMPONENT" in notes
    assert "writes a new skeleton only for files that do not exist yet" in notes


def test_cpp_api_null_means_hooks(make_demo_kernel) -> None:
    kernel = make_demo_kernel()
    p = kernel.call("set_cpp_memory", {**STATS, "cpp_api": None})
    impl = resulting(kernel, p)
    assert "cpp_api" not in impl and "memory" not in impl and p["ok"] is True
    assert "from 'class' to 'hooks'" in " ".join(p["operations"][0]["notes"])


def test_refusals(make_demo_kernel, demo: Path) -> None:
    kernel = make_demo_kernel()
    err = refused(kernel, {"component": "Sensor", "implementation": "linux_c", "cpp_api": "class"})
    assert err.code == "conflict" and "language 'c'" in err.message and "cannot be changed" in err.message
    err = refused(kernel, {**STATS, "cpp_api": "hooks", "pmr_bytes": 4096})
    assert err.code == "conflict" and "cpp_api 'class' only" in err.message
    err = refused(kernel, {"component": "Stats", "implementation": "fpga"})
    assert err.code == "not_found" and "linux_cpp, rtos_cpp" in err.message
    assert refused(kernel, {"component": "Nope", "implementation": "linux_cpp", "cpp_api": "class"}).code == "not_found"
    assert refused(kernel, STATS).code == "invalid_input", "nothing to change"
    for bad in ({"pmr_bytes": 255}, {"pmr_bytes": 268435457}, {"pmr_bytes": 1.5}, {"pmr_bytes": "4096"},
                {"pmr_resource": "heap"}, {"cpp_api": "virtual"}, {"memory": {"pmr_bytes": 4096}}):
        assert refused(kernel, {**STATS, **bad}).code == "invalid_input", bad
    # The edges of the range are accepted.
    for size in (256, 268435456):
        assert kernel.call("set_cpp_memory", {**STATS, "pmr_bytes": size})["ok"] is True
    assert not any(json.loads(f.read_text())["status"] != "pending"
                   for f in (demo.parent / ".wf" / "proposals").glob("p*.json"))


def test_the_editor_checks_its_own_input() -> None:
    """apply_operation is also reached without the tool schema (a stored proposal is replayed on apply)."""
    model = json.loads(DEMO.read_text(encoding="utf-8"))
    cat = Catalogue(model, [])
    for bad in ({"pmr_bytes": True}, {"pmr_bytes": 100}, {"pmr_bytes": "4096"}, {"pmr_resource": "heap"},
                {"cpp_api": "virtual"}):
        with pytest.raises(OpError) as err:
            apply_operation(json.loads(DEMO.read_text(encoding="utf-8")), "set_cpp_memory", {**STATS, **bad}, cat)
        assert err.value.code == "invalid_input", bad
    notes = apply_operation(model, "set_cpp_memory", {"component": "Stats", "implementation": "rtos_cpp",
                                                      "pmr_bytes": 1024}, cat)
    assert impl_of(model, "Stats", "rtos_cpp")["memory"] == {"pmr_bytes": 1024, "pmr_resource": "monotonic"}
    assert notes[-1] == "pmr arena: 1024 bytes of static memory per instance, monotonic resource"


def test_bounds_and_default_match_the_schema_and_the_generator() -> None:
    from wf.generators.native import view
    schema = json.loads((repo_root() / "schemas" / "model.schema.json").read_text(encoding="utf-8"))
    text = json.dumps(schema)
    assert '"pmr_bytes": {"type": "integer", "minimum": 256, "maximum": 268435456' in text
    assert (proposals.PMR_BYTES_MIN, proposals.PMR_BYTES_MAX) == (256, 268435456)
    assert proposals.PMR_DEFAULT_BYTES == view.PMR_DEFAULT_BYTES
    spec = {t.name: t for t in tools.all_tools()}["set_cpp_memory"].input_schema
    assert spec["properties"]["pmr_bytes"]["minimum"] == proposals.PMR_BYTES_MIN
    assert spec["properties"]["pmr_bytes"]["maximum"] == proposals.PMR_BYTES_MAX
    assert spec["additionalProperties"] is False and spec["required"] == ["component", "implementation"]


def test_listed_described_and_reported(make_demo_kernel, demo: Path, capsys) -> None:
    assert "set_cpp_memory" in EDIT_SCOPE and "(set_cpp_memory)" in EDIT_SCOPE
    assert "set_cpp_memory" in proposals.MODEL_OPERATIONS
    assert "set_cpp_memory" not in proposals.CONTEXT_OPERATIONS
    names = {t.name for t in make_demo_kernel().list_tools(SAFE_EFFECTS)}
    assert "set_cpp_memory" in names
    assert "set_cpp_memory" not in {t.name for t in make_demo_kernel(read_only=True).list_tools(SAFE_EFFECTS)}
    # project_summary shows the API and arena of each implementation that has them.
    summary = make_demo_kernel().call("project_summary")
    impls = {i["id"]: i for c in summary["components"] for i in c["implementations"] if c["id"] == "Stats"}
    assert impls["linux_cpp"]["cpp_api"] == "class" and impls["rtos_cpp"]["memory"]["pmr_resource"] == "monotonic"
    sensor = next(c for c in summary["components"] if c["id"] == "Sensor")["implementations"][0]
    assert "cpp_api" not in sensor and "memory" not in sensor
    # interface_diff names the API change of an implementation.
    other = load(demo)
    impl_of(other, "Stats", "linux_cpp")["cpp_api"] = "hooks"
    del impl_of(other, "Stats", "linux_cpp")["memory"]
    (demo.parent / "other.json").write_text(json.dumps(other, indent=1), encoding="utf-8")
    diff = make_demo_kernel().call("interface_diff", {"other_model_path": "other.json"})
    changed = {c["id"]: c for c in diff["components"]["changed"]}
    impl_change = next(c for c in changed["Stats"]["implementations"]["changed"] if c["id"] == "linux_cpp")
    assert impl_change["cpp_api"] == ["class", "hooks"] and {"cpp_api", "memory"} <= set(impl_change["changed_keys"])
    # From the command line.
    args = {**STATS, "pmr_resource": "monotonic"}
    assert cli.main(["agent", "call", str(demo), "set_cpp_memory", json.dumps(args)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["operations"][0]["op"] == "set_cpp_memory"
    assert cli.main(["agent", "call", str(demo), "set_cpp_memory",
                     json.dumps({"component": "Sensor", "implementation": "rtos_c", "cpp_api": "class"})]) == 2
    assert "language 'c'" in capsys.readouterr().err
