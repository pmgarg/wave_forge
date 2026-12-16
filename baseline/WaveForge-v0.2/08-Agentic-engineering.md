# 08 — Optional agent layer, tool contracts and security

Version 0.2 · 2026-12-16

**Purpose.** This document describes the optional agent layer of WaveForge v0.2: what it is for,
the three layers it is built from, the complete tool catalogue, how a proposed change reaches the
model, the MCP server, the threat model and its controls, and what it costs to run. The product
is complete without this layer. It is off by default.

> **Changes from v0.1**
> - The draft catalogue of 9 tools (`contracts/tools.json`, status `draft_not_admitted`) is
>   replaced by a typed tool kernel with 29 tools: 9 read, 5 compute, 11 propose, 1 apply, 3 job.
>   Section 3 maps every v0.1 tool to its v0.2 form.
> - The one generic `proposal_create` tool that took a free-form patch is split into ten typed
>   model edits and one user-file patch tool. A language model chooses an operation and its typed
>   arguments; it does not write JSON Patch against the model.
> - New first layer: deterministic analysers with stable rule ids (`A-ARCH-*`, `A-CODE-*`) that
>   need no language model. Most of the "analyse and correct doubtful things" requirement is met here.
> - Known components are a searchable catalogue. Edit tools take catalogue ids, so a component
>   cannot be invented.
> - Tool definitions are pinned by SHA-256 in a manifest that is checked at start-up.
> - Apply is reachable by a tool, which v0.1 forbade. It exists only when a person starts the
>   server with `--allow-apply`, and the built-in assistant never gets it. Section 5 states the deviation.
> - Reduced from v0.1: no project classification gate, no signed approvals bound to role and
>   expiry, no sandbox for build and run jobs. Section 7 lists what is not built.
> - Three operating modes become one switch: the provider variable. Unset means off.

![Agent layer and its controls](diagrams/07-agent-security.svg)

## 1. Role and modes

A language model is useful for explaining diagnostics, ranking findings, proposing an edit to the
architecture, drafting a first model from a description and suggesting a change to user code. It
is not needed, and not used, for schema validation, resolution, generation, memory accounting,
building, testing or release. It is absent from the deployed runtime.

Principles, binding on the implementation:

| Principle | Meaning |
|---|---|
| Off by default | With no provider configured there are no provider calls, no model loading and no network use. Nothing outside `host/wf/agent` imports the layer |
| Deterministic tools decide | The compiler, the analysers, the build and the tests give the verdicts. A model may explain, rank and propose |
| Least agency | No shell tool, no general file tool, no network tool. Tools take typed parameters and work inside one project directory |
| Catalogue ids, never inventions | Components, boards and transports are chosen by id from the catalogue. An unknown id is an error, not a new component |
| Proposals, not edits | An edit tool returns a proposal. Applying it is a separate, explicitly enabled, approved step that re-validates with the compiler |

Modes:

| v0.1 mode | v0.2 | How it is selected |
|---|---|---|
| `OFF` (default) | Off. The analysers, the tool kernel and the MCP server still work; they contain no model | `WF_AGENT_PROVIDER` unset, `off` or `none` |
| `LOCAL` | A local server with an OpenAI-compatible interface, for example vLLM | `WF_AGENT_PROVIDER=openai_compatible`, `WF_AGENT_BASE_URL`, `WF_AGENT_MODEL` |
| `APPROVED_REMOTE` | A hosted provider | `WF_AGENT_PROVIDER=anthropic` with the provider's usual key variable |
| — | A scripted provider for tests | `WF_AGENT_PROVIDER=mock` |

There is no fallback from one provider to another: one variable names one provider. v0.1's
field-level export policy and classification gate are not implemented; in v0.2 the person who sets
the provider variable decides what may leave the machine.

```mermaid
flowchart TD
  U[Question or request] --> R[Rule-based router]
  R -->|validate, checks, summary| D[Deterministic answer, no model]
  R -->|needs interpretation and a provider is set| M[Provider adapter]
  M -->|typed tool call| K[Tool kernel]
  K --> T1[Read and compute tools]
  K --> T2[Propose tools]
  T1 -->|bounded result, marked as data| M
  T2 --> P[(Pending proposal:<br/>diff, diagnostics before and after)]
  P --> H[Person reviews]
  H -->|approve, server started with --allow-apply| A[apply_proposal]
  A --> C[Compiler re-validates, stale base refused]
  C --> W[(model.json or user file, backup kept, audit record)]
```

