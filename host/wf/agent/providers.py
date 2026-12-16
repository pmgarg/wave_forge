"""Chat providers for the optional assistant: mock, Anthropic and OpenAI-compatible.

Importing this module opens no connection and imports no HTTP code: the HTTP client
(``http_client``, standard library only) is imported inside the one function that sends a request,
and that function is reached only when ``WF_AGENT_PROVIDER`` names a real provider.

Configuration (environment):
  WF_AGENT_PROVIDER   anthropic | openai_compatible | mock   (unset, "off" or "none": assistant off)
  WF_AGENT_MODEL      model id (default for anthropic: claude-opus-5-5; required for openai_compatible)
  WF_AGENT_BASE_URL   API base (required for openai_compatible, e.g. http://localhost:8000/v1 for vLLM)
  WF_AGENT_EFFORT     anthropic output effort: low | medium | high | xhigh | max | off (default medium)
  WF_AGENT_FALLBACKS  anthropic server-side refusal fallback: auto | on | off (default auto)
  WF_AGENT_PROMPT_CACHE  auto | on | off (default auto): cache breakpoints, see "Prompt caching" below
  WF_AGENT_HTTP_RETRIES  retries of a failed request, 0 to 8 (default 3); see http_client
  WF_AGENT_MOCK_SCRIPT  path of a JSON list of scripted steps for the mock provider
  WF_AGENT_SHARE_SOURCE  on | off (default off): whether a hosted provider may be given user source files

A base URL must be https://, or http:// on a loopback host (localhost, 127.0.0.0/8, ::1) for a
local server. Redirects are never followed, so a key or a request body is never forwarded to
another host.
  Keys come from the provider's usual variable: ANTHROPIC_API_KEY (or ANTHROPIC_AUTH_TOKEN), OPENAI_API_KEY.

Prompt caching. Every request starts with the same bytes: the system prompt, then the tool list
(sorted, no per-run values), then the conversation, whose variable part (the question, tool results)
comes last. Providers with automatic prefix caching (OpenAI-family, DeepSeek, Gemini, Grok, a local
vLLM) need nothing more. Anthropic-family models need explicit ``cache_control`` breakpoints: one on
the system block (it covers the tools, which render before it), one on a long stable block of a
first message (the draft's catalogue), and one moving breakpoint on the last block of the newest
message. The Anthropic provider always sends them; the OpenAI-compatible provider sends them when
the model id names an Anthropic-family model (``anthropic/...``, ``claude``) or when
WF_AGENT_PROMPT_CACHE=on (for other models a router caches explicitly, such as Gemini or Qwen through
OpenRouter). On openrouter.ai a ``session_id`` derived from the model, system prompt and tool list
(no user data) keeps the steps of a run, and runs with the same prefix, on one upstream provider so
that its cache is warm. WF_AGENT_PROMPT_CACHE=off sends no breakpoint and no session_id.

The Anthropic provider has NOT been exercised against a live endpoint in this repository's tests
(no key was available); its request and response shapes follow the published Messages API and are
covered by unit tests. The OpenAI-compatible provider has been run against OpenRouter by hand
(docs/plan/live-assistant-test.md) and has an opt-in live test (tests/agent/test_agent_http.py,
WF_LIVE_LLM=1).
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit       # parsing only; the HTTP client is imported lazily in _post_json

ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_DEFAULT_MODEL = "claude-opus-5-5"
ANTHROPIC_DEFAULT_BASE = "https://api.anthropic.com"
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models for which the server-side refusal fallback is enabled when WF_AGENT_FALLBACKS=auto.
ANTHROPIC_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2",
                             "claude-fable-5-1")
MAX_RESPONSE_BYTES = 4 * 1024 * 1024        # the same limit is applied by http_client
RETRY_STATUS = (408, 409, 429, 500, 502, 503, 504, 529)
PROMPT_CACHE_MODES = ("auto", "on", "off")
CACHE_MARKER = {"type": "ephemeral"}
DEFAULT_HTTP_RETRIES = 3
MAX_HTTP_RETRIES = 8


def wants_cache_markers(model: str) -> bool:
    """Whether a model id names an Anthropic-family model, which caches only at explicit breakpoints.

    Covers router ids (``anthropic/claude-haiku-4.5``, ``~anthropic/claude-sonnet-latest``) and cloud ids
    that carry the family name (``us.anthropic.claude-...``, ``claude-...``).
    """
    m = (model or "").strip().lower()
    return m.startswith(("anthropic/", "~anthropic/")) or "claude" in m or ".anthropic." in m


def is_openrouter_host(host: str) -> bool:
    host = (host or "").rstrip(".").lower()
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _cache_mode(value: str | None) -> str:
    mode = (value or "auto").strip().lower()
    if mode not in PROMPT_CACHE_MODES:
        raise ProviderError("WF_AGENT_PROMPT_CACHE must be auto, on or off")
    return mode


def http_retries_from_env(env: dict | None = None) -> int:
    """WF_AGENT_HTTP_RETRIES: how often a failed request is sent again (0 to 8, default 3)."""
    env = os.environ if env is None else env
    raw = (env.get("WF_AGENT_HTTP_RETRIES") or "").strip()
    if not raw:
        return DEFAULT_HTTP_RETRIES
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if not 0 <= value <= MAX_HTTP_RETRIES:
        raise ProviderError(f"WF_AGENT_HTTP_RETRIES must be a whole number from 0 to {MAX_HTTP_RETRIES}")
    return value


class ProviderError(Exception):
    """The provider is misconfigured or a request failed."""


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[dict]            # [{"id", "name", "input"}]
    stop_reason: str                  # end_turn | tool_use | max_tokens | refusal | other
    # What the provider reported for this request; an empty dict when it reported nothing (the caller then
    # estimates). Keys: input_tokens (cache reads and writes included), output_tokens, cache_read_input_tokens,
    # cache_creation_input_tokens, and, only when the provider sends them, cost (its own figure, in its own
    # unit), cache_discount (what caching saved, same unit; negative when a cache write cost more),
    # served_model (the model that answered, when a router picked it) and served_provider (a router's upstream).
    usage: dict = field(default_factory=dict)
    assistant_message: dict = field(default_factory=dict)   # provider-native, appended to history unchanged


def is_loopback_host(host: str | None) -> bool:
    """True for localhost, 127.0.0.0/8 and ::1. Names are not resolved: only literals count."""
    if not host:
        return False
    host = host.strip("[]").rstrip(".").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_base_url(url: str, variable: str = "WF_AGENT_BASE_URL") -> tuple[str, bool]:
    """Validate a provider base URL; returns (host, is_loopback).

    https:// is accepted for any host. http:// is accepted only for a loopback host (a local
    model server); anything else would send the key and the request in clear text.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port      # raises ValueError on a malformed port
    except ValueError as exc:
        raise ProviderError(f"{variable} is not a valid URL: {exc}") from None
    if parts.scheme not in ("http", "https") or not host:
        raise ProviderError(f"{variable} must be an https:// URL (or http:// on localhost for a local server)")
    if parts.username or parts.password:
        raise ProviderError(f"{variable} must not contain credentials; use the provider's key variable")
    loopback = is_loopback_host(host)
    if parts.scheme == "http" and not loopback:
        raise ProviderError(f"{variable} uses http:// with the non-loopback host '{host}': refused, because the key "
                            "and the request would travel in clear text. Use https://, or http:// only for "
                            "localhost, 127.0.0.0/8 or ::1")
    return host, loopback


