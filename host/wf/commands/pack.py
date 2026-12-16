"""`wf pack ...`: the board-pack SDK commands. The logic lives in wf.packsdk.

Exit codes follow the wf convention: 0 ok, 2 validation errors (or an over-claimed
qualification), 3 missing capability / nothing to test, 5 tool failure.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from wf import packsdk
from wf.paths import repo_root

DEFAULT_MODEL = Path("examples") / "ref_waveform" / "model.json"


def _pack_dirs(args) -> list[Path]:
    return [Path(p) for p in (getattr(args, "packs", None) or [])]


def _soc_dirs(args) -> list[Path]:
    return [Path(p) for p in (getattr(args, "soc_dir", None) or [])]


def _fail(exc: Exception) -> int:
    print(f"error: {exc}", file=sys.stderr)
    return 2


def _guarded(func):
    """Turn file-system errors into a message and exit code 5 instead of a traceback."""
    def wrapper(args) -> int:
        try:
            return func(args)
        except packsdk.PackError as exc:
            return _fail(exc)
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 5
    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


def _size(n: int) -> str:
    for unit, factor in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= factor and n % factor == 0:
            return f"{n // factor} {unit}"
    return f"{n} bytes"


def _show_value(value) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 400 else text[:397] + "..."


# ----------------------------------------------------------------------------------
def cmd_list(args) -> int:
    rows = packsdk.list_pack_summaries(_pack_dirs(args), _soc_dirs(args))
    if args.json:
        print(json.dumps({"packs": rows}, indent=2))
        return 0
    for row in rows:
        if not row["name"]:
            print(f"{row['id']:22} INVALID       ({row['errors']} error(s); run `wf pack validate {row['id']}`)")
            continue
        state = "ok" if row["valid"] else f"{row['errors']} error(s)"
        if row["warnings"]:
            state += f", {row['warnings']} warning(s)"
        print(f"{row['id']:22} {row['qualification']:13} {row['soc_family']:11} {state:22} {row['name']}")
        print(f"{'':22} domains: {', '.join(row['domains'])}")
    if not rows:
        print("no board packs found")
    return 0


def cmd_families(args) -> int:
    rows = []
    for family in packsdk.list_families(_soc_dirs(args)):
        try:
            template = packsdk.load_family(family, _soc_dirs(args))
            rows.append({"family": family, "name": template["name"], "valid": True,
                         "domains": [f"{d['id']}:{d['kind']}/{d['os']}" for d in template["domains"]]})
        except packsdk.PackError as exc:
            rows.append({"family": family, "name": "", "valid": False, "error": str(exc), "domains": []})
    if args.json:
        print(json.dumps({"families": rows}, indent=2))
        return 0
    for row in rows:
        if row["valid"]:
            print(f"{row['family']:14} {row['name']}  [{', '.join(row['domains'])}]")
        else:
            print(f"{row['family']:14} INVALID: {row['error']}")
    return 0


def cmd_show(args) -> int:
    try:
        path = packsdk.resolve_pack_ref(args.pack, _pack_dirs(args))
        pack, diags = packsdk.validate_pack_file(path, _soc_dirs(args))
        if pack is None or any(d.rule_id in ("P-001", "P-003") for d in diags.items):
            for d in diags.items:
                print(d.format(), file=sys.stderr)
            return 2
        info = packsdk.describe_pack(pack, path)
    except packsdk.PackError as exc:
        return _fail(exc)
    errors = sum(1 for d in diags.items if d.severity == "error")
    info["validation"] = {"errors": errors, "warnings": sum(1 for d in diags.items if d.severity == "warning")}
    if args.json:
        print(json.dumps(info, indent=2))
        return 0
    print(f"{info['id']}: {info['name']}")
    print(f"  file           {info['file']}")
    print(f"  SoC family     {info['soc_family']}")
    print(f"  qualification  {info['qualification']}")
    print(f"  provenance     {info['provenance'] or '(none)'}")
    if info["description"]:
        print(f"  description    {info['description']}")
    print(f"  validation     {errors} error(s), {info['validation']['warnings']} warning(s)")
    print("domains:")
    for d in info["domains"]:
        cc = d["toolchain"].get("cc", "-")
        print(f"  {d['id']:8} {d['kind']:6} os={d['os']:9} cluster={d['cluster'] or '-':12} arch={d['arch'] or '-':12} "
              f"cores={d['cores'] if d['cores'] is not None else '-'} execution={d['execution']} cc={cc}")
    print("links:")
    for link in info["links"]:
        print(f"  {link['a']} - {link['b']}")
        for t in link["transports"]:
            extra = []
            if t["max_payload_bytes"] is not None:
                extra.append(f"max {t['max_payload_bytes']} bytes")
            if t["implementation"]:
                extra.append(f"impl {t['implementation']}")
            if t["scope"]:
                extra.append(f"scope {t['scope']}")
            print(f"    {t['id']:12} {','.join(t['classes']):20} {t['qualification']:13} {'; '.join(extra)}")
    print("memory regions:")
    if not info["memory_regions"]:
        print("  (none)")
    for r in info["memory_regions"]:
        base = r["base"] if r["base"] is not None else "null (not imported)"
        print(f"  {r['id']:12} size={_size(r['size_bytes'])} base={base} cache={r['cache_policy'] or '-'} "
              f"shared by {', '.join(r['shared_by'])}")
    print("fpga:")
    if info["fpga"] is None:
        print("  (no FPGA domain)")
    else:
        for key, value in info["fpga"].items():
            print(f"  {key:22} {value}")
    sidecar = info["hardware_sidecar"]
    if sidecar:
        print(f"imported hardware facts ({sidecar['file']}):")
        for src in sidecar.get("sources", []):
            print(f"  source {src.get('kind')}: {src.get('file')} sha256:{src.get('sha256')}")
        hardware = sidecar.get("hardware")
        if hardware:
            print(f"  address map: {len(hardware.get('address_map', []))} range(s)")
            for entry in hardware.get("address_map", []):
                print(f"    {entry['base']:>12} - {entry['high']:<12} {entry['instance']} via {entry['master_bus_interface']}")
        tree = sidecar.get("device_tree")
        if tree:
            print(f"  device tree: {len(tree.get('reserved_memory', []))} reserved-memory node(s), "
                  f"bindings {tree.get('bindings') or '{}'}")
    return 0


def cmd_validate(args) -> int:
    try:
        path = packsdk.resolve_pack_ref(args.pack, _pack_dirs(args))
    except packsdk.PackError as exc:
        if args.json:
            print(json.dumps({"pack": args.pack, "valid": False, "diagnostics": [
                {"rule_id": "P-003", "severity": "error", "path": args.pack, "message": str(exc), "hint": ""}]},
                indent=2))
            return 2
        return _fail(exc)
    _, diags = packsdk.validate_pack_file(path, _soc_dirs(args))
    counts = {s: sum(1 for d in diags.items if d.severity == s) for s in ("error", "warning", "info")}
    if args.json:
        print(json.dumps({"pack": str(path), "valid": not diags.has_errors, "counts": counts,
                          "diagnostics": diags.to_list()}, indent=2))
    else:
        for d in diags.items:
            print(d.format(), file=sys.stderr)
        verdict = "INVALID" if diags.has_errors else "valid"
        print(f"{path}: {verdict}: {counts['error']} error(s), {counts['warning']} warning(s), "
              f"{counts['info']} note(s)")
    return 2 if diags.has_errors else 0


def cmd_rules(args) -> int:
    if args.json:
        print(json.dumps({"rules": [{"id": rid, "severity": sev, "statement": text}
                                    for rid, (sev, text) in sorted(packsdk.RULES.items())]}, indent=2))
        return 0
    for rid, (sev, text) in sorted(packsdk.RULES.items()):
        print(f"{rid}  {sev:7}  {text}")
    return 0


def cmd_new(args) -> int:
    toolchains = {}
    for item in args.toolchain or []:
        domain, sep, value = item.partition("=")
        if not sep or not domain or not value:
            return _fail(ValueError(f"--toolchain expects DOMAIN=CC[,CXX], got '{item}'"))
        toolchains[domain] = value
    try:
        path, pack = packsdk.create_pack(args.id, args.family, args.name, part=args.part,
                                         out_dir=Path(args.out) if args.out else None,
                                         description=args.description, toolchains=toolchains,
                                         soc_dirs=_soc_dirs(args))
    except packsdk.PackError as exc:
        return _fail(exc)
    diags = packsdk.validate_pack(pack, file_stem=args.id, soc_dirs=_soc_dirs(args))
    for d in diags.items:
        print(d.format(), file=sys.stderr)
    print(f"created {path}")
    print(f"  qualification: {pack['qualification']} (structure only; memory bases are null)")
    print(f"  next: wf pack validate {args.id}; wf pack import {args.id} --xsa/--hwh/--dts FILE; "
          f"wf pack test {args.id}")
    return 0


def _print_change(change: dict) -> None:
    sign = {"add": "+", "remove": "-", "change": "~"}[change["op"]]
    if change["op"] == "add":
        print(f"  {sign} {change['path']}: {_show_value(change['new'])}")
    elif change["op"] == "remove":
        print(f"  {sign} {change['path']}: {_show_value(change['old'])}")
    elif isinstance(change["old"], str) and isinstance(change["new"], str) \
            and change["new"].startswith(change["old"]):
        print(f"  {sign} {change['path']}: appended {json.dumps(change['new'][len(change['old']):])}")
    else:
        print(f"  {sign} {change['path']}: {_show_value(change['old'])} -> {_show_value(change['new'])}")


def cmd_import(args) -> int:
    regions = {}
    for item in args.region or []:
        region, sep, node = item.partition("=")
        if not sep or not region or not node:
            return _fail(ValueError(f"--region expects REGION=NODE_OR_LABEL, got '{item}'"))
        if region in regions:
            return _fail(ValueError(f"--region names '{region}' twice"))
        regions[region] = node
    try:
        path = packsdk.resolve_pack_ref(args.pack, _pack_dirs(args))
        report = packsdk.import_into_pack(
            path, hwh=Path(args.hwh) if args.hwh else None, xsa=Path(args.xsa) if args.xsa else None,
            dts=Path(args.dts) if args.dts else None, regions=regions or None,
            hwh_member=args.hwh_member, write=args.write, soc_dirs=_soc_dirs(args))
    except packsdk.PackError as exc:
        return _fail(exc)
    failed = bool(report["validation_errors"])
    if args.json:
        print(json.dumps(report, indent=2))
        return 2 if failed else 0

    src = report["source"]
    print(f"import into pack '{report['board']}' ({report['pack_file']})")
    print(f"  source: {src['kind']} {src['file']} sha256:{src['sha256']}")
    if "container" in src:
        print(f"  from:   {src['container']['kind']} {src['container']['file']} sha256:{src['container']['sha256']}")
    print(f"NOTE: {report['caveat']}.")
    hardware = report.get("hardware")
    if hardware:
        print(f"hardware: design '{hardware['design']}', device '{hardware['device']}', package "
              f"'{hardware['package']}', speed grade '{hardware['speed_grade']}', part {hardware['part'] or '(not derived)'}")
        print(f"hardware.address_map: {len(hardware['address_map'])} range(s) "
              f"(information only; stored in the sidecar, not in the pack)")
        for entry in hardware["address_map"]:
            print(f"  {entry['base']:>12} - {entry['high']:<12} {_size(entry['size_bytes']):>9}  {entry['instance']}"
                  f"  master {entry['processor']}/{entry['master_bus_interface']}  {entry['mem_type']}")
    tree = report.get("device_tree")
    if tree:
        print(f"device tree: #address-cells={tree['address_cells']} #size-cells={tree['size_cells']}")
        for mem in tree["memory"]:
            spans = ", ".join(f"{r['base']} + {_size(r['size_bytes'])}" for r in mem["ranges"]) or "(no reg)"
            print(f"  memory          {mem['node']}: {spans}")
        for node in tree["reserved_memory"]:
            spans = ", ".join(f"{r['base']} + {_size(r['size_bytes'])}" for r in node["ranges"])
            if not spans:
                spans = (f"dynamic, {_size(node['dynamic_size_bytes'])}" if node["dynamic_size_bytes"] is not None
                         else "(no reg)")
            flags = [f for f, on in (("no-map", node["no_map"]), ("reusable", node["reusable"])) if on]
            label = ",".join(node["labels"]) or "-"
            print(f"  reserved-memory {node['node']} label={label}: {spans}"
                  f"{' [' + ', '.join(flags) + ']' if flags else ''}"
                  f"{' compatible=' + ','.join(node['compatible']) if node['compatible'] else ''}")
        for region, node in tree["bindings"].items():
            print(f"  bound: region {region} = {node}")
    for note in report["notes"]:
        print(f"note: {note}")
    for warning in report["warnings"]:
        print(f"WARNING: {warning}")
    print(f"pack changes ({len(report['pack_changes'])}):")
    if not report["pack_changes"]:
        print("  (none)")
    for change in report["pack_changes"]:
        _print_change(change)
    print(f"qualification: {report['qualification']} (an import never changes it)")
    if failed:
        print("the updated pack would not validate; nothing was written:", file=sys.stderr)
        for d in report["validation_errors"]:
            print(f"  {d['severity'].upper()} {d['rule_id']} {d['path']}: {d['message']}", file=sys.stderr)
        return 2
    if report["written"]:
        print(f"written: {report['pack_file']}" if report["pack_changes"] else "pack file unchanged")
        if report["sidecar_changed"]:
            print(f"written: {report['sidecar_file']}")
    elif args.write:
        print("nothing to write: the pack and the sidecar are already up to date")
    else:
        print("dry run: nothing was written. Re-run with --write to apply"
              + (f" (the sidecar {report['sidecar_file']} would be written too)" if report["sidecar_changed"] else ""))
    return 0


def cmd_test(args) -> int:
    model = Path(args.model) if args.model else repo_root() / DEFAULT_MODEL
    try:
        result = packsdk.run_acceptance(args.pack, model, out_dir=Path(args.out) if args.out else None,
                                        pack_dirs=_pack_dirs(args), retarget=args.retarget,
                                        timeout_s=args.timeout, soc_dirs=_soc_dirs(args))
    except packsdk.PackError as exc:
        return _fail(exc)
    if args.json:
        print(json.dumps(result, indent=2))
        return result["exit_code"]
    print(f"pack acceptance suite: board '{result['board']}' (declared: {result['declared_qualification']})")
    print(f"  pack   {result['pack_file']}")
    print(f"  model  {result['model']}")
    print(f"  pack validate: {result['pack_validation']['status']}")
    for d in result["pack_validation"]["diagnostics"]:
        if d["severity"] != "info":
            print(f"    {d['severity'].upper()} {d['rule_id']} {d['path']}: {d['message']}")
    for item in result["retargeted"]:
        print(f"  deployment '{item['deployment']}' re-targeted from board '{item['from_board']}' in a temporary "
              "copy of the model (only the board id was changed)")
    for dep in result["deployments"]:
        where = {True: " (host execution)", False: " (target execution)", None: ""}[dep["host_executed"]]
        print(f"deployment {dep['id']}{where}")
        for step in dep["steps"]:
            reason = f"  ({step['reason']})" if step["reason"] else ""
            print(f"  {step['step']:9} {step['status']:14}{reason}".rstrip())
            output = step.get("detail", {}).get("output")
            if output and step["status"] == packsdk.FAIL:
                for line in output.splitlines()[-15:]:
                    print(f"      | {line}")
            for line in step.get("detail", {}).get("diagnostics", [])[:5]:
                print(f"      | {line}")
    if result["deployments"]:
        covered = [f"{c['a']}-{c['b']}:{c['transport']}={c['evidence']}" for c in result["coverage"]
                   if c["evidence"] != "none"]
        idle = [f"{c['a']}-{c['b']}:{c['transport']}" for c in result["coverage"] if c["evidence"] == "none"]
        print("transport coverage (highest passing step that used it):")
        print(f"  exercised:     {', '.join(covered) or '(none)'}")
        print(f"  not exercised: {', '.join(idle) or '(none)'}")
    print(f"evidence supports: {result['supported_qualification']} (this suite never reports more than "
          "experimental; qualified needs hardware)")
    for message in result["messages"]:
        print(message)
    return result["exit_code"]


# ----------------------------------------------------------------------------------
def register(subparsers) -> None:
    pack = subparsers.add_parser("pack", help="board-pack SDK: list, show, validate, new, import, test",
                                 description="Board packs are data: add a board without touching the compiler.")
    pack.add_argument("--soc-dir", action="append", metavar="DIR", help="extra SoC family template directory")
    sub = pack.add_subparsers(dest="pack_command", required=True)

    p = sub.add_parser("list", help="list board packs with their qualification and validation state")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_list))

    p = sub.add_parser("families", help="list the SoC family templates `wf pack new` can scaffold from")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_families))

    p = sub.add_parser("show", help="show domains, links, memory regions, FPGA facts and provenance of a pack")
    p.add_argument("pack", metavar="ID")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_show))

    p = sub.add_parser("validate", help="check a pack against the schema and the P-xxx rules (exit 2 on errors)")
    p.add_argument("pack", metavar="FILE_OR_ID")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_validate))

    p = sub.add_parser("rules", help="list the P-xxx validation rules")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_rules))

    p = sub.add_parser("new", help="scaffold an illustrative pack from a SoC family template")
    p.add_argument("id", metavar="ID")
    p.add_argument("--family", required=True, help="SoC family template (see `wf pack families`)")
    p.add_argument("--name", required=True, help="human-readable board name")
    p.add_argument("--part", help="FPGA part string, for example xczu9eg-ffvb1156-2-e")
    p.add_argument("--description")
    p.add_argument("--toolchain", action="append", metavar="DOMAIN=CC[,CXX]",
                   help="override the template's compiler for one software domain")
    p.add_argument("--out", metavar="DIR", help="directory for <ID>.json (default: packs/boards)")
    p.set_defaults(func=_guarded(cmd_new))

    p = sub.add_parser("import", help="fill hardware facts into a pack from a vendor export (dry run "
                                      "unless --write)",
                       description="Importers were written from the documented formats and exercised on "
                                   "synthetic fixtures only; they have NOT been tested against a real Vivado "
                                   "export or a real board device tree.")
    p.add_argument("pack", metavar="ID")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--hwh", metavar="FILE", help="hardware handoff XML")
    source.add_argument("--xsa", metavar="FILE", help="XSA archive containing a hardware handoff")
    source.add_argument("--dts", metavar="FILE", help="device tree source")
    p.add_argument("--hwh-member", metavar="NAME", help="with --xsa: which .hwh to read when there are several")
    p.add_argument("--region", action="append", metavar="REGION=NODE",
                   help="with --dts: bind a pack memory region to a reserved-memory node (label or name)")
    p.add_argument("--write", action="store_true", help="apply the changes (default: print the diff only)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_import))

    p = sub.add_parser("test", help="run the pack acceptance suite and state what the evidence supports")
    p.add_argument("pack", metavar="ID")
    p.add_argument("--model", help=f"model with deployments for this board (default: {DEFAULT_MODEL})")
    p.add_argument("--retarget", action="append", metavar="DEPLOYMENT",
                   help="re-target this deployment of the model to the board, in a temporary copy")
    p.add_argument("--out", metavar="DIR", help="keep generated trees here (default: a temporary directory)")
    p.add_argument("--timeout", type=float, default=900.0, help="seconds allowed for each build or run step")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_guarded(cmd_test))