## 2. Budget-friendly architecture

Three layers, cheapest first. Each works without the one after it.

| Layer | What it is | Needs a model | Command |
|---|---|---|---|
| 1. Deterministic analysers | Architecture rules on the model and the resolved plan; code rules on user-owned files | No | `wf agent check MODEL`, `wf agent rules` |
| 2. Typed tool kernel | One registry of tools with JSON schemas, used by direct Python calls, the MCP server and the assistant | No | `wf mcp MODEL` |
| 3. Bounded assistant | A router, then a tool-use loop with hard budgets | Only if a provider is set | `wf agent ask`, `wf agent draft` |

### 2.1 Analyser rules

Each finding has a rule id, a severity, a subject, a message, evidence and a suggestion. The rule
table is printed by `wf agent rules` and explained by the `explain_rule` tool.

| Rule | Severity | Finds |
|---|---|---|
| `A-ARCH-01` | warning | RPMsg bound to a data link |
| `A-ARCH-02` | warning | A deadline shorter than the receiver's timer period |
| `A-ARCH-03` | info | A data link that crosses domains without a deadline |
| `A-ARCH-04` | warning | A queue too shallow for the declared timer rates |
| `A-ARCH-05` | warning | A receiver that runs below its sender on a tight deadline |
| `A-ARCH-06` | info | Several high-rate handlers sharing one context |
| `A-ARCH-07` | warning | A `MANAGED` instance feeding a strict instance |
| `A-ARCH-08` | warning | A message close to or above the transport payload limit |
| `A-ARCH-09` | warning | An illustrative board pack or transport in a deployment |
| `A-ARCH-10` | info | An unused message, interface or component |
| `A-ARCH-11` | warning | A stack below the floor for the target kind |
| `A-ARCH-12` | warning | High fan-in on one context |
| `A-ARCH-13` | warning | A missing implementation for a target kind a deployment needs |
| `A-CODE-01` | error | Heap allocation in user code |
| `A-CODE-02` | error | A standard container or wrapper without a bounded memory resource |
| `A-CODE-03` | warning | Unbounded stack use: `alloca` or a variable-length array |
| `A-CODE-04` | warning | A blocking or non-real-time call in a hook |
| `A-CODE-05` | warning | A handler that keeps the message pointer |
| `A-CODE-06` | warning | An unchecked result of a generated send, commit or loan |
| `A-CODE-07` | warning | Recursion |
| `A-CODE-08` | error | A hook the generator declared that the user file does not implement |
| `A-CODE-09` | warning | A cppcheck finding, when cppcheck is installed |

Code rules read user-owned files only, never generated code. They use a small C token and
function-body scanner with comments and strings removed. They are heuristics: a clean report is
not a proof, and the heap guard at run time remains the enforcement for allocation.

### 2.2 Cost design

- **Deterministic first.** Validation, checks and summaries are answered by the router without a
  model. A model is called only when something is left to interpret and a provider is set.
- **Compact slices.** Tools return a part of the model or a summary of the plan, not the file.
  Every result is capped at 20 KiB of JSON, with truncation markers and paging parameters.
- **Stable prefix.** The system prompt and the tool list are byte-stable across calls and marked
  cacheable, so repeated turns pay the cached-input price for them.
- **Budgets.** Maximum steps, input tokens, output tokens, wall time and tool-result bytes per
  step. Reaching a budget ends the run with what was found; it never escalates.
- **Local works.** The same loop runs against a local OpenAI-compatible server.

The research behind this (`reference/sources.md`, note N4) reported provider caching discounts
and list prices from one provider's page (verified) and others from search summaries (reported).
No price is built into the tool, and no benchmark of models on WaveForge tasks has been run.

Budgets, v0.1 starting policy against the defaults in the code when this was written
(`host/wf/agent/assistant.py`; they are configurable and may change before delivery):

| Budget | v0.1 starting figure | v0.2 default |
|---|---|---|
| Steps (provider round trips) | 8 | 8 |
| Input tokens, cumulative | 12,000 | 100,000 |
| Output tokens, cumulative | 3,000 | 8,000 |
| Proposal or repair revisions | 2 | 2 repair rounds, `draft` only |
| Tool-result bytes | 256 KiB per tool output | 20 KiB per tool result, and 8,000 bytes of results per step to the model |
| Wall time | 120 s | 120 s |
| Tool calls per step | — | 4 |
| Estimated spend cap | $0.50 for a remote provider | None. There is no spend estimator; the bound is the token budget |

