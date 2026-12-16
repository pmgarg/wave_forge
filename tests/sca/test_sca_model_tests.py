"""Review 05, S-09 remainder (FIX-SCA): tests declared in the model, the user test hook and PRF `test` elements.

A component may declare `tests` (id >= 2, label, inputs, results; inputs and results are scalar or string
properties of the component). Then:
  - the PRF has one `test` element per declared test, after the built-in 0 and 1, with `inputvalue` and
    `resultvalue` naming the properties (DTD-valid);
  - the generated op_run_test calls the user's `<Component>_test(self, test_id)` for a declared id
    (declared in `<Component>.h`, with one `<COMPONENT>_TEST_<LABEL>` macro per test; the user skeleton
    has a stub); other ids stay UnknownTest;
  - wf_sca::Resource::runTest configures the writable entries of testValues before the test and reads
    every entry back after it (SCA19, SCA21); an unknown entry is UNKNOWN_PROPERTIES (SCA24, SCA25);
  - the compiler refuses duplicate ids/labels (E-TEST-01) and unknown, non-scalar or read-only inputs
    (E-TEST-02); the schema refuses ids 0 and 1.
The build test compiles the generated component test, which runs the declared test through the hook.
"""
from __future__ import annotations

import copy
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import native, sca
from wf.paths import repo_root

etree = pytest.importorskip("lxml.etree", reason="lxml is needed to parse the generated XML")

SHOWCASE = repo_root() / "examples" / "sca_showcase"
TEST = {"id": 7, "label": "tune_check", "description": "Tunes to tune_khz and reports the acknowledgements.",
        "inputs": ["tune_khz"], "results": ["tunes_acked"]}
# The showcase itself declares Controller test 2 (`tune_in_band`) and defines Controller_test in its user
# file; the build test renames that function and appends a hook that adds the fixture's test 7.
SHOWCASE_HOOK = "wf_status Controller_test(Controller *self, uint32_t test_id)\n{"
HOOK = """

/* FIX-SCA S-09 test fixture: the model-declared tests of Controller (the showcase's own and test 7). */
wf_status Controller_test(Controller *self, uint32_t test_id)
{
    return test_id == CONTROLLER_TEST_TUNE_CHECK ? WF_OK : showcase_Controller_test(self, test_id);
}
"""


def _showcase() -> dict:
    if not (SHOWCASE / "model.json").is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return json.loads((SHOWCASE / "model.json").read_text(encoding="utf-8"))


def _showcase_tests() -> list[dict]:
    """The tests the showcase model itself declares for Controller (kept, so its user test still builds)."""
    return next(c for c in _showcase()["components"] if c["id"] == "Controller").get("tests", [])


def _model(tests: list[dict]) -> dict:
    doc = _showcase()
    doc = copy.deepcopy(doc)
    comp = next(c for c in doc["components"] if c["id"] == "Controller")
    comp["tests"] = tests
    return doc


def _compile(tmp: Path, tests: list[dict]):
    path = tmp / "model.json"
    path.write_text(json.dumps(_model(tests), indent=2), encoding="utf-8")
    return path, compiler.compile_file(path, "host_linux")


def _codes(diags) -> set[str]:
    return {d.rule_id if hasattr(d, "rule_id") else d.format().split()[0] for d in diags.items}


