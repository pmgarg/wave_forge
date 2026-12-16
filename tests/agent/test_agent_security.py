"""Security review follow-ups: provider egress (M-2), approval and MCP (M-3), manifest pin (L-2),
interface_diff (L-3) and the job tools against the real `wf build` / `wf run`.

Network use in this file is limited to a server on 127.0.0.1 that the test starts itself.
"""
from __future__ import annotations

import json
import shutil
import socket
from pathlib import Path

import pytest
from agent_support import REF, approve, load, local_server

from wf import cli
from wf.agent import assistant, providers, tools
from wf.agent.assistant import Budgets
from wf.agent.proposals import OpError
from wf.agent.providers import AnthropicProvider, MockProvider, OpenAICompatibleProvider, ProviderError
from wf.agent.tools import ManifestError, ToolError, ToolKernel

FREE_FORM = "please look at the user code of the scheduler and tell me what you would change in it and why"
USER_C = "/* TOP-SECRET-ALGORITHM */\nint mac_step(int x) { return x + 1; }\n"
SOURCE_TOOLS = {"read_user_file", "propose_user_patch"}


@pytest.fixture()
def user_code(project: Path) -> Path:
    folder = project.parent / "user" / "MacScheduler"
    folder.mkdir(parents=True)
    (folder / "MacScheduler_linux_c.c").write_text(USER_C, encoding="utf-8")
    return folder


@pytest.fixture()
def fresh_announcements():
    assistant._ANNOUNCED.clear()
    yield
    assistant._ANNOUNCED.clear()


# -- M-2 (a): base URL policy -----------------------------------------------------------------------
@pytest.mark.parametrize("url", ["http://models.example.com/v1", "http://10.0.0.5:8000/v1", "http://localhost.example.com/v1",
                                 "http://192.168.1.10/v1", "http://0.0.0.0:8000/v1", "ftp://localhost/v1",
                                 "https://user:secret@models.example.com/v1", "//models.example.com/v1", "localhost:8000/v1"])
def test_non_https_base_url_is_refused_unless_loopback(url: str, monkeypatch) -> None:
    def no_socket(*args, **kwargs):
        raise AssertionError("a refused base URL must not open a connection")

    monkeypatch.setattr(socket, "create_connection", no_socket)
    monkeypatch.setattr(socket, "getaddrinfo", no_socket)
    with pytest.raises(ProviderError, match="WF_AGENT_BASE_URL"):
        OpenAICompatibleProvider("local-model", url)
    with pytest.raises(ProviderError, match="WF_AGENT_BASE_URL"):
        AnthropicProvider(api_key="k", base_url=url)
    with pytest.raises(ProviderError, match="WF_AGENT_BASE_URL"):
        providers.provider_from_env({"WF_AGENT_PROVIDER": "openai_compatible", "WF_AGENT_MODEL": "m",
                                     "WF_AGENT_BASE_URL": url})
    with pytest.raises(ProviderError, match="WF_AGENT_BASE_URL"):
        providers.provider_from_env({"WF_AGENT_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k",
                                     "ANTHROPIC_BASE_URL": url})
    # The transport applies the same rule on its own, so a provider object cannot be pointed elsewhere later.
    with pytest.raises(ProviderError):
        providers._post_json(url, {"x-api-key": "k"}, {"a": 1}, 2)


@pytest.mark.parametrize("url,host", [("http://localhost:8000/v1", "localhost"), ("http://127.0.0.1:8000/v1", "127.0.0.1"),
                                      ("http://127.8.9.10/v1", "127.8.9.10"), ("http://[::1]:8000/v1", "::1"),
                                      ("https://localhost:8443/v1", "localhost")])
def test_loopback_base_url_is_allowed_over_http_and_is_not_hosted(url: str, host: str) -> None:
    p = OpenAICompatibleProvider("local-model", url)
    assert p.hosted is False and p.host == host
    a = AnthropicProvider(api_key="k", base_url=url)
    assert a.hosted is False and a.host == host
    assert providers.check_base_url(url) == (host, True)


