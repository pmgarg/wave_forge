# WaveForge agent layer (optional)

The agent layer is **off by default** and WaveForge is complete without it. Nothing outside
`host/wf/agent` imports it except the two command modules (`wf agent`, `wf mcp`), and those import
it only when one of their commands runs. With the layer off there are no provider calls, no model
loading and no network use.

## What leaves your machine

With the default configuration: **nothing**. The checks, the tool kernel and the MCP server make no
outbound connection. Data leaves only when you set `WF_AGENT_PROVIDER` to a provider at an address
that is not on this machine, and then only this:

| Sent to the provider | When |
|---|---|
| your question or description, the tool definitions, and the results of the tools the model calls: slices of the model file, compiler diagnostics, analyser findings (which quote short lines of evidence from user code), file names | `wf agent ask` with a hosted provider, for questions the deterministic router does not answer |
| your description and the catalogue entries (component, board and transport definitions) | `wf agent draft` |
| **user source files** (`read_user_file`, patch proposals) | **never by default.** Only with `WF_AGENT_SHARE_SOURCE=on`, and then only the files the model asks for |

- A provider is *hosted* when the host of its base URL is not loopback (`localhost`, `127.0.0.0/8`,
  `::1`). For a hosted provider, `read_user_file` and `propose_user_patch` are removed from the
  tool list and refused if called anyway, and a stored source patch cannot be read back, unless
  `WF_AGENT_SHARE_SOURCE=on`. The default is `off`; any value other than `on` or `off` is an error.
  A local (loopback) provider gets these tools, because nothing leaves the machine.
- The first time a hosted provider is used in a process, one line on stderr says where data goes:
  `assistant: sending model slices and tool results to <host>; user source files are sent only when
  the model calls read_user_file` (or `... are not sent (WF_AGENT_SHARE_SOURCE is off)`).
- The base URL must be `https://`. Plain `http://` is accepted only for a loopback host; anything
  else is refused with an error that names `WF_AGENT_BASE_URL`, before any connection is opened.
  A URL with a user name or password in it is refused.
- Redirects are never followed. A 3xx answer from the provider is an error, so the API key and the
  request body are not re-sent to another address. Requests to a loopback address bypass any
  proxy configured in the environment.
- TLS is always verified (system CA store, plus the bundle named by `SSL_CERT_FILE` or
  `REQUESTS_CA_BUNDLE`); there is no setting that turns verification off. An `HTTPS_PROXY` is used
  through a CONNECT tunnel, so the proxy sees the host name but not the key or the request.
- On `openrouter.ai` the request carries a `session_id`: a digest of the model id, the system prompt
  and the tool list, the same for every user of this WaveForge version. It keeps the steps of a run
  on one upstream provider (prompt caching, see "Cost"); it holds nothing about you or the project.
  `WF_AGENT_PROMPT_CACHE=off` leaves it out.
- An MCP client (Part 3) is a program you start yourself: what its model sees is governed by that
  client, not by the settings above. `wf mcp --read-only` and your client's own settings apply.

## Parts

It has four parts. Each later part depends on the earlier ones; only the last one can involve a
language model.

| Part | What it is | Command | Uses a language model |
|---|---|---|---|
| 1 | Deterministic analysers (architecture and code rules) | `wf agent check`, `wf agent rules` | no |
| 2 | Tool kernel: typed, project-confined, audited tools | `wf agent tools`, `wf agent call`, `wf agent proposals`, `wf agent show`, `wf agent apply`, `wf agent manifest`, `wf agent audit verify` | no |
| 3 | MCP server over stdio | `wf mcp MODEL` | the client's, if any |
| 4 | Bounded assistant | `wf agent ask`, `wf agent draft` | only if `WF_AGENT_PROVIDER` is set |

## Rules of the design

- **Deterministic tools decide.** The real compiler (`wf.compiler`) and the analysers say what is
  valid. A language model may explain, rank and propose.
- **A proposal is never applied by a model.** Edit tools write a proposal file under
  `<project>/.wf/proposals/`. Applying is done by a person, in a front end where a person acts:
  `wf agent apply MODEL ID --approve` on the command line, or a click in the Studio. The MCP server
  and the assistant have no way to apply, generate, build or run, whatever flags are given. The
  kernel re-validates with the compiler before it writes.
- **Least agency.** There is no shell tool, no general file tool and no network tool. Tools take
  typed parameters and work only inside one project directory, the directory of the model file.
  Paths are resolved component by component; absolute paths, `..`, backslashes, NUL bytes and
  symbolic links are rejected.
- **Known components are selected by id from a catalogue**, never invented.

## Part 1: deterministic checks

```
wf agent check MODEL [--deployment D] [--out OUT] [--user-dir DIR] [--scope all|architecture|code]
                     [--aep DOMAIN=PROFILE]... [--no-cppcheck] [--strict] [--json]
wf agent rules [--all] [--json]
wf agent aep [--profile sca_aep|lw_aep] [--json]
```

