"""PMR (REQ-07) in the Studio: the implementation editor sets cpp_api and memory (pmr_bytes, pmr_resource) of a
language cpp implementation (studio/src/modelOps.ts setCppApi, setCppMemory, setImplementationLanguage,
checkPmrBytes, checkCppMemory; studio/src/components/ComponentDialog.tsx CppMemoryEditor).

The form-level messages of checkCppMemory are compared with what the compiler says (E-EXEC-07 and the schema)
through the Studio service's /api/validate, on a copy of examples/cpp_pmr_demo/model.json."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from studio_support import rule_ids

REPO = Path(__file__).resolve().parents[2]
MODEL_OPS = REPO / "studio" / "src" / "modelOps.ts"
DIALOG = REPO / "studio" / "src" / "components" / "ComponentDialog.tsx"
DEMO = REPO / "examples" / "cpp_pmr_demo" / "model.json"

SCRIPT = r"""
const ops = await import(process.argv[2]);
const demo = JSON.parse((await import("node:fs")).readFileSync(process.argv[3], "utf-8"));
const stats = () => structuredClone(demo.components.find((c) => c.id === "Stats").implementations[0]);
const out = { constants: [ops.PMR_BYTES_MIN, ops.PMR_BYTES_MAX, ops.PMR_DEFAULT_BYTES] };
out.bytes = ["4096", " 256 ", "268435456", "255", "268435457", "1.5", "-4096", "", "4k", "1e4"].map(ops.checkPmrBytes);
out.demo_problems = ops.checkCppMemory(stats());

let impl = stats();
ops.setCppMemory(impl, "pmr_bytes", 4096);
ops.setCppMemory(impl, "pmr_resource", "monotonic");
out.set = structuredClone(impl);
ops.setCppMemory(impl, "pmr_resource", undefined);
out.unset_one = structuredClone(impl);
ops.setCppMemory(impl, "pmr_bytes", undefined);
out.unset_all = structuredClone(impl);

impl = stats();
ops.setCppApi(impl, "hooks");
out.hooks = structuredClone(impl);
ops.setCppApi(impl, "class");
out.class_again = structuredClone(impl);

impl = stats();
ops.setImplementationLanguage(impl, "cpp");
out.still_cpp = structuredClone(impl);
ops.setImplementationLanguage(impl, "c");
out.to_c = structuredClone(impl);

// Inconsistent definitions, as a hand-edited model may hold them: the form says what the compiler will say.
const bad = {};
bad.c_with_class = { ...stats(), language: "c" };
bad.hooks_with_memory = { ...stats(), cpp_api: "hooks" };
bad.no_api_with_memory = (() => { const i = stats(); delete i.cpp_api; return i; })();
bad.tiny_arena = { ...stats(), memory: { pmr_bytes: 100 } };
bad.odd_resource = { ...stats(), memory: { pmr_resource: "heap" } };
bad.odd_api = { ...stats(), cpp_api: "virtual" };
out.bad = Object.fromEntries(Object.entries(bad).map(([k, v]) => [k, { impl: v, problems: ops.checkCppMemory(v) }]));

