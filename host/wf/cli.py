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


def cmd_generate(args) -> int:
    ir, diags = compiler.compile_file(Path(args.model), args.deployment, _pack_dirs(args))
    _print_diags(diags, False)
    if ir is None:
        return 2
    backends = args.backends.split(",") if args.backends else None
    if backends:
        unknown = [b for b in backends if b not in generators.available_backends()]
        if unknown:
            print(f"backend(s) not available: {', '.join(unknown)}", file=sys.stderr)
            return 3
    try:
        user_dir = Path(args.user_dir) if args.user_dir else Path(args.model).resolve().parent / "user"
        summary = compiler.generate(ir, Path(args.out), backends, force=args.force, user_dir=user_dir)
    except GenerationConflict as exc:
        print(f"generation conflict: {exc}", file=sys.stderr)
        return 4
    except ValueError as exc:
        # A backend refused the model (for example a name that cannot become a C identifier, or
        # an FPGA register map that does not fit). Report it as an error, not as a traceback.
        print(f"ERROR   E-GEN-01  backend refused the model: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2) if args.json else
          f"generated {len(summary['written'])} file(s) with backends {summary['backends']}; "
          f"kept {len(summary['kept_user_files'])} user file(s); removed {len(summary['removed'])}")
    return 0


def cmd_deployments(args) -> int:
    diags = Diagnostics()
    model = load_model(Path(args.model), diags)
    if model is None:
        _print_diags(diags, False)
        return 2
    for dep in model["deployments"]:
        print(f"{dep['id']:16} board={dep['board']:10} {dep.get('description', '')}")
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
    p.add_argument("--force", action="store_true", help="overwrite hand-edited generated files")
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
