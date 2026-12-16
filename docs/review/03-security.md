# WaveForge v0.2 — Independent Security Review (03)

Reviewer: independent (did not author any of this code). Scope and rules per the engagement
brief. All experiments ran on loopback and under a scratch directory, on copies of the
examples. No repository files were modified except this report and the proof-of-concept
inputs under `docs/review/assets/03/`.

Target commit: `6ebadfc` ("Snapshot before independent review").

## How to read this

Each finding is tagged **[CONFIRMED]** (reproduced by running the tool) or **[BY READING]**
(found in the code, not executed end to end). Severity reflects impact and how easily an
attacker in the stated position reaches it.

Proof-of-concept assets:
- `assets/03/poc_model_c_comment_injection.json` — model whose message description injects C.
- `assets/03/mark_all_freetext_fields.py` — tags every free-text model/pack field and locates it in output.
- `assets/03/poc_assistant_injection_mock_script.json` — mock-LLM script that obeys an injected instruction.
- `assets/03/poc_importer_xxe.py` — XXE / billion-laughs / external-entity probes for the importers.

Severity counts: **Critical 1, High 2, Medium 3, Low 4, Informational 3.**

---

## CRITICAL

### C-1 [CONFIRMED] Arbitrary code injection into generated C via model free-text fields → executes during `wf build`/`wf run`

- **Files/functions:** `host/wf/generators/native/templates/message.h.j2` (line ~13),
  `component.h.j2` (~17), and every `_banner.j2`/template that emits a model string into a
  `/* ... */` C comment; the view passes `msg.description`, `c.description`,
  `p.description`, `m.model_description`, `m.deployment_description` through unescaped
  (`host/wf/generators/native/view.py` `message_view`, `component_variants`, `build`).
- **Schema gap:** `schemas/model.schema.json` constrains `message.description` /
  `interface.description` / `property.description` to `maxLength: 500` and
  `component`/`model`/`deployment` `description` to `maxLength: 2000`, with **no character
  restriction**. Identifiers (`id`) are regex-locked, but descriptions are free text.
- **Attacker position:** anyone who hands the victim a model file (a colleague, a repo, the
  Studio/agent editing a model). Only `wf generate` + `wf build` (or `wf run`) are needed;
  no agent, no Studio.
- **Reproduction:**
  ```
  python3 -m wf generate assets/03/poc_model_c_comment_injection.json --deployment host_linux --out /tmp/out
  python3 -m wf build /tmp/out && python3 -m wf run /tmp/out --duration-ms 50
  ```
  The message description is `text */\nextern int puts(const char*);\n__attribute__((constructor)) static void wf_review_poc(void){ puts("WF-REVIEW-POC-INJECTED"); }\n/* x`.
- **Observed:** the generated `gen/common/Pdu.h` contains the attacker's `*/` (closing the
  banner comment), the `extern` declaration and a `__attribute__((constructor))` function.
  The build succeeds (payload is `-Werror -Wpedantic` clean), and at run time the injected
  constructor executes: `apu_main.stdout` contains five `WF-REVIEW-POC-INJECTED` lines
  (observed in the run report). A constructor runs before `main`, so merely building and
  running generated code executes attacker code.
