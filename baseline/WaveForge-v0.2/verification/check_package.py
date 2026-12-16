#!/usr/bin/env python3
"""Consistency check for the WaveForge Engineering Baseline v0.2 document package.

This checks the package against itself: files present, requirement and trace bookkeeping, JSON
that parses, links that resolve, diagrams that load and wording that makes no conformance claim.
It is not the WaveForge compiler and it proves nothing about the runtime, any target or SCA.

Run from anywhere:  python3 -I verification/check_package.py
Standard library only. If the `jsonschema` package happens to be installed, the example models
and board packs are also validated against the schemas in contracts/; otherwise that step is
reported as skipped.
"""
from __future__ import annotations

import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_FILES = [
    "README.md",
    "00-Changes-from-v0.1.md",
    "01-Research-and-decisions.md",
    "02-SRS.md",
    "03-HLD.md",
    "04-LLD.md",
    "05-Metamodel.md",
    "06-Transport-contracts.md",
    "07-Runtime-memory.md",
    "08-Agentic-engineering.md",
    "09-SCA-conformance.md",
    "10-Verification.md",
    "11-Implementation-roadmap.md",
    "contracts/model.schema.json",
    "contracts/board-pack.schema.json",
    "contracts/wf.h",
    "reference/sources.md",
    "verification/rtm.csv",
    "verification/check_package.py",
]
DIAGRAMS = [
    "01-system-overview.svg", "02-architecture-blocks.svg", "03-deployment-domains.svg",
    "04-runtime-blocks.svg", "05-generated-structure.svg", "06-sca-mapping.svg",
    "07-agent-security.svg", "08-v01-to-v02-changes.svg", "09-implementation-plan.svg",
]
NUMBERED_DOCS = [f for f in REQUIRED_FILES if re.match(r"\d\d-", f)]

CHANGE_STATES = {"unchanged", "amended", "new", "withdrawn", "deferred"}
RTM_STATES = {"NOT_RUN", "PASS", "FAIL", "BLOCKED", "PARTIAL"}
METHODS = {"Test", "Analysis", "Inspection", "Demonstration"}
PRIORITIES = {"P0", "P1", "P2"}

failures: list[str] = []
warnings: list[str] = []
notes: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key '{key}'")
        seen[key] = value
    return seen


# --------------------------------------------------------------------------- 1. files
def check_files() -> None:
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    for f in missing:
        fail(f"missing file: {f}")
    for d in DIAGRAMS:
        if not (ROOT / "diagrams" / d).is_file():
            fail(f"missing diagram: diagrams/{d}")
    notes.append(f"files: {len(REQUIRED_FILES) - len(missing)}/{len(REQUIRED_FILES)} required files present")