def test_https_base_url_is_allowed_and_counts_as_hosted() -> None:
    assert AnthropicProvider(api_key="k").hosted is True
    assert AnthropicProvider(api_key="k").host == "api.anthropic.com"
    p = OpenAICompatibleProvider("m", "https://models.example.com/v1")
    assert p.hosted is True and p.host == "models.example.com"
    assert MockProvider([]).hosted is False


# -- M-2 (b): redirects are never followed -----------------------------------------------------------
@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirect_is_an_error_and_nothing_is_forwarded(code: int) -> None:
    with local_server() as server:
        base = f"http://127.0.0.1:{server.port}"
        with pytest.raises(ProviderError, match=f"redirect \\(HTTP {code}\\).*not followed"):
            providers._post_json(f"{base}/redirect/{code}", {"x-api-key": "sk-secret"}, {"private": "body"}, 5)
        # One request, to the address that was configured; the redirect target saw nothing (no key, no body).
        assert server.paths() == [f"/redirect/{code}"]
        assert server.requests[0]["headers"]["x-api-key"] == "sk-secret"


def test_provider_objects_do_not_follow_redirects_either(project: Path) -> None:
    with local_server() as server:
        base = f"http://127.0.0.1:{server.port}/redirect/307"
        anthropic = AnthropicProvider(api_key="sk-secret", base_url=base)
        with pytest.raises(ProviderError, match="redirect"):
            anthropic.complete("system", [], [anthropic.user_message("hello")], 100)
        local = OpenAICompatibleProvider("m", base, api_key="sk-other")
        result = assistant.ask(project, FREE_FORM, provider=local)
        assert result["stopped_reason"] == "provider_error" and "redirect" in result["answer"]
        assert "/target" not in server.paths() and len(server.requests) == 2


