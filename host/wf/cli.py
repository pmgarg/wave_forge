"""wf: the WaveForge command line.

Exit codes: 0 ok, 2 validation errors, 3 missing capability, 4 generation conflict, 5 tool failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wf import __version__, compiler, generators
from wf.artifacts import GenerationConflict
from wf.diagnostics import Diagnostics
from wf.model import list_packs, load_model, load_pack
from wf.resolve import ir_to_json


def _print_diags(diags: Diagnostics, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"diagnostics": diags.to_list()}, indent=2))
        return
    for d in diags.items:
        print(d.format(), file=sys.stderr)
    counts = {s: sum(1 for d in diags.items if d.severity == s) for s in ("error", "warning", "info")}
    print(f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} note(s)", file=sys.stderr)


def _pack_dirs(args) -> list[Path]:
    return [Path(p) for p in (args.packs or [])]


def cmd_validate(args) -> int:
    _, diags = compiler.validate_model_file(Path(args.model), args.deployment, _pack_dirs(args))
    _print_diags(diags, args.json)
    return 2 if diags.has_errors else 0


def cmd_plan(args) -> int:
    ir, diags = compiler.compile_file(Path(args.model), args.deployment, _pack_dirs(args))
    if ir is None:
        _print_diags(diags, False)
        return 2
    text = ir_to_json(ir)
    if args.output:
        Path(args.output).write_text(text)
    else:
        sys.stdout.write(text)
    return 0


def _parse_backends(text: str | None) -> tuple[list[str] | None, str | None, int]:
    """--backends as a list, or (None, message, exit code) when it cannot be used."""
    if text is None:
        return None, None, 0
    names = [name.strip() for name in text.split(",")]
    known = ", ".join(generators.KNOWN_BACKENDS)
    if any(not name for name in names):
        return None, f"--backends {text!r}: empty backend name; give a comma-separated list of: {known}", 2
    unknown = [name for name in names if name not in generators.KNOWN_BACKENDS]
    if unknown:
        return None, f"--backends: unknown backend(s) {', '.join(unknown)}; known backends: {known}", 2
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        return None, f"--backends: backend(s) named more than once: {', '.join(repeated)}", 2
    missing = [name for name in names if name not in generators.available_backends()]
    if missing:
        return None, f"backend(s) not available in this installation: {', '.join(missing)}", 3
    return names, None, 0


def _print_generate_summary(summary: dict, out: Path) -> None:
    changed = len(summary["updated"])
    print(f"generated {len(summary['written'])} file(s) ({changed} changed, {len(summary['unchanged'])} unchanged) "
          f"with backends {summary['backends_with_files']}; "
          f"kept {len(summary['kept_user_files'])} user file(s); removed {len(summary['removed'])}")
    user_dir = Path(summary["user_dir"])

    def user_path(rel: str) -> Path:
        return user_dir.joinpath(*Path(rel).parts[1:])
    for rel in summary["created_user_files"]:
        print(f"  new user template: {user_path(rel)} (yours from now on; wf will not write it again)")
    for rel in summary["orphan_user_files"]:
        print(f"  orphan user file: {user_path(rel)} (its component or implementation is no longer part of this "
              "model and deployment; wf never deletes user files)")
    for rel in summary["orphan_user_dirs"]:
        print(f"  orphan user directory: {user_path(rel)} (no component of that name in the model)")
    from wf.artifacts import format_user_code_report
    for line in format_user_code_report(summary["user_code"], out):
        print(f"  user code: {line}")
    if summary["kept_other_backends"]:
        note = f"  note: {len(summary['kept_other_backends'])} file(s) of backends that did not run were left as they are"
        if summary["stale_backends"]:
            note += (f"; the files of {', '.join(summary['stale_backends'])} come from another state of the model: "
                     "run `wf generate` without --backends to refresh them")
        print(note + " (--prune removes them)")
    if summary.get("restored"):
        shown = ", ".join(summary["restored"][:5]) + (", ..." if len(summary["restored"]) > 5 else "")
        print(f"  note: restored {len(summary['restored'])} generated file(s) that were deleted since the last "
              f"generation: {shown}")
    if summary["unknown_files"]:
        shown = ", ".join(summary["unknown_files"][:5]) + (", ..." if len(summary["unknown_files"]) > 5 else "")
        print(f"  note: {len(summary['unknown_files'])} file(s) under gen/ were not written by wf generate and were "
              f"left alone: {shown}")


def cmd_generate(args) -> int:
    """Exit codes: 0 ok, 2 model, argument or output directory unusable, 3 a backend is not
    installed, 4 generated files were edited by hand, 5 internal error."""
    import os
    from wf.artifacts import OutputError
    backends, problem, code = _parse_backends(args.backends)
    if problem:
        print(f"wf generate: {problem}", file=sys.stderr)
        return code
    if getattr(args, "prune", False) and backends is None:
        print("wf generate: --prune only makes sense with --backends", file=sys.stderr)
        return 2
    ir, diags = compiler.compile_file(Path(args.model), args.deployment, _pack_dirs(args))
    _print_diags(diags, False)
    if ir is None:
        return 2
    # Both directories are made absolute here, so nothing later depends on the current directory.
    out = Path(os.path.abspath(args.out))
    user_dir = Path(os.path.abspath(args.user_dir)) if args.user_dir else Path(args.model).resolve().parent / "user"
    try:
        summary = compiler.generate(ir, out, backends, force=args.force, user_dir=user_dir,
                                    prune=getattr(args, "prune", False))
    except OutputError as exc:
        print(f"wf generate: {exc}", file=sys.stderr)
        return 2
    except GenerationConflict as exc:
        if not getattr(exc, "paths", None):
            print(f"wf generate: internal error: {exc}", file=sys.stderr)
            return 5
        print(f"generation conflict: {exc}", file=sys.stderr)
        return 4
    except ValueError as exc:
        # A backend refused the model (for example a name that cannot become a C identifier, or
        # an FPGA register map that does not fit). Report it as an error, not as a traceback.
        print(f"ERROR   E-GEN-01  backend refused the model: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"wf generate: cannot write the output: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:   # noqa: BLE001 - a defect in a backend must not look like a user error
        if os.environ.get("WF_DEBUG"):
            raise
        print(f"wf generate: internal error in a generator backend: {type(exc).__name__}: {exc} "
              "(set WF_DEBUG=1 for the traceback)", file=sys.stderr)
        return 5
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        _print_generate_summary(summary, out)
    return 0


def cmd_deployments(args) -> int:
    diags = Diagnostics()
    model = load_model(Path(args.model), diags)
    if model is None:
        _print_diags(diags, False)
        return 2
    # DEMO-AUDIT: columns as wide as the longest deployment id and board name, so the rows stay aligned.
    iw = max([16] + [len(d["id"]) for d in model["deployments"]])
    bw = max([10] + [len(d["board"]) for d in model["deployments"]])
    for dep in model["deployments"]:
        print(f"{dep['id']:{iw}} board={dep['board']:{bw}} {dep.get('description', '')}")
    return 0


def cmd_packs(args) -> int:
    for pack_id in list_packs(_pack_dirs(args)):
        diags = Diagnostics()
        pack = load_pack(pack_id, diags, _pack_dirs(args))
        if pack is None:
            print(f"{pack_id:12} INVALID")
            continue
        doms = ", ".join(f"{d['id']}:{d['kind']}/{d['os']}" for d in pack["domains"])
        print(f"{pack_id:12} {pack['qualification']:13} {pack['name']}  [{doms}]")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wf", description="WaveForge model compiler and generator")
    parser.add_argument("--version", action="version", version=f"wf {__version__}")
    parser.add_argument("--packs", action="append", metavar="DIR", help="extra board-pack directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="check a model (all deployments unless one is named)")
    p.add_argument("model")
    p.add_argument("--deployment")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("plan", help="print the resolved IR for one deployment")
    p.add_argument("model")
    p.add_argument("--deployment", required=True)
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("generate", help="generate code and descriptors for one deployment")
    p.add_argument("model")
    p.add_argument("--deployment", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--backends", help="comma-separated subset of: " + ",".join(generators.KNOWN_BACKENDS))
    p.add_argument("--user-dir", help="directory of user-owned code (default: <model dir>/user)")
    p.add_argument("--force", action="store_true",
                   help="overwrite hand-edited generated files, a gen/ directory without a manifest, "
                        "or a damaged manifest")
    p.add_argument("--prune", action="store_true",
                   help="with --backends: remove the generated files of the backends that are not listed "
                        "(default: leave them alone)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("deployments", help="list the deployments in a model")
    p.add_argument("model")
    p.set_defaults(func=cmd_deployments)

    p = sub.add_parser("packs", help="list the available board packs")
    p.set_defaults(func=cmd_packs)

    # Further commands (build, run, test, studio, pack, mcp) register themselves here.
    try:
        from wf import commands  # noqa: WPS433 - optional extension point
        commands.register(sub)
    except ImportError:
        pass
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