class Provider:
    """Common interface. Conversation history is kept in the provider's own message format."""

    name = "base"
    model = ""
    host = ""             # host the requests go to ("" for the mock)
    hosted = False        # True when requests leave this machine (the base URL is not loopback)
    # How the requests use the provider's prompt cache: "explicit" (cache_control breakpoints are sent),
    # "automatic" (no breakpoints; a stable prefix for providers that cache on their own), "off", or "none".
    prompt_cache = "none"

    def user_message(self, text: str) -> dict:
        return {"role": "user", "content": [{"type": "text", "text": text}]}

    def user_message_parts(self, stable: str, variable: str) -> dict:
        """A user message whose first part is long and the same across runs (a catalogue) and whose second
        part varies (a description). Providers that cache at explicit breakpoints put one after the first."""
        return {"role": "user", "content": [{"type": "text", "text": stable}, {"type": "text", "text": variable}]}

    def tool_results(self, results: list[dict]) -> list[dict]:
        """Messages that return tool results; each result is {"id", "name", "content", "is_error"}."""
        return [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"],
             **({"is_error": True} if r.get("is_error") else {})} for r in results]}]

    def complete(self, system: str, tools: list[dict], messages: list[dict], max_tokens: int,
                 json_schema: dict | None = None, timeout_s: float = 60.0) -> LLMResponse:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# HTTP (standard library only; imported lazily)
