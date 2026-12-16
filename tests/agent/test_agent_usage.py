"""Token usage of a provider run is reported and recorded (audit finding m13).

Figures come from the provider response when it has them; otherwise they are estimated locally and
labelled as such. No price is computed. The OpenAI-compatible provider is checked here against the
request and response shapes of a hosted router (openrouter.ai) over a fake transport: no test makes
a request to a hosted endpoint.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from agent_support import REF

from wf import cli
from wf.agent import assistant, providers
from wf.agent.providers import MockProvider, OpenAICompatibleProvider, ProviderError

QUESTION = "Why might the MAC miss its slot on the ZCU102 split, and what would you change first?"
ROUTER = "https://openrouter.ai/api/v1"
SELECTION = {"board": "board:host_sim", "components": ["AppSource", "MacScheduler", "PhyLoopback"], "missing": []}
DESCRIPTION = "An application source feeding a MAC scheduler and a loopback PHY, on the host simulator."


@pytest.fixture()
def fresh_announcements():
    assistant._ANNOUNCED.clear()
    yield
    assistant._ANNOUNCED.clear()


def audit(project_dir: Path) -> list[dict]:
    path = project_dir / ".wf" / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def router(script: list[dict], usage=True) -> tuple[OpenAICompatibleProvider, list[dict]]:
    """An OpenAI-compatible provider pointed at the router's address, answered by a local function."""
    sent: list[dict] = []

    def transport(url: str, headers: dict, body: dict, timeout_s: float) -> dict:
        step = script[len(sent)]
        sent.append({"url": url, "headers": dict(headers), "body": body})
        if "error" in step:
            raise ProviderError(step["error"])
        calls = [{"id": f"call_{len(sent)}_{i}", "type": "function",
                  "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                 for i, c in enumerate(step.get("tool_calls", []))]
        reply = {"id": "gen-1", "model": "vendor/model-large-20260101", "choices": [{
            "finish_reason": "tool_calls" if calls else "stop",
            "message": {"role": "assistant", "content": step.get("text"), **({"tool_calls": calls} if calls else {})}}]}
        if usage:
            reply["usage"] = {"prompt_tokens": 1000 + 100 * len(sent), "completion_tokens": 40,
                              "total_tokens": 1040 + 100 * len(sent), "cost": 0.00125,
                              "prompt_tokens_details": {"cached_tokens": 600 if len(sent) > 1 else 0}}
        return reply

    return OpenAICompatibleProvider("vendor/model-large", ROUTER, api_key="placeholder", transport=transport), sent


# -- what the provider reports ---------------------------------------------------------------------
def test_openai_compatible_usage_fields() -> None:
    parse = OpenAICompatibleProvider.parse_usage
    assert parse({"usage": {"prompt_tokens": 11, "completion_tokens": 7}}) == {"input_tokens": 11, "output_tokens": 7}
    assert parse({"model": "vendor/m", "usage": {
        "prompt_tokens": 1200, "completion_tokens": 80, "cost": 0.0042,
        "prompt_tokens_details": {"cached_tokens": 1000, "cache_write_tokens": 50}}}) == {
        "input_tokens": 1200, "output_tokens": 80, "cache_read_input_tokens": 1000,
        "cache_creation_input_tokens": 50, "cost": 0.0042, "served_model": "vendor/m"}
    # Nothing reported, or nonsense: nothing claimed.
    assert parse({}) == {} and parse({"usage": None}) == {} and parse({"usage": "many"}) == {}
    assert parse({"usage": {"prompt_tokens": "12", "completion_tokens": -3, "cost": "free",
                            "prompt_tokens_details": {"cached_tokens": True}}}) == {
        "input_tokens": 0, "output_tokens": 0}


def test_anthropic_usage_counts_cache_reads_and_writes_as_input() -> None:
    parsed = providers.AnthropicProvider.parse_response({
        "type": "message", "model": "claude-x", "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
        "usage": {"input_tokens": 20, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 80, "output_tokens": 5}})
    assert parsed.usage == {"input_tokens": 1000, "output_tokens": 5, "cache_read_input_tokens": 900,
                            "cache_creation_input_tokens": 80, "served_model": "claude-x"}
    bare = providers.AnthropicProvider.parse_response({"type": "message", "content": [], "stop_reason": "end_turn"})
    assert bare.usage == {}


# -- a run through the loop ---------------------------------------------------------------------------
def test_run_reports_provider_tokens_per_step_and_records_them(project: Path) -> None:
    script = [{"tool_calls": [{"name": "validate", "input": {}}], "usage": {"input_tokens": 9000, "output_tokens": 30}},
              {"text": "All good.", "usage": {"input_tokens": 9400, "output_tokens": 55, "cache_read_input_tokens": 8800}}]
    result = assistant.ask(project, QUESTION, provider=MockProvider(script))
    usage = result["usage"]
    assert usage["steps"] == 2 and usage["input_tokens"] == 18400 and usage["output_tokens"] == 85
    assert usage["cache_read_input_tokens"] == 8800 and usage["token_source"] == "provider"
    assert usage["provider_reported_steps"] == 2 and usage["recorded"] is True
    assert "provider_reported_cost" not in usage, "no cost is invented when the provider reports none"
    assert [(s["step"], s["input_tokens"], s["output_tokens"], s["source"]) for s in usage["per_step"]] == [
        (1, 9000, 30, "provider"), (2, 9400, 55, "provider")]
    records = [r for r in audit(project.parent) if r["tool"] == "assistant.ask"]
    assert len(records) == 1
    record = records[0]
    assert record["effect"] == "provider" and record["ok"] is True and record["stopped_reason"] == "end_turn"
    assert (record["provider"], record["model"], record["hosted"]) == ("mock", "mock", False)
    assert (record["steps"], record["input_tokens"], record["output_tokens"], record["cache_read_input_tokens"],
            record["token_source"]) == (2, 18400, 85, 8800, "provider")
    # Counts and names only: nothing of the question or the answer is in the record.
    text = json.dumps(record)
    assert "MAC" not in text and "All good" not in text and "per_step" not in record
    # The tool call the model made is in the same log, recorded by the kernel as before; each request to the
    # provider is recorded as a digest of what was sent (WF-SEC-05), never its text.
    rows = audit(project.parent)
    assert [r["tool"] for r in rows] == ["assistant.prompt", "validate", "assistant.prompt", "assistant.ask"]
    prompts = [r for r in rows if r["tool"] == "assistant.prompt"]
    assert [p["step"] for p in prompts] == [1, 2] and all(len(p["prompt_sha256"]) == 64 for p in prompts)
    assert prompts[0]["prompt_sha256"] != prompts[1]["prompt_sha256"] and prompts[1]["messages"] > prompts[0]["messages"]
    assert "MAC" not in json.dumps(prompts) and "All good" not in json.dumps(prompts)


def test_run_without_reported_usage_is_marked_as_an_estimate(project: Path) -> None:
    result = assistant.ask(project, QUESTION, provider=MockProvider([
        {"tool_calls": [{"name": "validate", "input": {}}]}, {"text": "Done."}]))
    usage = result["usage"]
    assert usage["token_source"] == "estimate" and usage["provider_reported_steps"] == 0
    assert usage["input_tokens"] > 1000 and usage["output_tokens"] >= 2
    assert all(step["source"] == "estimate" for step in usage["per_step"])
    assert "estimated locally" in assistant.format_usage("mock", "mock", usage)
    mixed = assistant.ask(project, QUESTION, provider=MockProvider([
        {"tool_calls": [{"name": "validate", "input": {}}], "usage": {"input_tokens": 50, "output_tokens": 5}},
        {"text": "Done."}]))["usage"]
    assert mixed["token_source"] == "mixed" and mixed["provider_reported_steps"] == 1
    assert [r["token_source"] for r in audit(project.parent) if r["tool"] == "assistant.ask"] == ["estimate", "mixed"]


def test_deterministic_answers_and_the_off_mode_use_and_record_nothing(project: Path) -> None:
    for question in ("validate", QUESTION):
        result = assistant.ask(project, question, env={})
        assert result["usage"] == {"steps": 0, "input_tokens": 0, "output_tokens": 0, "token_source": "none"}
    assert not [r for r in audit(project.parent) if r["tool"].startswith("assistant.")]


def test_usage_record_failure_does_not_lose_the_answer(project: Path, tmp_path: Path) -> None:
    kernel_calls = [{"text": "An answer without tools."}]
    state = project.parent / ".wf"
    state.mkdir()
    (state / "audit.jsonl").symlink_to(tmp_path / "elsewhere.jsonl")
    result = assistant.ask(project, QUESTION, provider=MockProvider(kernel_calls))
    assert result["answer"] == "An answer without tools." and result["usage"]["recorded"] is False
    assert not (tmp_path / "elsewhere.jsonl").exists(), "a symbolic link in place of the log is not followed"


# -- the command line ---------------------------------------------------------------------------------
def test_ask_prints_the_usage_line_on_stderr_and_puts_it_in_json(project: Path, monkeypatch, capsys, tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": "Short answer.", "usage": {"input_tokens": 4321, "output_tokens": 12,
                                                                    "cache_read_input_tokens": 4000}}]), encoding="utf-8")
    monkeypatch.setenv("WF_AGENT_PROVIDER", "mock")
    monkeypatch.setenv("WF_AGENT_MOCK_SCRIPT", str(script))
    assert cli.main(["agent", "ask", str(project), QUESTION]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "Short answer."
    assert ("[mock/mock: 1 step(s), 4321 input tokens (4000 read from cache), 12 output tokens, "
            "as reported by the provider; stopped: end_turn]") in captured.err
    assert cli.main(["agent", "ask", str(project), QUESTION, "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["usage"]["input_tokens"] == 4321 and doc["usage"]["token_source"] == "provider"
    assert doc["usage"]["recorded"] is True and len(doc["usage"]["per_step"]) == 1
    assert len([r for r in audit(project.parent) if r["tool"] == "assistant.ask"]) == 2


def test_draft_prints_and_records_usage_also_when_it_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    from test_agent_assistant import SPEC
    good = tmp_path / "good"
    good.mkdir()
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": json.dumps(SELECTION), "usage": {"input_tokens": 700, "output_tokens": 20}},
                                  {"text": json.dumps(SPEC), "usage": {"input_tokens": 1500, "output_tokens": 300}}]),
                      encoding="utf-8")
    monkeypatch.setenv("WF_AGENT_PROVIDER", "mock")
    monkeypatch.setenv("WF_AGENT_MOCK_SCRIPT", str(script))
    out = good / "drafted.json"
    assert cli.main(["agent", "draft", DESCRIPTION, "--out", str(out), "--catalogue", str(REF), "--no-library"]) == 0
    printed = capsys.readouterr().out
    assert "usage: mock/mock: 2 step(s), 2200 input tokens, 320 output tokens, as reported by the provider" in printed
    records = audit(good)
    # Each request is recorded as a digest of what was sent (WF-SEC-05), then the run's usage.
    assert [(r["tool"], r.get("kind")) for r in records] == [
        ("assistant.prompt", "draft"), ("assistant.prompt", "draft"), ("assistant.draft", None)]
    assert [(r["tool"], r["ok"], r["steps"], r["input_tokens"], r["output_tokens"]) for r in records[2:]] == [
        ("assistant.draft", True, 2, 2200, 320)]
    assert all(len(r["prompt_sha256"]) == 64 for r in records[:2])
    assert DESCRIPTION[:20] not in json.dumps(records)

    # A draft that fails after a request was sent still says what it used; nothing but the log is written.
    bad = tmp_path / "bad"
    bad.mkdir()
    script.write_text(json.dumps([{"text": "not json", "usage": {"input_tokens": 650, "output_tokens": 4}}]), encoding="utf-8")
    assert cli.main(["agent", "draft", DESCRIPTION, "--out", str(bad / "never.json"), "--catalogue", str(REF),
                     "--no-library"]) == 2
    err = capsys.readouterr().err
    assert "not a JSON object" in err
    assert "[mock/mock: 1 step(s), 650 input tokens, 4 output tokens, as reported by the provider; nothing was written]" in err
    assert not (bad / "never.json").exists()
    assert [(r["tool"], r["ok"], r.get("input_tokens")) for r in audit(bad)] == [
        ("assistant.prompt", True, None), ("assistant.draft", False, 650)]

    # Refused before any request (the file exists): no usage, no log.
    quiet = tmp_path / "quiet"
    quiet.mkdir()
    (quiet / "there.json").write_text("{}", encoding="utf-8")
    assert cli.main(["agent", "draft", DESCRIPTION, "--out", str(quiet / "there.json"), "--catalogue", str(REF),
                     "--no-library"]) == 2
    assert "step(s)" not in capsys.readouterr().err and not (quiet / ".wf").exists()


