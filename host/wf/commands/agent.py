"""`wf agent ...`: the optional agent layer (deterministic checks, tool kernel, bounded assistant).

The layer is off by default. This module only declares the command line; ``wf.agent`` is
imported inside a command function when that command runs, so no other `wf` command loads it.

Exit codes follow the wf convention: 0 ok, 2 errors found (compiler errors, error findings, a
proposal that was refused), 3 capability not available (assistant off for `draft`), 5 tool failure.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _pack_dirs(args) -> list[Path] | None:
    dirs = [Path(p) for p in (getattr(args, "packs", None) or [])]
    return dirs or None


def _print_json(obj) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def _kernel(args, **kwargs):
    from wf.agent.tools import ToolKernel
    return ToolKernel(args.model, allow_unpinned=getattr(args, "allow_unpinned", False),
                      user_dir=getattr(args, "user_dir", None), pack_dirs=_pack_dirs(args), caller="cli", **kwargs)


def _guarded(func):
    """Report expected failures as a message and an exit code instead of a traceback."""
    def wrapper(args) -> int:
        from wf.agent.project import PathRejected
        from wf.agent.proposals import OpError
        from wf.agent.tools import ManifestError, ToolError
        try:
            return func(args)
        except OpError as exc:
            print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
            return 2
        except ManifestError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 5
        except ToolError as exc:
            print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
            return 5 if exc.code in ("internal", "timeout", "audit_failed", "generator_failed") else 2
        except (PathRejected, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 5
    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


# ----------------------------------------------------------------------------------
# Part 1: deterministic analysers
# ----------------------------------------------------------------------------------

@_guarded
def cmd_check(args) -> int:
    from wf.agent import checks
    if not Path(args.model).is_file():
        print(f"error: model file not found: {args.model}", file=sys.stderr)
        return 2
    from wf.agent import aep
    selection = aep.parse_selection(args.aep)          # a bad value is a ValueError: message and exit code 2
    report = checks.run_checks(Path(args.model), args.deployment, Path(args.out) if args.out else None,
                               Path(args.user_dir) if args.user_dir else None, _pack_dirs(args), args.scope,
                               "off" if args.no_cppcheck else "auto", aep_selection=selection)
    if args.json:
        _print_json(report)
    else:
        print(checks.format_report(report))
    summary = report.get("summary", {})
    failed = (not report.get("compiler", {}).get("ok", True)) or summary.get("errors", 0) > 0 \
        or (args.strict and summary.get("warnings", 0) > 0)
    return 2 if failed else 0


def cmd_rules(args) -> int:
    from wf.agent import checks
    rows = checks.rule_table()
    if not args.all:
        rows = [r for r in rows if r["source"] == "check"]
    if args.json:
        _print_json(rows)
        return 0
    label = {"error": "error", "warning": "warning", "info": "note"}
    print(f"{'RULE':11} {'SEVERITY':8} {'SCOPE':13} RATIONALE")
    for r in rows:
        print(f"{r['rule_id']:11} {label[r['severity']]:8} {r['scope']:13} {r['title']}")
        if r["rationale"] and r["rationale"] != r["title"]:
            print(f"{'':34} {r['rationale']}")
    return 0


@_guarded
def cmd_aep(args) -> int:
    """Print the function lists rule A-CODE-10 checks against."""
    from wf.agent import aep
    doc = aep.describe()
    if args.profile and args.profile not in doc["profiles"]:
        print(f"error: unknown profile '{args.profile}' (use one of: {', '.join(doc['profiles'])})", file=sys.stderr)
        return 2
    if args.json:
        _print_json(doc)
        return 0
    print(doc["label"])
    for note in doc["notes"]:
        print(f"  {note}")
    for pid, profile in doc["profiles"].items():
        if args.profile and pid != args.profile:
            continue
        print(f"\n{pid}: {profile['title']} (default for target kind: {', '.join(profile['default_for']) or 'none'}; "
              f"{profile['functions']} functions)")
        for group in profile["groups"]:
            print(f"  {group}: {' '.join(doc['groups'][group])}" if args.profile else f"  {group}")
        for group, names in profile["partial"].items():
            print(f"  {group} (partly): {' '.join(names)}")
        if args.profile:
            missing = sorted(g for g in doc["groups"] if g not in profile["groups"] and g not in profile["partial"])
            print(f"  not included: {' '.join(missing)}")
    print(f"\nalways allowed: names starting with {', '.join(doc['always_allowed']['prefixes'])}, the component's own "
          "functions, and C language macros; dynamic memory is reported by A-CODE-01")
    return 0


@_guarded
def cmd_manifest(args) -> int:
    from wf.agent import tools
    if args.write:
        path = tools.write_manifest()
        print(f"wrote {path} ({len(tools.all_tools())} tools pinned)")
        return 0
    manifest = tools.load_manifest()
    problems = tools.verify_manifest(tools.all_tools(), manifest)
    if args.json:
        _print_json({"path": str(tools.MANIFEST_PATH), "ok": not problems, "problems": problems,
                     "tools": tools.build_manifest()["tools"]})
    else:
        for name, entry in sorted(tools.build_manifest()["tools"].items()):
            print(f"{entry['sha256'][:16]}  {entry['effect']:8} {name}")
        for problem in problems:
            print(f"MISMATCH {problem}", file=sys.stderr)
        print("manifest matches" if not problems else
              f"{len(problems)} mismatch(es): review the tool definitions, then `wf agent manifest --write`")
    return 2 if problems else 0


# ----------------------------------------------------------------------------------
# Part 2: the tool kernel from the command line
# ----------------------------------------------------------------------------------

@_guarded
def cmd_tools(args) -> int:
    kernel = _kernel(args)
    listed = kernel.list_tools()
    if args.all:
        # Documentation only: the apply and job tools are listed, not made callable.
        from wf.agent import tools as kernel_tools
        listed = sorted(kernel_tools.all_tools(), key=lambda t: t.name)
    rows = [{"name": t.name, "effect": t.effect, "description": t.description, "input_schema": t.input_schema,
             "output_schema": t.output_schema} for t in listed]
    if args.json:
        _print_json(rows)
    else:
        for r in rows:
            print(f"{r['effect']:8} {r['name']:28} {r['description'].split('. ')[0].rstrip('.')}.")
    return 0


@_guarded
def cmd_call(args) -> int:
    try:
        arguments = json.loads(args.arguments) if args.arguments else {}
    except ValueError as exc:
        print(f"error: the arguments are not valid JSON: {exc}", file=sys.stderr)
        return 2
    if args.tool == "apply_proposal":
        print(f"error: proposals are applied with `wf agent apply {args.model} ID --approve`, after reviewing "
              f"`wf agent show {args.model} ID`", file=sys.stderr)
        return 2
    if args.approve:
        # A person at the command line approves this one call: needed for the job tools generate, build and run.
        kernel = _kernel(args, allow_apply=True, approval_source="cli")
    else:
        kernel = _kernel(args)        # read, compute and propose only
    _print_json(kernel.call(args.tool, arguments))
    return 0


@_guarded
def cmd_proposals(args) -> int:
    kernel = _kernel(args)
    rows = kernel.proposals.list()
    if args.json:
        _print_json(rows)
        return 0
    if not rows:
        print("no proposals")
    for r in rows:
        ops = ", ".join(r.get("operations", [])) if isinstance(r.get("operations"), list) else ""
        print(f"{r['id']}  {r.get('status', '?'):8} {r.get('kind', ''):11} new_errors={r.get('new_errors', '?')}  {ops}")
    return 0


@_guarded
def cmd_show(args) -> int:
    kernel = _kernel(args)
    proposal = kernel.proposals.load(args.id)
    if args.json:
        _print_json(proposal)
        return 0
    print(f"proposal {proposal['id']}  status={proposal.get('status')}  kind={proposal.get('kind')}  "
          f"target={proposal.get('target')}")
    for op in proposal.get("operations", []):
        print(f"  op {op.get('op')}: {json.dumps(op.get('args', {}), sort_keys=True)}")
        for note in op.get("notes", []):
            print(f"     note: {note}")
    print(proposal.get("diff", "").rstrip("\n"))
    for d in proposal.get("shared_state", []):
        print(f"  WARNING {d['rule_id']}: {d['message']}")
        for where in d.get("where", []):
            print(f"     at {where}")
    if proposal.get("shared_state"):
        print("  applying needs --accept-shared-state as well as --approve, or a change of the user code first")
    new_errors = proposal.get("new_errors", [])
    from wf.agent.approvals import content_sha256
    print(f"content sha256: {content_sha256(proposal)}  (approve exactly this: --approve --content-sha256 HASH)")
    print(f"new errors: {len(new_errors)}")
    for d in new_errors:
        print(f"  ERROR {d['rule_id']} {d.get('path', '')}: {d['message']}")
    return 0


@_guarded
def cmd_apply(args) -> int:
    if not args.approve:
        print("error: applying a proposal needs an explicit approval: review it with "
              f"`wf agent show {args.model} {args.id}`, then repeat this command with --approve", file=sys.stderr)
        return 2
    approved_by = args.by
    if not approved_by:
        import getpass
        try:
            approved_by = getpass.getuser()
        except (KeyError, OSError):
            approved_by = "unknown-user"
    # The only place on the command line where a kernel that can apply is built: after --approve.
    kernel = _kernel(args, allow_apply=True, approval_source="cli")
    # WF-SEC-06: the person's approval is recorded first, bound to the proposal content (and, with
    # --content-sha256, to exactly the content shown by `wf agent show`); apply refuses without it.
    from wf.agent import approvals
    try:
        approvals.grant(kernel.project, kernel.proposals.load(args.id), approved_by, "cli",
                        getattr(args, "content_sha256", None))
    except approvals.ApprovalError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    call_args = {"id": args.id, "approved_by": approved_by}
    if args.accept_new_errors:
        call_args["accept_new_errors"] = True
    if getattr(args, "accept_shared_state", False):
        call_args["accept_shared_state"] = True
    result = kernel.call("apply_proposal", call_args)
    if args.json:
        _print_json(result)
    else:
        print(f"applied {result['id']} to {result['target']} (approved by {result['approved_by']} "
              f"on the command line); "
              f"backup: {result.get('backup') or 'none'}")
        lines = result.get("lines_changed")
        if lines is not None:
            how = "layout kept" if result.get("layout_kept") else "file rewritten as indented JSON in the original key order"
            print(f"{result['target']}: {lines['removed']} line(s) removed, {lines['added']} added ({how})")
    return 0


@_guarded
def cmd_audit(args) -> int:
    """`wf agent audit verify MODEL`: check the hash chain of .wf/audit.jsonl (WF-SEC-05)."""
    from wf.agent import audit
    from wf.agent.project import Project
    project = Project(args.model)
    result = audit.verify(project.state_dir, getattr(args, "expect_head", None))
    if args.json:
        _print_json(result)
    else:
        legacy = f", {result['legacy_records']} older unchained record(s)" if result["legacy_records"] else ""
        if result["ok"]:
            print(f"audit log intact: {result['records']} chained record(s){legacy}; head {result['head']}")
        else:
            print(f"audit log FAILED verification ({result['records']} chained record(s){legacy}):")
            for problem in result["problems"][:50]:
                print(f"  {problem}")
    return 0 if result["ok"] else 2


# ----------------------------------------------------------------------------------
# Part 4: bounded assistant
# ----------------------------------------------------------------------------------

def _budget_overrides(args) -> dict:
    return {"max_steps": args.max_steps, "wall_time_s": args.wall_time,
            "max_input_tokens": args.max_input_tokens, "max_output_tokens": args.max_output_tokens}


def _add_budget_options(p) -> None:
    p.add_argument("--max-steps", type=int, help="provider round trips (default 8, env WF_AGENT_MAX_STEPS)")
    p.add_argument("--wall-time", type=float, metavar="SECONDS", help="time budget (default 120)")
    p.add_argument("--max-input-tokens", type=int, help="cumulative input tokens (default 100000)")
    p.add_argument("--max-output-tokens", type=int, help="cumulative output tokens (default 8000)")


@_guarded
def cmd_ask(args) -> int:
    from wf.agent import assistant
    from wf.agent.providers import ProviderError
    if not Path(args.model).is_file():
        print(f"error: model file not found: {args.model}", file=sys.stderr)
        return 2
    try:
        budgets = assistant.Budgets.from_env(**_budget_overrides(args))
        kernel = _kernel(args)        # never allow_apply: the assistant cannot apply, generate, build or run
        result = assistant.ask(args.model, args.question, args.deployment, budgets=budgets, kernel=kernel)
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    if args.json:
        _print_json(result)
    else:
        print(result["answer"])
        if result.get("pending_proposals"):
            print("\npending proposals (nothing was applied):")
            for pid in result["pending_proposals"]:
                print(f"  {pid}   review: wf agent show {args.model} {pid}   apply: wf agent apply {args.model} {pid} --approve")
        if result.get("refused_calls"):
            print(f"\nrefused tool calls: {', '.join(c['tool'] for c in result['refused_calls'])}", file=sys.stderr)
        if result["mode"] == "assistant":
            # On stderr, so that stdout stays the answer alone. The same figures are in --json and in the audit log.
            line = assistant.format_usage(result["provider"], result["model"], result["usage"], result.get("provider_host"))
            print(f"\n[{line}; stopped: {result['stopped_reason']}]", file=sys.stderr)
            if not result["usage"].get("recorded"):
                print("[the usage of this run could not be written to .wf/audit.jsonl]", file=sys.stderr)
    return 5 if result.get("stopped_reason") == "provider_error" else 0


@_guarded
def cmd_draft(args) -> int:
    from wf.agent import assistant
    from wf.agent.providers import ProviderError
    try:
        budgets = assistant.Budgets.from_env(**_budget_overrides(args), repair_rounds=args.repair_rounds)
        result = assistant.draft(args.description, args.out, budgets=budgets, catalogue_paths=args.catalogue,
                                 pack_dirs=_pack_dirs(args), include_library=not args.no_library)
    except assistant.DraftError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if exc.usage:       # a failed draft still used tokens: say how many
            print("[" + assistant.format_usage(exc.usage["provider"], exc.usage["model"], exc.usage,
                                               exc.usage.get("provider_host")) + "; nothing was written]", file=sys.stderr)
        return 3 if "assistant is off" in str(exc) else 2
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    if args.json:
        _print_json(result)
    else:
        c = result["counts"]
        print(f"wrote {result['out']}: model {result['model_id']} on {result['board']} from "
              f"{', '.join(result['components'])}")
        print(f"compiler: {c['error']} error(s), {c['warning']} warning(s), {c['info']} note(s) "
              f"after {result['repair_rounds']} repair round(s)")
        for d in result["diagnostics"]:
            if d["severity"] != "info":
                print(f"  {d['severity'].upper():7} {d['rule_id']} {d.get('path', '')}: {d['message']}")
        for item in result["unknown_component_ids"]:
            print(f"  not in the catalogue, left out: {item}")
        for item in result["missing"]:
            print(f"  not covered by the catalogue: {item}")
        print("usage: " + assistant.format_usage(result["provider"], result["model"], result["usage"],
                                                 result.get("provider_host")))
        print("This is a draft: review it, then run `wf validate` and `wf agent check` on it.")
    return 0 if result["ok"] else 2


# ----------------------------------------------------------------------------------

def register(subparsers) -> None:
    agent = subparsers.add_parser("agent", help="optional agent layer: checks, tool kernel, bounded assistant")
    sub = agent.add_subparsers(dest="agent_command", required=True)

    def model_command(name: str, help_text: str, func):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("model", help="model file; its directory is the project the tools are confined to")
        p.add_argument("--user-dir", help="directory of user-owned code (default: <model dir>/user)")
        p.add_argument("--allow-unpinned", action="store_true",
                       help="start even if the tool definitions differ from the pinned manifest")
        p.set_defaults(func=func)
        return p

    p = sub.add_parser("check", help="run the deterministic architecture and code analysers (no language model)")
    p.add_argument("model")
    p.add_argument("--deployment", help="one deployment (default: all)")
    p.add_argument("--out", help="generated output directory, to compare user code with the generated headers")
    p.add_argument("--user-dir", help="directory of user-owned code (default: <model dir>/user)")
    p.add_argument("--scope", choices=["all", "architecture", "code"], default="all")
    p.add_argument("--no-cppcheck", action="store_true", help="skip the optional cppcheck pass")
    p.add_argument("--aep", action="append", metavar="DOMAIN=PROFILE",
                   help="AEP profile for rule A-CODE-10 per board domain or target kind (sca_aep, lw_aep, ulw_aep or off), "
                        "for example --aep rpu=sca_aep; a bare `--aep off` turns the rule off. Default: lw_aep for "
                        "rtos, sca_aep for linux (repeatable)")
    p.add_argument("--strict", action="store_true", help="exit 2 on warnings as well as errors")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("rules", help="print the rule table (id, severity, rationale)")
    p.add_argument("--all", action="store_true", help="include the compiler's diagnostic rules")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_rules)

    p = sub.add_parser("aep", help="print the SCA 4.1 Appendix B AEP function lists used by rule A-CODE-10")
    p.add_argument("--profile", help="list the functions of one profile (sca_aep, lw_aep or ulw_aep)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_aep)

    p = sub.add_parser("manifest", help="verify the pinned tool manifest, or rewrite it with --write")
    p.add_argument("--write", action="store_true", help="pin the current tool definitions")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_manifest)

    p = model_command("tools", "list the kernel tools with their effect class", cmd_tools)
    p.add_argument("--all", action="store_true",
                   help="also list the apply and job tools (never offered to an MCP client or the assistant)")
    p.add_argument("--json", action="store_true")

    p = model_command("call", "call one kernel tool with JSON arguments and print the JSON result", cmd_call)
    p.add_argument("tool")
    p.add_argument("arguments", nargs="?", help="JSON object (default {})")
    p.add_argument("--approve", action="store_true",
                   help="confirm this one call; required for the job tools generate, build and run")

    p = model_command("proposals", "list stored proposals", cmd_proposals)
    p.add_argument("--json", action="store_true")

    p = model_command("show", "show one proposal: operations, diff and new errors", cmd_show)
    p.add_argument("id")
    p.add_argument("--json", action="store_true")

    p = model_command("apply", "apply a reviewed proposal (needs --approve)", cmd_apply)
    p.add_argument("id")
    p.add_argument("--approve", action="store_true", help="confirm that a person reviewed the proposal")
    p.add_argument("--by", metavar="NAME", help="who approved (default: the current user name)")
    p.add_argument("--accept-new-errors", action="store_true",
                   help="apply even if the result has compiler errors the model did not have")
    p.add_argument("--accept-shared-state", action="store_true",
                   help="apply a context change although callbacks that share user state will then run "
                        "concurrently (rule A-CODE-11); you take responsibility for protecting that state")
    p.add_argument("--content-sha256", metavar="HASH",
                   help="approve only if the proposal still has this content hash (printed by `wf agent show`)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("audit", help="check the tamper-evident audit log of the agent layer")
    p.add_argument("action", choices=["verify"], help="verify: recompute the hash chain of <project>/.wf/audit.jsonl")
    p.add_argument("model", help="model file; its directory holds .wf/audit.jsonl")
    p.add_argument("--expect-head", metavar="HASH", help="also require the last record to have this hash "
                                                          "(a head hash kept outside the project)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = model_command("ask", "ask about the project (deterministic unless WF_AGENT_PROVIDER is set)", cmd_ask)
    p.add_argument("question")
    p.add_argument("--deployment")
    p.add_argument("--json", action="store_true")
    _add_budget_options(p)

    p = sub.add_parser("draft", help="draft a NEW model file from prose (needs WF_AGENT_PROVIDER)")
    p.add_argument("description")
    p.add_argument("--out", required=True, help="path of the model file to create; must not exist")
    p.add_argument("--catalogue", action="append", metavar="PATH",
                   help="extra catalogue source: a model file or a directory of component files (repeatable)")
    p.add_argument("--no-library", action="store_true", help="do not offer the built-in component library")
    p.add_argument("--repair-rounds", type=int, help="corrections after a failed validation (default 2)")
    p.add_argument("--json", action="store_true")
    _add_budget_options(p)
    p.set_defaults(func=cmd_draft)