A finding is `{rule_id, severity, subject, message, evidence, suggestion}`. Rule ids are stable:
`A-ARCH-nn` for rules over the model and one deployment, `A-CODE-nn` for rules over user-owned
source. `wf agent rules` prints the table with severity and rationale. Exit code 2 when the compiler
reports errors or a finding has severity error (`--strict` adds warnings), otherwise 0.

There are 17 architecture rules (`A-ARCH-01` to `A-ARCH-17`) and 11 code rules (`A-CODE-01` to
`A-CODE-11`). Code rules read **user-owned code only** (default `<model dir>/user`), with one
exception: `A-CODE-10` also reads the generated per-component sources when `--out` is given. The
scanner is a small C tokenizer and function-body scanner, not a compiler front end: it finds call
sites, definitions and simple patterns, and it says so in each finding's evidence. If `cppcheck` is
installed it is run with a time bound and its XML output is folded in as `A-CODE-09`; without it
the report states `cppcheck absent`.

Some rules worth knowing:

- `A-ARCH-17` (error): a connection bound to `direct` runs the receiver's handler in the sender's
  thread. That is safe only into a component without timers, whose inputs are all `direct` from one
  sender that has a single context, and when the `direct` connections form no cycle. The finding
  lists every reason that applies and carries the change that removes it as a typed proposal:
  `bind_transport` with `transport: local_queue` (`evidence.proposal`). It states the same
  condition as the resolver's rule for `direct`, so the compiler error and the explanation point at
  the same connection.
- `A-CODE-05`: a handler keeps a pointer to its message. Targets that outlive the call are reported:
  component state, file-scope variables and **function-static** variables (`static const Pdu *last;`
  inside the handler, also when initialised in the declaration). A local alias (`const Pdu *p = msg;`)
  is followed one assignment at a time.
- `A-CODE-06`: the result of a generated `_send`, `_commit` or `_loan` is ignored. A call whose
  value is used through a conditional expression (`rc = a ? X_commit(..) : Y_commit(..);`) is not
  reported.
- `A-CODE-11` (warning): state shared by callbacks that the model puts on different contexts of one
  component (`sharedstate.py`). Handlers and timers on one context are serialised; on two contexts
  they run concurrently. The rule follows calls inside the implementation file, the local headers it
  includes and the other non-test sources of the component directory, and reports a file-scope
  variable, a `static` local or a field of `<Comp>_state` that callbacks on two contexts use, with a
  write on at least one side. Atomic accesses (`atomic_*`, `_Atomic` / `atomic_*` fields,
  `std::atomic` members) and callbacks that take a lock on their call path count as protected; that
  is a heuristic, not a proof. A context-split proposal (`add_context`, `set_handler_context`,
  `set_timer_context`, `remove_context`) that creates such sharing carries the findings in
  `shared_state` and `needs_acknowledgement: "shared_state"`, and `wf agent apply` refuses it
  unless `--accept-shared-state` is given as well as `--approve` (judged again against the user
  files at apply time, so changing the user code first also clears it).
- `A-ARCH-14` (warning): a property of kind `allocation` on a component that is not a device.
  `A-ARCH-15` (warning): an operation with a reply whose client implementation has no handler for
  the reply port. `A-ARCH-16` (note): request and reply share no integer field to correlate on.

**Model shapes.** Properties of type `string`, `struct` and `sequence` with `kinds`, and interfaces
of style `request_reply` and `operations`, are accepted everywhere. The architecture rules and the
per-connection tools work on the lowered model (the push connections `c__op` and `c__op_reply` the
loader derives), so a finding may name a lowered connection or port; hooks are named after the
lowered ports (`Comp_on_port_op`, `Comp_on_port_op_reply`). Tools that take a connection id take
the id as written in the model file.

### AEP limits check (`A-CODE-10`)

> **Indicative: derived from POSIX option groups, unverified against the official SCA 4.1
> Appendix B tables.** A finding from this rule is a prompt to look the function up in Appendix B.
> It is not a statement about the standard, and its absence is not evidence of anything.

The rule reports calls from component code to functions outside the allow-list of the Application
Environment Profile assumed for the component's domain: `lw_aep` (SCA 4.1 Lightweight AEP) for a
component placed on an `rtos` domain, `sca_aep` (SCA 4.1 AEP) for one placed on a `linux` domain.
`--aep DOMAIN=PROFILE` selects per board domain or per target kind (`--aep rpu=sca_aep`,
`--aep linux=lw_aep`, `--aep rpu=off`); a bare `--aep off` turns the rule off.

- The allow-lists are data: `aep_profiles.json` (POSIX option groups with their functions, and the
  groups each profile draws on). They were written from memory of POSIX.1-2008 and POSIX.13 and
  were not compared with Appendix B; the file says so in its `label`, and a copy whose label was
  changed is refused when it is loaded. `wf agent aep` prints the profiles. Correct the data file, not your
  code, when a function is wrongly listed.