@pytest.fixture(scope="module")
def planned(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("model_tests")
    path, (ir, diags) = _compile(tmp, _showcase_tests() + [TEST])
    assert ir is not None, [d.format() for d in diags.items]
    files = {a.path: a.content for a in sca.plan(ir)}
    natives = {a.path: a.content for a in native.plan(ir)}
    return {"ir": ir, "sca": files, "native": natives, "model": path}


def test_ir_carries_the_tests_only_when_declared(planned):
    comp = next(c for c in planned["ir"]["components"] if c["id"] == "Controller")
    assert comp["tests"] == _showcase_tests() + [TEST]
    others = [c for c in planned["ir"]["components"] if c["id"] != "Controller"]
    assert all("tests" not in c for c in others)


def test_prf_declares_the_model_tests_after_the_built_in_ones(planned, helpers):
    text = planned["sca"]["gen/sca/Controller.prf.xml"]
    root = etree.fromstring(text.encode())
    tests = root.findall("test")
    declared = [(str(t["id"]), t["label"]) for t in _showcase_tests()]
    assert [(t.get("id"), t.get("label")) for t in tests] == [("0", "presence"), ("1", "self_check"),
                                                              *declared, ("7", "tune_check")]
    mine = tests[-1]
    assert mine.findtext("description") == TEST["description"]
    # A PRF id is an XML ID: test<id>.<property> (runTest accepts it and the bare property id).
    assert [(s.get("id"), s.get("name"), s.get("type")) for s in mine.findall("inputvalue/simple")] == [
        ("test7.tune_khz", "tune_khz", "ulong")]
    assert [(s.get("id"), s.get("name"), s.get("type")) for s in mine.findall("resultvalue/simple")] == [
        ("test7.tunes_acked", "tunes_acked", "ulong")]
    directory = helpers.dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory")
    dtd = etree.DTD(io.StringIO(helpers.dtd_text(directory / "properties.4.1.dtd")))
    assert dtd.validate(root), [str(e) for e in dtd.error_log][:5]


def test_generated_code_calls_the_user_hook(planned):
    files = planned["native"]
    header = next(v for k, v in files.items() if k.endswith("components/Controller/Controller.h"))
    assert "wf_status Controller_test(Controller *self, uint32_t test_id);" in header
    assert "#define CONTROLLER_TEST_TUNE_CHECK 7u" in header
    gen = next(v for k, v in files.items() if k.endswith("Controller_gen.c"))
    body = gen[gen.index("static wf_status op_run_test("):]
    body = body[:body.index("\n}\n")]
    assert "case 7u:" in body and "Controller_test(self, test_id)" in body
    skeleton = next(v for k, v in files.items() if k.endswith("Controller/Controller_linux_c.c"))
    assert "wf_status Controller_test(Controller *self, uint32_t test_id)" in skeleton
    test = next(v for k, v in files.items() if k.endswith("test_Controller_gen.c"))
    assert "run_test(Controller_harness_self(), 7u) != WF_INVALID" in test
    ids = {t["id"] for t in _showcase_tests() + [TEST]}
    first_free = next(n for n in range(2, 70000) if n not in ids)
    assert f"run_test(Controller_harness_self(), {first_free}u), WF_INVALID" in test   # first undeclared id


def test_adapter_run_test_carries_test_values(planned):
    cpp = planned["sca"]["gen/sca/src/Resource.cpp"]
    body = cpp[cpp.index("CF::Status Resource::runTest("):]
    body = body[:body.index("\n}\n")]
    assert "detail::findProperty(*component_, property_of(entry.id)) == nullptr" in body
    assert "detail::configureProperty(" in body and "detail::queryProperty(" in body
    assert "CF::Status::UNKNOWN_PROPERTIES" in body


@pytest.mark.parametrize("tests, code", [
    ([TEST, dict(TEST, label="other")], "E-TEST-01"),
    ([TEST, dict(TEST, id=8)], "E-TEST-01"),
    ([dict(TEST, inputs=["no_such_property"])], "E-TEST-02"),
    ([dict(TEST, inputs=["tunes_acked"])], "E-TEST-02"),          # read-only input
])
def test_compiler_refuses_bad_tests(tmp_path, tests, code):
    _path, (ir, diags) = _compile(tmp_path, tests)
    assert ir is None
    assert any(code in d.format() for d in diags.items), [d.format() for d in diags.items]


def test_schema_reserves_the_built_in_ids(tmp_path):
    _path, (ir, diags) = _compile(tmp_path, [dict(TEST, id=1)])
    assert ir is None and diags.items


def test_component_test_runs_the_declared_test_through_the_hook(planned, tmp_path):
    for tool in ("cmake", "cc"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(SHOWCASE / "user", user)
    source = user / "Controller" / "Controller_linux_c.c"
    text = source.read_text(encoding="utf-8")
    if _showcase_tests():
        assert text.count(SHOWCASE_HOOK) == 1, "the showcase's Controller_test hook was not found"
        text = text.replace(SHOWCASE_HOOK, SHOWCASE_HOOK.replace("wf_status Controller_test(",
                                                                 "static wf_status showcase_Controller_test("))
    else:
        text += "\nstatic wf_status showcase_Controller_test(Controller *self, uint32_t test_id)\n" \
                "{\n    (void)self;\n    (void)test_id;\n    return WF_INVALID;\n}\n"
    source.write_text(text + HOOK, encoding="utf-8")
    gen = subprocess.run([sys.executable, "-m", "wf", "generate", str(planned["model"]), "--deployment", "host_linux",
                          "--out", str(out), "--user-dir", str(user), "--backends", "native"],
                         capture_output=True, text=True, timeout=300)
    assert gen.returncode == 0, gen.stdout[-3000:] + gen.stderr[-3000:]
    build = subprocess.run([sys.executable, "-m", "wf", "build", str(out), "--jobs", "2"],
                           capture_output=True, text=True, timeout=1200)
    assert build.returncode == 0, build.stdout[-4000:] + build.stderr[-4000:]
    runs = sorted(p for p in (out / "build").rglob("test_Controller") if p.is_file())
    assert runs, "the component test of Controller was not built"
    run = subprocess.run([str(runs[0])], capture_output=True, text=True, timeout=120, cwd=runs[0].parent)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
