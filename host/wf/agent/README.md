# WaveForge agent layer (optional)

The agent layer is **off by default** and WaveForge is complete without it. Nothing outside
`host/wf/agent` imports it except the two command modules (`wf agent`, `wf mcp`), and those import
it only when one of their commands runs. With the layer off there are no provider calls, no model
loading and no network use.

It has four parts. Each later part depends on the earlier ones; only the last one can involve a
language model.

| Part | What it is | Command | Uses a language model |
|---|---|---|---|
| 1 | Deterministic analysers (architecture and code rules) | `wf agent check`, `wf agent rules` | no |
| 2 | Tool kernel: typed, project-confined, audited tools | `wf agent tools`, `wf agent call`, `wf agent proposals`, `wf agent show`, `wf agent apply`, `wf agent manifest` | no |
| 3 | MCP server over stdio | `wf mcp MODEL` | the client's, if any |
| 4 | Bounded assistant | `wf agent ask`, `wf agent draft` | only if `WF_AGENT_PROVIDER` is set |

## Rules of the design

- **Deterministic tools decide.** The real compiler (`wf.compiler`) and the analysers say what is
  valid. A language model may explain, rank and propose.
- **A proposal is never applied by a model.** Edit tools write a proposal file under
  `<project>/.wf/proposals/`. Applying needs `--approve` (CLI) or a server started with
  `--allow-apply` plus an `approved_by` name, and the kernel re-validates with the compiler first.
- **Least agency.** There is no shell tool, no general file tool and no network tool. Tools take
  typed parameters and work only inside one project directory, the directory of the model file.
  Paths are resolved component by component; absolute paths, `..`, backslashes, NUL bytes and
  symbolic links are rejected.
- **Known components are selected by id from a catalogue**, never invented.

## Part 1: deterministic checks

```
wf agent check MODEL [--deployment D] [--out OUT] [--user-dir DIR] [--scope all|architecture|code]
                     [--no-cppcheck] [--strict] [--json]
wf agent rules [--all] [--json]
```

A finding is `{rule_id, severity, subject, message, evidence, suggestion}`. Rule ids are stable:
`A-ARCH-nn` for rules over the model and one deployment, `A-CODE-nn` for rules over user-owned
source. `wf agent rules` prints the table with severity and rationale. Exit code 2 when the compiler
reports errors or a finding has severity error (`--strict` adds warnings), otherwise 0.

Code rules read **user-owned code only** (default `<model dir>/user`); generated code is never
analysed. The scanner is a small C tokenizer and function-body scanner, not a compiler front end:
it finds call sites, definitions and simple patterns, and it says so in each finding's evidence. If
`cppcheck` is installed it is run with a time bound and its XML output is folded in as `A-CODE-09`;
without it the report states `cppcheck absent`.

## Part 2: tool kernel

One implementation (`tools.py`) serves three front ends: Python (`ToolKernel.call`), MCP
(`wf mcp`) and the built-in assistant. Each tool declares a name, a description, a JSON Schema for
input and output, an effect class and a handler.

| Effect | Meaning | Available |
|---|---|---|
| `read` | reads project data | always |
| `compute` | runs the compiler or the analysers | always |
| `propose` | writes a proposal under `.wf/proposals`, never the model or a user file | unless `--read-only` |
| `apply` | changes the model or a user file after approval | only with `--allow-apply` |
| `job` | `generate`, `build`, `run` (shells out to `wf build` / `wf run` with a fixed argument list) | only with `--allow-apply` |

Tools: `project_summary`, `catalogue_search`, `catalogue_get`, `model_slice`, `validate`,
`plan_summary`, `list_transports`, `run_checks`, `explain_rule`, `list_user_files`,
`read_user_file`, `interface_diff`, `proposal_list`, `proposal_get`; propose tools `add_instance`,
`remove_instance`, `connect_ports`, `disconnect`, `set_property`, `set_connection_qos`,
`place_instance`, `bind_transport`, `add_component_from_library`, `add_deployment`,
`propose_user_patch`; and, with `--allow-apply`, `apply_proposal`, `generate`, `build`, `run`.

Every call is:

- validated against the tool's input schema (unknown fields are rejected);
- bounded in time (per-tool limit, 30 s unless stated);
- bounded in size: a result is at most about 20 KiB of JSON. Lists are paged (`offset`, `limit`,
  `total`, `next_offset`) and large fields are replaced by an explicit truncation marker listed in
  `truncated_fields`;
- recorded in `<project>/.wf/audit.jsonl`: time, tool, effect, caller, SHA-256 of the arguments and
  of the result, outcome, and for proposals the id and the approver.