- Always allowed: `wf_*` and generated `wfgen_*` calls, the component's own functions (those
  defined or declared in its sources, in the generated headers, or in shared user code outside the
  component directories), function-like macros it defines, and compiler built-ins.
- Dynamic memory (`malloc`, `calloc`, `realloc`, `free`, `new`) is left to `A-CODE-01` and is not
  reported twice.
- Findings are warnings with `file:line`, never errors. A known POSIX function outside the profile
  is reported with the group it belongs to; a call to a function the data file does not know at
  all is reported as unknown. In C++ sources only known POSIX names are reported.
- Scanned: user sources per component, and with `--out` the generated sources under
  `gen/components/<Component>/`. Test files (`test_*`) are skipped. Shared user code is checked
  against every profile in use.

## Part 2: tool kernel

One implementation (`tools.py`) serves three front ends: Python (`ToolKernel.call`), MCP
(`wf mcp`) and the built-in assistant. Each tool declares a name, a description, a JSON Schema for
input and output, an effect class and a handler.

| Effect | Meaning | Available |
|---|---|---|
| `read` | reads project data | always |
| `compute` | runs the compiler or the analysers | always |
| `propose` | writes a proposal under `.wf/proposals`, never the model or a user file | unless `--read-only` |
| `apply` | changes the model or a user file after approval | only `wf agent apply --approve` and the Studio |
| `job` | `generate`, `build`, `run` (`wf build` / `wf run` in the isolated tool runner, see "Isolated tool runner") | only `wf agent call ... --approve` and the Studio |

Tools: `project_summary`, `catalogue_search`, `catalogue_get`, `model_slice`, `validate`,
`plan_summary`, `list_transports`, `run_checks`, `explain_rule`, `list_user_files`,
`read_user_file`, `interface_diff`, `proposal_list`, `proposal_get`; propose tools `add_instance`,
`remove_instance`, `connect_ports`, `disconnect`, `set_property`, `set_connection_qos`,
`place_instance`, `bind_transport`, `add_component_from_library`, `add_deployment`, `add_context`,
`set_handler_context`, `set_timer_context`, `remove_context`, `set_cpp_memory`, `propose_user_patch`;
and, for the command line and the Studio only, `apply_proposal`, `generate`, `build`, `run` (34 tools in all;
`wf agent tools MODEL --all` lists them; listing does not make them callable).

**What the proposal tools can and cannot change.** One statement (`EDIT_SCOPE` in `tools.py`) is
shown wherever a model or a client reads about the tools: in the description of `project_summary`,
in the assistant's system prompt and in the MCP server instructions.

| Can be proposed | Tools |
|---|---|
| instances and their property overrides | `add_instance`, `remove_instance`, `set_property` |
| connections and their delivery settings | `connect_ports`, `disconnect`, `set_connection_qos` |
| placement and transport binding per deployment, a new deployment | `place_instance`, `bind_transport`, `add_deployment` |
| a component copied from the catalogue | `add_component_from_library` |
| the contexts of an implementation, and which context runs each port handler and timer | `add_context`, `set_handler_context`, `set_timer_context`, `remove_context` |
| the C++ API and pmr arena of a language `cpp` implementation (`cpp_api`, `memory`) | `set_cpp_memory` |
| a user source file, by patch | `propose_user_patch` |

Not covered by any tool, and the statement says so in order that a model reports it instead of
searching: messages, interfaces, the ports and property declarations of a component, timer periods
and overrun policy, adding or removing timers, memory profile and language of an implementation,
removing a component or a deployment, board packs, generated code, anything outside the project.

**Execution structure.** `add_context` (component, implementation, id, priority, stack_bytes,
optional affinity), `set_handler_context` (component, implementation, port, context),
`set_timer_context` (component, implementation, timer, context) and `remove_context` (component,
implementation, id) edit one implementation of a component definition, so the change applies to
every instance placed with that implementation; the proposal's notes list them. The two `set_`
tools accept `create_context: {priority, stack_bytes}` to add the context in the same step.
`remove_context` refuses a context that a handler or timer still uses and names the users. For a
`request_reply` or `operations` port the handler port is the lowered id (`port_op`,
`port_op_reply`). Like every edit, the result is checked by the compiler and new errors are
reported in the proposal (a handler on a port that is not a provides port gives `E-EXEC-02`).
Handlers and timers on different contexts of one component run concurrently: the notes say so,
because state they share in user code then needs protection.

**C++ API and pmr arena (PMR hook, REQ-07).** `set_cpp_memory` (component, implementation, and any of
`cpp_api` `hooks`/`class`, `pmr_bytes` 256..268435456, `pmr_resource` `pool`/`monotonic`) edits one
language `cpp` implementation; other languages are refused (the language itself is out of reach). A
value `null` removes the setting, so its default applies (hooks, 16384 bytes, pool), and an empty
`memory` is removed. `cpp_api hooks` has no arena: its memory settings are removed with a note, and
giving `pmr_bytes` or `pmr_resource` with it is refused. A change of `cpp_api` is noted as needing new
user code, since `wf generate` does not overwrite existing user files. `project_summary` shows
`cpp_api` and `memory` of the implementations that set them, and `interface_diff` names a `cpp_api`
change.