# -- a hosted OpenAI-compatible router (shapes only, fake transport) ---------------------------------------
def test_router_address_is_accepted_and_the_key_may_be_a_placeholder() -> None:
    assert providers.check_base_url(ROUTER) == ("openrouter.ai", False)
    env = {"WF_AGENT_PROVIDER": "openai_compatible", "WF_AGENT_BASE_URL": ROUTER + "/",
           "WF_AGENT_MODEL": "vendor/model-large", "OPENAI_API_KEY": "placeholder"}
    provider = providers.provider_from_env(env)
    assert isinstance(provider, OpenAICompatibleProvider)
    assert (provider.host, provider.hosted, provider.model) == ("openrouter.ai", True, "vendor/model-large")
    url, headers, body = provider.build_request("SYSTEM", [], [provider.user_message("hi")], 64)
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    # The key is sent as given: a proxy on the way may replace a placeholder with the real one.
    assert headers == {"Authorization": "Bearer placeholder"}
    assert body["model"] == "vendor/model-large" and body["max_tokens"] == 64
    # Nothing that identifies the user or the project is added to the request. The session_id that keeps a
    # run on one upstream provider (prompt caching, M13) is a digest of the model, system prompt and tools only.
    assert set(body) == {"model", "max_tokens", "temperature", "messages", "session_id"}
    _, _, other = provider.build_request("SYSTEM", [], [provider.user_message("another question")], 64)
    assert body["session_id"] == other["session_id"] == provider.session_key("SYSTEM", [])
    # The same address over plain http is refused before anything is sent.
    with pytest.raises(ProviderError, match="WF_AGENT_BASE_URL"):
        providers.provider_from_env({**env, "WF_AGENT_BASE_URL": "http://openrouter.ai/api/v1"})