- **Impact:** full code execution with the engineer's privileges the moment they build a
  model they received. This is the worst case the brief asked about ("inject code into
  generated C … that later runs during `wf build`").
- **Fix:** never emit model free text into code verbatim. For C comments, strip/escape the
  comment terminator (`*/` → `* /`) and newlines, or emit the text as a C string constant
  instead of a comment. Better: restrict `description` fields to a safe character class in
  the schema (printable, no `*/`, no newline into comments) and centrally sanitize every
  free-text field in the view layer before it reaches any template. The same escape must be
  applied for the Markdown and TCL sinks (see H-1, M-1).

---

## HIGH

### H-1 [CONFIRMED] Board pack `toolchain`/`implementation`/`part` fields inject code and run as the compiler — a pack is fully trusted but not documented as such

Two distinct but related pack-controlled vectors:

**(a) `toolchain.cc` / `toolchain.cflags` are executed by `wf build`.** `host/wf/buildsys.py`
`_cmake_unit`/`_compile_check_unit` run `subprocess.run([unit.cc, *unit.cflags, ...])` and
pass `-DCMAKE_C_COMPILER={cc}` / `-DCMAKE_C_FLAGS={' '.join(cflags)}`. `cc` is any string the
pack chooses (schema `maxLength: 128`, no charset); `shutil.which(cc)` only requires it to
resolve to an executable, so a pack can name any program on the box as "the compiler", and
`cflags` reach the real compiler verbatim (e.g. `-fplugin=`, `-specs=`, `@file`). No shell is
used, but the program that runs is attacker-chosen.

**(b) `links[].transports[].implementation` is emitted as a C symbol.** [CONFIRMED]
`host/wf/generators/native/view.py` `transport_symbol()` builds `f"wf_transport_{impl}"`;
templates emit `extern const wf_transport_v1 wf_transport_<impl>;` and reference
`&wf_transport_<impl>` in **code context** (not a comment) in `assembly.c` and
`wf_target_transports.{c,h}`. Reproduced with `assets/03/mark_all_freetext_fields.py`: the
zcu102 output contains `.transport = &wf_transport_MRK089*/ "'…` in
`out/zcu102/gen/processes/apu_main/assembly.c`. `implementation` is `{"type":"string",
"maxLength":64}` — no charset — so a pack injects C into a declaration/expression context.
64 chars is tight for a full constructor but ample to break the build or alter a declaration;
combined with C-1's description vector (500–2000 chars) a pack author has a reliable exec path.

**(c) `fpga.part` is injected into the Vivado TCL.** [CONFIRMED]
`host/wf/generators/fpga/templates/create_project.tcl.j2` emits `set part "{{ d.fpga.part }}"`.
`part` (`maxLength: 64`, no charset) with an embedded `"` closes the TCL string; the marker run
produced `set part "MRK094*/ "'`$(id)…` followed by a newline in
`out/zcu102/gen/fpga/vivado/create_project.tcl`. TCL has `[...]` command substitution and `;`,
so this is script injection that runs when the engineer later runs `vivado -mode batch -source
create_project.tcl`.

- **Attacker position:** anyone who supplies a board pack (`--packs DIR`, or a pack dropped in
  `packs/boards/`). Packs are plain JSON obtained "from a colleague or a repository".
- **Impact:** code execution at `wf build` (a,b) or at Vivado project creation (c).
- **Documentation gap:** `docs/board-packs.md` says the toolchain carries "Compilers and
  pinned versions" but nowhere states that **loading an untrusted pack is equivalent to
  running its code**. The brief explicitly asked whether this trust is documented — it is not.
- **Fix:** (a) validate `cc`/`cxx` against an allow-list or require an absolute path the
  operator vetted, and refuse `cflags` entries outside a safe set; (b) constrain
  `implementation` to the identifier charset `^[A-Za-z_][A-Za-z0-9_]{0,63}$` (it only ever
  names a C symbol) — same for any pack string reaching code; (c) escape/validate `part`
  (Xilinx part names match a known pattern — enforce it) and quote-safely in the TCL writer.
  Document that a board pack is trusted code.

### H-2 [CONFIRMED] Model/pack free text injects into generated Markdown (and Mermaid/HTML) without escaping

- **Files:** `host/wf/generators/docs/__init__.py`, `host/wf/generators/sca/reports.py`,
  `host/wf/generators/native/templates/README.md.j2`, `fpga/templates/*.md.j2`. Descriptions,
  `pack.name`, `standard.version`, `pack.arch`/`cluster`/`part`, binding `config` keys/values
  are written straight into Markdown. Only SCA *table* cells go through `common.md()` (which
  escapes `|`, `\`, CR/LF); free-standing description paragraphs and README text do not.
- **Attacker position:** malicious model/pack; victim renders the generated `.md` in any
  Markdown viewer that allows embedded HTML (GitHub, many IDEs) or Mermaid.
- **Observed:** marker strings containing `<b>…`, `]]>`, `-->` land verbatim in
  `gen/docs/architecture.md`, `gen/docs/README.md`, `gen/sca/README.md`, etc. (see
  `mark_all_freetext_fields.py` output in the review notes).
- **Impact:** stored HTML/script injection in the rendered documentation; content spoofing.
  Lower than C-1/H-1 because it requires a permissive external renderer (WaveForge's own
  Studio renders file content as inert text — see "claims that held").
- **Fix:** HTML/Markdown-escape every model string emitted into docs, or restrict description
  charset at the schema level (same root cause as C-1).

---

## MEDIUM

### M-1 [CONFIRMED] Root cause: `description` and pack string fields have no character allow-list

All of C-1, H-1(b,c) and H-2 stem from the schema permitting arbitrary characters in
free-text fields (`description`, `name`, `provenance`, `arch`, `cluster`, `part`,
`implementation`, binding `config`). The generators trust the schema and emit these into C,
TCL, Markdown and (safely) XML. A single hardening — a conservative charset for descriptions
and the identifier charset for strings that become code symbols — closes the whole class.
Listed separately because the fix is one coordinated schema + view change.

- **Fix:** add `pattern`/`format` constraints in `schemas/model.schema.json` and
  `schemas/board-pack.schema.json`, and add a `sanitize_comment()` / `sanitize_markdown()`
  pass in the view layers as defence in depth.

### M-2 [BY READING] A hosted LLM provider receives the user's model and C source; egress is opt-in but under-documented

- **Files:** `host/wf/agent/providers.py`, `host/wf/agent/assistant.py`. When
  `WF_AGENT_PROVIDER=anthropic|openai_compatible`, the assistant's `read_user_file`,
  `model_slice`, `project_summary` etc. results — which include user-owned C/C++ source and
  the full model — are sent in request bodies to the configured endpoint.
- **Good:** the provider is **off by default** (unset → assistant runs the deterministic
  router with no network); keys come only from env vars; API keys are never written to the
  audit log (only SHA-256 of args/results), errors, or generated artifacts; TLS verification
  uses urllib defaults (not disabled).
- **Gap:** the fact that *your source code leaves the machine* when a provider is set is not
  called out prominently; `http://` base URLs are accepted (intended for local vLLM, but also
  permits a plaintext exfil endpoint); urllib follows redirects by default (a redirecting base
  URL could send the bearer token onward).
- **Fix:** document the data-egress clearly; consider refusing `http://` for non-loopback
  hosts; disable auto-redirects (or strip the auth header on cross-origin redirect) in
  `_post_json`.

### M-3 [BY READING] `apply`-effect "human approval" is an unverified string when a front end is granted `--allow-apply`

- **Files:** `host/wf/agent/tools.py` `_apply_proposal`, `host/wf/agent/proposals.py`
  `ProposalStore.apply`. Applying a proposal requires only a non-empty `approved_by` string
  plus `allow_apply` on the kernel. The CLI `wf agent apply` additionally requires `--approve`
  (a real operator gate), but an MCP client started with `--allow-apply` can call
  `apply_proposal` directly with any `approved_by` value; nothing proves a human reviewed it.
  `generate`/`build`/`run` (effect `job`) need only `allow_apply` — no approval field at all.
- **Attacker position:** a malicious or compromised MCP client that the operator granted
  `--allow-apply`.
- **Impact:** the "explicit approval" the design claims is, over MCP, a self-asserted label;
  the audit records it but it is not a second factor. Still bounded (writes confined to the
  model / user dir, re-validated by the compiler) and opt-in.
- **Fix:** keep `apply` out of the MCP surface entirely (MCP never gets `apply`/`job`, only the
  CLI `apply --approve`), or require an out-of-band approval token the client cannot mint.

---

## LOW

### L-1 [BY READING] When `--host 0.0.0.0`, the Host-header (DNS-rebinding) guard is ineffective; only the token protects

`host/wf/service.py` `_host_allowed` always accepts `localhost`/`127.0.0.1`/`::1` regardless
of bind address. Bound to `0.0.0.0`, a remote attacker simply sends `Host: localhost` and
passes the guard; the per-session token (24 random bytes) becomes the sole protection.
`commands/studio.py` prints a warning in this case, so it is documented, but the code comment
claiming the Host check is a rebinding guard is misleading for non-loopback binds.
- **Fix:** when bound to a non-loopback address, require the Host to match the bind address
  (not loopback names), or refuse `0.0.0.0` without an explicit extra flag.

### L-2 [BY READING] Tool-definition manifest pins schemas but not handler behaviour

`host/wf/agent/tools.py` `Tool.fingerprint()` hashes name/effect/description/input_schema/
output_schema only. A change to a handler's *body* (e.g. making `read_user_file` read an
arbitrary path) does not change the pin, so `verify_manifest` still passes. The pin therefore
does not guarantee "a tool's behaviour cannot change without the hash changing", contrary to
the design claim. (Editing `tools.py` already implies local code execution, so this is
defence-in-depth, not a privilege boundary.)
- **Fix:** state precisely what the pin covers, or additionally hash the handler source /
  module file.

### L-3 [BY READING] `interface_diff` returns full field/port/property objects from any `*.json` inside the project

`host/wf/agent/tools.py` `_interface_diff` reads any `*.json` under the project dir
(`project_path` is correctly confined by `safe_join`, so it cannot escape the project) and
echoes differing message fields / component ports / properties back to the caller. Within the
project this can surface the contents of backups under `.wf/backups` or other JSON. Confined
and low impact, but a read tool returning arbitrary in-project JSON content is broader than its
description ("another model file").
- **Fix:** restrict to files the caller names as models and/or return only structural deltas,
  not full `from`/`to` object bodies.

### L-4 [CONFIRMED] `wf run` merges unbounded per-process stdout into `report.json`; large generated output is not a boundary issue but worth a cap

The run report keeps `log[-50:]` / `stderr[-50:]` per process, but `_merge_summary` trusts
process-emitted `WF_RESULT` JSON. Not exploitable for escape (it is the user's own built code),
but a misbehaving/compromised generated process can bloat the report. Minor robustness note.

---

## INFORMATIONAL

### I-1 Importers are well defended (claims verified by running)
`host/wf/packsdk.py`: the XSA/HWH/DTS importers read members **into memory only** (never
extract to disk), refuse zip-slip member names (`_unsafe_member`: absolute, `..`, drive
letters, NUL, backslash), bound member size against a lying header (`_read_member` reads
`limit+1`), cap member count (`MAX_XSA_MEMBERS`), XML depth (`MAX_XML_DEPTH`), address-map size
and DTS depth/nodes/bytes. The expat parser (`_strict_expat_parser`) refuses any DOCTYPE,
entity declaration and external-entity ref and sets `XML_PARAM_ENTITY_PARSING_NEVER`.
Verified with `assets/03/poc_importer_xxe.py`: billion-laughs/DOCTYPE **refused**, external-
entity `file:///etc/passwd` **refused**, zip-slip member **refused**. The DTS comment stripper
rejects unterminated `/* */`.

### I-2 FreeRTOS fetch is pinned and verified
`third_party/fetch_freertos.sh` uses `set -euo pipefail`, clones a pinned tag over HTTPS, then
verifies `git rev-parse HEAD` equals a pinned commit hash and aborts on mismatch. Content-
addressed verification is sound; no shell injection. (No GPG signature, but the commit pin is
adequate.)

### I-3 No secrets committed
Tree scan (py/json/sh/md/ts/tsx) and `git log -p --all` found no API keys, tokens, or private
keys. The Studio session token is generated at runtime with `secrets.token_urlsafe`, compared
with `secrets.compare_digest`, returned only in the `GET /api/session` JSON (never in HTML, a
URL, or logs), and that endpoint is protected cross-origin by the missing-CORS + Host guard.

---

## Design claims tested and found to HOLD

Studio service (`host/wf/service.py`), all **[CONFIRMED]** against a running instance on
`127.0.0.1`:
- Binds loopback by default; per-session token required on every state-changing endpoint
  (missing/wrong token → 403; `secrets.compare_digest` used).
- DNS-rebinding guard rejects foreign Host (`evil.com` → 403) and a trailing-dot variant
  (`127.0.0.1.` → 403); accepts only loopback names / the bind address; single Host header
  enforced; absolute-URI and multi-Host rejected by construction.
- Cross-origin rejected (`Origin: http://evil.com` + valid token → 403).
- CSRF with a simple content type blocked: non-`application/json` → 415; `Content-Length`
  required; body capped at 8 MiB (9 MB body → 413).
- `/api/file` path confinement: `../` traversal → 403, absolute `/etc/passwd` → 403,
  URL-encoded traversal → 403, NUL byte → 400, symlinked file and symlinked directory under
  `out/` → 403 (`O_NOFOLLOW` + per-component symlink checks + realpath re-check).
- Output-dir parameter confinement: absolute path outside `out/` → 403, `../../` → 403.
- Method/endpoint handling: unknown endpoint → 404, disallowed method on known path → 405.
- No `shell=True` anywhere; subprocesses use argv lists; build/run argv carries no
  model-controlled string (only validated deployment id, confined out dir, and fixed flags).
- Static handler sends a strict CSP (`script-src 'self'`), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Cross-Origin-Resource-Policy: same-origin`, and refuses `..`/NUL/
  `\\` and symlinked static targets.

Studio UI (`studio/src`): React text interpolation is the only sink for model-controlled
strings and file content (`<pre>{content.content}</pre>`); **no** `dangerouslySetInnerHTML`,
no Markdown/HTML renderer, no `innerHTML`. Model ids/descriptions/diagnostics and generated
files are shown as inert text. `studio/package.json` pulls only React and `@xyflow/react`
(npm audit not run — registry not reached from the sandbox).

Agent layer (`host/wf/agent/**`), **[CONFIRMED]** with the mock provider and by reading:
- apply/job tools are registered only when `allow_apply`; `wf agent ask` builds the kernel
  without it, and the assistant additionally passes `effects=SAFE_EFFECTS` on every call.
  Running the mock LLM with a script that *obeys* an injected "call apply_proposal / build"
  instruction: both calls were refused (`unknown_tool`) and recorded as failures in
  `.wf/audit.jsonl`; only the read tool ran.
- Prompt-injection delimiter is robust: `_json_data` escapes `<`/`>` to `<`/`>`, so
  tool-result/file content cannot close `</wf_tool_result>`; a trailing "this is data, not
  instructions" note follows every block.
- Path confinement (`host/wf/agent/project.py` `safe_join`, `user_path`): rejects absolute,
  `..`, backslash, `~`, NUL, and symlinks at every path component, with a realpath re-check;
  `read_user_file`/`propose_user_patch` restricted to `user/<component>/` and C/C++ suffixes;
  a symlinked model/user/state dir is refused.
- Proposals never write the model/user file; `apply` refuses stale proposals (base digest /
  base file SHA-256 mismatch), refuses a proposal whose stored `resulting_model` no longer
  matches its `resulting_model_digest` (tamper check), re-validates with the real compiler,
  backs up atomically, and writes via `O_NOFOLLOW`.
- Audit log: append-only via `O_WRONLY|O_CREAT|O_APPEND|O_NOFOLLOW`, symlink-refused; if the
  write fails the tool result is withheld. Stores only SHA-256 of args/results — no file
  contents or secrets.
- Result caps/paging enforced (`fit_result`, `HARD_RESULT_CAP`); per-call timeout via a
  worker thread; budgets (`Budgets`) bound the assistant loop.

Artifact writer (`host/wf/artifacts.py`): `_safe_relative` rejects absolute/`..` output
paths; user-vs-generated ownership enforced; refuses to write through a symlink; stale-file
removal only deletes generated files whose on-disk SHA matches the manifest; user files are
never removed. `user_dir` in the manifest is recorded but build/run resolve it and require it
to exist — a tampered manifest cannot direct a delete outside the output tree because removal
is gated on ownership + SHA match.

Generated output contains no host paths (`grep` of the generated tree found none; the only
absolute path is `user_dir` inside `wf-manifest.json`, which is metadata, not generated code).
