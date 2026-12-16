"""wf build: compile a generated output directory with the tool chains of its board."""
from __future__ import annotations

import json
import sys

from wf import buildsys


def cmd_build(args) -> int:
    try:
        out = buildsys.load_output(args.out, args.user_dir)
        code, results = buildsys.build(out, strict=args.strict, jobs=args.jobs)
    except buildsys.BuildsysError as exc:
        print(f"wf build: {exc}", file=sys.stderr)
        return exc.code
    if args.json:
        print(json.dumps({"ok": code == 0, "exit_code": code, "strict": args.strict,
                          "units": [r.to_dict() for r in results]}, indent=2))
    else:
        print(f"wf build: {out.label}{' (strict: heap guard linked)' if args.strict else ''}", file=sys.stderr)
    buildsys.print_build(results)
    if code == buildsys.EXIT_MISSING:
        print("wf build: incomplete: a tool chain or capability is missing (see above)", file=sys.stderr)
    return code


def register(subparsers) -> None:
    p = subparsers.add_parser("build", help="build the generated code of an output directory")
    p.add_argument("out", help="output directory of `wf generate`")
    p.add_argument("--strict", action="store_true",
                   help="link the heap guard: allocations in strict contexts after start-up become violations")
    p.add_argument("--user-dir", help="user code directory (default: the one recorded by `wf generate`)")
    p.add_argument("--jobs", "-j", type=int, help="parallel build jobs")
    p.add_argument("--json", action="store_true", help="print a machine-readable summary on stdout")
    p.set_defaults(func=cmd_build)
