# Live assistant test

Run on 16 Dec 2026, 17:30 to 17:40 UTC, against a hosted model through OpenRouter
(`WF_AGENT_PROVIDER=openai_compatible`, `WF_AGENT_BASE_URL=https://openrouter.ai/api/v1`,
`WF_AGENT_MODEL=anthropic/claude-haiku-4.5`). The key is held by the environment's network proxy;
the tool was given a placeholder. All runs worked on a copy of the reference waveform, never on the
repository. Total spend reported by OpenRouter for the first five model calls: 0.0878 US dollars; with the repeat of run 3, about 0.14.

| # | Command | Result | Steps | Input / output tokens | Cost reported |
|---|---|---|---|---|---|
| 1 | `wf agent ask MODEL "…which connections cross a process boundary…" --deployment host_split` | Correct: four connections, all `shm_ring`, and it named the A-ARCH-06 note and the missing deadlines | 2 | 16304 / 348 | 0.0180 |
| 2 | `wf agent draft "…traffic generator, MAC scheduler, statistics sink, one Linux process…" --out model.json` | A new model built from three library components; the compiler reports 0 errors after 2 repair rounds; `wf validate` confirms | 4 | 9403 / 942 | 0.0141 |
| 3 | `wf agent ask MODEL "Prepare a proposal that fixes the A-ARCH-06 finding…"` | **No proposal.** The assistant explained the fix (a second context for one handler) and said correctly that no tool can express it | 5 | 48344 / 1450 | 0.0556 |
| 4 | `wf agent ask MODEL "…give c_app_mac a deadline of 2000 microseconds and queue depth 128…"` | Proposal `p643a4742c641` stored, 0 new errors, nothing applied | 2 | 15616 / 297 | 0.0171 |
| 5 | `wf agent apply MODEL p643a4742c641` then the same with `--approve` | Refused without `--approve`; with it: applied, backup written, "1 line(s) removed, 1 added (layout kept)", model still validates | none | none | none |

What this shows:

- The OpenAI-compatible provider works against a real endpoint: tool calls, the egress notice
  ("sending model slices and tool results to openrouter.ai; user source files are not sent"),
  usage reporting and the approval gate.
- A question costs about 2 US cents with this model and a draft about 1.5 cents. Run 3 shows how
  cost grows when the assistant searches for a tool that does not exist.

What it does not show:

- The Anthropic provider (`WF_AGENT_PROVIDER=anthropic`) has still not been run against a live
  endpoint.
- One model, five runs: no statement about reliability.

Repeat of run 3 after the fix (17:50 UTC, same model, 4 steps, 46960 / 698 tokens, cost 0.0505):
the assistant stored proposal `p0c321a973e8c`, which moves the `from_app` handler of the MAC to a
new context `from_app_ctx`, and said that shared state in user code must then be protected.
Applied with `--approve`: 2 lines changed, layout kept, `wf agent check` then reports 0 errors,
0 warnings, 0 notes, and the strict build passes.

**The changed waveform then failed 1 of 3 runs**: "1999 of 2000 PDUs returned intact; 1 corrupted".
The reference MAC keeps one queue that the `from_app` handler and the `slot` timer both use. With
both in one context no lock was needed; after the proposal they run in two threads. The proposal
is a valid model change that makes existing user code unsafe, and no check says so after it is
applied. Tracked as REQ-09c. Until that is fixed, do not apply this proposal in a showcase without
also changing the user code.

REQ-09c, what was done (not yet repeated against the live model): rule `A-CODE-11`
(`host/wf/agent/sharedstate.py`) reads the user files of an implementation (the implementation
file, the local headers it includes such as `MacScheduler_logic.h`, and the other non-test sources
of the component directory), follows calls from each handler and timer hook, and reports a
file-scope variable, a `static` local or a field of `<Comp>_state` that callbacks on two different
contexts use, with a write on at least one side. Atomic accesses and callbacks that take a lock on
their call path count as protected. On the reference waveform it reports nothing (AppSource's two
contexts share only atomics); with `from_app` moved to its own context it reports the MAC's
`state.tx` FIFO, written by `mac_from_app` and by `mac_slot`, which is the race seen above.
`wf agent check` lists such findings. A proposal made with `add_context`, `set_handler_context`,
`set_timer_context` or `remove_context` that creates such sharing carries them in `shared_state`
and `needs_acknowledgement: "shared_state"`, its notes start with WARNING, `wf agent show` prints
them, and `wf agent apply --approve` refuses it unless `--accept-shared-state` is also given. The
check runs again at apply time, so protecting the state in user code first also clears it. It is a
static heuristic, not a proof. The Studio's apply button does not yet pass the acknowledgement: it
shows the refusal message. Tests: `tests/agent/test_agent_shared_state.py`.

Gap found (run 3): the proposal tools can change connections, bindings, placement and properties,
but not the contexts, timers and handlers of an implementation. The assistant therefore cannot
propose the fix for its own A-ARCH-06 finding. Tracked as REQ-09b in the plan.