# ---------------------------------------------------------------------------

def _post_json(url: str, headers: dict, body: dict, timeout_s: float, retries: int | None = None) -> dict:
    """POST a JSON body and return the JSON object of the answer (see ``http_client`` for the behaviour:
    TLS verification, proxy, connection reuse, timeouts, retries with backoff and Retry-After)."""
    check_base_url(url)          # before the client is even imported: a refused URL opens nothing
    from . import http_client
    return http_client.post_json(url, headers, body, timeout_s,
                                 http_retries_from_env() if retries is None else retries)


def _transport_with_retries(retries: int | None):
    if retries is None:
        return _post_json

    def transport(url: str, headers: dict, body: dict, timeout_s: float) -> dict:
        return _post_json(url, headers, body, timeout_s, retries)
    return transport


# ---------------------------------------------------------------------------
# Anthropic Messages API
# ---------------------------------------------------------------------------

class AnthropicProvider(Provider):
    """Claude through ``POST /v1/messages``. Not exercised against a live endpoint here."""

    name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None, auth_token: str | None = None,
                 base_url: str | None = None, effort: str | None = "medium", fallbacks: str = "auto",
                 transport=None, prompt_cache: str = "auto", http_retries: int | None = None) -> None:
        self.model = model or ANTHROPIC_DEFAULT_MODEL
        self.api_key = api_key
        self.auth_token = auth_token
        if not (api_key or auth_token):
            raise ProviderError("no Anthropic credential: set ANTHROPIC_API_KEY (or ANTHROPIC_AUTH_TOKEN)")
        self.base_url = (base_url or ANTHROPIC_DEFAULT_BASE).rstrip("/")
        self.host, loopback = check_base_url(self.base_url, "WF_AGENT_BASE_URL (or ANTHROPIC_BASE_URL)")
        self.hosted = not loopback
        self.effort = None if effort in (None, "", "off", "none") else effort
        if fallbacks not in ("auto", "on", "off"):
            raise ProviderError("WF_AGENT_FALLBACKS must be auto, on or off")
        self.fallbacks = fallbacks == "on" or (fallbacks == "auto" and self.model in ANTHROPIC_FALLBACK_MODELS)
        # Every Claude model caches only at explicit breakpoints, so "auto" and "on" both send them.
        self.cache_markers = _cache_mode(prompt_cache) != "off"
        self.prompt_cache = "explicit" if self.cache_markers else "off"
        self._transport = transport or _transport_with_retries(http_retries)

    def user_message_parts(self, stable: str, variable: str) -> dict:
        first = {"type": "text", "text": stable, **({"cache_control": dict(CACHE_MARKER)} if self.cache_markers else {})}
        return {"role": "user", "content": [first, {"type": "text", "text": variable}]}

    def build_request(self, system: str, tools: list[dict], messages: list[dict], max_tokens: int,
                      json_schema: dict | None = None) -> tuple[str, dict, dict]:
        """(url, headers, body). The system prompt and tool list form the cached prefix: they are sent
        byte-identically on every step, with one cache breakpoint on the system block (it covers the tools,
        which render before it) and a moving one on the last block of the newest message. With a long stable
        first message (the draft's catalogue) that is three breakpoints; the API allows four."""
        system_block = {"type": "text", "text": system}
        if self.cache_markers:
            system_block["cache_control"] = dict(CACHE_MARKER)
        body: dict = {
            "model": self.model,
            "max_tokens": int(max_tokens),
            "system": [system_block],
            "messages": self._mark_last(messages) if self.cache_markers else list(messages),
        }
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
                             for t in tools]
        output_config: dict = {}
        if self.effort:
            output_config["effort"] = self.effort
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        if output_config:
            body["output_config"] = output_config
        headers = {"anthropic-version": ANTHROPIC_VERSION}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        else:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if self.fallbacks:
            # A request the safety classifiers decline is re-run on Anthropic's recommended fallback model.
            body["fallbacks"] = "default"
            headers["anthropic-beta"] = ANTHROPIC_FALLBACK_BETA
        return f"{self.base_url}/v1/messages", headers, body

    @staticmethod
    def _mark_last(messages: list[dict]) -> list[dict]:
        out = list(messages)
        if out and out[-1].get("role") == "user" and isinstance(out[-1].get("content"), list) and out[-1]["content"]:
            last = dict(out[-1])
            blocks = list(last["content"])
            blocks[-1] = {**blocks[-1], "cache_control": dict(CACHE_MARKER)}
            last["content"] = blocks
            out[-1] = last
        return out

    @staticmethod
    def parse_response(data: dict) -> LLMResponse:
        if data.get("type") == "error":
            raise ProviderError(f"provider error: {str(data.get('error', {}).get('message', ''))[:300]}")
        content = data.get("content") or []
        stop = data.get("stop_reason")
        text = "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        calls = [{"id": b.get("id", ""), "name": b.get("name", ""), "input": b.get("input")}
                 for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
        usage = data.get("usage") or {}
        cached = int(usage.get("cache_read_input_tokens") or 0)
        total_in = int(usage.get("input_tokens") or 0) + cached + int(usage.get("cache_creation_input_tokens") or 0)
        reason = {"end_turn": "end_turn", "stop_sequence": "end_turn", "tool_use": "tool_use",
                  "max_tokens": "max_tokens", "refusal": "refusal"}.get(stop, "other")
        if reason == "refusal":
            # Check the stop reason before reading content: a declined turn has nothing to run.
            calls = []
        reported = {"input_tokens": total_in, "output_tokens": int(usage.get("output_tokens") or 0),
                    "cache_read_input_tokens": cached,
                    "cache_creation_input_tokens": int(usage.get("cache_creation_input_tokens") or 0)}
        if isinstance(data.get("model"), str):
            reported["served_model"] = data["model"][:120]
        return LLMResponse(text=text, tool_calls=calls, stop_reason=reason,
                           usage=reported if isinstance(data.get("usage"), dict) else {},
                           # Thinking and fallback blocks are passed back unchanged on the next request.
                           assistant_message={"role": "assistant", "content": content})

    def complete(self, system, tools, messages, max_tokens, json_schema=None, timeout_s=60.0) -> LLMResponse:
        url, headers, body = self.build_request(system, tools, messages, max_tokens, json_schema)
        return self.parse_response(self._transport(url, headers, body, timeout_s))