The input-token default is higher than v0.1's figure because it is cumulative over all steps and
includes the cached prefix. A cost-sensitive site should lower it.

## 3. Tool registry and permissions

One registry, in `host/wf/agent/tools.py`. Each tool has a name, a description, a JSON Schema for
its input and its output, an effect and a handler. Every call is validated against the input
schema, bounded in time (30 s by default) and in output size, and written to the audit log.

| Effect | Meaning | Available |
|---|---|---|
| read | Returns stored facts | Always |
| compute | Runs the compiler or the analysers; changes nothing | Always |
| propose | Stores a proposal under `.wf/proposals/`; changes neither the model nor user files | Unless the kernel is read-only |
| apply | Writes the model or a user file from an approved proposal | Only with `allow_apply` |
| job | Runs generate, build or run | Only with `allow_apply` |

The project is fixed when the kernel starts: it is the directory of the model file. Tools take no
project id and no path outside it. Paths are resolved and rejected on traversal and on symlinks.

### 3.1 Catalogue

| Tool | Effect | Inputs (`?` optional) | Returns |
|---|---|---|---|
| `project_summary` | read | — | Model id, counts, components with implementations, instances, deployments |
| `catalogue_search` | read | `query`, `kind?`, `target_kind?`, paging | Matching components (model and library), board packs and transports |
| `catalogue_get` | read | `id` | One catalogue entry in full |
| `model_slice` | read | `path?` (JSON pointer) or `element?` (id), paging | One part of the model |
| `explain_rule` | read | `rule_id` | Meaning and fix for a compiler diagnostic or analyser rule |
| `list_user_files` | read | `component?`, paging | User-owned source files |
| `read_user_file` | read | `component`, `file`, paging | One user file, at most 256 KiB |
| `proposal_list` | read | paging | Stored proposals and their status |
| `proposal_get` | read | `id`, `field`, paging | One field of a proposal, for results that were truncated |
| `validate` | compute | `deployment?`, paging | Compiler diagnostics |
| `plan_summary` | compute | `deployment` | Processes, contexts with timers and handlers, connections with transports, memory ledger |
| `list_transports` | compute | `deployment`, `connection` | Each transport the board offers for that connection, tried with the compiler, legal or not and why |
| `run_checks` | compute | `deployment?`, `scope?`, paging | Analyser findings |
| `interface_diff` | compute | `other_model_path` | Differences in messages, interfaces, ports and properties against another model in the project |
| `add_instance` | propose | `instance_id`, `component`, `properties?`, `placements?`, `auto_place?` | Proposal |
| `remove_instance` | propose | `instance_id` | Proposal; removes its connections, bindings and placements too |
| `connect_ports` | propose | `from`, `to`, `connection_id?`, `class?`, `queue_depth?`, `overflow?`, `deadline_us?`, `transports?`, `auto_bind?` | Proposal |
| `disconnect` | propose | `connection_id` | Proposal |
| `set_property` | propose | `instance_id`, `property`, `value` | Proposal |
| `set_connection_qos` | propose | `connection_id`, `queue_depth?`, `overflow?`, `deadline_us?`, `class?` | Proposal |
| `place_instance` | propose | `deployment`, `instance_id`, `domain`, `implementation`, `process?`, `rebind?` | Proposal |
| `bind_transport` | propose | `deployment`, `connection_id`, `transport`, `config?` | Proposal |
| `add_component_from_library` | propose | `library_id`, `instance_id?` | Proposal; copies the definition and the messages and interfaces it needs |
| `add_deployment` | propose | `deployment_id`, `board`, `copy_from?`, `placements?`, `bindings?`, `auto_bind?` | Proposal |
| `propose_user_patch` | propose | `component`, `file`, `unified_diff` | Proposal against one user-owned file |
| `apply_proposal` | apply | `id`, `approved_by`, `accept_new_errors?` | Writes the change; refuses a stale proposal |
| `generate` | job | `deployment`, `backends?`, `force?` | Generation summary |
| `build` | job | `deployment`, `strict?` | Build result, or "not available" |
| `run` | job | `deployment`, `duration_ms?` | The run report |

Every model-edit tool also accepts `proposal_id`, so several operations compose into one proposal.

### 3.2 From the v0.1 draft tools