Repeat against the live model after REQ-09c (18:20 UTC, same model, 3 steps, 33983 / 681
tokens, cost 0.0374), on a scratch copy of the reference waveform: asked for a proposal that gives
the MAC's `from_app` handler its own context. The assistant stored the same proposal
`p0c321a973e8c` and its answer named the A-CODE-11 warning: "the `tx` state field is accessed by
both the `from_app` handler and the `slot` timer, which will now run concurrently". `wf agent apply
--approve` then refused it with `needs_acknowledgement`, naming field `tx` and the two callbacks
and contexts; nothing was applied. The race of the earlier run is now reported before the model
is changed, not found by a failed run afterwards.

## Prompt caching and the new HTTP client (M13), 16 Dec 2026, 22:45 to 23:05 UTC

Same set-up (OpenRouter, key put in by the network proxy, the request carried `Authorization:
Bearer proxy-injected`), now with the standard-library client of `host/wf/agent/http_client.py`
going through the environment's `HTTPS_PROXY` with TLS verified against `SSL_CERT_FILE`, and with
cache breakpoints for Anthropic-family models. All runs on scratch copies of the reference
waveform. Cost as reported by OpenRouter (`usage.cost`); no response carried `cache_discount`.

| # | What | Model | Input tokens (read from cache / written) | Output | Cost |
|---|---|---|---|---|---|
| 1 | Two identical requests, real system prompt and tool list, `max_tokens` 8, breakpoints on | `anthropic/claude-haiku-5.5` | 13096 (0 / 13092), then 13096 (13092 / 0) | 4, 4 | 0.0016389, 0.0001333 |
| 2 | The same with `WF_AGENT_PROMPT_CACHE=off` (no breakpoints: the state before this change) | `anthropic/claude-haiku-5.5` | 13096 (0 / 0), twice | 4, 4 | 0.0013116, 0.0013116 |
| 3 | The same, automatic caching, no breakpoints sent | `openai/gpt-5-nano` | 6658 (0 / 0), then 6658 (6528 / 0) | 0, 0 | 0.0003329, 0.0000718 |
| 4 | The opt-in test `WF_LIVE_LLM=1 pytest tests/agent/test_agent_prompt_cache.py -k live` (as row 1) | `anthropic/claude-haiku-5.5` | 13096 (0 / 13092), then 13096 (13092 / 0) | 4, 4 | 0.0016389, 0.0001333 |
| 5 | `wf agent ask MODEL "Which connections cross a process boundary on this deployment, and how are they bound?" --deployment host_split`: correct (four `shm_ring` connections), 2 steps | `anthropic/claude-haiku-4.5` | 21475 (10170 / 11297) | 499 | 0.0176413 |
| 6 | Run 5 repeated at once: same answer | `anthropic/claude-haiku-4.5` | 21475 (21467 / 0) | 499 | 0.0046497 |
| 7 | `wf agent ask MODEL "What deadline does the c_mac_phy connection have, and which queue depth?" --deployment host_split`: correct (2000 microseconds, depth 32), 2 steps | `anthropic/claude-haiku-4.5` | 20565 (19995 / 562) | 119 | 0.0033050 |
| 8 | `wf agent draft "A traffic generator feeding a MAC scheduler and a statistics sink, all in one Linux process."`: 0 errors after 1 repair round, 3 steps | `anthropic/claude-haiku-5.5` | 8825 (2979 / 5834) | 1437 | 0.0014787 |
| 9 | `wf agent draft "A traffic generator feeding a MAC scheduler with a loopback PHY, in one Linux process."`: 0 errors after 1 repair round, 3 steps | `anthropic/claude-haiku-5.5` | 8907 (6556 / 2339) | 2116 | 0.0014171 |
| 10 | Row 4 repeated at 23:04 on the final code: both requests read the prefix written less than five minutes before | `anthropic/claude-haiku-5.5` | 13096 (13092 / 0), twice | 4, 4 | 0.0001333, 0.0001333 |

Total reported for these calls: about 0.035 US dollars.

What this shows:

- Prompt caching works through OpenRouter for Anthropic-family models once breakpoints are sent
  (rows 1, 4 to 9), and did not without them (row 2: 0 cached tokens on an identical request).
  An OpenAI-family model caches the same prefix on its own (row 3).
- Within one `ask`, the second step reads the first step's prefix (row 5: 10170 tokens). Across
  runs within about five minutes the system prompt and tool list are read from the cache whatever
  the question (row 7), so a follow-up question costs about a fifth of a cold one with this model
  (0.0033 against 0.0176). The first request of a cold run costs more than without caching (cache
  writes are billed at 1.25 times the input price), so a single cold two-step question costs about
  the same as before (0.0176 against 0.0180 for run 1 of the first session).
- The second draft read the catalogue listing written by the first (row 9: 6556 tokens). With
  `anthropic/claude-haiku-4.5` that would not happen: its minimum cacheable prompt is 4,096 tokens
  and the draft's selection prefix is about 1,300.
- The `wf agent` usage line and the audit log now carry the cache reads and writes, the
  `prompt_cache` mode, the cost and the upstream providers (rows 8 and 9 were served by two
  different upstream providers across their steps, which the steps' different system prompts allow).

What it does not show: the Anthropic provider (`WF_AGENT_PROVIDER=anthropic`) is still not run
against a live endpoint; retries were not provoked live (no 429 or 5xx occurred); one router, a
handful of runs.