# ---------------------------------------------------------------------------
# OpenAI-compatible Chat Completions (for example a local vLLM server)
# ---------------------------------------------------------------------------

class OpenAICompatibleProvider(Provider):
    """``POST {base}/chat/completions``: a local server such as vLLM, or a hosted router such as OpenRouter."""

    name = "openai_compatible"

    def __init__(self, model: str | None, base_url: str | None, api_key: str | None = None, transport=None,
                 prompt_cache: str = "auto", http_retries: int | None = None) -> None:
        if not base_url:
            raise ProviderError("WF_AGENT_BASE_URL is required for openai_compatible (for example http://localhost:8000/v1)")
        if not model:
            raise ProviderError("WF_AGENT_MODEL is required for openai_compatible")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.host, loopback = check_base_url(self.base_url)
        self.hosted = not loopback
        self.api_key = api_key
        self.structured_output = True     # cleared when the endpoint refuses response_format
        mode = _cache_mode(prompt_cache)
        # Explicit breakpoints for models that cache only there (Anthropic-family), or for any model on request.
        # Without them the request is exactly the plain Chat Completions shape a local server expects.
        self.cache_markers = mode == "on" or (mode == "auto" and wants_cache_markers(model))
        self.prompt_cache = "explicit" if self.cache_markers else ("off" if mode == "off" else "automatic")
        # OpenRouter routes requests with the same session_id to the same upstream provider, whose cache holds
        # the prefix. Other endpoints do not get the field (a strict server could reject an unknown one).
        self.session_affinity = mode != "off" and is_openrouter_host(self.host)
        self._transport = transport or _transport_with_retries(http_retries)

    def user_message(self, text: str) -> dict:
        return {"role": "user", "content": text}

    def user_message_parts(self, stable: str, variable: str) -> dict:
        if not self.cache_markers:
            return {"role": "user", "content": stable + variable}
        return {"role": "user", "content": [{"type": "text", "text": stable, "cache_control": dict(CACHE_MARKER)},
                                            {"type": "text", "text": variable}]}

    def tool_results(self, results: list[dict]) -> list[dict]:
        return [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in results]

    def session_key(self, system: str, tools: list[dict]) -> str:
        """The sticky-routing key: a digest of the model, system prompt and tool list (no question, no user data),
        so every step of a run, and every run with the same prefix, reaches the provider that cached it."""
        blob = json.dumps([self.model, system, tools], sort_keys=True, ensure_ascii=True).encode("utf-8")
        return "wf-" + hashlib.sha256(blob).hexdigest()[:32]

    def build_request(self, system, tools, messages, max_tokens, json_schema=None) -> tuple[str, dict, dict]:
        """(url, headers, body). Order of the prompt: system, tools, then the conversation with the newest and
        most variable part last. With cache markers, the system text is one block with a breakpoint (it covers
        the tools, which an Anthropic-family model reads before it) and the last block of the newest message
        carries a moving one; the stored history is not changed."""
        if self.cache_markers:
            system_message = {"role": "system",
                              "content": [{"type": "text", "text": system, "cache_control": dict(CACHE_MARKER)}]}
            conversation = self._mark_last(messages)
        else:
            system_message = {"role": "system", "content": system}
            conversation = list(messages)
        body: dict = {"model": self.model, "max_tokens": int(max_tokens), "temperature": 0,
                      "messages": [system_message, *conversation]}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": t["input_schema"]}} for t in tools]
        if json_schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "wf_draft", "schema": json_schema, "strict": True}}
        if self.session_affinity:
            body["session_id"] = self.session_key(system, tools)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        return f"{self.base_url}/chat/completions", headers, body

    @staticmethod
    def _mark_last(messages: list[dict]) -> list[dict]:
        """A copy of the conversation with a cache breakpoint on the last text of the newest user or tool message.

        Every user and tool message is sent as a list of text blocks (the breakpoint needs a block), so that a
        message has the same form in every later request and only the breakpoint moves.
        """
        out = []
        for message in messages:
            if message.get("role") in ("user", "tool") and isinstance(message.get("content"), str):
                message = {**message, "content": [{"type": "text", "text": message["content"]}]}
            out.append(message)
        if out and out[-1].get("role") in ("user", "tool"):
            content = out[-1].get("content")
            if isinstance(content, list) and content and isinstance(content[-1], dict) \
                    and content[-1].get("type") == "text":
                out[-1] = {**out[-1], "content": [*content[:-1], {**content[-1], "cache_control": dict(CACHE_MARKER)}]}
        return out

    @staticmethod
    def parse_response(data: dict) -> LLMResponse:
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("the provider returned no choices")
        choice = choices[0]
        message = choice.get("message") or {}
        calls = []
        for tc in message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                arguments = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                arguments = None      # the kernel rejects a non-object input and the model is told why
            calls.append({"id": tc.get("id", ""), "name": fn.get("name", ""), "input": arguments})
        finish = choice.get("finish_reason")
        reason = "tool_use" if calls else {"stop": "end_turn", "length": "max_tokens",
                                           "content_filter": "refusal"}.get(finish, "other")
        assistant = {"role": "assistant", "content": message.get("content")}
        if message.get("tool_calls"):
            assistant["tool_calls"] = message["tool_calls"]
        return LLMResponse(text=message.get("content") or "", tool_calls=calls, stop_reason=reason,
                           usage=OpenAICompatibleProvider.parse_usage(data), assistant_message=assistant)

    @staticmethod
    def parse_usage(data: dict) -> dict:
        """Token counts as the endpoint reports them; an empty dict when it reports none.

        ``prompt_tokens`` (cached tokens included) and ``completion_tokens`` are the Chat Completions names.
        Cache reads come from ``prompt_tokens_details.cached_tokens`` (OpenAI, OpenRouter), else from
        ``cache_read_input_tokens`` (gateways that pass Anthropic's names through) or ``prompt_cache_hit_tokens``
        (DeepSeek's own API). Cache writes come from ``prompt_tokens_details.cache_write_tokens`` (OpenRouter,
        for models with explicit caching), else ``cache_creation_input_tokens``. ``usage.cost`` and
        ``cache_discount`` (in ``usage`` or at the top level; what caching saved, negative when a cache write
        cost more than it saved) are passed on when present. They are the endpoint's own numbers and unit and
        are not checked here.
        """
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return {}

        def number(value) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value

        def count(value) -> int:
            return int(value) if number(value) and 0 <= value < 1e12 else 0

        out = {"input_tokens": count(usage.get("prompt_tokens")), "output_tokens": count(usage.get("completion_tokens"))}
        details = usage.get("prompt_tokens_details")
        details = details if isinstance(details, dict) else {}
        for key, sources in (("cache_read_input_tokens", ((details, "cached_tokens"), (usage, "cache_read_input_tokens"),
                                                          (usage, "prompt_cache_hit_tokens"))),
                             ("cache_creation_input_tokens", ((details, "cache_write_tokens"),
                                                              (usage, "cache_creation_input_tokens")))):
            for where, name in sources:
                if number(where.get(name)):
                    out[key] = count(where.get(name))
                    break
        cost = usage.get("cost")
        if number(cost) and 0 <= cost < 1e6:
            out["cost"] = float(cost)
        discount = usage.get("cache_discount", data.get("cache_discount"))
        if number(discount) and abs(discount) < 1e6:
            out["cache_discount"] = float(discount)
        if isinstance(data.get("model"), str):
            out["served_model"] = data["model"][:120]
        if isinstance(data.get("provider"), str):
            # A router's upstream provider: a cache lives with one provider, so a change of provider explains a miss.
            out["served_provider"] = data["provider"][:80]
        return out

    def complete(self, system, tools, messages, max_tokens, json_schema=None, timeout_s=60.0) -> LLMResponse:
        started = time.monotonic()
        if not self.structured_output:
            json_schema = None
        url, headers, body = self.build_request(system, tools, messages, max_tokens, json_schema)
        try:
            return self.parse_response(self._transport(url, headers, body, timeout_s))
        except ProviderError as exc:
            # Not every model behind a compatible endpoint accepts response_format. The reply is checked
            # against the schema on this side in any case, so ask once more without it and remember.
            if json_schema is None or not any(f"HTTP {code}" in str(exc) for code in (400, 404, 422)):
                raise
            self.structured_output = False
            url, headers, body = self.build_request(system, tools, messages, max_tokens, None)
            left = max(1.0, timeout_s - (time.monotonic() - started))
            return self.parse_response(self._transport(url, headers, body, left))


