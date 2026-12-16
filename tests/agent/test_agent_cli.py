"""`wf agent ...` commands, and the guarantee that the layer is off and unloaded by default."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from agent_support import REF, conn_of, load

import wf
from wf import cli

HOST = Path(wf.__file__).resolve().parents[1]
WF_DIR = Path(wf.__file__).resolve().parent


def run_cli(*args: str, env_extra: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WF_AGENT_", "ANTHROPIC_", "OPENAI_"))}
    env["PYTHONPATH"] = str(HOST) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "wf", *args], capture_output=True, text=True, timeout=120,
                          env=env, cwd=str(cwd) if cwd else None, check=False)


# -- off by default ---------------------------------------------------------------------------
def test_nothing_outside_the_agent_package_imports_it() -> None:
    # service.py is the Studio's local service: it imports the layer lazily, after the user switches AI on.
    allowed = {WF_DIR / "commands" / "agent.py", WF_DIR / "commands" / "mcp.py", WF_DIR / "service.py"}
    offenders = []
    for path in WF_DIR.rglob("*.py"):
        if WF_DIR / "agent" in path.parents:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                names = [base] + [f"{base}.{a.name}" for a in node.names]
                if node.level and (base == "agent" or base.startswith("agent.") or any(a.name == "agent" for a in node.names)):
                    names.append("wf.agent")
            if any(n == "wf.agent" or n.startswith("wf.agent.") or n == "mcp" or n.startswith("mcp.") for n in names):
                if path not in allowed:
                    offenders.append(str(path.relative_to(WF_DIR)))
    assert offenders == []
    # The two command modules may import the layer, but only inside a command function.
    for path in allowed:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                text = ast.unparse(node)
                assert "wf.agent" not in text and "mcp" not in text.replace("commands.mcp", ""), (path.name, text)


def test_other_commands_do_not_load_the_agent_layer_or_a_provider(project: Path) -> None:
    probe = (
        "import sys\n"
        "from wf import cli\n"
        f"code = cli.main(['validate', {str(project)!r}, '--deployment', 'zcu102'])\n"
        "cli.build_parser()\n"
        "loaded = sorted(m for m in sys.modules if m == 'wf.agent' or m.startswith('wf.agent.') or m == 'mcp' "
        "or m.startswith('mcp.') or m in ('anthropic', 'openai', 'httpx'))\n"
        "print('LOADED', loaded, 'CODE', code)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("WF_AGENT_")}
    env["PYTHONPATH"] = str(HOST)
    env["WF_AGENT_PROVIDER"] = "anthropic"          # even with a provider named, other commands stay clear of it
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60, env=env, check=True)
    assert "LOADED [] CODE 0" in out.stdout
    assert not (project.parent / ".wf").exists()


# -- check / rules / manifest ----------------------------------------------------------------------
def test_check_on_the_reference_model(project: Path) -> None:
    out = run_cli("agent", "check", str(project), "--deployment", "zcu102", "--no-cppcheck")
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0].startswith("WARNING A-ARCH-09  board:zcu102")
    assert any(line.startswith("NOTE    A-ARCH-03  connection:c_app_mac") for line in lines)
    assert lines[-1] == "0 error(s), 1 warning(s), 5 note(s)"
    assert run_cli("agent", "check", str(project), "--deployment", "zcu102", "--no-cppcheck", "--strict").returncode == 2
    assert sorted(p.name for p in project.parent.iterdir()) == ["model.json"], "check writes nothing"

    as_json = run_cli("agent", "check", str(project), "--deployment", "zcu102", "--scope", "architecture", "--json")
    report = json.loads(as_json.stdout)
    assert report["summary"] == {"errors": 0, "warnings": 1, "infos": 5,
                                 "by_rule": {"A-ARCH-03": 3, "A-ARCH-06": 1, "A-ARCH-09": 2}}
    for finding in report["findings"]:
        assert set(finding) == {"rule_id", "severity", "subject", "message", "evidence", "suggestion"}


def test_check_exit_codes(project: Path, tmp_path: Path, capsys) -> None:
    model = load(project)
    next(b for b in model["deployments"][3]["bindings"] if b["connection"] == "c_app_mac")["transport"] = "rpmsg"
    project.write_text(json.dumps(model), encoding="utf-8")
    assert cli.main(["agent", "check", str(project), "--deployment", "zcu102", "--no-cppcheck"]) == 2
    out = capsys.readouterr().out
    assert "E-LINK-01" in out and "A-ARCH-01" in out       # the compiler's verdict and the analyser's explanation
    assert cli.main(["agent", "check", str(tmp_path / "absent.json")]) == 2
    user = project.parent / "user" / "MacScheduler"
    user.mkdir(parents=True)
    (user / "MacScheduler_linux_c.c").write_text(
        "void MacScheduler_on_from_app(MacScheduler *s, const Pdu *msg) { s->p = malloc(8); (void)msg; }\n", encoding="utf-8")
    project.write_text(REF.read_text(encoding="utf-8"), encoding="utf-8")
    assert cli.main(["agent", "check", str(project), "--deployment", "host_linux", "--scope", "code", "--no-cppcheck"]) == 2
    assert "A-CODE-01" in capsys.readouterr().out


def test_rules_table(capsys) -> None:
    assert cli.main(["agent", "rules"]) == 0
    out = capsys.readouterr().out
    for n in range(1, 14):
        assert f"A-ARCH-{n:02d}" in out
    for n in range(1, 10):
        assert f"A-CODE-{n:02d}" in out
    assert "E-LINK-01" not in out
    assert cli.main(["agent", "rules", "--all", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {"A-ARCH-01", "A-CODE-09", "E-LINK-01", "I-QUAL-01"} <= {r["rule_id"] for r in rows}
    assert all(r["severity"] in ("error", "warning", "info") and r["rationale"] for r in rows)


def test_manifest_command_verifies(capsys) -> None:
    assert cli.main(["agent", "manifest"]) == 0
    out = capsys.readouterr().out
    assert "manifest matches" in out and "apply_proposal" in out
    assert cli.main(["agent", "manifest", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["problems"] == [] and len(doc["tools"]) == 34   # PMR hook (REQ-07): set_cpp_memory


# -- kernel from the command line ----------------------------------------------------------------
def test_propose_show_and_apply_need_explicit_approval(project: Path, capsys) -> None:
    model = str(project)
    assert cli.main(["agent", "tools", model]) == 0
    listing = capsys.readouterr().out
    assert "connect_ports" in listing and "apply_proposal" not in listing
    assert cli.main(["agent", "tools", model, "--all"]) == 0             # listed for documentation only
    assert "apply_proposal" in capsys.readouterr().out
    with pytest.raises(SystemExit):                                       # the old switch is gone
        cli.main(["agent", "call", model, "validate", "{}", "--allow-apply"])
    capsys.readouterr()

    assert cli.main(["agent", "call", model, "set_connection_qos", '{"connection_id": "c_app_mac", "queue_depth": 128}']) == 0
    pid = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["agent", "proposals", model]) == 0
    assert pid in capsys.readouterr().out
    assert cli.main(["agent", "show", model, pid]) == 0
    shown = capsys.readouterr().out
    assert '"queue_depth": 128' in shown and "new errors: 0" in shown

    before = project.read_bytes()
    assert cli.main(["agent", "apply", model, pid]) == 2                       # no --approve
    assert "--approve" in capsys.readouterr().err
    for extra in ([], ["--approve"]):                                          # `call` is never a way to apply
        assert cli.main(["agent", "call", model, "apply_proposal", json.dumps({"id": pid, "approved_by": "x"}), *extra]) == 2
        assert "wf agent apply" in capsys.readouterr().err
    assert cli.main(["agent", "call", model, "generate", '{"deployment": "host_linux"}']) == 2    # a job needs --approve
    assert "unknown_tool" in capsys.readouterr().err
    assert project.read_bytes() == before and not (project.parent / "out").exists()

    assert cli.main(["agent", "apply", model, pid, "--approve", "--by", "Reviewer"]) == 0
    assert "approved by Reviewer on the command line" in capsys.readouterr().out
    audit = [json.loads(line) for line in (project.parent / ".wf" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    applied = [r for r in audit if r["tool"] == "apply_proposal" and r["ok"]]
    assert len(applied) == 1 and applied[0]["approval_source"] == "cli" and applied[0]["approved_by"] == "Reviewer"
    assert conn_of(load(project), "c_app_mac")["queue_depth"] == 128
    assert cli.main(["agent", "apply", model, pid, "--approve"]) == 2          # already applied
    assert cli.main(["agent", "show", model, "p00000000dead"]) == 2
    assert cli.main(["agent", "call", model, "validate", "{not json"]) == 2
    capsys.readouterr()


def test_ask_from_the_command_line(project: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    assert cli.main(["agent", "ask", str(project), "validate", "--deployment", "host_linux"]) == 0
    assert capsys.readouterr().out.startswith("Validation passed: 0 error(s)")
    assert cli.main(["agent", "ask", str(project), "what should I look at before a hardware build of this design?"]) == 0
    assert "The assistant is off" in capsys.readouterr().out

    script = tmp_path / "script.json"
    script.write_text(json.dumps([
        {"tool_calls": [{"name": "set_connection_qos", "input": {"connection_id": "c_app_mac", "deadline_us": 2000}},
                        {"name": "apply_proposal", "input": {"id": "p000000000000", "approved_by": "me"}}]},
        {"text": "Proposed a deadline on c_app_mac."}]), encoding="utf-8")
    monkeypatch.setenv("WF_AGENT_PROVIDER", "mock")
    monkeypatch.setenv("WF_AGENT_MOCK_SCRIPT", str(script))
    before = project.read_bytes()
    assert cli.main(["agent", "ask", str(project), "what should I look at before a hardware build of this design?",
                     "--json", "--max-steps", "4"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "assistant" and result["budgets"]["max_steps"] == 4
    assert len(result["pending_proposals"]) == 1 and [c["tool"] for c in result["refused_calls"]] == ["apply_proposal"]
    assert project.read_bytes() == before
    assert cli.main(["agent", "ask", str(project), "a long free-form question that the router will not match at all",
                     "--max-steps", "0"]) == 2
    capsys.readouterr()