| v0.1 tool | v0.2 | Change | Reason |
|---|---|---|---|
| `model_slice` | `model_slice` | Kept. Takes a JSON pointer or an element id; no `project_id` or `snapshot_sha256` | The project is fixed at start-up; staleness is caught by the base digest in a proposal |
| `validate` | `validate` | Kept. Optional deployment, paged | Same compiler, same rule ids |
| `resource_report` | `plan_summary` | Renamed and widened | The memory ledger is one part of the resolved plan; contexts and transports belong in the same view |
| `profile_lookup` | — | Dropped for now | It looked up official SCA tags in a pinned catalogue. The official list could not be imported, and the tool must not answer from memory. `explain_rule` covers WaveForge's own rule ids. It returns with the imported list |
| `symbol_query` | `list_user_files`, `read_user_file` | Replaced | No syntax-tree index is built. User files are small and bounded, and the code analysers do the structural work |
| `interface_diff` | `interface_diff` | Kept. Compares with another model file inside the project instead of a snapshot digest | No snapshot store in v0.2 |
| `build` | `build` | Kept as a job | Shells out to `wf build`; registered only with `allow_apply` |
| `test` | `run` | Narrowed and renamed | Runs a host deployment for a bounded time and returns its report. Suite selection by artefact digest is not implemented |
| `proposal_create` | Ten model-edit tools and `propose_user_patch` | Split | A typed operation can be validated and cannot touch a path it was not written for; a free-form patch can |
| — | `project_summary`, `catalogue_search`, `catalogue_get` | Added | Known components exposed as a catalogue |
| — | `list_transports`, `run_checks`, `explain_rule` | Added | The board pack's rules and the analysers as tools |
| — | `proposal_list`, `proposal_get` | Added | Review, and paging of large proposals |
| — | `apply_proposal`, `generate` | Added, gated | See section 5 |

v0.1 fields that are gone from every tool: `project_id`, `snapshot_sha256`, `role`, per-tool
`approval` and `implementation_digest`. What replaces them: one project per kernel, the base model
digest inside each proposal, the effect classes above, and one manifest that pins every tool.

### 3.3 Pinned manifest

`host/wf/agent/tools.manifest.json` holds, for each tool, the SHA-256 of its name, effect,
description and schemas. At start-up the kernel recomputes the hashes and refuses to start on a
mismatch unless `--allow-unpinned` is given. A reviewed change is recorded with
`wf agent manifest --write`. This guards against a tool definition being changed after it was
reviewed. It is a hash check, not a signature: it does not defend against someone who can rewrite
both the code and the manifest.

### 3.4 MCP server

`wf mcp MODEL [--allow-apply] [--read-only]` serves the same kernel to any MCP client.

| Property | v0.2 |
|---|---|
| Transport | stdio only. No network listener, so no token handling and no OAuth surface |
| Default tools | read, compute and propose: 25 tools |
| With `--allow-apply` | Adds `apply_proposal`, `generate`, `build`, `run` |
| With `--read-only` | read and compute only |
| Scope | One project directory |
| Resources | The model and the rule tables, where the SDK supports it |

MCP is a way to package the tools, not a trust boundary. The server trusts the person who started
it and nothing else: a client can only do what the registered tools allow. A remote, authenticated
MCP server as sketched in v0.1 is not built.

## 4. Agent run state machine

The bounded assistant is a single loop. There are no sub-agents and no recursion.

```
REQUESTED -> ROUTED -> (deterministic answer) -> COMPLETE
                    -> TOOL_OR_MODEL_STEP ... -> ANSWER_READY or PROPOSAL_READY -> COMPLETE
errors -> FAILED        budget reached -> LIMIT_REACHED
```

| Aspect | v0.2 |
|---|---|
| Router | Rule-based. Validate, checks and summary intents are answered without a model. With no provider it answers what it can and says the assistant is off |
| Tools in the loop | read, compute and propose only. The assistant is never given `apply_proposal` or a job tool, whatever the flags |
| Budgets | Steps, input tokens, output tokens, wall time, tool-result bytes per step. Checked before each call |
| End of run | An answer and the ids of any pending proposals. A proposal waits for a person; the run does not |
| `wf agent draft` | Two steps: the model proposes a model built from catalogue ids, the compiler validates it, diagnostics are fed back for a fixed number of repair rounds. The result is written only as a new file, with its remaining diagnostics reported |
| Unknown tool requested by the model | Refused and counted as a step |

v0.1's `APPROVAL_PENDING -> VALIDATING -> APPROVED_APPLY` states are not part of the run. Approval
and apply happen outside it, by a person, through `apply_proposal`.