# --------------------------------------------------------------------------- 2. requirements and trace
def check_requirements() -> None:
    if not (ROOT / "02-SRS.md").is_file() or not (ROOT / "verification/rtm.csv").is_file():
        return
    srs_rows = re.findall(
        r"^\| `?(WF-[A-Z]+-\d+)`? \| (\d) \| (P\d) \| ([a-z]+)[^|]*\|", read("02-SRS.md"), re.M)
    srs_ids = [r[0] for r in srs_rows]
    dup = [i for i, c in Counter(srs_ids).items() if c > 1]
    if dup:
        fail(f"02-SRS.md: duplicate requirement ids: {', '.join(dup)}")
    if not srs_ids:
        fail("02-SRS.md: no requirement rows found")
    with (ROOT / "verification/rtm.csv").open(newline="", encoding="utf-8") as f:
        rtm = list(csv.DictReader(f))
    needed = {"requirement_id", "title", "priority", "gate", "change_status", "verification_group",
              "verification_method", "verifying_artefact", "status", "evidence_ref"}
    if rtm and not needed <= set(rtm[0]):
        fail(f"rtm.csv: missing columns: {', '.join(sorted(needed - set(rtm[0])))}")
        return
    rtm_ids = [r["requirement_id"] for r in rtm]
    dup = [i for i, c in Counter(rtm_ids).items() if c > 1]
    if dup:
        fail(f"rtm.csv: requirement listed more than once: {', '.join(dup)}")
    for rid in sorted(set(srs_ids) - set(rtm_ids)):
        fail(f"requirement {rid} is in 02-SRS.md but not in rtm.csv")
    for rid in sorted(set(rtm_ids) - set(srs_ids)):
        fail(f"requirement {rid} is in rtm.csv but not in 02-SRS.md")

    groups = set()
    if (ROOT / "10-Verification.md").is_file():
        found = re.findall(r"^\| (V\d\d) \|", read("10-Verification.md"), re.M)
        dupg = [g for g, c in Counter(found).items() if c > 1]
        if dupg:
            fail(f"10-Verification.md: duplicate verification groups: {', '.join(dupg)}")
        groups = set(found)

    srs = {r[0]: r for r in srs_rows}
    for r in rtm:
        rid = r["requirement_id"]
        if r["priority"] not in PRIORITIES:
            fail(f"rtm.csv {rid}: bad priority '{r['priority']}'")
        if r["gate"] not in {str(g) for g in range(7)}:
            fail(f"rtm.csv {rid}: bad gate '{r['gate']}'")
        if r["change_status"] not in CHANGE_STATES:
            fail(f"rtm.csv {rid}: bad change status '{r['change_status']}'")
        if r["verification_method"] not in METHODS:
            fail(f"rtm.csv {rid}: bad verification method '{r['verification_method']}'")
        if r["status"] not in RTM_STATES:
            fail(f"rtm.csv {rid}: bad status '{r['status']}'")
        if r["status"] in {"PASS", "PARTIAL", "FAIL"} and not r["evidence_ref"].strip():
            fail(f"rtm.csv {rid}: status {r['status']} needs an evidence reference")
        if groups and r["verification_group"] not in groups:
            fail(f"rtm.csv {rid}: verification group {r['verification_group']} is not defined in 10-Verification.md")
        if not r["verifying_artefact"].strip() or not r["title"].strip():
            fail(f"rtm.csv {rid}: empty title or verifying artefact")
        if rid in srs:
            _, gate, prio, change = srs[rid]
            if (gate, prio, change) != (r["gate"], r["priority"], r["change_status"]):
                fail(f"{rid}: gate/priority/change differ between 02-SRS.md ({gate}/{prio}/{change}) and "
                     f"rtm.csv ({r['gate']}/{r['priority']}/{r['change_status']})")
    unused = sorted(groups - {r["verification_group"] for r in rtm})
    if unused:
        warn(f"verification groups with no requirement: {', '.join(unused)}")

    by_change = Counter(r["change_status"] for r in rtm)
    by_status = Counter(r["status"] for r in rtm)
    notes.append(f"requirements: {len(srs_ids)} in SRS, {len(rtm)} in trace matrix; "
                 + ", ".join(f"{k} {by_change[k]}" for k in sorted(by_change)))
    notes.append("trace status: " + ", ".join(f"{k} {by_status[k]}" for k in sorted(by_status)))
    notes.append(f"verification groups: {len(groups)}")

    # Every WF-* id mentioned anywhere must be a real requirement.
    known = set(srs_ids)
    for md in sorted(ROOT.rglob("*.md")):
        for rid in sorted(set(re.findall(r"\bWF-[A-Z]+-\d+\b", md.read_text(encoding="utf-8")))):
            if rid not in known:
                fail(f"{md.relative_to(ROOT)}: refers to unknown requirement {rid}")


# --------------------------------------------------------------------------- 3. decisions
def check_decisions() -> None:
    if not (ROOT / "01-Research-and-decisions.md").is_file():
        return
    defined = re.findall(r"^\| `?(ADR-\d+)`? \|", read("01-Research-and-decisions.md"), re.M)
    dup = [i for i, c in Counter(defined).items() if c > 1]
    if dup:
        fail(f"01-Research-and-decisions.md: duplicate decision ids: {', '.join(dup)}")
    known = set(defined)
    for md in sorted(ROOT.rglob("*.md")):
        for adr in sorted(set(re.findall(r"\bADR-\d+\b", md.read_text(encoding="utf-8")))):
            if adr not in known:
                fail(f"{md.relative_to(ROOT)}: refers to unknown decision {adr}")
    notes.append(f"decisions: {len(defined)} ADRs")