def test_run_against_router_shapes_reports_tokens_cost_and_names_the_host(project: Path, fresh_announcements,
                                                                          capsys) -> None:
    provider, sent = router([{"tool_calls": [{"name": "project_summary", "input": {}}]}, {"text": "Looks fine."}])
    result = assistant.ask(project, QUESTION, provider=provider, env={})
    err = capsys.readouterr().err
    assert "assistant: sending model slices and tool results to openrouter.ai; user source files are not sent" in err
    assert result["answer"] == "Looks fine." and result["provider_host"] == "openrouter.ai" and result["hosted"] is True
    assert [s["url"] for s in sent] == ["https://openrouter.ai/api/v1/chat/completions"] * 2
    assert all(s["headers"] == {"Authorization": "Bearer placeholder"} for s in sent)
    assert not {"read_user_file", "propose_user_patch"} & {t["function"]["name"] for t in sent[0]["body"]["tools"]}
    usage = result["usage"]
    assert (usage["steps"], usage["input_tokens"], usage["output_tokens"]) == (2, 2300, 80)
    assert usage["cache_read_input_tokens"] == 600 and usage["token_source"] == "provider"
    assert usage["provider_reported_cost"] == pytest.approx(0.0025)
    assert usage["served_models"] == ["vendor/model-large-20260101"]
    line = assistant.format_usage(result["provider"], result["model"], usage, result["provider_host"])
    assert line == ("openai_compatible/vendor/model-large at openrouter.ai: 2 step(s), 2300 input tokens "
                    "(600 read from cache), 80 output tokens, as reported by the provider; "
                    "prompt cache: provider-automatic; "
                    "cost as reported by the provider: 0.002500 (its unit, not checked)")
    record = [r for r in audit(project.parent) if r["tool"] == "assistant.ask"][0]
    assert record["provider_host"] == "openrouter.ai" and record["hosted"] is True
    assert record["provider_reported_cost"] == pytest.approx(0.0025)
    assert "placeholder" not in json.dumps(audit(project.parent)), "the key never reaches the log"


