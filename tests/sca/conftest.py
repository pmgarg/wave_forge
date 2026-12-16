"""Shared helpers for the SCA backend tests.

Everything is planned in memory with `wf.generators.sca.plan`; tests that need files write
them under pytest's tmp_path. Nothing is written into the examples directory.

`plan_files` returns the files of the SCA backend proper. The files of the framework facade
sub-package (host/wf/generators/sca/framework, tested in tests/sca_framework) are left out;
`plan_all_files` returns everything.
"""
from __future__ import annotations

import copy
import os
import re
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import sca
from wf.paths import repo_root

REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
SHOWCASE_MODEL = repo_root() / "examples" / "sca_showcase" / "model.json"
NATIVE_MODEL = Path(__file__).parent / "fixtures" / "native_model.json"
REVIEW_MODELS = repo_root() / "docs" / "review" / "assets" / "01" / "models"
DEPLOYMENTS = ("host_linux", "host_split", "host_full", "zcu102")
SHOWCASE_DEPLOYMENTS = ("host_linux", "host_split")

# The SCA 4.1 DTDs to validate against, in this order of preference:
# 1. WF_SCA_OFFICIAL_DIR: the official DTDs (the directory, or its parent holding dtd/);
# 2. WF_SCA_DTD_DIR: any directory with <name>.4.1.dtd files, named explicitly;
# 3. third_party/sca41-official/dtd: the official DTD text that third_party/import_sca41_official.sh
#    reconstructs from the official release's PDFs (git-ignored, never committed);
# 4. third_party/sca41/dtd: the third-party copy (Geontech/sca-jtnc at 9059fc2, not the official
#    distribution) that third_party/fetch_sca41_reference.sh fetches (git-ignored).
# The copy used is printed in the terminal summary of the test run.
OFFICIAL_DTD_DIR = repo_root() / "third_party" / "sca41-official" / "dtd"
THIRD_PARTY_DTD_DIR = repo_root() / "third_party" / "sca41" / "dtd"
FETCH_HINT = ("run third_party/import_sca41_official.sh or third_party/fetch_sca41_reference.sh, "
              "or set WF_SCA_OFFICIAL_DIR / WF_SCA_DTD_DIR")
DTD_OF_ROOT = {"softpkg": "softpkg.4.1.dtd", "softwarecomponent": "softwarecomponent.4.1.dtd",
               "properties": "properties.4.1.dtd", "softwareassembly": "softwareassembly.4.1.dtd",
               "deviceconfiguration": "deviceconfiguration.4.1.dtd"}

_IR_CACHE: dict[tuple[str, str], dict] = {}


def load_ir(deployment: str, model: Path = REF_MODEL) -> dict:
    key = (str(model), deployment)
    if key not in _IR_CACHE:
        ir, diags = compiler.compile_file(model, deployment)
        assert ir is not None, [d.format() for d in diags.items]
        _IR_CACHE[key] = ir
    return copy.deepcopy(_IR_CACHE[key])


def _framework_owns(path: str) -> bool:
    try:
        from wf.generators.sca import framework
    except ImportError:
        return False
    return bool(framework.owns(path))


def plan_all_files(ir: dict) -> dict[str, str]:
    files = {}
    for art in sca.plan(ir):
        assert art.path.startswith("gen/sca/"), art.path
        assert art.ownership == "generated"
        assert art.path not in files, f"duplicate artifact {art.path}"
        files[art.path[len("gen/sca/"):]] = art.content
    return files


def plan_files(ir: dict) -> dict[str, str]:
    return {name: text for name, text in plan_all_files(ir).items() if not _framework_owns("gen/sca/" + name)}