## 5. Structured proposal and patch application

A proposal is a file under `<project>/.wf/proposals/<id>.json`:

| Field | Content |
|---|---|
| `id`, `status` | `pending`, `applied` or `stale` |
| `base_model_digest` | Digest of the model the proposal was computed against |
| `operations[]` | The typed operations, in order |
| `resulting_model` | The whole model after the operations (model edits) |
| `diff` | Unified diff of the canonical JSON, or of the user file |
| `diagnostics_before`, `diagnostics_after`, `new_errors` | Compiler diagnostics on both sides |

A proposal that introduces errors is still returned, marked, so the caller can repair it with a
further operation. Limits: 500 stored proposals, 200 operations per proposal, 256 KiB of diff.

`propose_user_patch` accepts a unified diff for one file under the user directory. Context and
removed lines must match the file. Generated files cannot be patched; they are recreated by the
generators.

Apply path:

1. A person starts the kernel or MCP server with `--allow-apply`. Without it the tool does not exist.
2. `apply_proposal {id, approved_by}` is called.
3. The base digest is compared with the current model. A changed model makes the proposal stale and it is refused.
4. The compiler validates the result again. New errors are refused unless `accept_new_errors` is set.
5. The file is written atomically, a backup of the previous content is kept, and an audit record is appended.

**Deviation from v0.1, stated plainly.** v0.1 said apply, release and deploy endpoints are never
exposed to an agent. In v0.2 `apply_proposal` is a tool. Three things bound it: it is absent
unless a person enables it at start-up, the built-in assistant never receives it, and it can only
apply a stored proposal that still matches the model and still validates. What it does not have is
v0.1's approval object: `approved_by` is a recorded string, not an authenticated identity, and
there is no role, scope or expiry. An MCP client started with `--allow-apply` could therefore
propose and apply in one session. Use `--allow-apply` only with a client whose tool calls you
confirm one by one.

Not carried over from v0.1: the independent verifier that builds baseline and candidate and runs
held-out tests before apply. In v0.2 the check before apply is compiler validation; building and
running the result is a separate step the person takes.

## 6. Threat model and controls

Assets: the model and user code, the build host, and anything a prompt could carry to a provider.
Threat sources: text inside the project that the model reads (comments in user files, descriptions
in a model or a library component, diagnostics, build output), a changed tool definition, a faulty
or manipulated model, and a careless start-up flag. No model output is trusted.

The references are the OWASP Top 10 for Agentic Applications 2026 [R13], the OWASP LLM Top 10
[R14], the MCP security guidance [R11] and the OWASP MCP cheat sheet [R12]. What our research
could check: the MCP revision changelog and the cheat sheet content were read (verified); the
agentic Top 10 was seen through secondary summaries only (reported), which confirmed the names of
ASI01 to ASI05, ASI09 and ASI10 and the "least agency" principle, and did not confirm the names of
ASI06 to ASI08. The mapping below is design intent, not an assessment.

| Risk | Reference | v0.2 control | Test | Not covered |
|---|---|---|---|---|
| Prompt injection through project content | ASI01 Agent Goal Hijack (reported) | Tool results and file contents go to the model inside delimited data blocks with an instruction that they are not instructions. The tool set contains nothing that can exfiltrate or execute | Mock scenario: an instruction injected in a tool result asks for a missing tool and for an apply tool; the loop must refuse | A model can still be misled into a wrong proposal; the person reviewing the diff is the control |
| Tool misuse, excessive agency | ASI02 Tool Misuse (reported); least agency | No shell, file or network tool. Typed parameters. Effects separated; apply and jobs absent by default | Apply tool not registered without the flag; malformed input rejected by schema | — |
| Privilege and identity abuse | ASI03 (reported) | stdio server, one project, the user's own rights, no credentials handled by tools | — | No roles, no authenticated approver |
| Tool-definition tampering, "rug pull" | ASI04 Supply Chain (reported); MCP cheat sheet: pin definitions by hash (verified) | Pinned manifest checked at start-up; first-party tools only; no discovery of third-party servers | Manifest tamper test | Hash, not signature |
| Unexpected code execution | ASI05 (reported) | The model cannot run code. Build and run are fixed commands with typed arguments, behind `--allow-apply`. No `shell=True` | Argument schema tests | Build and run execute the project's own code unsandboxed, with the user's rights |
| Path traversal and symlink escape | MCP cheat sheet: validate inputs (verified) | Paths resolved inside the project; traversal and symlinks rejected in `read_user_file` and `propose_user_patch` | Traversal and symlink tests | — |
| Memory or context poisoning | Theme of ASI06 to ASI08 (names not confirmed) | No persistent agent memory. Each run starts from the model and the catalogue | — | Library components are content: a poisoned description is data, but it is still read |
| Cascading failure, runaway loop | Same | Step, token, time and byte budgets; no sub-agents | Budget tests with the mock provider | — |
| Denial of wallet | LLM Top 10: unbounded consumption (not re-checked) | Token and step budgets; deterministic layers cost nothing; off by default | Budget tests | No spend estimator |
| Human trust exploitation | ASI09 (reported) | A proposal shows the exact diff and the diagnostics before and after; the tool never reports success it did not measure | Proposal content tests | Review quality is a human matter |
| Data leaving the machine | ASI10 Rogue Agents (reported) | Off by default; with no provider no network call is attempted; a local provider keeps everything on site | Test that fails if a socket is opened with no provider set | With a hosted provider, model slices and user-file excerpts are sent; there is no classification gate |
| Audit and non-repudiation | MCP guidance: log actions | Every call appended to `<project>/.wf/audit.jsonl`: time, tool, argument digest, result digest, effect, caller | Audit entry tests | The log is a plain file, not tamper-evident |

