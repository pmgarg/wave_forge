"""Prompt caching and its accounting (review 04, m13: "Prompt caching is not shown to work").

Offline: request shapes (where the cache breakpoints go, and for which models), a byte-stable prefix
across the steps of a run and across runs over a local HTTP server, and the cached-token figures in
the usage report, the `wf agent` output and the audit log.

Live (opt-in, WF_LIVE_LLM=1): two identical short requests to a hosted model through OpenRouter; the
second must report tokens read from the cache. See docs/plan/live-assistant-test.md.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from test_agent_http import ScriptedServer

from wf import cli
from wf.agent import assistant, http_client, providers
from wf.agent.providers import AnthropicProvider, MockProvider, OpenAICompatibleProvider, ProviderError

ROUTER = "https://openrouter.ai/api/v1"
QUESTION = "Why might the MAC miss its slot on the ZCU102 split, and what would you change first?"
OTHER_QUESTION = "Which connections cross a process boundary on the host_split deployment, and how are they bound?"
TOOLS = [{"name": "validate", "description": "Run the compiler.", "input_schema": {"type": "object", "properties": {}}}]
MARK = {"type": "ephemeral"}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    assistant._ANNOUNCED.clear()
    http_client.close_idle_connections()
    yield
    assistant._ANNOUNCED.clear()
    http_client.close_idle_connections()


def markers(obj) -> int:
    return json.dumps(obj).count('"cache_control"')


def strip_markers(obj):
    """The request without its cache breakpoints (they move; everything else must not)."""
    if isinstance(obj, dict):
        return {k: strip_markers(v) for k, v in obj.items() if k != "cache_control"}
    if isinstance(obj, list):
        return [strip_markers(v) for v in obj]
    return obj


def audit(project_dir: Path) -> list[dict]:
    path = project_dir / ".wf" / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


# ---------------------------------------------------------------------------
# Which models get explicit breakpoints
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model,expected", [
    ("anthropic/claude-haiku-4.5", True), ("anthropic/claude-haiku-5.5", True), ("~anthropic/claude-sonnet-latest", True),
    ("claude-opus-5-5", True), ("us.anthropic.claude-sonnet-5-5-v1:0", True), ("Anthropic/Claude-Haiku-5.5", True),
    ("openai/gpt-5-nano", False), ("deepseek/deepseek-chat-v3.1", False), ("google/gemini-2.5-flash-lite", False),
    ("qwen/qwen3-max", False), ("Qwen/Qwen3-32B", False), ("x-ai/grok-4", False), ("", False),
])
def test_cache_markers_are_for_anthropic_family_models(model: str, expected: bool) -> None:
    assert providers.wants_cache_markers(model) is expected


def test_openai_compatible_request_carries_breakpoints_for_an_anthropic_model() -> None:
    p = OpenAICompatibleProvider("anthropic/claude-haiku-5.5", ROUTER, api_key="k")
    assert p.cache_markers and p.prompt_cache == "explicit" and p.session_affinity
    history = [p.user_message("question"), {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "validate", "arguments": "{}"}}]},
        *p.tool_results([{"id": "c1", "name": "validate", "content": "result text", "is_error": False}])]
    kept = copy.deepcopy(history)
    _, _, body = p.build_request("SYSTEM", TOOLS, history, 64)
    assert body["messages"][0] == {"role": "system",
                                   "content": [{"type": "text", "text": "SYSTEM", "cache_control": MARK}]}
    assert body["messages"][-1] == {"role": "tool", "tool_call_id": "c1",
                                    "content": [{"type": "text", "text": "result text", "cache_control": MARK}]}
    assert markers(body) == 2, "the system block and the newest message; nothing else"
    assert history == kept, "the stored history is not changed by the moving breakpoint"
    # The tool list is unchanged: the system breakpoint covers it (tools are read before the system text).
    assert body["tools"][0]["function"]["name"] == "validate" and markers(body["tools"]) == 0
    assert body["session_id"] == p.session_key("SYSTEM", TOOLS) and body["session_id"].startswith("wf-")
    # A first request: the opening user message carries the moving breakpoint.
    _, _, first = p.build_request("SYSTEM", TOOLS, [p.user_message("question")], 64)
    assert first["messages"][1] == {"role": "user", "content": [{"type": "text", "text": "question",
                                                                 "cache_control": MARK}]}
    # An assistant message last (never sent by the loop, but possible): no breakpoint on it.
    _, _, odd = p.build_request("SYSTEM", [], [p.user_message("q"), {"role": "assistant", "content": "a"}], 64)
    assert markers(odd["messages"][1:]) == 0


@pytest.mark.parametrize("model", ["openai/gpt-5-nano", "deepseek/deepseek-chat-v3.1", "google/gemini-2.5-flash-lite"])
def test_automatic_caching_models_get_the_plain_request(model: str) -> None:
    p = OpenAICompatibleProvider(model, ROUTER, api_key="k")
    assert not p.cache_markers and p.prompt_cache == "automatic"
    _, _, body = p.build_request("SYSTEM", TOOLS, [p.user_message("q")], 64)
    assert markers(body) == 0 and body["messages"][0] == {"role": "system", "content": "SYSTEM"}
    assert body["messages"][1] == {"role": "user", "content": "q"}
    assert "session_id" in body, "on OpenRouter the session keeps the run on the provider holding the cache"


def test_a_local_server_gets_no_router_fields() -> None:
    p = OpenAICompatibleProvider("Qwen/Qwen3-32B", "http://localhost:8000/v1")
    _, _, body = p.build_request("SYSTEM", TOOLS, [p.user_message("q")], 64)
    assert set(body) == {"model", "max_tokens", "temperature", "messages", "tools"} and markers(body) == 0
    # An Anthropic-family model behind some other compatible gateway still gets breakpoints, not a session_id.
    gateway = OpenAICompatibleProvider("claude-haiku-5-5", "https://gateway.example/v1")
    _, _, body = gateway.build_request("SYSTEM", TOOLS, [gateway.user_message("q")], 64)
    assert markers(body) == 2 and "session_id" not in body


def test_prompt_cache_setting() -> None:
    on = OpenAICompatibleProvider("google/gemini-2.5-flash-lite", ROUTER, prompt_cache="on")
    assert on.cache_markers and markers(on.build_request("S", [], [on.user_message("q")], 8)[2]) == 2
    off = OpenAICompatibleProvider("anthropic/claude-haiku-5.5", ROUTER, prompt_cache="off")
    _, _, body = off.build_request("S", TOOLS, [off.user_message("q")], 8)
    assert off.prompt_cache == "off" and markers(body) == 0 and "session_id" not in body
    anthropic_off = AnthropicProvider(api_key="k", prompt_cache="off")
    _, _, body = anthropic_off.build_request("S", TOOLS, [anthropic_off.user_message("q")], 8)
    assert anthropic_off.prompt_cache == "off" and markers(body) == 0
    assert AnthropicProvider(api_key="k", prompt_cache="on").prompt_cache == "explicit"
    env = {"WF_AGENT_PROVIDER": "openai_compatible", "WF_AGENT_BASE_URL": ROUTER,
           "WF_AGENT_MODEL": "anthropic/claude-haiku-5.5"}
    assert providers.provider_from_env(env).prompt_cache == "explicit"
    assert providers.provider_from_env({**env, "WF_AGENT_PROMPT_CACHE": "OFF"}).prompt_cache == "off"
    assert providers.provider_from_env({"WF_AGENT_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k",
                                        "WF_AGENT_PROMPT_CACHE": "off"}).prompt_cache == "off"
    for bad in ("yes", "1", "sometimes"):
        with pytest.raises(ProviderError, match="WF_AGENT_PROMPT_CACHE must be auto, on or off"):
            providers.provider_from_env({**env, "WF_AGENT_PROMPT_CACHE": bad})
    assert MockProvider().prompt_cache == "none"


def test_a_stable_first_part_gets_its_own_breakpoint() -> None:
    anthropic = AnthropicProvider(api_key="k")
    assert anthropic.user_message_parts("CATALOGUE", "description") == {"role": "user", "content": [
        {"type": "text", "text": "CATALOGUE", "cache_control": MARK}, {"type": "text", "text": "description"}]}
    assert markers(AnthropicProvider(api_key="k", prompt_cache="off").user_message_parts("C", "d")) == 0
    claude = OpenAICompatibleProvider("anthropic/claude-haiku-5.5", ROUTER)
    message = claude.user_message_parts("CATALOGUE", "description")
    assert message["content"][0] == {"type": "text", "text": "CATALOGUE", "cache_control": MARK}
    _, _, body = claude.build_request("S", [], [message], 8)
    assert markers(body) == 3 and body["messages"][1]["content"][1]["cache_control"] == MARK
    # Without breakpoints the message is the plain string a local server expects: the same text, joined.
    plain = OpenAICompatibleProvider("openai/gpt-5-nano", ROUTER)
    assert plain.user_message_parts("CATALOGUE\n\n", "description") == {"role": "user", "content": "CATALOGUE\n\ndescription"}


def test_draft_requests_stay_within_four_breakpoints(tmp_path: Path) -> None:
    from agent_support import REF
    from test_agent_assistant import SELECTION, SPEC
    broken = json.loads(json.dumps(SPEC))
    broken["connections"][1]["to"] = "phy.transmit"
    replies = [SELECTION, broken, SPEC]
    sent: list[dict] = []

    def transport(url, headers, body, timeout_s):
        sent.append(json.loads(json.dumps(body)))
        return {"type": "message", "content": [{"type": "text", "text": json.dumps(replies[len(sent) - 1])}],
                "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5}}

    result = assistant.draft("An application source feeding a MAC scheduler and a loopback PHY.", tmp_path / "d.json",
                             provider=AnthropicProvider(api_key="k", transport=transport), catalogue_paths=[REF],
                             include_library=False)
    assert result["repair_rounds"] == 1 and len(sent) == 3
    for body in sent:
        assert 2 <= markers(body) <= 4, "the Messages API allows four breakpoints per request"
        assert body["messages"][0]["content"][0]["cache_control"] == MARK, "the catalogue block is cacheable"
        assert body["messages"][0]["content"][0]["text"].startswith("<wf_catalogue>")


# ---------------------------------------------------------------------------
# A whole run over a local HTTP server: stable prefix and the cache figures
# ---------------------------------------------------------------------------

def completion(step: int, tool: str | None = None, cached: int = 0, written: int = 0, extra: dict | None = None) -> dict:
    message = {"role": "assistant", "content": None if tool else "All good."}
    if tool:
        message["tool_calls"] = [{"id": f"call_{step}", "type": "function",
                                  "function": {"name": tool, "arguments": "{}"}}]
    return {"body": {"id": f"gen-{step}", "model": "anthropic/claude-haiku-5.5", "provider": "Upstream A",
                     "choices": [{"finish_reason": "tool_calls" if tool else "stop", "message": message}],
                     "usage": {"prompt_tokens": 5000 + 400 * step, "completion_tokens": 30, "cost": 0.001,
                               "prompt_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written},
                               **(extra or {})}}}


def test_prefix_is_byte_identical_across_steps_and_runs(project: Path) -> None:
    steps = [completion(1, "project_summary", written=4900), completion(2, "validate", cached=4900, written=500),
             completion(3, cached=5400), completion(4, cached=4900)]
    with ScriptedServer(steps) as server:
        p = OpenAICompatibleProvider("anthropic/claude-haiku-5.5", server.url("/v1"), api_key="k")
        first = assistant.ask(project, QUESTION, provider=p, env={})
        second = assistant.ask(project, OTHER_QUESTION, provider=p, env={})
    assert first["stopped_reason"] == "end_turn" and second["stopped_reason"] == "end_turn"
    bodies = [r["body"] for r in server.requests]
    assert len(bodies) == 4
    # System and tools: the same bytes in every request, in this run and the next.
    assert len({json.dumps(b["messages"][0]) for b in bodies}) == 1
    assert len({json.dumps(b["tools"]) for b in bodies}) == 1
    assert bodies[0]["messages"][0]["content"][0]["text"] == assistant.SYSTEM_PROMPT
    # The conversation only grows: apart from the moving breakpoint, each request extends the previous one.
    for earlier, later in zip(bodies[:2], bodies[1:3]):
        assert strip_markers(later["messages"])[: len(earlier["messages"])] == strip_markers(earlier["messages"])
    # The variable part (the question) comes after the prefix, and the newest message carries the breakpoint.
    assert QUESTION in json.dumps(bodies[0]["messages"][1]) and OTHER_QUESTION in json.dumps(bodies[3]["messages"][1])
    for body in bodies:
        assert markers(body) == 2 and body["messages"][-1]["content"][-1]["cache_control"] == MARK


def test_cached_tokens_are_reported_shown_and_recorded(project: Path, monkeypatch, capsys) -> None:
    steps = [completion(1, "project_summary", written=4900, extra={"cache_discount": -0.0002}),
             completion(2, cached=4900, extra={"cache_discount": 0.0004})]
    with ScriptedServer(steps) as server:
        monkeypatch.setenv("WF_AGENT_PROVIDER", "openai_compatible")
        monkeypatch.setenv("WF_AGENT_BASE_URL", server.url("/v1"))
        monkeypatch.setenv("WF_AGENT_MODEL", "anthropic/claude-haiku-5.5")
        assert cli.main(["agent", "ask", str(project), QUESTION, "--json"]) == 0
        result = json.loads(capsys.readouterr().out)
        steps2 = [completion(1, cached=4900)]
        server.steps.extend(steps2)
        assert cli.main(["agent", "ask", str(project), QUESTION]) == 0
        err = capsys.readouterr().err
    usage = result["usage"]
    assert (usage["input_tokens"], usage["cache_read_input_tokens"], usage["cache_creation_input_tokens"]) == \
        (5400 + 5800, 4900, 4900)
    assert usage["prompt_cache"] == "explicit" and usage["served_providers"] == ["Upstream A"]
    assert usage["provider_reported_cost"] == pytest.approx(0.002)
    assert usage["provider_reported_cache_discount"] == pytest.approx(0.0002)
    assert [(s["cache_read_input_tokens"], s["cache_creation_input_tokens"], s["cost"], s["cache_discount"])
            for s in usage["per_step"]] == [(0, 4900, 0.001, -0.0002), (4900, 0, 0.001, 0.0004)]
    # The line `wf agent ask` prints on stderr.
    assert ("(4900 read from cache), 30 output tokens, as reported by the provider; prompt cache: explicit "
            "breakpoints; cost as reported by the provider: 0.001000") in err
    # The audit log: counts, cache figures and settings, no text.
    records = [r for r in audit(project.parent) if r["tool"] == "assistant.ask"]
    assert len(records) == 2
    assert {k: records[0][k] for k in ("cache_read_input_tokens", "cache_creation_input_tokens", "prompt_cache",
                                       "served_providers")} == {
        "cache_read_input_tokens": 4900, "cache_creation_input_tokens": 4900, "prompt_cache": "explicit",
        "served_providers": ["Upstream A"]}
    assert records[0]["provider_reported_cache_discount"] == pytest.approx(0.0002)
    assert QUESTION not in json.dumps(audit(project.parent))


def test_format_usage_cache_text() -> None:
    base = {"steps": 2, "input_tokens": 9000, "output_tokens": 50, "token_source": "provider"}
    assert "cache" not in assistant.format_usage("mock", "mock", {**base, "prompt_cache": "none"})
    line = assistant.format_usage("x", "m", {**base, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 4500,
                                            "prompt_cache": "automatic", "provider_reported_cache_discount": -0.5})
    assert "9000 input tokens (4000 read from cache, 4500 written to cache)" in line
    assert "prompt cache: provider-automatic" in line and line.endswith("cache discount as reported: -0.500000")
    assert "prompt cache: off" in assistant.format_usage("x", "m", {**base, "prompt_cache": "off"})


@pytest.mark.parametrize("usage,expected", [
    # OpenRouter / OpenAI
    ({"prompt_tokens": 13096, "completion_tokens": 4, "cost": 0.000133,
      "prompt_tokens_details": {"cached_tokens": 13092, "cache_write_tokens": 0, "audio_tokens": 0}},
     {"cache_read_input_tokens": 13092, "cache_creation_input_tokens": 0, "cost": 0.000133}),
    # DeepSeek's own API
    ({"prompt_tokens": 900, "completion_tokens": 4, "prompt_cache_hit_tokens": 640, "prompt_cache_miss_tokens": 260},
     {"cache_read_input_tokens": 640}),
    # a gateway that passes the Anthropic names through
    ({"prompt_tokens": 900, "completion_tokens": 4, "cache_read_input_tokens": 512, "cache_creation_input_tokens": 300},
     {"cache_read_input_tokens": 512, "cache_creation_input_tokens": 300}),
    # cache_discount in usage; nonsense is ignored
    ({"prompt_tokens": 10, "completion_tokens": 1, "cache_discount": 0.25, "prompt_tokens_details": {"cached_tokens": "x"}},
     {"cache_discount": 0.25}),
    ({"prompt_tokens": 10, "completion_tokens": 1, "cache_discount": float("nan")}, {}),
])
def test_cache_figures_from_compatible_endpoints(usage: dict, expected: dict) -> None:
    parsed = OpenAICompatibleProvider.parse_usage({"usage": usage, "provider": "Upstream B"})
    assert parsed["served_provider"] == "Upstream B"
    assert {k: v for k, v in parsed.items() if k not in ("input_tokens", "output_tokens", "served_provider")} == expected
    top = OpenAICompatibleProvider.parse_usage({"usage": {"prompt_tokens": 1}, "cache_discount": -0.1})
    assert top["cache_discount"] == -0.1


# ---------------------------------------------------------------------------
# Live (opt-in): the second of two identical requests is served from the cache
# ---------------------------------------------------------------------------

LIVE = os.environ.get("WF_LIVE_LLM") == "1"


@pytest.mark.skipif(not LIVE, reason="live provider test; set WF_LIVE_LLM=1 (costs about 0.002 US dollars)")
def test_live_second_identical_request_reads_the_cache(project: Path, make_kernel) -> None:
    """Two identical requests with the assistant's real system prompt and tool list (about 13,000 tokens).

    Model: WF_LIVE_LLM_MODEL (default anthropic/claude-haiku-5.5, which caches only at explicit breakpoints
    and from 512 tokens). Endpoint: WF_LIVE_LLM_BASE_URL (default OpenRouter). The key is put in by the
    network proxy; the request carries WF_LIVE_LLM_API_KEY (default the placeholder "proxy-injected").
    """
    import time
    model = os.environ.get("WF_LIVE_LLM_MODEL") or "anthropic/claude-haiku-5.5"
    p = OpenAICompatibleProvider(model, os.environ.get("WF_LIVE_LLM_BASE_URL") or ROUTER,
                                 api_key=os.environ.get("WF_LIVE_LLM_API_KEY") or "proxy-injected")
    tools = assistant.tool_definitions(make_kernel(), share_source=False)
    messages = [p.user_message("Reply with the single word OK.")]
    seen = []
    for attempt in range(2):
        response = p.complete(assistant.SYSTEM_PROMPT, tools, messages, 8, timeout_s=60)
        seen.append(response.usage)
        print("WF_LIVE_LLM " + json.dumps({"model": model, "request": attempt + 1, "prompt_cache": p.prompt_cache,
                                           **response.usage}))
        time.sleep(1)
    assert all(u.get("input_tokens", 0) > 1024 for u in seen), seen
    assert seen[1].get("cache_read_input_tokens", 0) > 0, f"the second request read nothing from the cache: {seen}"
