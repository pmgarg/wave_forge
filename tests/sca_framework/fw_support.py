"""Shared helpers of the tests for the SCA framework facade (host/wf/generators/sca/framework).

Generation tests plan in memory with `wf.generators.sca.plan` (the facade is hooked into that
function). Build tests go through the command line (`wf generate`, `wf build`) and run the
generated program `sca_demo`; they skip, with the reason, when a tool or the runtime is missing.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wf import compiler
from wf.generators import sca
from wf.generators.sca import framework
from wf.paths import repo_root

REPO = repo_root()
RUNTIME = REPO / "runtime"
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
SHOWCASE_MODEL = REPO / "examples" / "sca_showcase" / "model.json"
NATIVE_MODEL = REPO / "tests" / "sca" / "fixtures" / "native_model.json"
REF_DEPLOYMENTS = ("host_linux", "host_split", "host_full", "zcu102")

DRAFT_LABEL = "draft, unverified against the official SCA 4.1 files"
NOT_SUPPORTED_LABEL = "not supported on a static deployment"

# The files of the facade that every SCA deployment gets, and the ones that need a Linux process
# (the library) or a deployment with exactly one Linux process (the demo program).
ALWAYS = ("framework/README.md", "framework/DomainManager.spd.xml", "framework/DeviceManager.spd.xml",
          "framework/ExecutableDevice.spd.xml", "framework/ComponentFactory.spd.xml",
          "framework/PlatformComponentFactory.spd.xml",   # SCA-REST: the platform component factory
          "framework/idl/CF_framework.idl", "framework/include/CF/CFFramework.hpp",
          # WP-B: the standard event types and the push model, written for WaveForge
          "framework/idl/CF_StandardEvent.idl", "framework/idl/CosEventComm.idl")
LIBRARY = ("framework/CMakeLists.txt", "framework/include/wf_sca/Framework.hpp", "framework/src/Framework.cpp",
           "framework/src/framework_tables.cpp",
           # WP-A: the static application component factories
           "framework/include/wf_sca/ComponentFactory.hpp", "framework/src/ComponentFactory.cpp",
           # WP-E: file services and the domain profile as a read-only file system
           "framework/include/wf_sca/FileServices.hpp", "framework/src/FileServices.cpp",
           "framework/src/framework_files.cpp",
           # WP-B: events and logging
           "framework/include/wf_sca/Events.hpp", "framework/src/Events.cpp",
           # WP-D: the deployment plan checks of create() and the deployment plan verifier
           "framework/include/wf_sca/DeploymentPlan.hpp", "framework/src/DeploymentPlan.cpp",
           "framework/src/deployment_plan_tables.cpp", "framework/tests/plan_dump.cpp",
           "framework/tests/verify_deployment_plan.py",
           # B1: the life cycle through the per-component adapters
           "framework/include/wf_sca/AdapterControl.hpp", "framework/include/wf_sca/ProcessAdapters.hpp",
           "framework/src/framework_adapters.cpp",
           # WP-F: the life cycle of components in other processes (stubs when there are none)
           "framework/include/wf_sca/RemoteControl.hpp", "framework/src/remote_control.cpp",
           # SCA-REST: event-channel connections of the SAD and DCDs (SCA88, SCA89)
           "framework/include/wf_sca/EventConnections.hpp", "framework/src/EventConnections.cpp",
           # SCA-REST: the platform devices of the DCDs deployed with execute parameters (SCA442)
           "framework/include/wf_sca/PlatformDeployment.hpp", "framework/src/PlatformDeployment.cpp",
           # SCA-REST: the platform component factory of the DCD (SCA449, SCA438, SCA416)
           "framework/include/wf_sca/PlatformComponentFactory.hpp", "framework/src/PlatformComponentFactory.cpp",
           # WINNF-TIME2: TS-3004-aligned time service queries (header only)
           "framework/include/wf_sca/TimeService.hpp",
           # SCA-FINAL (S-06): the DCD's domainmanager, resolved as an initial reference
           "framework/include/wf_sca/DomainRegistration.hpp", "framework/src/DomainRegistration.cpp",
           # SCA-LAST: stack size and priority as deployment options (SCA75, SCA226, SCA287)
           "framework/include/wf_sca/ExecOptions.hpp", "framework/src/ExecOptions.cpp")
DEMO = ("framework/demo/sca_demo.cpp", "framework/demo/sca_demo_factories.inc",
        "framework/demo/sca_demo_files.inc",   # WP-E
        "framework/demo/sca_demo_events.inc",  # WP-B
        "framework/demo/sca_demo_plan.inc",    # WP-D
        "framework/demo/sca_demo_lifecycle.inc",   # B1
        "framework/demo/sca_demo_screst.inc",   # SCA-REST: event-channel connections
        "framework/demo/sca_demo_time.inc",     # WINNF-TIME2: the time service steps
        "framework/demo/sca_demo_ports.inc",    # FIX-SCA S-08: a connection made at run time
        "framework/demo/sca_demo_tests.inc",    # FIX-SCA S-09: the tests the model declares
        "framework/demo/sca_demo_domain.inc",   # SCA-FINAL (S-06): registration through the DCD
        "framework/demo/sca_demo_scalast.inc")  # SCA-LAST: stack size / priority, the users capacity
# WP-F: a Linux process on the build machine plus an RTOS-simulator process with components:
# the control-link proxies and sca_split_demo.
SPLIT = ("framework/include/wf_sca/RemoteResource.hpp", "framework/src/RemoteResource.cpp",
         "framework/demo/sca_split_demo.cpp")


def has_split_demo(ir: dict) -> bool:
    """WP-F: the deployment gets sca_split_demo (see wf.generators.sca.framework.split)."""
    procs = ir["processes"]
    return (any(p["kind"] == "linux" and p["execution"] == "native_process" for p in procs)
            and any(p["kind"] == "rtos" and p["execution"] == "freertos_posix_sim" and p["instances"] for p in procs))

_IR: dict[tuple[str, str], dict] = {}
_PLAN: dict[tuple[str, str], dict[str, str]] = {}


def models() -> list[tuple[str, Path, str]]:
    """(label, model, deployment) of every example deployment the facade is tested with."""
    cases = [(f"ref_waveform-{d}", REF_MODEL, d) for d in REF_DEPLOYMENTS]
    if SHOWCASE_MODEL.is_file():
        doc = json.loads(SHOWCASE_MODEL.read_text(encoding="utf-8"))
        deployments = doc.get("deployments", [])
        names = [d.get("id") or d.get("name") for d in deployments] if isinstance(deployments, list) else list(deployments)
        cases += [(f"sca_showcase-{d}", SHOWCASE_MODEL, d) for d in names if d]
    return cases


CASES = models()
CASE_IDS = [c[0] for c in CASES]


def load_ir(model: Path, deployment: str) -> dict:
    key = (str(model), deployment)
    if key not in _IR:
        ir, diags = compiler.compile_file(model, deployment)
        assert ir is not None, [d.format() for d in diags.items]
        _IR[key] = ir
    return copy.deepcopy(_IR[key])


def plan_files(model: Path, deployment: str, fresh: bool = False) -> dict[str, str]:
    """Every file of the SCA backend for one deployment: path below gen/sca/ -> content."""
    key = (str(model), deployment)
    if fresh or key not in _PLAN:
        files: dict[str, str] = {}
        ir = load_ir(model, deployment)
        try:
            artifacts = sca.plan(ir)
        except Exception as exc:   # noqa: BLE001 - the reason is reported, whatever it is
            if model == REF_MODEL:
                raise
            # The facade cannot be looked at when the adapter layer of the backend does not plan
            # this model. That failure belongs to tests/sca; here it is a skip with the reason.
            pytest.skip(f"the SCA backend cannot plan {model.parent.name} ({deployment}) yet: {exc!r}")
        for art in artifacts:
            assert art.path.startswith("gen/sca/"), art.path
            assert art.path not in files, f"duplicate artifact {art.path}"
            assert art.ownership == "generated"
            files[art.path[len("gen/sca/"):]] = art.content
        if fresh:
            return files
        _PLAN[key] = files
    return dict(_PLAN[key])


def facade_alone(model: Path, deployment: str) -> dict[str, str]:
    """The facade's files planned without the adapter layer's artifacts (no SAD, no backend IDL)."""
    from wf.generators.sca.common import View
    arts = framework.plan(View(load_ir(model, deployment)), [])
    return {a.path[len("gen/sca/"):]: a.content for a in arts}


def facade_files(files: dict[str, str]) -> dict[str, str]:
    """The files the framework sub-package owns (framework/** and the DPD, DMD, PDD and ADD)."""
    return {rel: text for rel, text in files.items() if framework.owns("gen/sca/" + rel)}


def by_suffix(files: dict[str, str], suffix: str) -> dict[str, str]:
    return {rel: text for rel, text in files.items() if rel.endswith(suffix)}


def write_tree(files: dict[str, str], root: Path) -> Path:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def dtd_text(path: Path) -> str:
    """A DTD file as text, without the page header and footer lines that the third-party copy
    carries (they are not DTD syntax); the official text has none. Same rule as tests/sca."""
    keep = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"\s*\S+\.4\.1\.dtd\s+UNCLASSIFIED", line) or re.match(r"\s*(Distribution Statement|UNCLASSIFIED)", line):
            continue
        keep.append(line)
    return "\n".join(keep) + "\n"


def dtd_dir() -> Path | None:
    """Directory with the SCA 4.1 DTD files (`*.4.1.dtd`), when one is available on this machine.

    WF_SCA_OFFICIAL_DIR names the official one, WF_SCA_DTD_DIR any (the variables tests/sca uses;
    WF_SCA41_DTD_DIR is read too); otherwise the official DTD text in third_party/sca41-official/dtd,
    the third-party copy in third_party/sca41/dtd, or a clone of Geontech/sca-jtnc next to the
    repository is used, in that order.
    The files are not part of WaveForge.
    """
    candidates = []
    if os.environ.get("WF_SCA_OFFICIAL_DIR"):
        official = Path(os.environ["WF_SCA_OFFICIAL_DIR"])
        candidates += [official / "dtd", official]
    candidates += [Path(os.environ[name]) for name in ("WF_SCA_DTD_DIR", "WF_SCA41_DTD_DIR") if os.environ.get(name)]
    # The official DTD text reconstructed by third_party/import_sca41_official.sh, then the
    # third-party copy of third_party/fetch_sca41_reference.sh (both git-ignored).
    candidates.append(REPO / "third_party" / "sca41-official" / "dtd")
    candidates.append(REPO / "third_party" / "sca41" / "dtd")
    candidates.append(REPO.parent / "geontech" / "sca-jtnc" / "xml" / "dtd")
    candidates.append(REPO.parent / "sca-jtnc" / "xml" / "dtd")
    for path in candidates:
        if (path / "devicepkg.4.1.dtd").is_file():
            return path
    return None


def need_build_tools() -> None:
    for tool in ("cmake", "ninja", "cc", "c++"):
        if shutil.which(tool) is None:
            pytest.skip(f"'{tool}' is not installed")
    if not (RUNTIME / "BUILD_READY").is_file():
        pytest.skip("the runtime is not ready (runtime/BUILD_READY is missing)")
    if not (RUNTIME / "SCA_API_READY").is_file():
        pytest.skip("the runtime has no SCA control interface yet (runtime/SCA_API_READY is missing)")


def wf(*args, timeout: int = 900) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(REPO / "host"))
    return subprocess.run([sys.executable, "-m", "wf", *[str(a) for a in args]], cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=timeout)


def build_demo(tmp: Path, model: Path, deployment: str, strict: bool = True) -> dict:
    """wf generate (native + sca) with a copy of the example's user code, wf build; locate sca_demo."""
    need_build_tools()
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(model.parent / "user", user)
    proc = wf("generate", model, "--deployment", deployment, "--out", out, "--user-dir", user,
              "--backends", "native,sca")
    assert proc.returncode == 0, f"wf generate failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}"
    proc = wf("build", out, *(["--strict"] if strict else []))
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    found = sorted((out / "build").rglob("sca_demo"))
    found = [p for p in found if p.is_file() and os.access(p, os.X_OK)]
    assert len(found) == 1, f"expected one sca_demo below {out / 'build'}, found {found}"
    return {"out": out, "exe": found[0], "strict": strict, "build": out / "build"}


def run_demo(exe: Path, *args: str, timeout: int = 120) -> tuple[int, list[str], dict]:
    """Run sca_demo. Returns (exit code, output lines, the SCA_DEMO_RESULT object)."""
    proc = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=timeout, cwd=exe.parent)
    lines = (proc.stdout + proc.stderr).splitlines()
    results = [line for line in lines if line.startswith("SCA_DEMO_RESULT ")]
    assert len(results) == 1, "sca_demo must print exactly one SCA_DEMO_RESULT line:\n" + "\n".join(lines[-40:])
    return proc.returncode, lines, json.loads(results[0][len("SCA_DEMO_RESULT "):])


def steps(lines: list[str]) -> list[tuple[int, str, bool]]:
    """The step lines `[ n] title ... OK|FAILED` as (number, title, ok)."""
    found = []
    for line in lines:
        if line.startswith("[") and "]" in line[:5] and (line.endswith(" OK") or line.endswith(" FAILED")):
            number = int(line[1:line.index("]")])
            ok = line.endswith(" OK")
            title = line[line.index("]") + 1:line.rindex(" OK" if ok else " FAILED")].strip()
            found.append((number, title, ok))
    return found
