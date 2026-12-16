"""wf library: versioned library components (review 04, note n6).

  wf library check <model> [--library DIR] [--json]
      exit 0: every component copied from the library matches its library entry
      exit 1: drift (library version or content hash changed since the copy, entry gone, or a library
              file whose stored hash does not match its content)
      exit 2: the model cannot be read
  wf library list [--library DIR] [--json]
  wf library stamp [--library DIR] [--check]
      rewrite (or with --check only verify) the "hash" of every library file
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from wf import library
from wf.model import load_json, read_error_text


def _dirs(args) -> list[Path]:
    return [Path(d) for d in (args.library or [])] + library.default_library_dirs()


def cmd_check(args) -> int:
    path = Path(args.model)
    try:
        model = load_json(path)
    except (OSError, ValueError) as exc:
        print(f"wf library check: cannot read model: {read_error_text(path, exc)}", file=sys.stderr)
        return 2
    if not isinstance(model, dict):
        print("wf library check: the model root must be an object", file=sys.stderr)
        return 2
    report = library.check_model(model, _dirs(args))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for row in report["components"]:
            line = (f"{row['component']:24} {row['library']} {row['copied_version']}: {row['status'].upper()}")
            if row["status"] == "updated":
                line += f" (library now {row['library_version']})"
            if row["locally_modified"]:
                line += " [edited in the model]"
            print(line)
            for note in row["notes"]:
                print(f"    {note}")
        if report["untracked"]:
            print(f"not from the library (no record): {', '.join(str(c) for c in report['untracked'])}")
        for name in report["stale_library_entries"]:
            print(f"library entry {name}: its stored hash does not match its content; bump its version and run "
                  "`wf library stamp`")
        for problem in report["library_problems"]:
            print(f"library file {problem['file']}: {problem['message']}", file=sys.stderr)
        drifted = sum(1 for r in report["components"] if r["drift"])
        print(f"{len(report['components'])} tracked component(s), {drifted} with drift", file=sys.stderr)
    return 1 if report["drift"] else 0


def cmd_list(args) -> int:
    entries, problems = library.load_library(_dirs(args))
    rows = [{"name": name, "component": e["doc"]["component"].get("id"), "version": e["record"]["version"],
             "hash": e["record"]["hash"], "stamped": e["stored_hash"] == e["record"]["hash"], "file": str(e["path"])}
            for name, e in sorted(entries.items())]
    if args.json:
        print(json.dumps({"entries": rows, "problems": problems}, indent=2))
    else:
        for row in rows:
            print(f"{row['name']:20} {row['component']:20} {row['version']:8} {row['hash'][:19]}"
                  f"{'' if row['stamped'] else '  (hash not stamped)'}")
    return 0


def cmd_stamp(args) -> int:
    # Only the directories named with --library when there are any: never rewrite files nobody asked about.
    dirs = [Path(d) for d in args.library] if args.library else library.default_library_dirs()
    entries, problems = library.load_library(dirs)
    stale = 0
    for name, e in sorted(entries.items()):
        if e["stored_hash"] == e["record"]["hash"]:
            continue
        stale += 1
        if args.check:
            print(f"{name}: stored hash {e['stored_hash']} != content {e['record']['hash']}")
            continue
        text = e["path"].read_text(encoding="utf-8")
        new = library.stamp_text(text, e["record"]["hash"])
        if load_json_text(new).get("hash") != e["record"]["hash"]:
            print(f"wf library stamp: {e['path']}: could not place the hash", file=sys.stderr)
            return 2
        e["path"].write_text(new, encoding="utf-8")
        print(f"{name}: hash {e['record']['hash']}")
    for problem in problems:
        print(f"library file {problem['file']}: {problem['message']}", file=sys.stderr)
    return 1 if (args.check and stale) else 0


def load_json_text(text: str) -> dict:
    return json.loads(text)


def _library_arg(parser) -> None:
    parser.add_argument("--library", action="append", metavar="DIR",
                        help="extra library directory, searched before library/components (repeatable)")


def register(subparsers) -> None:
    p = subparsers.add_parser("library", help="versioned library components: check a model for drift, list, stamp")
    sub = p.add_subparsers(dest="library_command", required=True)
    c = sub.add_parser("check", help="report components whose library version or hash changed since they were copied")
    c.add_argument("model")
    c.add_argument("--json", action="store_true")
    _library_arg(c)
    c.set_defaults(func=cmd_check)
    c = sub.add_parser("list", help="list the library entries with version and content hash")
    c.add_argument("--json", action="store_true")
    _library_arg(c)
    c.set_defaults(func=cmd_list)
    c = sub.add_parser("stamp", help="write the content hash into every library file")
    c.add_argument("--check", action="store_true", help="only verify; exit 1 when a stored hash is stale")
    _library_arg(c)
    c.set_defaults(func=cmd_stamp)
