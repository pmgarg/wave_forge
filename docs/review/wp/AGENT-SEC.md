# AGENT-SEC: deferred security requirements of the optional agent layer

Package scope: RTM rows WF-SEC-02 (isolated tool runner), WF-SEC-05 (tamper-evident audit) and
WF-SEC-06 (no self-approval), for the agent layer in `host/wf/agent`, its MCP server and the Studio.

## Status

| Row | Status | Evidence |
|---|---|---|
| WF-SEC-06 No self-approval | FIXED | `tests/agent/test_agent_sec_approval.py` (12 tests), `tests/studio/test_studio_agent_sec.py` (3 tests) |
| WF-SEC-05 Tamper-evident audit | FIXED (tamper and replay detection; see limits) | `tests/agent/test_agent_sec_audit.py` (17 tests) |
| WF-SEC-02 Isolated tool runner | PARTIAL (all of it that works without root; no mount namespace, seccomp or cgroups) | `tests/agent/test_agent_sec_runner.py` (25 tests) |

## What was implemented

### WF-SEC-06: no self-approval (`host/wf/agent/approvals.py`)
- `ProposalStore.apply` (every path: CLI, Studio, Python, the `apply_proposal` tool) now requires an
  approval record `.wf/approvals/<id>.json` whose `content_sha256` equals the sha256 of the proposal's
  content now (id, kind, target, revision, operations, base digests, resulting model digest or resulting
  file content, acknowledgement need). Missing: `not_approved`. Content changed since (another
  operation, edited file): `stale_approval`. An approval is single use (`consumed` after apply).
- Approvals are created only by `approvals.grant`, called by the two human front ends:
  `wf agent apply MODEL ID --approve [--by NAME] [--content-sha256 HASH]` and the Studio Apply button
  (`/api/agent/apply`, which accepts `content_sha256` from the card the user saw). No kernel tool
  creates one. As a second barrier `grant` (and `require`) refuse inside an agent context:
  every assistant provider request, every assistant / router tool call and every MCP tool call runs in
  `approvals.agent_context()` (a context variable the kernel carries into its tool threads), and
  `wf mcp` marks its whole process (`deny_in_process`). `grant` also refuses a source other than
  `cli`/`studio`, an approver name that is an agent identity (`assistant`, `mcp`, `agent`, `model`, ...),
  a non-pending proposal and a hash other than the reviewed one.
- `wf agent show` prints the content hash; every proposal tool result and Studio card carries
  `content_sha256`. Approvals and refused approvals are audit records (`tool: "approval"`).
- Studio front end (`studio/src`): the Apply button sends the card's `content_sha256`. The built
  bundle `studio/dist` was **not** rebuilt by this package (other packages edit `studio/src` at the same
  time); the server accepts the field as optional, so the next `npm run build` picks it up. Without it the
  click approves the content as it is at the click.

### WF-SEC-05: tamper-evident audit (`host/wf/agent/audit.py`)
- Every record in `<project>/.wf/audit.jsonl` (kernel tool calls, provider runs, approvals) gets
  `seq`, `prev` and `hash = sha256(prev + "\n" + canonical JSON of the record without hash)`, written under
  a thread lock and an `flock`, plus a head file `.wf/audit.head` (`seq`, `hash` of the last record).
- New records: `assistant.prompt` for every provider request (sha256 and size of system prompt plus
  messages, step, provider, model; never the text), for `ask` and `draft`; `approval` (granted / refused).
  Tool calls (including refusals with `error_code`), proposals and applies were already recorded.
- `wf agent audit verify MODEL [--expect-head HASH] [--json]` (exit 0 intact, 2 otherwise) reports a
  modified record, a deleted, inserted, replayed or reordered record, a truncated tail (head file), a
  deleted log, a missing head file, broken JSON and a partly written last line. Records from before the
  chain (no `seq`) are accepted only as a prefix and are bound by the first chained record.
- Records are scrubbed before writing: API-key, bearer, GitHub, AWS and Slack token patterns, values of
  environment variables whose names look secret, and secret-named fields become `[redacted]`.
- Limit: somebody who can write the project directory can rebuild the whole chain and head file; the
  `--expect-head` anchor (a head hash kept elsewhere) catches that. Access control of the log is the file
  system's (the SRS asks for "access-controlled"; no extra mechanism was added).

### WF-SEC-02: isolated tool runner (`host/wf/agent/runner.py`, `host/wf/agent/_sandbox_exec.py`)
- The only way the agent layer starts a program now: the `build` and `run` job tools (`wf build`,
  `wf run`) and the analysers' `cppcheck` (`run_checks`, which the assistant and MCP clients can call).
- Allow-list: `wf build`, `wf run`, `cppcheck`; anything else is refused before a process exists.
  argv lists through `execve`, never a shell; NUL bytes refused.
- Confinement: the working directory and every absolute / `..` argument (also after `-I` or `--opt=`)
  must resolve inside the confinement root (`<project>/out` for jobs, the user directory plus the include
  directories for cppcheck); symlinks that lead out are caught by resolving.
- Minimal environment: `PATH`, `LANG`, `HOME`/`TMPDIR` = working directory, `PYTHONPATH` for `wf`, a short
  tool-chain list (`CC`, `CXX`, `CFLAGS`, ...); nothing secret-named, no `WF_AGENT_*`, no proxy settings.
