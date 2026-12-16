"""wf test: build, run the generated component tests, run the deployment, summarise."""
from __future__ import annotations

import json
import sys

from wf import buildsys


def cmd_test(args) -> int:
    try:
        out = buildsys.load_output(args.out, args.user_dir)
        code, report = buildsys.test(out, strict=args.strict, jobs=args.jobs, duration_ms=args.duration_ms,
                                     timeout_s=args.timeout_s, overrides=args.set)
    except buildsys.BuildsysError as exc:
        print(f"wf test: {exc}", file=sys.stderr)
        return exc.code
    if args.json:
        buildsys.emit(lambda: print(json.dumps(report, indent=2)))
    else:
        buildsys.emit(lambda: buildsys.print_test(report))
    return code


def register(subparsers) -> None:
    p = subparsers.add_parser("test", help="build, run component tests and the deployment, print a summary")
    p.add_argument("out", help="output directory of `wf generate`")
    p.add_argument("--strict", action="store_true", help="link the heap guard and count heap violations")
    p.add_argument("--user-dir", help="user code directory (default: the one recorded by `wf generate`)")
    p.add_argument("--jobs", "-j", type=int, help="parallel build jobs")
    p.add_argument("--duration-ms", type=int, default=0, help="limit the system run to N ms")
    p.add_argument("--timeout-s", type=float, default=60.0, help="give up on the system run after N seconds")
    p.add_argument("--set", action="append", default=[], metavar="INSTANCE.PROPERTY=VALUE",
                   help="override a read-write property for the system run (repeatable)")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    p.set_defaults(func=cmd_test)