**Findings that carry their fix.** `A-ARCH-06` (several high-rate sources on one context) and
`A-ARCH-17` (unsafe `direct` binding) put the change that removes them in `evidence.proposal`:
`{tool, arguments}`, and for more than one step `then: [{tool, arguments}, ...]`, where each later
step takes the `proposal_id` returned by the step before. For `A-ARCH-06` every source but one (a
timer stays where it is) moves to a new context with the priority and stack of the shared one:

```
wf agent call MODEL set_handler_context '{"component": "MacScheduler", "implementation": "linux_c",
    "port": "from_app", "context": "from_app_ctx", "create_context": {"priority": 50, "stack_bytes": 65536}}'
```

Every call is:

- validated against the tool's input schema (unknown fields are rejected);
- bounded in time (per-tool limit, 30 s unless stated);
- bounded in size: a result is at most about 20 KiB of JSON. Lists are paged (`offset`, `limit`,
  `total`, `next_offset`) and large fields are replaced by an explicit truncation marker listed in
  `truncated_fields`;
- recorded in `<project>/.wf/audit.jsonl`: time, tool, effect, caller, SHA-256 of the arguments and
  of the result, outcome, and for proposals the id and the approver. Apply and job calls also
  record `approval_source`: `cli` or `studio`. A provider run adds one line of its own
  (`assistant.ask` or `assistant.draft`, see "Token usage"), every request to a provider one
  `assistant.prompt` line (SHA-256 and size of what was sent, never the text), and every approval
  one `approval` line. The log is tamper-evident (see "Audit log").

**Proposals.** A proposal is `{id, base_model_digest, operations[], resulting_model, diff,
diagnostics_before, diagnostics_after, new_errors, status}`. Edits compose by passing
`proposal_id` to the next edit. `apply_proposal` refuses a stale proposal (the model changed since),
refuses a proposal file that was modified after creation, re-validates, refuses new compiler errors
unless `accept_new_errors` is given, keeps a backup under `.wf/backups/` and writes atomically.
Every proposal result carries `content_sha256`, the hash a person's approval is bound to.

**Applying keeps the layout of the model file** (`jsonfmt.py`). Values that did not change are
copied character for character; objects keep the order of their keys (new keys go after the
existing ones); array elements are matched by `id`, so adding or removing one leaves the others
alone; a new element is written like its neighbours (on one line if they are) with the file's
indent width and line endings. Changing one value of the hand-formatted reference model changes
one line. The rewritten text is parsed and compared with the proposal before it is written. If the
layout cannot be kept (for example a file with duplicate keys), the file is written as indented
JSON in the original key order instead, and the result says so: `layout_kept: false`. The result
also reports `lines_changed: {removed, added}`, and `wf agent apply` prints it.

`set_property` takes a scalar, a string, a list of scalars (sequence) or an object (struct); the
compiler checks the value against the property's declaration.

```
wf agent call MODEL connect_ports '{"from": "mac.to_phy", "to": "phy.tx"}'
wf agent proposals MODEL
wf agent show MODEL p0123456789ab
wf agent apply MODEL p0123456789ab --approve [--by NAME] [--content-sha256 HASH]
wf agent audit verify MODEL [--expect-head HASH] [--json]
wf agent call MODEL build '{"deployment": "host_linux"}' --approve     # job tools: generate, build, run
```

**Approval.** The apply tool and the job tools exist only on a kernel built with
`ToolKernel(model, allow_apply=True, approval_source="cli" | "studio")`. `approval_source` is
keyword-only, must be one of those two values, and names the front end where a person gave the
go-ahead; it is stored in the proposal and in the audit line next to `approved_by` (the person's
name, kept for the record and not treated as proof of anything). Only two places build such a
kernel: `wf agent apply` / `wf agent call` after `--approve`, and the Studio service when a person
clicks. The MCP server refuses to serve such a kernel and filters by effect on every call; the
assistant loop refuses to run on one. `wf agent call` never applies a proposal, with or without
`--approve`. This is a rule enforced in the code paths of this package, not a cryptographic
boundary: other Python code in the same process can construct the kernel with the same arguments.

For the Studio: `ToolKernel(model_path, allow_apply=True, approval_source="studio", caller="studio")`,
built in the request handler of the button, then `approvals.grant(kernel.project, proposal, name,
"studio", content_sha256_from_the_card)` and `call("apply_proposal", {"id": pid, "approved_by": name})`.
Use a kernel without `allow_apply` for everything else, including anything the assistant drives.

