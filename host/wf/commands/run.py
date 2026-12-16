"""wf run: launch every process of a host deployment and merge their results."""
from __future__ import annotations

import json
import os
import sys

from wf import buildsys


def cmd_run(args) -> int:
    try:
        with buildsys.interruptible():
            out = buildsys.load_output(args.out)
            code, report = buildsys.run(out, duration_ms=args.duration_ms, timeout_s=args.timeout_s,
                                        overrides=args.set, quiet=not args.verbose,
                                        cycle_connection=args.cycle_connection,
                                        cycle_component=args.cycle_component,
                                        sca=args.sca,
                                        control_loss_ms=args.control_loss_ms,   # WP-F
                                        control_abandon_ms=args.control_abandon_ms)
    except buildsys.BuildsysError as exc:
        print(f"wf run: {exc}", file=sys.stderr)
        return exc.code
    except buildsys.Interrupted as exc:
        print(f"wf run: interrupted by {exc.name}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:   # noqa: BLE001 - exit code 5 is reserved for defects of the tool
        if os.environ.get("WF_DEBUG"):
            raise
        print(f"wf run: internal error: {type(exc).__name__}: {exc} (set WF_DEBUG=1 for the traceback)",
              file=sys.stderr)
        return buildsys.EXIT_INTERNAL
    if args.json:
        buildsys.emit(lambda: print(json.dumps(report, indent=2)))
    else:
        buildsys.emit(lambda: buildsys.print_run(report))
    if report.get("interrupted"):
        print(f"wf run: interrupted by {report['interrupted']}: every process was stopped and the shared memory "
              "of the run was removed; the report above is partial", file=sys.stderr)
    return code


def register(subparsers) -> None:
    p = subparsers.add_parser("run", help="run a built host deployment and report the merged result")
    p.add_argument("out", help="output directory of `wf generate`, already built with `wf build`")
    p.add_argument("--duration-ms", type=buildsys.duration_ms_arg, default=0,
                   help="stop every process after N ms (default 0: until a component requests stop)")
    p.add_argument("--timeout-s", type=buildsys.timeout_s_arg, default=60.0,
                   help="give up after N seconds, N > 0 (default 60)")
    p.add_argument("--set", action="append", default=[], metavar="INSTANCE.PROPERTY=VALUE",
                   help="override a read-write property before start (repeatable); the value is checked "
                        "against the property type before anything is started")
    p.add_argument("--cycle-connection", metavar="CONNECTION", default=None,
                   help="system test of the connection table: wait for traffic on the connection, disconnect "
                        "it, check that sends are refused and counted, connect it again and check that "
                        "traffic resumes; the run fails when a step does not happen")
    p.add_argument("--cycle-component", metavar="INSTANCE", default=None,
                   help="system test of the per-component stop: under traffic, stop the instance through the "
                        "application manager, check that none of its handlers or timer hooks runs, start it "
                        "again and check that it works, three times; a stop refused by on_stop must leave it "
                        "running and working")
    p.add_argument("--sca", action="store_true",
                   help="run the process that has one under the SCA framework facade (wf_<process>_sca, built "
                        "with the sca backend): DomainManager, ApplicationFactory.create, ApplicationManager "
                        "start, stop and releaseObject drive the components through their SCA adapters; an "
                        "RTOS-simulator process of the deployment runs with --control and its components are "
                        "driven over the control link (WP-F)")
    p.add_argument("--control-loss-ms", type=buildsys.control_ms_arg, default=None, metavar="MS",
                   help="with --sca: how long a process's heartbeat on the control link may stop before the "
                        "other side counts it as lost (default: WF_CTL_LOSS_MS of the environment, else 2000); "
                        "a call over the link waits that long for its reply, at least 2000 ms")
    p.add_argument("--control-abandon-ms", type=buildsys.control_ms_arg, default=None, metavar="MS",
                   help="with --sca: how long an RTOS-simulator process under --control waits after the "
                        "framework's heartbeat stopped before it stops and releases its components itself "
                        "(default: WF_CTL_ABANDON_MS of the environment, else 10000)")
    p.add_argument("--json", action="store_true", help="print the full merged report as JSON")
    p.add_argument("--verbose", action="store_true", help="do not pass --quiet to the processes")
    p.set_defaults(func=cmd_run)