# --------------------------------------------------------------------------- 4. SCA starter matrix
def check_sca_matrix() -> None:
    path = ROOT / "verification/sca-matrix.csv"
    if not path.is_file():
        warn("verification/sca-matrix.csv is absent: SCA starter matrix not checked")
        return
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            fail("sca-matrix.csv: empty file")
            return
        rows = list(reader)
    key = header[0]
    for n, row in enumerate(rows, start=2):
        if len(row) != len(header):
            fail(f"sca-matrix.csv line {n}: {len(row)} fields, header has {len(header)}")
    records = [dict(zip(header, row)) for row in rows if len(row) == len(header)]
    dup = [k for k, c in Counter(r[key] for r in records).items() if c > 1]
    if dup:
        fail(f"sca-matrix.csv: duplicate {key}: {', '.join(dup[:8])}")
    if any(not r[key].strip() for r in records):
        fail(f"sca-matrix.csv: empty {key}")
    # Nothing has been assessed: no row may claim applicability, a result or evidence.
    if "status" in header:
        bad = [r[key] for r in records if r["status"] != "NOT_RUN"]
        if bad:
            fail(f"sca-matrix.csv: rows with a status other than NOT_RUN: {', '.join(bad[:8])}")
    if "applicability" in header:
        bad = [r[key] for r in records if r["applicability"] != "UNDETERMINED"]
        if bad:
            fail(f"sca-matrix.csv: rows with applicability other than UNDETERMINED: {', '.join(bad[:8])}")
    if "evidence" in header:
        bad = [r[key] for r in records if r["evidence"].strip()]
        if bad:
            fail(f"sca-matrix.csv: rows with evidence recorded although nothing was run: {', '.join(bad[:8])}")
    # A matrix row id must not reuse an SRS requirement id for a different thing.
    if (ROOT / "02-SRS.md").is_file():
        srs_ids = set(re.findall(r"^\| `?(WF-[A-Z]+-\d+)`? \|", read("02-SRS.md"), re.M))
        clash = sorted(r[key] for r in records if r[key] in srs_ids)
        own = sorted(r[key] for r in records if re.fullmatch(r"WF-[A-Z]+-\d+", r[key]) and r[key] not in srs_ids)
        if clash:
            fail(f"sca-matrix.csv: {len(clash)} row ids reuse SRS requirement ids with another meaning "
                 f"({clash[0]} to {clash[-1]}); rename the matrix rows")
        if own:
            fail(f"sca-matrix.csv: {len(own)} row ids look like requirement ids but are not in 02-SRS.md "
                 f"({own[0]} to {own[-1]}); rename the matrix rows")
    notes.append(f"SCA starter matrix: {len(records)} rows, all undetermined and not run")


# --------------------------------------------------------------------------- 5. JSON
def check_json() -> None:
    files = sorted(p for d in ("contracts", "examples") if (ROOT / d).is_dir() for p in (ROOT / d).rglob("*.json"))
    parsed: dict[Path, object] = {}
    for p in files:
        try:
            parsed[p] = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=no_duplicate_keys)
        except (ValueError, OSError) as exc:
            fail(f"{p.relative_to(ROOT)}: does not parse: {exc}")
    notes.append(f"JSON: {len(parsed)}/{len(files)} files under contracts/ and examples/ parse")

    try:
        from jsonschema import Draft202012Validator  # optional
    except ImportError:
        notes.append("schema validation: skipped (jsonschema not installed)")
        return
    schemas = {}
    for name in ("model", "board-pack"):
        p = ROOT / "contracts" / f"{name}.schema.json"
        if p in parsed:
            try:
                Draft202012Validator.check_schema(parsed[p])
                schemas[name] = Draft202012Validator(parsed[p])
            except Exception as exc:  # noqa: BLE001 - report any schema defect
                fail(f"{p.relative_to(ROOT)}: not a valid JSON Schema: {exc}")
    models = packs = 0
    for p, doc in parsed.items():
        if not isinstance(doc, dict) or p.name.endswith(".schema.json"):
            continue
        kind = "model" if {"assembly", "components"} <= set(doc) else "board-pack" if {"domains", "links"} <= set(doc) else None
        if kind is None or kind not in schemas:
            continue
        errors = sorted(schemas[kind].iter_errors(doc), key=lambda e: list(e.absolute_path))
        if errors:
            fail(f"{p.relative_to(ROOT)}: does not validate against {kind}.schema.json: {errors[0].message}")
        models += kind == "model"
        packs += kind == "board-pack"
    notes.append(f"schema validation: {len(schemas)} schemas valid; {models} models and {packs} board packs validate")


# --------------------------------------------------------------------------- 6. links and diagrams
LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_REF = re.compile(r"(?:src|href)\s*=\s*[\"']([^\"'#][^\"']*)[\"']")