# ---------------------------------------------------------------------------
# Mock (scripted; used by the tests and for dry runs)
# ---------------------------------------------------------------------------

class MockProvider(Provider):
    """Replays a script. Each step: {"text": str, "tool_calls": [{"name", "input"}], "usage": {...}, "stop_reason": str}."""

    name = "mock"
    model = "mock"

    def __init__(self, script: list[dict] | None = None) -> None:
        self.script = list(script or [])
        self.requests: list[dict] = []
        self._n = 0

    def complete(self, system, tools, messages, max_tokens, json_schema=None, timeout_s=60.0) -> LLMResponse:
        self.requests.append({"system": system, "tools": copy.deepcopy(tools), "messages": copy.deepcopy(messages),
                              "max_tokens": max_tokens, "json_schema": json_schema})
        step = self.script[self._n] if self._n < len(self.script) else {"text": "(mock script exhausted)"}
        self._n += 1
        text = step.get("text", "")
        if not isinstance(text, str):
            text = json.dumps(text)
        calls = [{"id": c.get("id") or f"mock_{self._n}_{i}", "name": c.get("name", ""), "input": c.get("input")}
                 for i, c in enumerate(step.get("tool_calls", []))]
        content = ([{"type": "text", "text": text}] if text else []) + [
            {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["input"]} for c in calls]
        return LLMResponse(text=text, tool_calls=calls,
                           stop_reason=step.get("stop_reason") or ("tool_use" if calls else "end_turn"),
                           usage=dict(step.get("usage", {})),
                           assistant_message={"role": "assistant", "content": content})