// An implementation for a new target copies the C++ settings of its donor.
const comp = structuredClone(demo.components.find((c) => c.id === "Stats"));
comp.implementations = [comp.implementations[0]];
out.added = ops.addImplementation(comp, "rtos", demo.interfaces);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def ops(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path_factory.mktemp("cpp") / "cpp.mjs"
    script.write_text(SCRIPT)
    proc = subprocess.run([node, "--no-warnings", str(script), MODEL_OPS.as_uri(), str(DEMO)], capture_output=True,
                          text=True, timeout=60)
    if proc.returncode != 0 and ("ERR_UNKNOWN_FILE_EXTENSION" in proc.stderr or "strip-types" in proc.stderr):
        pytest.skip("this node cannot load TypeScript directly")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def demo() -> dict:
    return json.loads(DEMO.read_text(encoding="utf-8"))


def with_stats(impl: dict) -> dict:
    """The demo model with Stats/linux_cpp replaced by ``impl``."""
    model = demo()
    comp = next(c for c in model["components"] if c["id"] == "Stats")
    comp["implementations"][0] = impl
    return model


def test_bounds_and_default_match_the_schema_and_the_generator(ops: dict) -> None:
    from wf.generators.native import view
    schema = json.loads((REPO / "schemas" / "model.schema.json").read_text(encoding="utf-8"))
    assert '"pmr_bytes": {"type": "integer", "minimum": 256, "maximum": 268435456' in json.dumps(schema)
    assert ops["constants"] == [256, 268435456, view.PMR_DEFAULT_BYTES]


def test_arena_size_check(ops: dict) -> None:
    ok = [b["value"] if b["ok"] else b["error"] for b in ops["bytes"]]
    assert ok[:3] == [4096, 256, 268435456]
    assert ok[3:5] == ["256..268435456 bytes"] * 2
    assert ok[5:] == ["a whole number of bytes"] * 5


def test_memory_settings_are_set_and_removed(ops: dict) -> None:
    assert ops["demo_problems"] == []
    assert ops["set"]["memory"] == {"pmr_bytes": 4096, "pmr_resource": "monotonic"} and ops["set"]["cpp_api"] == "class"
    assert ops["unset_one"]["memory"] == {"pmr_bytes": 4096}
    assert "memory" not in ops["unset_all"], "an empty memory is removed: the defaults apply"


def test_hooks_drops_the_arena_and_other_languages_drop_both(ops: dict) -> None:
    assert "cpp_api" not in ops["hooks"] and "memory" not in ops["hooks"], "hooks is the default and has no arena"
    assert ops["class_again"]["cpp_api"] == "class" and "memory" not in ops["class_again"]
    assert ops["still_cpp"]["cpp_api"] == "class" and ops["still_cpp"]["memory"]["pmr_bytes"] == 16384
    assert ops["to_c"]["language"] == "c" and "cpp_api" not in ops["to_c"] and "memory" not in ops["to_c"]
    assert ops["added"]["id"] == "rtos_cpp" and ops["added"]["cpp_api"] == "class"
    assert ops["added"]["memory"] == {"pmr_bytes": 16384, "pmr_resource": "pool"}


def test_form_messages_agree_with_the_compiler(ops: dict, studio) -> None:
    # What the helpers produce is accepted by the compiler.
    for key in ("set", "unset_one", "unset_all", "hooks", "class_again", "added"):
        model = with_stats(ops[key]) if key != "added" else demo()
        if key == "added":
            next(c for c in model["components"] if c["id"] == "Stats")["implementations"][1] = ops["added"]
        status, result = studio.post("/api/validate", {"model": model, "deployment": "host_linux"})
        assert status == 200 and result["counts"]["error"] == 0, (key, result["diagnostics"])
    # A language change to C leaves a model the compiler accepts too (the user code is another matter).
    _, result = studio.post("/api/validate", {"model": with_stats(ops["to_c"]), "deployment": "host_linux"})
    assert "E-EXEC-07" not in rule_ids(result["diagnostics"])

    expected = {
        "c_with_class": ("E-EXEC-07", "apply to language 'cpp' implementations only (this one is 'c')"),
        "hooks_with_memory": ("E-EXEC-07", "applies to the C++ API 'class' only"),
        "no_api_with_memory": ("E-EXEC-07", "applies to the C++ API 'class' only"),
        "tiny_arena": ("E-SCHEMA", "pmr arena of 100 bytes: the size must be a whole number of 256..268435456 bytes"),
        "odd_resource": ("E-SCHEMA", "pmr resource 'heap' is not pool or monotonic"),
        "odd_api": ("E-SCHEMA", "cpp_api 'virtual' is not hooks or class"),
    }
    for key, (rule, text) in expected.items():
        case = ops["bad"][key]
        assert len(case["problems"]) == 1 and text in case["problems"][0], (key, case["problems"])
        _, result = studio.post("/api/validate", {"model": with_stats(case["impl"])})
        errors = [d for d in result["diagnostics"] if d["severity"] == "error"]
        assert errors, key
        if rule == "E-EXEC-07":
            assert {d["rule_id"] for d in errors} == {"E-EXEC-07"}, (key, errors)
            # The dialog shows diagnostics under /components/<index>: the error is there.
            index = [c["id"] for c in demo()["components"]].index("Stats")
            assert all(d["path"].startswith(f"/components/{index}/implementations/0") for d in errors), errors
        else:
            assert result["schema_valid"] is False, (key, errors)


def test_dialog_offers_the_editor_for_cpp_implementations() -> None:
    text = DIALOG.read_text(encoding="utf-8")
    assert "<CppMemoryEditor impl={impl} onChange={onChange} />" in text
    assert 'impl.language === "cpp" ?' in text
    for testid in ("impl-cpp-api", "impl-pmr-bytes", "impl-pmr-resource", "impl-cpp-problem"):
        assert f'"{testid}"' in text, testid
    assert "parse={checkPmrBytes}" in text and "checkCppMemory(impl)" in text
    # Language and target changes go through setImplementationLanguage, so no cpp setting is left behind.
    assert "i.language =" not in text
    assert text.count("setImplementationLanguage(i, ") == 3