# -- M-2 (c): what leaves the machine ----------------------------------------------------------------
def hosted_provider(script: list[dict]) -> tuple[AnthropicProvider, list[dict]]:
    """An Anthropic provider on its default (hosted) address with a scripted transport: no socket is opened."""
    sent: list[dict] = []

    def transport(url, headers, body, timeout_s):
        sent.append(json.loads(json.dumps(body)))
        step = script[min(len(sent), len(script)) - 1]
        content = ([{"type": "text", "text": step["text"]}] if step.get("text") else []) + [
            {"type": "tool_use", "id": f"toolu_{len(sent)}_{i}", "name": c["name"], "input": c["input"]}
            for i, c in enumerate(step.get("tool_calls", []))]
        return {"type": "message", "role": "assistant", "content": content,
                "stop_reason": "tool_use" if step.get("tool_calls") else "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5}}

    return AnthropicProvider(api_key="k", transport=transport), sent


def test_source_tools_are_not_offered_to_a_hosted_provider_by_default(project: Path, user_code: Path,
                                                                      fresh_announcements, capsys) -> None:
    script = [{"tool_calls": [{"name": "project_summary", "input": {}}]}, {"text": "done"}]
    provider, sent = hosted_provider(script)
    result = assistant.ask(project, FREE_FORM, provider=provider, env={})
    offered = {t["name"] for t in sent[0]["tools"]}
    assert not SOURCE_TOOLS & offered and {"validate", "list_user_files", "connect_ports"} <= offered
    assert result["hosted"] is True and result["share_source"] is False and result["provider_host"] == "api.anthropic.com"
    assert "TOP-SECRET-ALGORITHM" not in json.dumps(sent)
    err = capsys.readouterr().err
    assert err.count("assistant: sending model slices and tool results to api.anthropic.com") == 1
    assert "user source files are not sent (WF_AGENT_SHARE_SOURCE is off)" in err

    # Same process, same host: the line is not repeated.
    provider, sent = hosted_provider(script)
    assistant.ask(project, FREE_FORM, provider=provider, env={"WF_AGENT_SHARE_SOURCE": "off"})
    assert not SOURCE_TOOLS & {t["name"] for t in sent[0]["tools"]}
    assert capsys.readouterr().err == ""


def test_hosted_model_that_asks_for_source_anyway_is_refused(project: Path, user_code: Path, make_kernel,
                                                             fresh_announcements) -> None:
    kernel = make_kernel()
    patch = "--- a/x\n+++ b/x\n@@ -2,1 +2,1 @@\n-int mac_step(int x) { return x + 1; }\n+int mac_step(int x) { return x + 2; }\n"
    stored = kernel.call("propose_user_patch", {"component": "MacScheduler", "file": "MacScheduler_linux_c.c",
                                                "unified_diff": patch})
    script = [{"tool_calls": [
        {"name": "read_user_file", "input": {"component": "MacScheduler", "file": "MacScheduler_linux_c.c"}},
        {"name": "propose_user_patch", "input": {"component": "MacScheduler", "file": "MacScheduler_linux_c.c",
                                                 "unified_diff": patch}},
        {"name": "proposal_get", "input": {"id": stored["id"], "field": "resulting_content"}}]},
        {"text": "I cannot read the source."}]
    provider, sent = hosted_provider(script)
    result = assistant.ask(project, FREE_FORM, provider=provider, env={}, kernel=kernel)
    refused = {c["tool"]: c["reason"] for c in result["refused_calls"]}
    assert refused == {"read_user_file": "not_permitted", "propose_user_patch": "not_permitted",
                       "proposal_get": "not_permitted"}
    # The model's own guess at a patch is in its turn; nothing from the file on disk went out.
    assert "TOP-SECRET-ALGORITHM" not in json.dumps(sent)
    assert all(block["content"].count("not_permitted") == 1 for block in sent[1]["messages"][-1]["content"])
    assert "WF_AGENT_SHARE_SOURCE" in json.dumps(sent[1]["messages"][-1])      # the model is told why


def test_source_tools_are_offered_to_a_hosted_provider_only_on_request(project: Path, user_code: Path,
                                                                       fresh_announcements, capsys) -> None:
    script = [{"tool_calls": [{"name": "read_user_file",
                               "input": {"component": "MacScheduler", "file": "MacScheduler_linux_c.c"}}]},
              {"text": "read it"}]
    provider, sent = hosted_provider(script)
    result = assistant.ask(project, FREE_FORM, provider=provider, env={"WF_AGENT_SHARE_SOURCE": "on"})
    assert SOURCE_TOOLS <= {t["name"] for t in sent[0]["tools"]}
    assert result["share_source"] is True and result["refused_calls"] == []
    assert "TOP-SECRET-ALGORITHM" in json.dumps(sent[1])
    assert ("assistant: sending model slices and tool results to api.anthropic.com; user source files are sent "
            "only when the model calls read_user_file") in capsys.readouterr().err
    for bad in ("yes", "1", "true", "maybe"):
        with pytest.raises(ProviderError, match="WF_AGENT_SHARE_SOURCE"):
            assistant.ask(project, FREE_FORM, provider=hosted_provider(script)[0], env={"WF_AGENT_SHARE_SOURCE": bad})
    assert providers.share_source_from_env({}) is False
    assert providers.share_source_from_env({"WF_AGENT_SHARE_SOURCE": " ON "}) is True


def test_source_tools_are_offered_to_a_loopback_provider(project: Path, user_code: Path, fresh_announcements,
                                                         capsys) -> None:
    with local_server() as server:
        server.replies["/v1/chat/completions"] = {
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "local answer"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
        provider = OpenAICompatibleProvider("local-model", f"http://127.0.0.1:{server.port}/v1")
        result = assistant.ask(project, FREE_FORM, provider=provider, env={})
        body = server.requests[0]["body"]
    assert result["answer"] == "local answer" and result["hosted"] is False and result["share_source"] is True
    assert SOURCE_TOOLS <= {t["function"]["name"] for t in body["tools"]}
    assert capsys.readouterr().err == "", "nothing leaves the machine, so there is nothing to announce"


def test_draft_announces_what_it_sends_to_a_hosted_provider(tmp_path: Path, fresh_announcements, capsys) -> None:
    provider, sent = hosted_provider([{"text": "not json"}])
    with pytest.raises(assistant.DraftError):
        assistant.draft("a source feeding a loopback phy", tmp_path / "new.json", provider=provider,
                        budgets=Budgets(repair_rounds=0), include_library=True)
    err = capsys.readouterr().err
    assert "assistant: sending the description and catalogue entries to api.anthropic.com" in err
    assert not (tmp_path / "new.json").exists()


# -- M-3: approval comes from a front end, never from a caller-supplied string --------------------------
def test_apply_kernel_needs_a_front_end_approval_source(project: Path, library: Path) -> None:
    for source in (None, "", "mcp", "assistant", "python", "CLI", True):
        with pytest.raises(ValueError, match="approval_source"):
            ToolKernel(project, allow_apply=True, approval_source=source, library_dirs=[library])
    with pytest.raises(ValueError, match="only meaningful together with allow_apply"):
        ToolKernel(project, approval_source="cli", library_dirs=[library])
    with pytest.raises(TypeError):
        ToolKernel(project, True, False, False, None, None, None, "python", None, "auto", 1, "cli")   # keyword-only
    for source in tools.APPROVAL_SOURCES:
        k = ToolKernel(project, allow_apply=True, approval_source=source, library_dirs=[library])
        assert k.approval_source == source and "apply_proposal" in k.tools
    assert tools.APPROVAL_SOURCES == ("cli", "studio")


def test_approval_source_is_recorded_and_a_string_from_the_caller_is_not_an_approval(make_kernel, project: Path) -> None:
    default = make_kernel()
    p = default.call("set_connection_qos", {"connection_id": "c_app_mac", "queue_depth": 128})
    before = project.read_bytes()
    # The store itself refuses without a front-end approval, whatever name is given.
    for source in (None, "mcp", "assistant"):
        with pytest.raises(OpError) as err:
            default.proposals.apply(p["id"], "A. Reviewer", approval_source=source)
        assert err.value.code == "not_permitted"
    with pytest.raises(TypeError):
        default.proposals.apply(p["id"], "A. Reviewer", False, "cli")            # keyword-only
    # Extra properties cannot smuggle an approval through the tool input either.
    studio = make_kernel(allow_apply=True, approval_source="studio", caller="studio")
    with pytest.raises(ToolError) as bad:
        studio.call("apply_proposal", {"id": p["id"], "approved_by": "x", "approval_source": "cli"})
    assert bad.value.code == "invalid_input" and project.read_bytes() == before

    approve(studio, p["id"], "A. Reviewer")
    out = studio.call("apply_proposal", {"id": p["id"], "approved_by": "A. Reviewer"})
    assert out["status"] == "applied" and out["approval_source"] == "studio" and out["approved_by"] == "A. Reviewer"
    stored = load(project.parent / ".wf" / "proposals" / f"{p['id']}.json")
    assert stored["approval_source"] == "studio" and stored["approved_by"] == "A. Reviewer"
    audit = [json.loads(line) for line in (project.parent / ".wf" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    applied = [r for r in audit if r["tool"] == "apply_proposal" and r["ok"]]
    assert len(applied) == 1 and applied[0]["approval_source"] == "studio" and applied[0]["caller"] == "studio"
    assert all("approval_source" not in r for r in audit if r["effect"] in ("read", "compute", "propose"))


def test_assistant_cannot_reach_apply_or_jobs_through_any_entry_point(make_kernel, project: Path) -> None:
    mock = MockProvider([{"text": "unused"}])
    for source in tools.APPROVAL_SOURCES:
        k = make_kernel(allow_apply=True, approval_source=source)
        with pytest.raises(ValueError, match="never runs on a kernel that can apply"):
            assistant.ask(project, FREE_FORM, provider=mock, kernel=k)
        with pytest.raises(ValueError, match="never runs on a kernel that can apply"):
            assistant.run_loop(k, mock, FREE_FORM, Budgets())
    assert mock.requests == []
    assert not {"apply_proposal", "generate", "build", "run"} & {t["name"] for t in assistant.tool_definitions(make_kernel())}


# -- L-2: the manifest also pins the handler modules ----------------------------------------------------
def test_manifest_pins_definitions_and_handler_module_sources(project: Path, tmp_path: Path, monkeypatch,
                                                              library: Path) -> None:
    import hashlib
    manifest = tools.load_manifest()
    assert manifest["manifest_version"] == 2
    assert set(manifest["modules"]) == {"tools.py", "proposals.py", "project.py", "catalogue.py", "jsonfmt.py",
                                        "approvals.py", "audit.py", "runner.py", "_sandbox_exec.py"}
    agent_dir = Path(tools.__file__).resolve().parent
    for name, pinned in manifest["modules"].items():
        assert pinned == hashlib.sha256((agent_dir / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest(), \
            f"{name}: run `wf agent manifest --write` after a reviewed change"

    good = tmp_path / "tools.manifest.json"
    tools.write_manifest(good)
    assert ToolKernel(project, manifest_path=good, library_dirs=[library]).manifest_problems == []

    # 1. The pinned hash of a handler module was altered in the manifest.
    doc = json.loads(good.read_text(encoding="utf-8"))
    doc["modules"]["proposals.py"] = "0" * 64
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ManifestError, match="proposals.py"):
        ToolKernel(project, manifest_path=bad, library_dirs=[library])

    # 2. A manifest written before module pinning is not accepted as complete.
    del doc["modules"]
    bad.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ManifestError, match="does not pin the handler modules"):
        ToolKernel(project, manifest_path=bad, library_dirs=[library])

    # 3. A handler module changed on disk while every tool definition stayed the same.
    real = tools.module_digests()
    monkeypatch.setattr(tools, "module_digests", lambda: {**real, "project.py": "f" * 64})
    assert tools.verify_manifest(tools.all_tools(), json.loads(good.read_text(encoding="utf-8"))) == [
        "handler module 'project.py' differs from its pinned source"]
    with pytest.raises(ManifestError, match="project.py"):
        ToolKernel(project, manifest_path=good, library_dirs=[library])
    k = ToolKernel(project, manifest_path=good, allow_unpinned=True, library_dirs=[library])
    assert k.manifest_problems == ["handler module 'project.py' differs from its pinned source"]


def test_module_digest_follows_the_file_content(tmp_path: Path, monkeypatch) -> None:
    agent_dir = Path(tools.__file__).resolve().parent
    copy = tmp_path / "agent"
    copy.mkdir()
    for name in tools.PINNED_MODULES:
        shutil.copyfile(agent_dir / name, copy / name)
    monkeypatch.setattr(tools, "__file__", str(copy / "tools.py"))
    same = tools.module_digests()
    assert same == tools.load_manifest()["modules"]
    with (copy / "proposals.py").open("a", encoding="utf-8") as handle:
        handle.write("\n# one more line\n")
    changed = tools.module_digests()
    assert changed["proposals.py"] != same["proposals.py"]
    assert {k: v for k, v in changed.items() if k != "proposals.py"} == {k: v for k, v in same.items() if k != "proposals.py"}


# -- L-3: interface_diff serves only models, and only structure ------------------------------------------
def test_interface_diff_refuses_files_that_are_not_models(kernel, project: Path) -> None:
    root = project.parent
    (root / "notes.json").write_text(json.dumps({"password": "hunter2", "components": [{"id": "X", "secret": "s3cr3t"}]}),
                                     encoding="utf-8")
    (root / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
    (root / "broken.json").write_text("{not json hunter2", encoding="utf-8")
    (root / "secrets.txt").write_text("hunter2", encoding="utf-8")
    for name, code in (("notes.json", "invalid_model"), ("list.json", "invalid_model"), ("broken.json", "invalid_model"),
                       ("secrets.txt", "not_found"), ("absent.json", "not_found")):
        with pytest.raises(ToolError) as err:
            kernel.call("interface_diff", {"other_model_path": name})
        assert err.value.code == code, name
        assert "hunter2" not in err.value.message and "s3cr3t" not in err.value.message, name


def test_interface_diff_refuses_state_output_and_hidden_paths(kernel, project: Path) -> None:
    root = project.parent
    model_text = REF.read_text(encoding="utf-8")
    for folder in (".wf/backups", "out/host_linux", ".git", "sub/.cache"):
        (root / folder).mkdir(parents=True, exist_ok=True)
        (root / folder / "model.json").write_text(model_text, encoding="utf-8")
    for relative in (".wf/backups/model.json", "out/host_linux/model.json", ".git/model.json", "sub/.cache/model.json",
                     "./.wf/backups/model.json", "sub/../.wf/backups/model.json", "out\\host_linux\\model.json"):
        with pytest.raises(ToolError) as err:
            kernel.call("interface_diff", {"other_model_path": relative})
        assert err.value.code == "path_rejected", relative
    outside = root.parent / "outside.json"
    outside.write_text(model_text, encoding="utf-8")
    (root / "link.json").symlink_to(outside)
    with pytest.raises(ToolError) as err:
        kernel.call("interface_diff", {"other_model_path": "link.json"})
    assert err.value.code in ("path_rejected", "not_found")
    # A model file elsewhere in the project is fine.
    (root / "variants").mkdir()
    (root / "variants" / "v2.json").write_text(model_text, encoding="utf-8")
    assert kernel.call("interface_diff", {"other_model_path": "variants/v2.json"})["identical"] is True


def test_interface_diff_returns_structure_not_content(kernel, project: Path, ref) -> None:
    pdu = next(m for m in ref["messages"] if m["id"] == "Pdu")
    pdu["description"] = "CONFIDENTIAL message note"
    first = pdu["fields"][0]
    first_old_type = first["type"]
    first["type"] = "u64"
    pdu["fields"].append({"id": "ttl", "type": "u8"})
    comp = next(c for c in ref["components"] if c["id"] == "AppSource")
    comp["description"] = "CONFIDENTIAL component note"
    prop = comp["properties"][0]
    old_type = prop["type"]
    prop["type"] = "u16" if old_type != "u16" else "u32"
    prop["default"] = 31337
    removed_port = comp["ports"][0]["id"]
    comp["ports"] = comp["ports"][1:]
    ref["messages"].append({"id": "Extra", "version": "1.0.0", "description": "CONFIDENTIAL new message",
                            "fields": [{"id": "CONFIDENTIAL_inner", "type": "u8"}]})
    (project.parent / "v2.json").write_text(json.dumps(ref), encoding="utf-8")

    diff = kernel.call("interface_diff", {"other_model_path": "v2.json"})
    text = json.dumps(diff)
    assert "CONFIDENTIAL" not in text and "31337" not in text
    assert diff["other"] == "v2.json" and diff["identical"] is False
    assert diff["messages"]["added"] == ["Extra"]                       # an id, not the object
    pdu_change = next(c for c in diff["messages"]["changed"] if c["id"] == "Pdu")
    assert set(pdu_change) == {"id", "wire_breaking", "max_wire_bytes", "version", "fields"}
    assert pdu_change["fields"]["added"] == ["ttl"]
    assert pdu_change["fields"]["changed"] == [{"id": first["id"], "changed_keys": ["type"], "type": [first_old_type, "u64"]}]
    app = next(c for c in diff["components"]["changed"] if c["id"] == "AppSource")
    assert set(app) == {"id", "ports", "properties", "implementations"}
    assert app["ports"]["removed"] == [removed_port]
    changed_prop = app["properties"]["changed"][0]
    assert changed_prop["id"] == prop["id"] and changed_prop["type"] == [old_type, prop["type"]]
    assert set(changed_prop["changed_keys"]) == {"type", "default"} and set(changed_prop) == {"id", "changed_keys", "type"}
    assert "component AppSource: ports or properties removed or changed (generated API changes)" in diff["breaking"]
    assert any(b.startswith("message Pdu:") for b in diff["breaking"])


# -- job tools against the real `wf build` / `wf run --json` (command line and Studio only) ------------
def test_job_tools_generate_build_and_run_the_reference_waveform(tmp_path: Path, library: Path, capsys) -> None:
    user_src = REF.parent / "user"
    if not user_src.is_dir():
        pytest.skip("examples/ref_waveform/user is not present in this checkout")
    root = tmp_path / "ref"
    root.mkdir()
    shutil.copyfile(REF, root / "model.json")
    shutil.copytree(user_src, root / "user")
    examples_before = sorted(p.name for p in REF.parent.iterdir())
    model = root / "model.json"

    # Not reachable without a front-end approval: the default kernel does not have the tools at all.
    plain = ToolKernel(model, library_dirs=[library], cppcheck="off")
    for name in ("generate", "build", "run"):
        with pytest.raises(ToolError) as err:
            plain.call(name, {"deployment": "host_linux"})
        assert err.value.code == "unknown_tool"
    assert not (root / "out").exists()

    k = ToolKernel(model, allow_apply=True, approval_source="cli", library_dirs=[library], cppcheck="off", caller="cli")
    from wf import generators
    if "native" not in generators.available_backends():
        pytest.skip("the native generator backend is not installed in this checkout")
    # Only the backend that `wf build` and `wf run` need: the test is about the job tools, not the SCA output.
    generated = k.call("generate", {"deployment": "host_linux", "backends": ["native"]})
    assert generated["ok"] is True and generated["backends"] == ["native"]
    assert generated["out_dir"] == "out/host_linux" and generated["written"] > 0
    assert (root / "out" / "host_linux" / "wf-manifest.json").is_file()

    build = k.call("build", {"deployment": "host_linux"})
    if not build.get("available", True):
        pytest.skip(f"wf build is not available: {build.get('reason')}")
    if build.get("exit_code") == 3:
        missing = [t for t in ("cmake", "cc", "gcc", "make", "ninja") if shutil.which(t) is None]
        pytest.skip(f"host tool chain missing (not on PATH: {', '.join(missing) or 'see output'}): "
                    f"{(build.get('stderr_tail') or build.get('stdout_tail') or '')[-300:]}")
    assert build["ok"] is True and build["exit_code"] == 0, build.get("stderr_tail") or build.get("stdout_tail")

    run = k.call("run", {"deployment": "host_linux", "duration_ms": 1500})
    if not run.get("available", True):
        pytest.skip(f"wf run is not available: {run.get('reason')}")
    assert run["ok"] is True and run["exit_code"] == 0, run.get("stderr_tail") or run.get("stdout_tail")
    report = run["report"]
    assert isinstance(report, dict) and report.get("ok") is True, "wf run --json must yield a parsed report"

    audit = [json.loads(line) for line in (root / ".wf" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    jobs = [r for r in audit if r["effect"] == "job"]
    assert [r["tool"] for r in jobs] == ["generate", "build", "run"]
    assert all(r["approval_source"] == "cli" and r["ok"] for r in jobs)
    assert sorted(p.name for p in REF.parent.iterdir()) == examples_before, "nothing may be written under examples/"

    # The same job through the command line needs --approve on that call.
    call = ["agent", "call", str(model), "run", '{"deployment": "host_linux", "duration_ms": 1500}']
    assert cli.main(call) == 2
    assert "unknown_tool" in capsys.readouterr().err
    assert cli.main([*call, "--approve"]) == 0
    assert json.loads(capsys.readouterr().out)["report"]["ok"] is True