**No self-approval (WF-SEC-06, `approvals.py`).** Applying needs more than an apply-capable kernel:
an approval record `.wf/approvals/<id>.json` bound to the proposal's `content_sha256` (its id,
revision, operations, base digests and resulting model or file content). `ProposalStore.apply`
refuses without one (`not_approved`) and when the proposal changed after the approval
(`stale_approval`: another operation added, the file edited); an approval is used once. Only
`approvals.grant` creates one, and only the two human front ends call it: `wf agent apply --approve`
(with `--content-sha256` it approves exactly the content `wf agent show` printed) and the Studio's
Apply button (which sends the hash of the card the user saw). No tool creates an approval. `grant`
refuses, and `apply` refuses, inside an agent context: assistant provider requests and tool calls,
the deterministic router, every MCP tool call, and any process that serves `wf mcp`. It also refuses
an approver named like an agent (`assistant`, `mcp`, `agent`, `model`, ...), a source other than
`cli` / `studio`, a proposal that is not pending and a hash other than the reviewed one. Like the
rest of this section it is enforced in the code paths of this package, not by a privilege boundary:
code in the same process can call `grant` outside an agent context.

**Audit log (WF-SEC-05, `audit.py`).** Each record carries `seq`, `prev` (the previous record's
hash) and `hash = sha256(prev + "\n" + canonical JSON of the record without hash)`; `.wf/audit.head`
holds the last `seq` and `hash`. `wf agent audit verify MODEL` (exit 0 intact, 2 otherwise) reports
modified, deleted, inserted, replayed and reordered records, a truncated tail, a deleted log and a
missing head file. A writer of the project directory could rebuild the whole chain; keep the printed
head hash elsewhere and pass `--expect-head HASH` to detect that. Records written before the chain
existed are accepted only as a prefix, bound by the first chained record. Before a record is written,
anything that looks like an API key or token, the values of secret-named environment variables, and
secret-named fields are replaced by `[redacted]`.

**Isolated tool runner (WF-SEC-02, `runner.py`, `_sandbox_exec.py`).** The agent layer starts other
programs only through the runner: the `build` and `run` job tools and the analysers' `cppcheck`
(`run_checks`, which the assistant and MCP clients can call). The runner allows only `wf build`,
`wf run` and `cppcheck`, passes an argument list to `execve` (no shell), confines the working
directory and every absolute or `..` path argument to `<project>/out` (jobs) or the user and include
directories (cppcheck), gives a minimal environment (no secret-named variables, no `WF_AGENT_*`, no
proxy settings; `HOME` and `TMPDIR` are the working directory), sets CPU, address-space, file-size,
process-count and open-file limits and no core files, kills the whole process group at the time
limit, and runs the program in a private network namespace with only loopback. If the kernel refuses
the namespace the run fails closed (exit 126; the tool says so) unless `WF_AGENT_RUNNER_NETWORK=allow`.
Not covered without root or a container engine: read-only mounts, seccomp, cgroup accounting; the
process-count limit does not apply to root.

**`interface_diff`.** Compares this model with another model file of the same project. The other
file must be a `.json` file that loads and passes the WaveForge model schema; anything else is
refused without quoting its content. Paths under `.wf/`, `out/` or any hidden directory are refused.
The result is structural: ids added and removed, and for changed elements the names of the changed
keys plus before/after of type-like keys (`type`, `max_bytes`, `direction`, `interface`, `version`,
wire size). For `request_reply` and `operations` interfaces the operations are compared by id
(added, removed, and request or reply message changed). Descriptions, defaults and whole objects
are not returned.

**Pinned tool manifest.** `tools.manifest.json` pins two things, and the kernel refuses to start
when either differs:

1. For every tool: its name, effect class, description, input schema and output schema (one
   SHA-256 over these). This is what a model or an MCP client is shown, so the pin protects against
   **tampering with tool descriptions and schemas**: a changed description cannot reach a client
   unreviewed, and a tool cannot be added, removed or change effect class silently.
2. The SHA-256 of the source of the modules that hold the handlers and what they rely on:
   `tools.py`, `proposals.py`, `project.py`, `catalogue.py`, `jsonfmt.py`, `approvals.py`,
   `audit.py`, `runner.py` and `_sandbox_exec.py` (line endings normalised). A changed handler module is detected at start-up even when every description
   stayed the same.

What it does not cover: the other modules of this package (`checks.py`, `cscan.py`, `aep.py`,
`mcp_server.py`, `assistant.py`, `providers.py`), the WaveForge compiler, the Python interpreter and
its libraries, and the manifest file itself (someone who can rewrite both a module and the manifest
defeats it). It is a review aid and a tripwire for accidental or partial changes, not a privilege
boundary and not a signature. After a deliberate change, review it and run
`wf agent manifest --write`. `--allow-unpinned` starts anyway (for development).

## Part 3: MCP server