Because the server is stdio only, the OAuth classes of MCP attack (token passthrough, confused
deputy across clients, metadata discovery) have no surface in v0.2.

## 7. Isolation implementation

v0.1 designed a sandboxed runner: a dedicated user, namespaces, seccomp, resource limits,
read-only inputs, no network, and a disposable VM for untrusted packages. **None of that is built
in v0.2.** What v0.2 has instead is a smaller attack surface.

| v0.1 item | v0.2 |
|---|---|
| Sandboxed build and analysis runner | Not built. `build` and `run` call the `wf` commands as ordinary processes, and only with `--allow-apply` |
| Network deny for tools | No tool makes a network call. Provider calls are made by the assistant only, to the configured endpoint |
| Secrets from a credential broker | The provider key is read from the environment by the provider adapter and is never placed in a prompt or a tool result |
| Hardware runner with human authorisation | No tool touches hardware. Nothing in v0.2 runs on hardware |
| Signed, tamper-evident audit log | Plain append-only JSON lines |
| Output redaction and size limits | Size limits yes (20 KiB per result, bounded tails of build output); redaction no |
| cppcheck as an analyser | Run with a time bound; its XML output is parsed, not passed through |

Consequence: do not point the layer at a project you do not trust and then enable
`--allow-apply`. Building a project runs its code. The sandbox remains the target design for a
multi-user or untrusted-project setting.

## 8. Model evaluation and acceptance

No model has been evaluated on WaveForge tasks, and no live provider has been called. The
environment had no key and the tests must not depend on one.

| What | State |
|---|---|
| Analysers | Each rule has a positive and a negative fixture |
| Tool kernel | Schema validity, input rejection, each propose tool's model change and diagnostics delta, stale-proposal refusal, output cap and paging, audit entries, manifest tamper detection |
| MCP server | Round trip with the SDK's client: list tools, call `validate` and `connect_ports` |
| Assistant loop | Exercised with the mock provider only: budgets, refusal of an unknown or apply tool requested through injected text, `draft` producing a model that validates |
| No provider | A test fails if any network call is attempted |
| Hosted and local providers | Written against the documented interfaces; **not exercised against a live endpoint** |
| Model quality, false fixes, cost per task | Not measured |

These are the tests the agent package was specified to deliver. Whether they exist and pass at
delivery is recorded in `docs/status.md` in the repository, not here.

v0.1's evaluation plan stands and is still to do: a held-out corpus of model mistakes, memory
violations, build errors and transport mismatches, with adversarial injection cases; a comparison
of the deterministic baseline, a local model and a hosted model under the same budget; false
acceptance and data leakage as zero-target metrics. Until it is run, a suggestion from the
assistant is a suggestion. It is never evidence of correctness, and no autonomy is granted on the
strength of a model's confidence.

The research note on model quality (N4) reported that unaided models still fail a large share of
embedded and RTL tasks on hard benchmarks, and that the pattern with the best support is a model
that proposes while deterministic tools decide. Those figures are reported, not verified, and are
the reason for the order of the three layers.
