"""F-27 of review 01: the memory ledger states the depth rule of remote links and the run statistics."""
from __future__ import annotations

from wf import compiler
from wf.generators import docs
from wf.paths import repo_root

REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"


def memory_md(deployment: str) -> str:
    ir, diags = compiler.compile_file(REF_MODEL, deployment)
    assert ir is not None, [d.format() for d in diags.items]
    return next(a.content for a in docs.plan(ir) if a.path.endswith("/memory.md"))


def section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end < 0 else text[start:end]


def test_split_ledger_states_the_three_stage_depth_rule_and_the_stats():
    part = section(memory_md("host_split"), "## Queue depth and run statistics")
    assert "three stages" in part and "three times `queue_depth`" in part
    assert "`c_app_mac` (depth 64)" in part
    for word in ("`sent`", "`delivered`", "`dropped`", "`full`"):
        assert word in part


def test_single_process_ledger_has_no_remote_depth_rule():
    part = section(memory_md("host_linux"), "## Queue depth and run statistics")
    assert "three stages" not in part
    assert "`sent`" in part and "`full`" in part