```
wf mcp MODEL [--read-only] [--allow-unpinned] [--user-dir DIR]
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
- **Exposure is read, compute and propose, and nothing else.** `apply_proposal`, `generate`, `build`
  and `run` are never listed and never callable over MCP, whatever flags are given: an MCP client
  is a program, and a program's call is not a person's approval. `--read-only` removes the propose
  tools as well. The option `--allow-apply` was removed; for one release it is still parsed so that
  an old client configuration fails with a clear message (exit code 2) instead of starting.
- **Proposals are applied elsewhere.** A client can create proposals; a person reviews the diff and
  applies with `wf agent apply MODEL ID --approve` or in the Studio.
- Tools carry MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint: false`) and return structured content that matches their output schema.
- Resources: `wf://model` (the model file), `wf://rules/checks` and `wf://rules/compiler` (rule
  tables).
- Text in tool results (model descriptions, source comments, diagnostics) is data. The server's
  instructions say so, but the client's model is outside this repository's control, which is why
  nothing it can call changes the model, a user file or the build output.

Written against the `mcp` Python SDK 2.x low-level server API. If the SDK is not installed,
`wf mcp` exits with code 3 and everything else works.

## Part 4: bounded assistant

Off unless configured through the environment:

| Variable | Meaning |
|---|---|
| `WF_AGENT_PROVIDER` | `anthropic`, `openai_compatible` or `mock`. Unset, `off` or `none`: assistant off |
| `WF_AGENT_MODEL` | model id. Default for `anthropic`: `claude-opus-5-5`. Required for `openai_compatible` |
| `WF_AGENT_BASE_URL` | API base. Must be `https://`, or `http://` on a loopback host. Required for `openai_compatible` (for example `http://localhost:8000/v1` for a local vLLM server). For `anthropic` it defaults to `https://api.anthropic.com`; `ANTHROPIC_BASE_URL` is honoured when this is unset |
| `WF_AGENT_SHARE_SOURCE` | `off` (default) or `on`: whether a hosted provider is offered `read_user_file` and `propose_user_patch`. Ignored for a loopback provider, which always gets them |
| `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`), `OPENAI_API_KEY` | the provider's usual key variable. For `openai_compatible` the value is sent as `Authorization: Bearer <value>` exactly as given, so a placeholder works where a proxy on the way puts in the real key; without the variable no such header is sent |
| `WF_AGENT_EFFORT` | Anthropic output effort: `low`, `medium` (default), `high`, `xhigh`, `max`, or `off` to omit the field for models that reject it |
| `WF_AGENT_FALLBACKS` | Anthropic server-side refusal fallback: `auto` (default), `on`, `off` |
| `WF_AGENT_PROMPT_CACHE` | `auto` (default), `on` or `off`. `auto`: cache breakpoints for the `anthropic` provider and for Anthropic-family model ids (`anthropic/...`, `claude...`) on `openai_compatible`; other models get the plain request and rely on the provider's automatic prefix caching. `on`: breakpoints for every model (for example Gemini or Qwen through OpenRouter). `off`: no breakpoints and no `session_id`. See "Cost" |
| `WF_AGENT_HTTP_RETRIES` | how often a failed request is sent again: 0 to 8, default 3. See "Provider HTTP client" |
| `WF_AGENT_MOCK_SCRIPT` | JSON file of scripted steps for the `mock` provider |

```
wf agent ask MODEL "question" [--deployment D] [--json] [--max-steps N] [--wall-time S]
wf agent draft "prose description" --out NEW_MODEL.json [--catalogue PATH]... [--no-library]
```

**`ask`.** Short questions with a deterministic intent (`validate`, `checks`, `summary`,
`explain E-LINK-01`) are answered by the kernel alone; no model is contacted even when a provider is
configured. Other questions run a tool-use loop over the read, compute and propose tools (without
the two source tools for a hosted provider, see "What leaves your machine"). With no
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
remove it. What bounds the damage is structural: the loop refuses to run on a kernel that has the
apply or job tools and also passes an effect filter on every call, a tool name that is not
registered is refused and recorded, and every call is validated and audited.

**Token usage.** Every provider run reports what it used, and no price is computed here:

- `wf agent ask` prints one line on stderr after the answer (stdout stays the answer alone). From a
  live run (16 Dec 2026): `[openai_compatible/anthropic/claude-haiku-4.5 at openrouter.ai: 2 step(s),
  20565 input tokens (19995 read from cache, 562 written to cache), 119 output tokens, as reported by
  the provider; prompt cache: explicit breakpoints; cost as reported by the provider: 0.003305 (its
  unit, not checked); stopped: end_turn]`. `wf agent draft` prints the same figures as a `usage:`
  line, and on stderr when the draft fails after a request was sent.
