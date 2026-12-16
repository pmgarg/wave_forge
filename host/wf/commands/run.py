"""wf run: launch every process of a host deployment and merge their results."""
from __future__ import annotations

import json
import sys

from wf import buildsys


def cmd_run(args) -> int:
    try:
        out = buildsys.load_output(args.out)
        code, report = buildsys.run(out, duration_ms=args.duration_ms, timeout_s=args.timeout_s,
                                    overrides=args.set, quiet=not args.verbose,
                                    cycle_connection=args.cycle_connection)
    except buildsys.BuildsysError as exc:
        print(f"wf run: {exc}", file=sys.stderr)
        return exc.code
    if args.json:
        buildsys.emit(lambda: print(json.dumps(report, indent=2)))
    else:
        buildsys.emit(lambda: buildsys.print_run(report))
    return code


def register(subparsers) -> None:
    p = subparsers.add_parser("run", help="run a built host deployment and report the merged result")
    p.add_argument("out", help="output directory of `wf generate`, already built with `wf build`")
    p.add_argument("--duration-ms", type=int, default=0,
                   help="stop every process after N ms (default: until a component requests stop)")
    p.add_argument("--timeout-s", type=float, default=60.0, help="give up after N seconds (default 60)")
    p.add_argument("--set", action="append", default=[], metavar="INSTANCE.PROPERTY=VALUE",
                   help="override a read-write property before start (repeatable)")
    p.add_argument("--cycle-connection", metavar="CONNECTION",
                   help="system test of the connection table: while the deployment runs, disconnect this "
                        "connection, check that sends are refused and counted, reconnect, check that traffic resumes")
    p.add_argument("--json", action="store_true", help="print the full merged report as JSON")
    p.add_argument("--verbose", action="store_true", help="do not pass --quiet to the processes")
    p.set_defaults(func=cmd_run)