def test_router_without_usage_block_falls_back_to_the_estimate(project: Path, fresh_announcements, capsys) -> None:
    provider, _ = router([{"text": "Fine."}], usage=False)
    usage = assistant.ask(project, QUESTION, provider=provider, env={})["usage"]
    capsys.readouterr()
    assert usage["token_source"] == "estimate" and usage["input_tokens"] > 0 and "provider_reported_cost" not in usage


def test_structured_output_refusal_is_retried_once_without_it(tmp_path: Path, fresh_announcements, capsys) -> None:
    from test_agent_assistant import SPEC
    provider, sent = router([{"error": "provider returned HTTP 400: response_format is not supported by this model"},
                             {"text": json.dumps(SELECTION)}, {"text": "```json\n" + json.dumps(SPEC) + "\n```"}])
    out = tmp_path / "routed.json"
    result = assistant.draft(DESCRIPTION, out, provider=provider, catalogue_paths=[REF], include_library=False)
    assert "sending the description and catalogue entries to openrouter.ai" in capsys.readouterr().err
    assert result["ok"] is True and out.is_file() and result["provider_host"] == "openrouter.ai"
    assert ["response_format" in s["body"] for s in sent] == [True, False, False]
    assert provider.structured_output is False
    assert result["usage"]["steps"] == 2, "the refused attempt and its retry are one step of the budget"
    # Another kind of failure is not retried.
    provider, sent = router([{"error": "provider returned HTTP 401: no key"}])
    with pytest.raises(assistant.DraftError, match="HTTP 401") as failure:
        assistant.draft(DESCRIPTION, tmp_path / "no.json", provider=provider, catalogue_paths=[REF], include_library=False)
    assert len(sent) == 1 and failure.value.usage["steps"] == 1 and failure.value.usage["provider_host"] == "openrouter.ai"