def write_tree(files: dict[str, str], root: Path) -> Path:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def dtd_source() -> tuple[Path | None, str]:
    """(directory with the SCA 4.1 DTD files to validate against, which copy it is)."""
    official = os.environ.get("WF_SCA_OFFICIAL_DIR")
    candidates = []
    if official:
        candidates += [(Path(official) / "dtd", "official (WF_SCA_OFFICIAL_DIR)"),
                       (Path(official), "official (WF_SCA_OFFICIAL_DIR)")]
    if os.environ.get("WF_SCA_DTD_DIR"):
        candidates.append((Path(os.environ["WF_SCA_DTD_DIR"]), "WF_SCA_DTD_DIR"))
    candidates += [(OFFICIAL_DTD_DIR, "official (third_party/sca41-official, from the SCA 4.1 release PDFs)"),
                   (THIRD_PARTY_DTD_DIR, "third-party copy (Geontech/sca-jtnc, not the official distribution)")]
    for path, label in candidates:
        if (path / DTD_OF_ROOT["softpkg"]).is_file():
            return path, label
    return None, "none"


def dtd_dir() -> Path | None:
    """The directory with the SCA 4.1 DTD files to validate against, or None."""
    return dtd_source()[0]


def pytest_terminal_summary(terminalreporter):
    path, label = dtd_source()
    terminalreporter.write_line(f"SCA 4.1 DTDs used by tests/sca: {label}"
                                + (f" at {path}" if path else ""))


def dtd_text(path: Path) -> str:
    """A DTD file as text, without the page header and footer lines that the third-party
    copy carries (they are not DTD syntax)."""
    keep = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"\s*\S+\.4\.1\.dtd\s+UNCLASSIFIED", line) or re.match(r"\s*(Distribution Statement|UNCLASSIFIED)", line):
            continue
        keep.append(line)
    return "\n".join(keep) + "\n"


def model_cases() -> list[tuple[str, Path, str]]:
    """(label, model file, deployment) of every model the SCA backend is exercised with."""
    cases = [(f"ref_waveform-{d}", REF_MODEL, d) for d in DEPLOYMENTS]
    if SHOWCASE_MODEL.is_file():
        cases += [(f"sca_showcase-{d}", SHOWCASE_MODEL, d) for d in SHOWCASE_DEPLOYMENTS]
    for name in ("n00_base", "n17_idl_keywords"):
        path = REVIEW_MODELS / f"{name}.json"
        if path.is_file():
            cases.append((f"{name}-host", path, "host"))
    return cases


@pytest.fixture(params=DEPLOYMENTS)
def deployment(request) -> str:
    return request.param


@pytest.fixture()
def ir(deployment) -> dict:
    return load_ir(deployment)


@pytest.fixture()
def files(ir) -> dict[str, str]:
    return plan_files(ir)


@pytest.fixture(params=model_cases(), ids=lambda case: case[0])
def any_ir(request) -> dict:
    """The IR of every model and deployment in model_cases()."""
    _label, model, deployment = request.param
    return load_ir(deployment, model)


@pytest.fixture()
def any_files(any_ir) -> dict[str, str]:
    return plan_files(any_ir)


@pytest.fixture(params=SHOWCASE_DEPLOYMENTS)
def showcase_ir(request) -> dict:
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase is not in this checkout")
    return load_ir(request.param, SHOWCASE_MODEL)


@pytest.fixture()
def showcase_files(showcase_ir) -> dict[str, str]:
    return plan_files(showcase_ir)


@pytest.fixture()
def helpers():
    """Access to the module-level helpers from test modules (conftest is not importable by name)."""
    class Helpers:
        pass
    h = Helpers()
    h.load_ir = load_ir
    h.plan_files = plan_files
    h.plan_all_files = plan_all_files
    h.write_tree = write_tree
    h.dtd_dir = dtd_dir
    h.dtd_text = dtd_text
    h.model_cases = model_cases
    h.REF_MODEL = REF_MODEL
    h.SHOWCASE_MODEL = SHOWCASE_MODEL
    h.NATIVE_MODEL = NATIVE_MODEL
    h.REVIEW_MODELS = REVIEW_MODELS
    h.DEPLOYMENTS = DEPLOYMENTS
    h.DTD_OF_ROOT = DTD_OF_ROOT
    return h