- Limits in a fresh single-threaded launcher process (`python -I -S _sandbox_exec.py`): RLIMIT_CPU,
  RLIMIT_AS (4 GiB default), RLIMIT_FSIZE (1 GiB), RLIMIT_NPROC (512; the kernel does not apply it to root),
  RLIMIT_NOFILE, no core files; own session, the whole process group is killed at the time limit.
- Network: `unshare(CLONE_NEWNET)` (or `CLONE_NEWUSER|CLONE_NEWNET` without root), loopback brought up.
  If the kernel refuses, the launcher exits 126 and the job reports "could not isolate" (fail closed)
  unless the person sets `WF_AGENT_RUNNER_NETWORK=allow`.
- Not done (needs root or a container engine): private mount namespace with read-only mounts, seccomp,
  cgroup memory and pids accounting. The Studio's own Generate/Build/Run buttons (`host/wf/service.py`,
  person-initiated, not agent-invocable) keep their existing subprocess path.

## Files changed
New: `host/wf/agent/approvals.py`, `host/wf/agent/audit.py`, `host/wf/agent/runner.py`,
`host/wf/agent/_sandbox_exec.py`, `tests/agent/test_agent_sec_approval.py`, `tests/agent/test_agent_sec_audit.py`,
`tests/agent/test_agent_sec_runner.py`, `tests/studio/test_studio_agent_sec.py`, this file.
Changed: `host/wf/agent/proposals.py` (apply requires approval), `host/wf/agent/tools.py` (chained audit,
context into tool threads, job tools through the runner, `content_sha256` in proposal views, pinned modules),
`host/wf/agent/project.py` (`append_audit` via the chain), `host/wf/agent/assistant.py` (prompt records,
agent context), `host/wf/agent/checks.py` (cppcheck through the runner), `host/wf/agent/mcp_server.py`
(agent context, deny in process), `host/wf/agent/tools.manifest.json` (re-pinned; also pins a `catalogue_search`
schema change made by the BAREMETAL package), `host/wf/commands/agent.py` (`apply --content-sha256`,
`show` prints the hash, `audit verify`), `host/wf/service.py` (two `AGENT-SEC hook` places: Studio approval and
card hash), `host/wf/agent/README.md`, `studio/src/api.ts`, `studio/src/types.ts`,
`studio/src/components/AgentPanels.tsx`, tests that apply proposals (`tests/agent/agent_support.py` `approve`
helper; `test_agent_tools.py`, `test_agent_contexts.py`, `test_agent_jsonfmt.py`, `test_agent_shared_state.py`,
`test_agent_security.py`, `test_agent_usage.py`).

## Tests

| Command | Result |
|---|---|
| `python3 -m pytest tests/agent -q` | 344 passed (58 new SEC tests: approval 13, audit 18, runner 27) |
| `python3 -m pytest tests/studio/test_studio_agent_sec.py tests/studio/test_studio_shared_state.py -q -k "not browser"` | 5 passed |
| `python3 -m pytest tests/studio/test_studio_v2.py tests/studio/test_studio_service.py -q -k "agent or checks_explain or ai_switch or assistant or proposal"` | 7 passed |
| `python3 -m pytest tests/studio -q` (whole package) | 79 passed, 8 failed, none in agent code: 6 template build/run tests fail in the generated SCA framework (`PlatformComponentFactory.cpp`: `WF_SCA_IDENTIFIER_MAX`, `g_service_name` not declared, another package mid-edit); 2 browser walk-throughs fail on canvas lane display |
| `wf agent manifest` | manifest matches (re-pinned; includes the new modules) |
| `ruff check --select F,E9 host/wf/agent ...` | clean |

The real `wf build` and `wf run` of the reference waveform run inside the runner (private network
namespace, rlimits) in `tests/agent/test_agent_security.py::test_job_tools_generate_build_and_run_the_reference_waveform`
(passes). On this machine the runner tests run with real isolation; none skipped. On a kernel without
network namespaces they skip and the fail-closed path is covered by `test_isolation_failure_fails_closed`.

Changed contract that tests elsewhere must follow: applying a proposal through the kernel now needs
`approvals.grant(...)` first (helper `approve(kernel, pid)` in `tests/agent/agent_support.py`), and the
audit log has additional `assistant.prompt` and `approval` records.

## User-guide text (for docs/user-guide.md)

Agent-layer safety. A proposal made by the assistant or an MCP client is never applied by them: applying
needs a person's approval, given with `wf agent apply MODEL ID --approve` or the Studio's Apply button.
The approval is bound to the proposal's content hash (`wf agent show` prints it; pass
`--content-sha256 HASH` to approve exactly what you reviewed). If the proposal changes afterwards, the
approval is stale and nothing is applied.
Every agent action (provider requests as a digest, tool calls, proposals, approvals, applies, refusals)
is written to `<project>/.wf/audit.jsonl` as a hash chain. `wf agent audit verify MODEL` checks it and
reports modified, deleted, inserted, replayed or reordered records; keep the printed head hash
elsewhere and pass it as `--expect-head HASH` to detect a rewritten log. Keys and tokens are redacted.
The build, run and cppcheck steps the agent layer starts run in an isolated runner: allow-listed
programs only, no shell, a minimal environment without secrets, the project's `out/` directory as the
only working area, CPU / memory / file-size / process limits, a time limit and no network (a private
network namespace). Where the kernel does not allow a network namespace the step is refused; set
`WF_AGENT_RUNNER_NETWORK=allow` to run it with network access.