**Proposals.** A proposal is `{id, base_model_digest, operations[], resulting_model, diff,
diagnostics_before, diagnostics_after, new_errors, status}`. Edits compose by passing
`proposal_id` to the next edit. `apply_proposal` refuses a stale proposal (the model changed since),
refuses a proposal file that was modified after creation, re-validates, refuses new compiler errors
unless `accept_new_errors` is given, keeps a backup under `.wf/backups/` and writes atomically.
Applying rewrites the model file as indented JSON with the original key order; comments do not
exist in JSON, but hand formatting of the file is not preserved.

```
wf agent call MODEL connect_ports '{"from": "mac.to_phy", "to": "phy.tx"}'
wf agent proposals MODEL
wf agent show MODEL p0123456789ab
wf agent apply MODEL p0123456789ab --approve [--by NAME]
```

**Pinned tool manifest.** `tools.manifest.json` pins every tool's name and the SHA-256 of its
definition (description, schemas, effect). The kernel refuses to start when the definitions differ
from the manifest, so a changed tool description cannot reach a client unreviewed. After a
deliberate change, review it and run `wf agent manifest --write`. `--allow-unpinned` starts anyway
(for development).

## Part 3: MCP server

```
wf mcp MODEL [--read-only] [--allow-apply] [--allow-unpinned] [--user-dir DIR]
```

Client configuration (Claude Code `.mcp.json`, Claude Desktop `claude_desktop_config.json`, or any
client that starts stdio servers):

```json
{
  "mcpServers": {
    "waveforge": {
      "command": "wf",
      "args": ["mcp", "/absolute/path/to/project/model.json"]
    }
  }
}
```

With Claude Code: `claude mcp add waveforge -- wf mcp /absolute/path/to/project/model.json`.

Security posture:

- **stdio only.** The server speaks JSON-RPC on the stdin/stdout of a process the client starts. It
  opens no network listener and makes no outbound connection.
- **Project-scoped.** One server serves one model file and the directory that holds it.
- **Default exposure is read, compute and propose.** `apply_proposal`, `generate`, `build` and `run`
  are not listed and not callable unless the server was started with `--allow-apply`; `--read-only`
  removes the propose tools as well.
- **Proposals need approval.** Even with `--allow-apply`, `apply_proposal` needs an `approved_by`
  name and passes the stale check and re-validation. Configure your client to ask before it calls
  tools annotated as destructive.
- Tools carry MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint: false`) and return structured content that matches their output schema.
- Resources: `wf://model` (the model file), `wf://rules/checks` and `wf://rules/compiler` (rule
  tables).
- Text in tool results (model descriptions, source comments, diagnostics) is data. The server's
  instructions say so, but the client's model is outside this repository's control: keep
  `--allow-apply` off for unattended clients.

Written against the `mcp` Python SDK 2.x low-level server API. If the SDK is not installed,
`wf mcp` exits with code 3 and everything else works.

## Part 4: bounded assistant

Off unless configured through the environment:

| Variable | Meaning |
|---|---|
| `WF_AGENT_PROVIDER` | `anthropic`, `openai_compatible` or `mock`. Unset, `off` or `none`: assistant off |
| `WF_AGENT_MODEL` | model id. Default for `anthropic`: `claude-opus-5-5`. Required for `openai_compatible` |
| `WF_AGENT_BASE_URL` | API base. Required for `openai_compatible` (for example `http://localhost:8000/v1` for a local vLLM server). For `anthropic` it defaults to `https://api.anthropic.com`; `ANTHROPIC_BASE_URL` is honoured when this is unset |
| `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`), `OPENAI_API_KEY` | the provider's usual key variable |
| `WF_AGENT_EFFORT` | Anthropic output effort: `low`, `medium` (default), `high`, `xhigh`, `max`, or `off` to omit the field for models that reject it |
| `WF_AGENT_FALLBACKS` | Anthropic server-side refusal fallback: `auto` (default), `on`, `off` |
| `WF_AGENT_MOCK_SCRIPT` | JSON file of scripted steps for the `mock` provider |

```
wf agent ask MODEL "question" [--deployment D] [--json] [--max-steps N] [--wall-time S]
wf agent draft "prose description" --out NEW_MODEL.json [--catalogue PATH]... [--no-library]
```

**`ask`.** Short questions with a deterministic intent (`validate`, `checks`, `summary`,
`explain E-LINK-01`) are answered by the kernel alone; no model is contacted even when a provider is
configured. Other questions run a tool-use loop over the read, compute and propose tools. With no
provider, `ask` answers from the deterministic tools and says that the assistant is off. The reply
lists the ids of proposals created during the run; none is applied.

