"""Shared fixtures for the agent-layer tests.

Every test works on a copy of the reference model in a temporary project directory; nothing is
written under examples/. Provider configuration is removed from the environment so that no test
can reach a network by accident.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from wf.paths import repo_root

REF = repo_root() / "examples" / "ref_waveform" / "model.json"

AGENT_ENV = ("WF_AGENT_PROVIDER", "WF_AGENT_MODEL", "WF_AGENT_BASE_URL", "WF_AGENT_EFFORT", "WF_AGENT_FALLBACKS",
             "WF_AGENT_MOCK_SCRIPT", "WF_AGENT_MAX_STEPS", "WF_AGENT_MAX_INPUT_TOKENS", "WF_AGENT_MAX_OUTPUT_TOKENS",
             "WF_AGENT_STEP_OUTPUT_TOKENS", "WF_AGENT_WALL_TIME_S", "WF_AGENT_MAX_TOOL_RESULT_BYTES",
             "WF_AGENT_MAX_TOOL_CALLS", "WF_AGENT_REPAIR_ROUNDS", "WF_AGENT_SHARE_SOURCE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
             "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "WF_AGENT_PROMPT_CACHE", "WF_AGENT_HTTP_RETRIES")


@pytest.fixture(autouse=True)
def _no_provider_env(monkeypatch):
    for name in AGENT_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def ref() -> dict:
    """The reference model as a dict (a fresh copy per test)."""
    return json.loads(REF.read_text(encoding="utf-8"))


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    """A temporary project holding a copy of the reference model; returns the model path."""
    root = tmp_path / "proj"
    root.mkdir()
    shutil.copyfile(REF, root / "model.json")
    return root / "model.json"


@pytest.fixture()
def library(tmp_path: Path, ref: dict) -> Path:
    """A one-component library directory that does not depend on the repository's library."""
    lib = tmp_path / "library"
    lib.mkdir()
    sink = {
        "library_version": "1", "title": "Probe sink", "summary": "Counts the PDUs it receives.",
        "tags": ["sink", "probe"],
        "messages": [m for m in ref["messages"] if m["id"] == "Pdu"],
        "interfaces": [i for i in ref["interfaces"] if i["id"] == "PduPush"],
        "component": {
            "id": "ProbeSink", "kind": "application", "description": "Counts PDUs.",
            "ports": [{"id": "input", "direction": "provides", "interface": "PduPush"}],
            "properties": [{"id": "seen", "type": "u32", "default": 0, "access": "readonly"}],
            "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c",
                                 "memory_profile": "STATIC_ONLY",
                                 "contexts": [{"id": "main", "priority": 10, "stack_bytes": 65536}],
                                 "timers": [], "handlers": [{"port": "input", "context": "main"}]}],
        },
    }
    (lib / "probe_sink.json").write_text(json.dumps(sink, indent=1), encoding="utf-8")
    return lib


@pytest.fixture()
def make_kernel(project: Path, library: Path):
    """Factory for a kernel on the temporary project, with the isolated library."""
    from wf.agent.tools import ToolKernel

    def factory(**kwargs):
        kwargs.setdefault("library_dirs", [library])
        kwargs.setdefault("cppcheck", "off")
        if kwargs.get("allow_apply"):
            # What the command line passes after --approve; tests that check the rule pass approval_source=None.
            kwargs.setdefault("approval_source", "cli")
        elif kwargs.get("approval_source", "") is None:
            del kwargs["approval_source"]
        return ToolKernel(project, **kwargs)
    return factory


@pytest.fixture()
def kernel(make_kernel):
    return make_kernel()