- `--json` holds them under `usage`: `steps`, `input_tokens` (cache reads and writes included),
  `output_tokens`, `cache_read_input_tokens` (tokens read from the provider's prompt cache),
  `cache_creation_input_tokens` (tokens written to it), `prompt_cache` (what was asked of the
  cache: `explicit` breakpoints, `automatic` (none sent; the provider caches on its own, or not),
  `off`, or `none` for the mock), `per_step` (the same counts per request, with `cost`,
  `cache_discount` and `served_provider` when reported), and `token_source`: `provider` when every
  step's figures came from the provider response, `estimate` when the provider reported none and
  sizes were estimated locally, `mixed` otherwise. An estimate is good enough to stop a run; do not
  compute a bill from it.
- Cached-token counts are read from `usage.prompt_tokens_details.cached_tokens` and
  `cache_write_tokens` (OpenAI, OpenRouter), `cache_read_input_tokens` and
  `cache_creation_input_tokens` (Anthropic, and gateways that pass those names through), or
  `prompt_cache_hit_tokens` (DeepSeek's own API).
- If the provider response carries its own cost figure (some routers send `usage.cost`), it is
  summed and passed on as `provider_reported_cost`, in the provider's unit and unchecked. A
  `cache_discount` (what caching saved; negative when a cache write cost more than it saved) is
  summed into `provider_reported_cache_discount` when a response carries it; OpenRouter documents
  it on its generation records and did not send it in chat responses in the live runs. A router's
  upstream provider (OpenRouter's `provider` field) is listed in `served_providers`: a cache lives
  with one provider, so a change of provider explains a miss.
- One line per run goes to the audit log (`<project>/.wf/audit.jsonl`, for `draft` next to the
  output file): `tool: assistant.ask` or `assistant.draft`, provider, model, host, steps, token
  counts including the cache reads and writes, `prompt_cache`, `token_source`, the reported cost and
  cache discount, the served models and providers, the stop reason. It holds counts and names only:
  no question, no description, no reply text, no key. `usage.recorded` says whether the line was
  written.

**Cost and prompt caching.** Every request starts with the same bytes: the system prompt (no
timestamps, no per-run values), then the tool list (sorted), then the conversation, whose variable
parts (the question, the tool results; in a draft, the description after the catalogue) come last.
Earlier messages are never rewritten, so each step extends the previous request.

- Providers with automatic prefix caching (OpenAI-family models, DeepSeek, Gemini, Grok, a local
  vLLM with prefix caching) need nothing more.
- Anthropic-family models cache only at explicit `cache_control` breakpoints. The `anthropic`
  provider always sends them, and so does `openai_compatible` when the model id names such a model
  (`anthropic/...`, `~anthropic/...`, an id containing `claude`) or `WF_AGENT_PROMPT_CACHE=on`. The
  breakpoints are: the system block (it covers the tool list, which these models read first), the
  draft's catalogue block, and a moving one on the last block of the newest message; at most three
  of the four the API allows. The stored conversation is not changed by them.
- On OpenRouter a `session_id` keeps the requests on the upstream provider that holds the cache
  (see "What leaves your machine").
- A provider caches only prompts above its minimum length (OpenRouter lists 4,096 tokens for
  `anthropic/claude-haiku-4.5`, 512 for `anthropic/claude-haiku-5.5`, 1,024 for OpenAI models), and
  a cache entry lives about five minutes after its last use. The ask prefix (system prompt and
  tools) is about 10,000 to 13,000 tokens, so it qualifies everywhere; the draft's catalogue prefix
  (about 1,300 tokens) does not reach a 4,096-token minimum.
- Measured live on 16 Dec 2026 (`docs/plan/live-assistant-test.md`, cost as reported by OpenRouter):
  with `anthropic/claude-haiku-4.5`, a two-step question cost 0.0176 US dollars cold (the first step
  writes the cache at 1.25 times the input price; the second step already read 10,170 tokens from
  it), 0.0046 when repeated, and 0.0033 for a different question within five minutes, against
  0.0180 for the same kind of question without caching before this change. Without breakpoints the
  same model reported 0 cached tokens on two identical requests.

The deterministic router answers the common questions with no tokens at all. The edit-scope
statement and the ready proposals in findings exist to keep a run from spending steps on searching
for a tool that does not exist (one such run used about 48,000 input tokens). These figures are not
a price list; measure your own provider and model with the usage line above.

**Provider HTTP client** (`http_client.py`, standard library only; review finding m13 asked about
`urllib`). WaveForge has no HTTP library among its dependencies (`httpx` and `requests` are not
installed with it), so the client is written on `http.client` and `ssl`:

- TLS verified as above; TLS 1.2 at least; host names checked, through a proxy too.
- `HTTPS_PROXY` / `https_proxy` (else `ALL_PROXY`) with `NO_PROXY` (names, `.suffix`, `*`, IP
  addresses, CIDR ranges); `user:password@` in the proxy URL becomes `Proxy-Authorization`; only
  `http://` proxies (CONNECT). A proxy that refuses the tunnel is reported, not retried.
- Kept-alive connections are reused across the steps of a run (one TLS handshake per run, not per
  step). A connection the server has closed is detected before use; a request that fails on a
  reused connection before any answer is sent again at once on a new one.
- The run's remaining wall time bounds each request, waits included; connecting is bounded by 15 s
  as well, and each read by the time left, so a server that trickles bytes cannot hold a run.
- HTTP 408, 409, 429, 500, 502, 503, 504 and 529 and connection failures are retried up to
  `WF_AGENT_HTTP_RETRIES` times (default 3) with exponential backoff and jitter (about 1, 2, 4 s ...,
  at most 16 s). `Retry-After` (seconds or a date) and `retry-after-ms` set the wait instead;
  `x-should-retry` overrides the status rule. A wait longer than 60 s, or one that would pass the
  run's time budget, is not started: the error says what the provider asked for. A timeout while
  waiting for the answer, and a connection that breaks once the answer has started, are not retried,
  because the provider may already have processed and billed the request.
- At most 4 MiB of answer, read piece by piece; chunked encoding is handled; an event stream and an
  answer cut short are errors.

**Provider status.**

- `mock`: scripted responses; this is what the tests use.
- `anthropic`: Messages API over the standard-library client above, because the official SDK is not
  installed in this environment. **Not exercised against a live endpoint.** Only the request builder
  and the response parser are unit-tested (the same Claude models were run through OpenRouter with
  `openai_compatible`, see below). Requests send no sampling parameters and no `thinking`
  field (current models think adaptively), `tool_choice` is left at `auto`, and `stop_reason` is
  checked before content is read. For `claude-opus-5-5`, `claude-opus-5`, `claude-sonnet-5-5`,
  `claude-fable-5-2` and `claude-fable-5-1` the server-side refusal fallback is enabled by default
  (`fallbacks: "default"` with the `server-side-fallback-2026-07-01` beta header): a request the
  safety classifiers decline is re-run on Anthropic's recommended fallback model. Set
  `WF_AGENT_FALLBACKS=off` to disable it. If the official SDK becomes a dependency, replace
  `AnthropicProvider` with a thin wrapper over it.
- `openai_compatible`: Chat Completions over the standard-library client above for a local or
  self-hosted server such as vLLM, or a hosted endpoint that speaks the same protocol (for example
  `WF_AGENT_BASE_URL=https://openrouter.ai/api/v1` with the router's model id in `WF_AGENT_MODEL`).
  Exercised against OpenRouter by hand, recorded in `docs/plan/live-assistant-test.md`: two
  Anthropic-family models with explicit breakpoints, and an OpenAI-family model with automatic
  caching. That is
  evidence that the request and response handling works there, and no statement about other
  endpoints, other models or reliability. The offline tests check the request builder, the response
  parser, the usage fields and whole runs over local servers (plain HTTP, TLS with a test
  certificate, and a CONNECT proxy). One opt-in test (`WF_LIVE_LLM=1`,
  `tests/agent/test_agent_prompt_cache.py`) sends two identical short requests to OpenRouter and
  checks that the second reads from the cache; no other test contacts a hosted address. The request
  holds the model id, `max_tokens`, `temperature: 0`, the messages and the tool list (and on
  OpenRouter the `session_id` described above), and no header or field that identifies you or the
  project. If the
  endpoint refuses `response_format` (HTTP 400, 404 or 422 during `draft`), the request is sent once
  more without it and later requests leave it out; the reply is checked against the schema on this
  side either way.

Requests go only to the configured base URL, over https unless it is a loopback address, and a
redirect is an error. See "What leaves your machine" at the top for what is sent. Do not point the
assistant at a provider that must not see your model file.

## Files

| File | Content |
|---|---|
| `checks.py`, `cscan.py`, `sharedstate.py` | analysers, rule tables, C scanner; state shared across contexts (`A-CODE-11`) |
| `aep.py`, `aep_profiles.json` | AEP limits check (`A-CODE-10`) and its data: POSIX option groups and the two profiles. Indicative, unverified against SCA 4.1 Appendix B |
| `project.py` | project confinement, safe path joining, atomic writes, in-memory validation |
| `catalogue.py` | components (model and library), boards, transports, searchable by id |
| `proposals.py` | typed model edits, unified-diff patches, proposal store, apply |
| `jsonfmt.py` | layout-preserving rewrite of the model file on apply |
| `tools.py`, `tools.manifest.json` | tool registry, kernel, pinned manifest |
| `approvals.py` | human approvals bound to proposal content (WF-SEC-06) |
| `audit.py` | hash-chained, scrubbed audit log and its verifier (WF-SEC-05) |
| `runner.py`, `_sandbox_exec.py` | isolated tool runner and its launcher (WF-SEC-02) |
| `mcp_server.py` | MCP front end |
| `providers.py`, `assistant.py` | providers (request shapes, cache breakpoints, usage parsing), router, tool-use loop, draft flow |
| `http_client.py` | the providers' HTTPS client: TLS, proxy, connection reuse, timeouts, retries (standard library) |

Tests: `python3 -m pytest tests/agent -q`.