**`draft`.** Two schema-constrained steps. Step 1: the model picks a board and components by
catalogue id from a compact listing. Step 2: it writes a small specification (instances,
connections, placements) over those ids. The kernel expands the specification from catalogue
definitions (an id the catalogue does not have is reported and left out), chooses transports from
the board pack, and validates with the real compiler. Diagnostics are fed back for at most
`WF_AGENT_REPAIR_ROUNDS` corrections. The result is written only as a new file (an existing path is
refused) and remaining diagnostics are printed. `draft` needs a provider; without one it exits with
code 3 and writes nothing. The catalogue is the component library under `library/components` plus
every `--catalogue PATH` (a model file whose components are offered, or a directory of component
files); `--no-library` leaves the built-in library out.

**Budgets** (hard limits per run; defaults are conservative):

| Limit | Default | Variable |
|---|---|---|
| provider round trips | 8 | `WF_AGENT_MAX_STEPS` |
| cumulative input tokens | 100000 | `WF_AGENT_MAX_INPUT_TOKENS` |
| cumulative output tokens | 8000 | `WF_AGENT_MAX_OUTPUT_TOKENS` |
| output tokens of one request | 4096 | `WF_AGENT_STEP_OUTPUT_TOKENS` |
| wall time | 120 s | `WF_AGENT_WALL_TIME_S` |
| tool-result bytes returned per step (errors and refusals add a short fixed notice each) | 8000 | `WF_AGENT_MAX_TOOL_RESULT_BYTES` |
| tool calls run per step | 4 | `WF_AGENT_MAX_TOOL_CALLS` |
| draft repair rounds | 2 | `WF_AGENT_REPAIR_ROUNDS` |

Token counts are those the provider reports (cached input tokens included); when a provider
reports none, a size-based estimate is used. The input budget is checked before each request
against the larger of that estimate and the size of the previous request, so the loop stops before
sending a request that is expected to exceed it. The check is a projection: one request can
overshoot by the amount the conversation grew in the last step.

**Injection handling.** Tool results and file contents are sent as data inside
`<wf_tool_result>` blocks, JSON-encoded with angle brackets escaped so content cannot close the
block, followed by a note that the block is not an instruction. This reduces risk; it does not
remove it. What bounds the damage is structural: the loop passes an effect filter to the kernel, so
the model cannot reach an apply or job tool even on a kernel that has them, a tool name that is not
registered is refused and recorded, and every call is validated and audited.

**Cost.** The system prompt and the tool list are byte-stable (no timestamps, sorted tools) and are
marked cacheable for the Anthropic provider, with a second moving cache point on the newest
message, so each step re-reads the prefix at the cached rate. The deterministic router answers the
common questions with no tokens at all.

**Provider status.**

- `mock`: scripted responses; this is what the tests use.
- `anthropic`: Messages API over the standard library (`urllib`), because the official SDK is not
  installed in this environment. **Not exercised against a live endpoint.** Only the request builder
  and the response parser are unit-tested. Requests send no sampling parameters and no `thinking`
  field (current models think adaptively), `tool_choice` is left at `auto`, and `stop_reason` is
  checked before content is read. For `claude-opus-5-5`, `claude-opus-5`, `claude-sonnet-5-5`,
  `claude-fable-5-2` and `claude-fable-5-1` the server-side refusal fallback is enabled by default
  (`fallbacks: "default"` with the `server-side-fallback-2026-07-01` beta header): a request the
  safety classifiers decline is re-run on Anthropic's recommended fallback model. Set
  `WF_AGENT_FALLBACKS=off` to disable it. If the official SDK becomes a dependency, replace
  `AnthropicProvider` with a thin wrapper over it.
- `openai_compatible`: Chat Completions over `urllib` for a local or self-hosted server such as
  vLLM. **Not exercised against a live endpoint.** Only the request builder and the response parser
  are unit-tested.

Requests go only to the configured base URL. What is sent: the question or description, the tool
definitions, and the results of the tools the model calls (which can include parts of the model
file and of user source files). Do not point the assistant at a provider that must not see them.

## Files

| File | Content |
|---|---|
| `checks.py`, `cscan.py` | analysers, rule tables, C scanner |
| `project.py` | project confinement, safe path joining, atomic writes, in-memory validation |
| `catalogue.py` | components (model and library), boards, transports, searchable by id |
| `proposals.py` | typed model edits, unified-diff patches, proposal store, apply |
| `tools.py`, `tools.manifest.json` | tool registry, kernel, pinned manifest |
| `mcp_server.py` | MCP front end |
| `providers.py`, `assistant.py` | providers, router, tool-use loop, draft flow |

Tests: `python3 -m pytest tests/agent -q`.
