"""MCP front end: round trips with the SDK client, in process and over stdio."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the mcp Python SDK is not installed")
anyio = pytest.importorskip("anyio")

from mcp import Client, StdioServerParameters  # noqa: E402

from wf.agent import mcp_server, tools  # noqa: E402


def run(coro_fn, *args):
    return anyio.run(coro_fn, *args)


def error_of(result) -> dict:
    """An error result has no structured content (it would not match the output schema); the detail is JSON text."""
    assert result.is_error is True and result.structured_content is None
    return json.loads(result.content[0].text)["error"]


def test_in_process_round_trip_default_exposure(kernel, project: Path) -> None:
    before = project.read_bytes()

    async def session():
        async with Client(mcp_server.build_server(kernel)) as client:
            listed = (await client.list_tools()).tools
            validate = await client.call_tool("validate", {"deployment": "zcu102"})
            connect = await client.call_tool("connect_ports", {"from": "mac.to_phy", "to": "phy.tx"})
            apply = await client.call_tool("apply_proposal", {"id": connect.structured_content["id"], "approved_by": "x"})
            bad = await client.call_tool("validate", {"deployment": 12})
            return listed, validate, connect, apply, bad

    listed, validate, connect, apply, bad = run(session)
    by_name = {t.name: t for t in listed}
    assert set(by_name) == set(kernel.tools)
    assert not {"apply_proposal", "generate", "build", "run"} & set(by_name)
    for t in listed:
        assert t.input_schema["type"] == "object" and t.output_schema["type"] == "object"
        assert t.annotations.open_world_hint is False and t.annotations.destructive_hint is False
    assert by_name["validate"].annotations.read_only_hint is True
    assert by_name["connect_ports"].annotations.read_only_hint is False

    assert validate.is_error is False
    assert validate.structured_content["ok"] is True and validate.structured_content["errors"] == 0
    assert json.loads(validate.content[0].text) == validate.structured_content

    proposal = connect.structured_content
    assert connect.is_error is False and proposal["status"] == "pending"
    assert [e["rule_id"] for e in proposal["new_errors"]] == ["E-PORT-03"]
    assert (project.parent / ".wf" / "proposals" / f"{proposal['id']}.json").is_file()

    assert error_of(apply)["code"] == "unknown_tool"
    assert error_of(bad)["code"] == "invalid_input"
    assert project.read_bytes() == before
    callers = {json.loads(line)["caller"] for line in
               (project.parent / ".wf" / "audit.jsonl").read_text(encoding="utf-8").splitlines()}
    assert callers == {"mcp"}


def test_read_only_exposure_and_no_apply_or_job_tool_whatever_the_kernel(make_kernel, project: Path) -> None:
    from wf.agent.tools import ToolKernel

    async def names(k):
        async with Client(mcp_server.build_server(k)) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    read_only = run(names, make_kernel(read_only=True))
    assert "validate" in read_only and "connect_ports" not in read_only and "apply_proposal" not in read_only
    default = run(names, make_kernel())
    assert "connect_ports" in default and not {"apply_proposal", "generate", "build", "run"} & set(default)
    assert all(t.meta["wf/effect"] in ("read", "compute", "propose") for t in default.values())

    # A kernel that can apply is refused by the server, for both approval sources.
    for source in ("cli", "studio"):
        with pytest.raises(ValueError, match="never serves a kernel that can apply"):
            mcp_server.build_server(make_kernel(allow_apply=True, approval_source=source))

    # Second barrier: even if such a kernel were smuggled past that check, listing and calling filter by effect.
    smuggled = make_kernel(allow_apply=True)
    assert "apply_proposal" in smuggled.tools
    hidden = ToolKernel.__new__(ToolKernel)
    hidden.__dict__.update(smuggled.__dict__)
    hidden.allow_apply, hidden.approval_source = False, None
    before = project.read_bytes()

    async def try_everything():
        async with Client(mcp_server.build_server(hidden)) as client:
            listed = {t.name for t in (await client.list_tools()).tools}
            p = await client.call_tool("set_connection_qos", {"connection_id": "c_app_mac", "queue_depth": 128})
            pid = p.structured_content["id"]
            calls = [await client.call_tool("apply_proposal", {"id": pid, "approved_by": "Reviewer"}),
                     await client.call_tool("generate", {"deployment": "host_linux"}),
                     await client.call_tool("build", {"deployment": "host_linux"}),
                     await client.call_tool("run", {"deployment": "host_linux"})]
            return listed, calls

    listed, calls = run(try_everything)
    assert not {"apply_proposal", "generate", "build", "run"} & listed
    assert [error_of(c)["code"] for c in calls] == ["not_permitted"] * 4
    assert project.read_bytes() == before and not (project.parent / "out").exists()


def test_resources_expose_model_and_rule_tables(kernel, project: Path) -> None:
    async def session():
        async with Client(mcp_server.build_server(kernel)) as client:
            listed = (await client.list_resources()).resources
            contents = {}
            for uri in ("wf://model", "wf://rules/checks", "wf://rules/compiler"):
                contents[uri] = (await client.read_resource(uri)).contents[0].text
            return listed, contents

    listed, contents = run(session)
    assert {str(r.uri) for r in listed} == {"wf://model", "wf://rules/checks", "wf://rules/compiler"}
    assert json.loads(contents["wf://model"])["id"] == "RefWaveform"
    assert {r["rule_id"] for r in json.loads(contents["wf://rules/checks"])} >= {"A-ARCH-01", "A-CODE-09"}
    assert "E-LINK-01" in contents["wf://rules/compiler"]


def test_stdio_subprocess_round_trip(project: Path, library: Path) -> None:
    """`wf mcp MODEL` as a real subprocess: list tools, call validate and connect_ports."""
    host = Path(tools.__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WF_AGENT_", "ANTHROPIC_", "OPENAI_"))}
    env["PYTHONPATH"] = str(host) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    params = StdioServerParameters(command=sys.executable, args=["-m", "wf", "mcp", str(project)], env=env,
                                   cwd=str(project.parent))

    async def session():
        with anyio.fail_after(90):
            async with Client(params) as client:
                names = sorted(t.name for t in (await client.list_tools()).tools)
                validate = await client.call_tool("validate", {})
                connect = await client.call_tool("connect_ports", {"from": "mac.to_phy", "to": "phy.tx",
                                                                   "connection_id": "c_extra"})
                return names, validate, connect

    names, validate, connect = run(session)
    assert "validate" in names and "connect_ports" in names and "apply_proposal" not in names
    assert validate.is_error is False and validate.structured_content["ok"] is True
    assert connect.is_error is False
    assert connect.structured_content["operations"][0]["args"]["connection_id"] == "c_extra"
    assert [e["rule_id"] for e in connect.structured_content["new_errors"]] == ["E-PORT-03"]
    assert '"c_extra"' not in project.read_text(encoding="utf-8")


def test_wf_mcp_rejects_allow_apply_and_missing_model(tmp_path: Path, project: Path, capsys) -> None:
    from wf import cli
    assert cli.main(["mcp", str(project), "--allow-apply"]) == 2
    out = capsys.readouterr()
    assert out.out == "", "nothing but protocol may go to stdout"
    assert "no longer accepts --allow-apply" in out.err
    assert "wf agent apply MODEL ID --approve" in out.err and "Studio" in out.err
    assert cli.main(["mcp", str(project), "--allow-apply", "--read-only"]) == 2
    assert "no longer accepts --allow-apply" in capsys.readouterr().err
    assert cli.main(["mcp", str(tmp_path / "absent.json")]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "not found" in out.err
    # The removed option is not advertised.
    with pytest.raises(SystemExit):
        cli.main(["mcp", "--help"])
    assert "--allow-apply" not in capsys.readouterr().out
