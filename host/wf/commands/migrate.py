"""wf migrate: upgrade a model written for schema 0.1.x to the current model schema (review 04, n1).

Exit codes: 0 migrated (or already current), 1 with --check: the model needs migrating,
2 the model cannot be read or migrated, or the migrated model does not validate.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from wf import migrate
from wf.model import load_json, read_error_text


def _pack_dirs(args) -> list[Path]:
    return [Path(p) for p in (getattr(args, "packs", None) or [])]


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.wf-migrate.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def cmd_migrate(args) -> int:
    src = Path(args.model)
    if args.in_place and args.out:
        print("wf migrate: give --out or --in-place, not both", file=sys.stderr)
        return 2
    try:
        old = load_json(src)
    except (OSError, ValueError) as exc:
        print(f"wf migrate: cannot read model: {read_error_text(src, exc)}", file=sys.stderr)
        return 2
    current = migrate.current_schema_version()
    if isinstance(old, dict) and old.get("schema_version") == current:
        print(f"wf migrate: {src} is already schema {current}; nothing to do", file=sys.stderr)
        return 0
    if not migrate.needs_migration(old):
        version = old.get("schema_version") if isinstance(old, dict) else None
        print(f"wf migrate: schema_version {version!r} is not one this tool migrates from (0.1.x to {current})",
              file=sys.stderr)
        return 2
    try:
        model, changes, diags = migrate.migrate_and_validate(old, _pack_dirs(args))
    except migrate.MigrationError as exc:
        print(f"wf migrate: cannot migrate {src}: {exc}", file=sys.stderr)
        return 2
    errors = [d for d in diags.items if d.severity == "error"]
    if args.json:
        print(json.dumps({"from": old["schema_version"], "to": current, "changes": changes,
                          "valid": not errors, "diagnostics": diags.to_list(),
                          "written": None if args.check or not (args.out or args.in_place)
                          else str(src if args.in_place else args.out)}, indent=2))
    else:
        print(f"wf migrate: {src}: schema {old['schema_version']} -> {current}, {len(changes)} change(s):",
              file=sys.stderr)
        for line in changes:
            print(f"  {line}", file=sys.stderr)
    for d in diags.items:
        print(d.format(), file=sys.stderr)
    if errors:
        print(f"wf migrate: the migrated model does not validate ({len(errors)} error(s)); nothing written",
              file=sys.stderr)
        return 2
    if args.check:
        print("wf migrate: --check: the model needs migrating; nothing written", file=sys.stderr)
        return 1
    text = json.dumps(model, indent=2) + "\n"
    if args.in_place:
        _write(src, text)
        print(f"wf migrate: {src} rewritten in place", file=sys.stderr)
    elif args.out:
        out = Path(args.out)
        if out.resolve() == src.resolve():
            print("wf migrate: --out names the input; use --in-place to overwrite it", file=sys.stderr)
            return 2
        _write(out, text)
        print(f"wf migrate: written to {out}", file=sys.stderr)
    elif not args.json:
        sys.stdout.write(text)
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("migrate", help="upgrade a schema 0.1.x model to the current schema")
    p.add_argument("model")
    p.add_argument("--out", metavar="FILE", help="write the migrated model here (default: standard output)")
    p.add_argument("--in-place", action="store_true", help="overwrite the input file with the migrated model")
    p.add_argument("--check", action="store_true",
                   help="write nothing; exit 1 when the model needs migrating (and can be), 0 when it is current")
    p.add_argument("--json", action="store_true", help="print the change report as JSON")
    p.set_defaults(func=cmd_migrate)
