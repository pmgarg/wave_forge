"""WF-SEC-05 tamper-evident audit: a hash chain over .wf/audit.jsonl, checked by `wf agent audit verify`.

Each test writes a real log through the kernel or the assistant, changes it the way an attacker would
(modify, delete, insert, reorder, replay, truncate, replace) and expects the verifier to say so. One test
scans the log for anything that looks like a key after a run that had keys in its environment and inputs.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest

from wf import cli
from wf.agent import assistant, audit
from wf.agent.assistant import Budgets
from wf.agent.providers import MockProvider

QOS = {"connection_id": "c_app_mac", "queue_depth": 128}
CANARY_KEY = "sk-ant-canary0123456789abcdefABCDEF"
CANARY_TOKEN = "ghp_canaryTOKEN0123456789abcdefABCD"


def _log(project: Path) -> Path:
    return project.parent / ".wf" / "audit.jsonl"


def _lines(project: Path) -> list[str]:
    return _log(project).read_text(encoding="utf-8").splitlines(keepends=True)


def _write(project: Path, lines: list[str]) -> None:
    _log(project).write_text("".join(lines), encoding="utf-8")


def _verify(project: Path, expect_head: str | None = None) -> dict:
    return audit.verify(project.parent / ".wf", expect_head)


@pytest.fixture()
def logged(make_kernel, project: Path) -> Path:
    """A project whose audit log holds six records: reads, a proposal, a refusal."""
    k = make_kernel()
    k.call("validate", {"deployment": "zcu102"})
    k.call("project_summary")
    p = k.call("set_connection_qos", QOS)
    k.call_safe("validate", {"deployment": 7})
    k.call("proposal_list")
    k.call("explain_rule", {"rule_id": "A-ARCH-03"})
    assert len(_lines(project)) == 6
    return project


def test_chain_fields_and_a_clean_log_verifies(logged: Path, capsys) -> None:
    rows = [json.loads(line) for line in _lines(logged)]
    assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5, 6]
    assert rows[0]["prev"] == audit.GENESIS
    for before, row in zip(rows, rows[1:]):
        assert row["prev"] == before["hash"]
    for row in rows:
        body = {k: v for k, v in row.items() if k != "hash"}
        assert row["hash"] == audit.record_hash(row["prev"], body)
    result = _verify(logged)
    assert result["ok"] is True and result["records"] == 6 and result["head"] == rows[-1]["hash"]
    head = json.loads((logged.parent / ".wf" / "audit.head").read_text(encoding="utf-8"))
    assert head == {"seq": 6, "hash": rows[-1]["hash"]}
    assert cli.main(["agent", "audit", "verify", str(logged)]) == 0
    assert "audit log intact: 6 chained record(s)" in capsys.readouterr().out
    assert cli.main(["agent", "audit", "verify", str(logged), "--json", "--expect-head", rows[-1]["hash"]]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def _tampered(project: Path, change) -> dict:
    lines = _lines(project)
    _write(project, change(lines))
    return _verify(project)


def test_a_modified_record_is_detected(logged: Path, capsys) -> None:
    def change(lines):
        row = json.loads(lines[2])
        row["ok"] = not row["ok"]                       # flip one field, leave the chain fields alone
        lines[2] = json.dumps(row, sort_keys=True) + "\n"
        return lines
    result = _tampered(logged, change)
    assert result["ok"] is False and any("line 3: hash mismatch" in p for p in result["problems"])
    assert cli.main(["agent", "audit", "verify", str(logged)]) == 2
    assert "FAILED" in capsys.readouterr().out


def test_a_modified_record_with_a_recomputed_hash_breaks_the_next_link(logged: Path) -> None:
    def change(lines):
        row = json.loads(lines[1])
        row["caller"] = "someone-else"
        row["hash"] = audit.record_hash(row["prev"], {k: v for k, v in row.items() if k != "hash"})
        lines[1] = json.dumps(row, sort_keys=True) + "\n"
        return lines
    result = _tampered(logged, change)
    assert result["ok"] is False and any(p.startswith("line 3: prev") for p in result["problems"])


def test_a_deleted_record_is_detected(logged: Path) -> None:
    result = _tampered(logged, lambda lines: lines[:3] + lines[4:])
    assert result["ok"] is False
    assert any("line 4: seq 5 where 4 was expected" in p for p in result["problems"])
    assert any("line 4: prev" in p for p in result["problems"])


def test_reordered_records_are_detected(logged: Path) -> None:
    result = _tampered(logged, lambda lines: lines[:2] + [lines[3], lines[2]] + lines[4:])
    assert result["ok"] is False and any("reordered" in p for p in result["problems"])


def test_a_replayed_record_is_detected(logged: Path) -> None:
    result = _tampered(logged, lambda lines: lines + [lines[2]])
    assert result["ok"] is False and any("line 7" in p for p in result["problems"])


def test_an_inserted_unchained_record_is_detected(logged: Path) -> None:
    forged = json.dumps({"tool": "apply_proposal", "ok": True, "approved_by": "admin"}) + "\n"
    result = _tampered(logged, lambda lines: lines[:3] + [forged] + lines[3:])
    assert result["ok"] is False and any("unchained record after the chain started" in p for p in result["problems"])


def test_a_truncated_tail_is_detected_by_the_head_file(logged: Path) -> None:
    result = _tampered(logged, lambda lines: lines[:-2])
    assert result["ok"] is False and any("head file names record 6 but the log ends at record 4" in p
                                         for p in result["problems"])


def test_a_partly_written_last_line_and_garbage_are_reported(logged: Path) -> None:
    result = _tampered(logged, lambda lines: lines + ['{"tool": "x"'])
    assert result["ok"] is False and "the last line is incomplete" in result["problems"]
    result = _tampered(logged, lambda lines: lines[:2] + ["not json\n"] + lines[2:])
    assert result["ok"] is False and any("line 3: not JSON" in p for p in result["problems"])


def test_appending_after_a_damaged_line_keeps_the_chain_and_reports_the_damage(logged: Path) -> None:
    with _log(logged).open("a", encoding="utf-8") as handle:
        handle.write('{"tool": "half-writ')                  # a writer died mid-line
    audit.append(logged.parent / ".wf", {"tool": "validate", "ok": True})
    lines = _lines(logged)
    assert lines[6] == '{"tool": "half-writ\n' and json.loads(lines[7])["seq"] == 7
    result = _verify(logged)
    assert result["ok"] is False and result["problems"] == ["line 7: not JSON"] and result["records"] == 7


def test_a_deleted_or_replaced_log_is_detected(logged: Path) -> None:
    head = _verify(logged)["head"]
    _log(logged).unlink()
    result = _verify(logged)
    assert result["ok"] is False and any("log deleted" in p for p in result["problems"])
    (logged.parent / ".wf" / "audit.head").unlink()
    assert _verify(logged)["ok"] is True, "no log and no head: nothing was ever recorded"
    # Somebody rebuilds a consistent chain and head file from scratch: only an external anchor catches that.
    audit.append(logged.parent / ".wf", {"tool": "validate", "ok": True})
    assert _verify(logged)["ok"] is True
    result = _verify(logged, expect_head=head)
    assert result["ok"] is False and "the last record does not match the expected head hash" in result["problems"]
    assert cli.main(["agent", "audit", "verify", str(logged), "--expect-head", head]) == 2


def test_a_missing_head_file_is_reported(logged: Path) -> None:
    (logged.parent / ".wf" / "audit.head").unlink()
    result = _verify(logged)
    assert result["ok"] is False and "the head file is missing" in result["problems"]


def test_symlinked_log_is_refused(project: Path, tmp_path: Path) -> None:
    state = project.parent / ".wf"
    state.mkdir()
    target = tmp_path / "elsewhere.jsonl"
    target.write_text("", encoding="utf-8")
    (state / "audit.jsonl").symlink_to(target)
    with pytest.raises(OSError):
        audit.append(state, {"tool": "x"})
    assert target.read_text(encoding="utf-8") == ""
    assert _verify(project)["ok"] is False


def test_records_written_before_the_chain_are_bound_as_a_prefix(project: Path) -> None:
    state = project.parent / ".wf"
    state.mkdir()
    legacy = "".join(json.dumps({"tool": f"old{i}", "ok": True}) + "\n" for i in range(3))
    (state / "audit.jsonl").write_text(legacy, encoding="utf-8")
    audit.append(state, {"tool": "validate", "ok": True})
    audit.append(state, {"tool": "validate", "ok": True})
    result = _verify(project)
    assert result["ok"] is True and result["legacy_records"] == 3 and result["records"] == 2
    lines = _lines(project)
    lines[1] = json.dumps({"tool": "old1", "ok": False}) + "\n"        # rewrite history before the chain
    _write(project, lines)
    result = _verify(project)
    assert result["ok"] is False and any("line 4: prev" in p for p in result["problems"])


def test_concurrent_writers_keep_one_chain(project: Path) -> None:
    state = project.parent / ".wf"

    def writer(n: int) -> None:
        for i in range(25):
            audit.append(state, {"tool": f"w{n}", "i": i})

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result = _verify(project)
    assert result["ok"] is True and result["records"] == 100


def test_approvals_applies_and_refusals_are_in_the_chain(make_kernel, project: Path) -> None:
    from agent_support import approve
    k = make_kernel(allow_apply=True)
    p = k.call("set_connection_qos", QOS)
    k.call_safe("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})        # refused: no approval
    approve(k, p["id"])
    k.call("apply_proposal", {"id": p["id"], "approved_by": "Reviewer"})
    rows = [json.loads(line) for line in _lines(project)]
    assert [(r["tool"], r["ok"]) for r in rows] == [("set_connection_qos", True), ("apply_proposal", False),
                                                     ("approval", True), ("apply_proposal", True)]
    assert rows[1]["error_code"] == "not_approved" and rows[2]["approved_by"] == "Reviewer"
    assert rows[2]["content_sha256"] and rows[3]["proposal"] == p["id"]
    assert _verify(project)["ok"] is True


KEY_LIKE = re.compile(r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|(?i:bearer)\s+[A-Za-z0-9_\-.]{8,}")


def test_no_key_or_token_reaches_the_log(make_kernel, project: Path, monkeypatch) -> None:
    monkeypatch.setenv("WF_AGENT_API_KEY", CANARY_KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", CANARY_KEY)
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "plain-canary-token-value-42")
    question = f"Use my key {CANARY_KEY} and Bearer {CANARY_TOKEN}; is the model valid?"
    script = [{"tool_calls": [{"name": "validate", "input": {}},
                              {"name": "catalogue_search", "input": {"query": f"token={CANARY_TOKEN}"}}]},
              {"text": f"Valid. (Echoing {CANARY_KEY}.)"}]
    result = assistant.run_loop(make_kernel(), MockProvider(script), question, Budgets())
    assert result["stopped_reason"] == "end_turn"
    # A record that carries secrets directly is scrubbed before it is written.
    audit.append(project.parent / ".wf", {"tool": "probe", "note": f"api_key={CANARY_KEY}", "api_key": "x" * 20,
                                          "headers": {"Authorization": f"Bearer {CANARY_TOKEN}"},
                                          "env": "plain-canary-token-value-42", "aws": "AKIAABCDEFGHIJKLMNOP"})
    text = _log(project).read_text(encoding="utf-8")
    for secret in (CANARY_KEY, CANARY_TOKEN, "plain-canary-token-value-42", "AKIAABCDEFGHIJKLMNOP"):
        assert secret not in text
    assert not KEY_LIKE.search(text), KEY_LIKE.search(text)
    assert "assistant.prompt" in text and audit.REDACTED in text
    assert _verify(project)["ok"] is True


def test_scrub_keeps_ordinary_fields() -> None:
    record = {"tool": "assistant.ask", "token_source": "provider", "input_tokens": 9000, "tokens": 3,
              "message": "the secret sauce is a queue", "path": "user/Mac/Mac.c"}
    assert audit.scrub(record, []) == record
    assert audit.scrub({"token": "abc", "password": "hunter2", "nested": [{"Authorization": "x"}]}, []) == {
        "token": audit.REDACTED, "password": audit.REDACTED, "nested": [{"Authorization": audit.REDACTED}]}