def strip_code(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def check_links() -> None:
    checked = outside = 0
    referenced: set[str] = set()
    docs = sorted(ROOT.rglob("*.md")) + sorted(ROOT.rglob("*.html"))
    for doc in docs:
        text = doc.read_text(encoding="utf-8")
        targets = HTML_REF.findall(text) if doc.suffix == ".html" else LINK.findall(strip_code(text))
        for target in targets:
            if re.match(r"[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("#"):
                continue
            rel = target.split("#", 1)[0].split("?", 1)[0].replace("%20", " ")
            if not rel:
                continue
            dest = (doc.parent / rel).resolve()
            checked += 1
            if ROOT not in dest.parents and dest != ROOT:
                outside += 1
                warn(f"{doc.relative_to(ROOT)}: link leaves the package: {target}")
                continue
            if not dest.exists():
                fail(f"{doc.relative_to(ROOT)}: broken link: {target}")
            elif dest.suffix == ".svg":
                referenced.add(dest.name)
    for d in DIAGRAMS:
        p = ROOT / "diagrams" / d
        if not p.is_file():
            continue
        raw = p.read_text(encoding="utf-8")
        if "<!DOCTYPE" in raw or "<!ENTITY" in raw:
            fail(f"diagrams/{d}: contains a DOCTYPE or entity declaration")
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            fail(f"diagrams/{d}: not well-formed XML: {exc}")
            continue
        if not root.tag.endswith("svg"):
            fail(f"diagrams/{d}: root element is not svg")
    unreferenced = [d for d in DIAGRAMS if d not in referenced and (ROOT / "diagrams" / d).is_file()]
    if unreferenced:
        warn("diagrams not embedded in any document: " + ", ".join(unreferenced))
    notes.append(f"links: {checked} relative links and images checked, {outside} leave the package; "
                 f"{len(DIAGRAMS) - len(unreferenced)}/{len(DIAGRAMS)} diagrams embedded")


# --------------------------------------------------------------------------- 7. document headers
def check_headers() -> None:
    for name in NUMBERED_DOCS:
        p = ROOT / name
        if not p.is_file():
            continue
        head = "\n".join(p.read_text(encoding="utf-8").splitlines()[:60])
        if not head.startswith("# "):
            fail(f"{name}: does not start with a title")
        if "Version 0.2" not in head:
            fail(f"{name}: 'Version 0.2' not found near the top")
        if "2026-12-16" not in head:
            fail(f"{name}: date 2026-12-16 not found near the top")
        if not re.search(r"changes from (the )?(baseline )?v0\.1", head, re.I):
            fail(f"{name}: no 'Changes from v0.1' box near the top")


# --------------------------------------------------------------------------- 8. wording
CLAIM = re.compile(r"\b(compliant|conformant|certified)\b", re.I)
STANDARD = re.compile(r"\b(sca|irsa)\b", re.I)
NEGATION = re.compile(
    r"\b(not|never|no|nor|neither|cannot|without|nothing|none|until|unless|whether|forbidden|avoid|"
    r"rejected?|refus\w+|claims?|claimed|wording|label\w*)\b|n't|rather than|instead of|only (when|after|if)", re.I)


def blocks(text: str):
    """Paragraphs, list items and table rows as single strings."""
    buf: list[str] = []
    for line in strip_code(text).splitlines():
        s = line.strip()
        starts_new = not s or s.startswith(("|", "- ", "* ", "> -", "#")) or re.match(r"\d+\. ", s)
        if starts_new and buf:
            yield " ".join(buf)
            buf = []
        if s:
            buf.append(s)
            if s.startswith(("|", "#")):
                yield " ".join(buf)
                buf = []
    if buf:
        yield " ".join(buf)


def check_wording() -> None:
    flagged = 0
    scanned = 0
    for md in sorted(ROOT.rglob("*.md")):
        # Titles of cited works are quotations, not claims: drop link text and target.
        text = LINK.sub(" ", md.read_text(encoding="utf-8"))
        for block in blocks(text):
            for sentence in re.split(r"(?<=[.!?;])\s+", block):
                scanned += 1
                if CLAIM.search(sentence) and STANDARD.search(sentence) and not NEGATION.search(sentence):
                    flagged += 1
                    fail(f"{md.relative_to(ROOT)}: reads as a conformance claim: \"{sentence.strip()[:160]}\"")
    notes.append(f"wording: {scanned} sentences scanned, {flagged} read as a conformance claim")


# --------------------------------------------------------------------------- main
def main() -> int:
    for check in (check_files, check_requirements, check_decisions, check_sca_matrix, check_json,
                  check_links, check_headers, check_wording):
        try:
            check()
        except Exception as exc:  # noqa: BLE001 - a crashing check is a failed check
            fail(f"{check.__name__} crashed: {type(exc).__name__}: {exc}")
    for n in notes:
        print(n)
    for w in warnings:
        print("WARNING:", w)
    for f in failures:
        print("FAIL:", f)
    verdict = "PASS" if not failures else "FAIL"
    print(f"{verdict} package consistency: {len(failures)} failure(s), {len(warnings)} warning(s).")
    print("NOT CHECKED HERE: compiler, runtime, generated code, targets, SCA assessment, agent security. "
          "Delivery status is in docs/status.md at the repository root.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
