# Live assistant test

Run on 16 Dec 2026, 17:30 to 17:40 UTC, against a hosted model through OpenRouter
(`WF_AGENT_PROVIDER=openai_compatible`, `WF_AGENT_BASE_URL=https://openrouter.ai/api/v1`,
`WF_AGENT_MODEL=anthropic/claude-haiku-4.5`). The key is held by the environment's network proxy;
the tool was given a placeholder. All runs worked on a copy of the reference waveform, never on the
repository. Total spend reported by OpenRouter for the five model calls: 0.0878 US dollars.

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

Gap found (run 3): the proposal tools can change connections, bindings, placement and properties,
but not the contexts, timers and handlers of an implementation. The assistant therefore cannot
propose the fix for its own A-ARCH-06 finding. Tracked as REQ-09b in the plan.
