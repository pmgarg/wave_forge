#!/usr/bin/env python3
"""Check every item of the plan against the repository and write docs/plan/tracker.md.

The plan (docs/plan/plan.json) lists what was asked for, every gap that a review found and
what "done" means for each as a check this script can run. Nothing is marked done by hand:
an item is DONE only when its check passes now.

    python3 scripts/verify_plan.py            quick checks (files, text, short commands)
    python3 scripts/verify_plan.py --full     also the slow checks (builds, runs, test suites)
    python3 scripts/verify_plan.py --only SCA show only items whose id starts with SCA

Exit status: 0 when no item is OPEN, 1 otherwise. DEFERRED and BLOCKED items are listed with
their reason and do not fail the run, but they are never shown as done.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT / "docs" / "plan" / "plan.json"
TRACKER = ROOT / "docs" / "plan" / "tracker.md"
LAST_FULL = ROOT / "docs" / "plan" / "last-full.json"

ENV = dict(os.environ, PYTHONPATH=str(ROOT / "host"), PYTHONDONTWRITEBYTECODE="1")


def run_check(check: dict) -> tuple[bool, str]:
    kind = check["type"]
    if kind == "file":
        missing = [p for p in check["paths"] if not list(ROOT.glob(p))]
        return (not missing, "missing: " + ", ".join(missing) if missing else "present")
    if kind == "grep":
        hits = []
        for spec in check["patterns"]:
            files = list(ROOT.glob(spec["file"]))
            found = False
            for f in files:
                try:
                    if re.search(spec["pattern"], f.read_text(errors="replace"), re.M):
                        found = True
                        break
                except OSError:
                    pass
            if found == bool(spec.get("absent", False)):
                hits.append(("still has " if spec.get("absent") else "no ") + f"/{spec['pattern']}/ in {spec['file']}")
        return (not hits, "; ".join(hits) if hits else "text found")
    if kind == "cmd":
        try:
            p = subprocess.run(check["run"], shell=True, cwd=ROOT, env=ENV, capture_output=True,
                               text=True, timeout=check.get("timeout", 120))
        except subprocess.TimeoutExpired:
            return False, f"timed out after {check.get('timeout', 120)} s"
        text = (p.stdout + p.stderr).strip().splitlines()
        tail = text[-1][:160] if text else ""
        if p.returncode != 0:
            return False, f"exit {p.returncode}: {tail}"
        want = check.get("expect")
        if want and not re.search(want, p.stdout + p.stderr, re.M):
            return False, f"output lacks /{want}/"
        return True, tail or "exit 0"
    raise ValueError(f"unknown check type {kind}")


def evaluate(item: dict, full: bool, last_full: dict) -> tuple[str, str]:
    fixed = item.get("state")
    if fixed in ("DEFERRED", "BLOCKED"):
        return fixed, item.get("reason", "")
    checks = item.get("checks", [])
    if not checks:
        return "OPEN", "no check defined yet"
    notes = []
    all_ok = True
    for c in checks:
        if c.get("slow") and not full:
            prev = last_full.get(item["id"])
            if prev is None:
                all_ok = False
                notes.append("slow check not run yet (use --full)")
            else:
                all_ok = all_ok and prev["ok"]
                notes.append(f"last full run {prev['when']}: {'pass' if prev['ok'] else 'FAIL'} ({prev['note']})")
            continue
        ok, note = run_check(c)
        if c.get("slow"):
            last_full[item["id"]] = {"ok": ok, "note": note,
                                     "when": datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M UTC")}
        all_ok = all_ok and ok
        if not ok or c.get("slow"):
            notes.append(note)
    return ("DONE" if all_ok else "OPEN"), "; ".join(notes)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    plan = json.loads(PLAN.read_text())
    last_full = json.loads(LAST_FULL.read_text()) if LAST_FULL.exists() else {}
    ids = [i["id"] for i in plan["items"]]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        print("duplicate ids in plan:", sorted(dup))
        return 2

    rows = []
    for item in plan["items"]:
        if args.only and not item["id"].startswith(args.only):
            continue
        status, note = evaluate(item, args.full, last_full)
        rows.append((item, status, note))
        print(f"{status:8} {item['id']:10} {item['title']}" + (f"  [{note}]" if status != "DONE" and note else ""))

    counts = {s: sum(1 for _, st, _ in rows if st == s) for s in ("DONE", "OPEN", "DEFERRED", "BLOCKED")}
    print("\n" + "  ".join(f"{k}: {v}" for k, v in counts.items()) + f"  (of {len(rows)})")

    if not args.no_write and not args.only:
        if args.full:
            LAST_FULL.write_text(json.dumps(last_full, indent=1, sort_keys=True) + "\n")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        out = ["# Plan tracker", "",
               f"Written by `scripts/verify_plan.py` on {now}" + (" (full run)." if args.full else " (quick run; slow checks show their last full result)."),
               "An item is DONE only when its check passes. Do not edit this file by hand; edit `docs/plan/plan.json`.", "",
               "| Status | Count |", "|---|---|"]
        out += [f"| {k} | {v} |" for k, v in counts.items()]
        for group in plan["groups"]:
            members = [r for r in rows if r[0]["group"] == group["id"]]
            if not members:
                continue
            out += ["", f"## {group['title']}", "", "| Id | Item | Source | Owner | Status | Evidence or reason |", "|---|---|---|---|---|---|"]
            for item, status, note in members:
                note = note.replace("|", "/")
                out.append(f"| {item['id']} | {item['title']} | {item.get('source', '')} | {item.get('owner', '')} | **{status}** | {note} |")
        TRACKER.write_text("\n".join(out) + "\n")
    return 1 if counts["OPEN"] else 0


if __name__ == "__main__":
    sys.exit(main())