def share_source_from_env(env: dict | None = None) -> bool:
    """Whether a hosted provider may be given user source files (WF_AGENT_SHARE_SOURCE, default off)."""
    env = os.environ if env is None else env
    value = (env.get("WF_AGENT_SHARE_SOURCE") or "off").strip().lower()
    if value == "on":
        return True
    if value in ("off", ""):
        return False
    # Anything else is a mistake worth stopping for: guessing here could send source code out.
    raise ProviderError("WF_AGENT_SHARE_SOURCE must be on or off (default off)")


def provider_from_env(env: dict | None = None) -> Provider | None:
    """The configured provider, or None when the assistant is off. Opens no connection."""
    env = os.environ if env is None else env
    kind = (env.get("WF_AGENT_PROVIDER") or "").strip().lower()
    if kind in ("", "off", "none", "0", "false"):
        return None
    model = (env.get("WF_AGENT_MODEL") or "").strip() or None
    base = (env.get("WF_AGENT_BASE_URL") or "").strip() or None
    if kind == "mock":
        script: list[dict] = []
        path = env.get("WF_AGENT_MOCK_SCRIPT")
        if path:
            with open(path, encoding="utf-8") as handle:
                script = json.load(handle)
            if not isinstance(script, list):
                raise ProviderError("WF_AGENT_MOCK_SCRIPT must hold a JSON list of steps")
        return MockProvider(script)
    cache = _cache_mode(env.get("WF_AGENT_PROMPT_CACHE"))
    retries = http_retries_from_env(env)
    if kind == "anthropic":
        return AnthropicProvider(model=model, api_key=env.get("ANTHROPIC_API_KEY") or None,
                                 auth_token=env.get("ANTHROPIC_AUTH_TOKEN") or None,
                                 base_url=base or env.get("ANTHROPIC_BASE_URL") or None,
                                 effort=env.get("WF_AGENT_EFFORT", "medium"),
                                 fallbacks=(env.get("WF_AGENT_FALLBACKS") or "auto").strip().lower(),
                                 prompt_cache=cache, http_retries=retries)
    if kind == "openai_compatible":
        return OpenAICompatibleProvider(model=model, base_url=base, api_key=env.get("OPENAI_API_KEY") or None,
                                        prompt_cache=cache, http_retries=retries)
    raise ProviderError(f"unknown WF_AGENT_PROVIDER '{kind}' (use anthropic, openai_compatible or mock)")


__all__ = ["Provider", "ProviderError", "LLMResponse", "AnthropicProvider", "OpenAICompatibleProvider",
           "MockProvider", "provider_from_env", "share_source_from_env", "check_base_url", "is_loopback_host",
           "wants_cache_markers", "is_openrouter_host", "http_retries_from_env", "ANTHROPIC_DEFAULT_MODEL",
           "ANTHROPIC_VERSION"]
