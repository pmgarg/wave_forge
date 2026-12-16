#!/usr/bin/env python3
"""Recount the summary table of docs/review/responses.md from its rows."""
import re, sys
from pathlib import Path

P = Path(__file__).resolve().parent.parent / "docs/review/responses.md"
STATUSES = ["FIXED", "PARTLY FIXED", "OPEN", "WONT FIX", "OWNER DECISION"]
SECTIONS = [("## Review 01", "01"), ("## Review 02", "02"),
            ("### Blockers and majors", "04 (blockers and majors)"),
            ("### Minors", "04 (minors)"), ("### Notes", "04 (notes)"),
            ("### SCA", "05 (sca)"), ("### FPGA", "05 (fpga)"), ("## Counting", None)]

def main() -> int:
    text = P.read_text()
    head, rest = text.split("<!-- /summary -->", 1)
    counts, current = {}, None
    for line in rest.splitlines():
        for prefix, name in SECTIONS:
            if line.startswith(prefix):
                current = name
        if current is None or not line.startswith("| "):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2 or cells[1] not in STATUSES:
            continue
        counts.setdefault(current, dict.fromkeys(STATUSES, 0))[cells[1]] += 1
    rows = ["| Review | FIXED | PARTLY FIXED | OPEN | WONT FIX | OWNER DECISION | Total |",
            "|---|---|---|---|---|---|---|"]
    total = dict.fromkeys(STATUSES, 0)
    for _, name in SECTIONS[:-1]:
        c = counts.get(name, dict.fromkeys(STATUSES, 0))
        for s in STATUSES:
            total[s] += c[s]
        rows.append(f"| {name} | " + " | ".join(str(c[s]) for s in STATUSES) + f" | {sum(c.values())} |")
    rows.append("| all | " + " | ".join(str(total[s]) for s in STATUSES) + f" | {sum(total.values())} |")
    before = head.split("<!-- summary -->")[0]
    P.write_text(before + "<!-- summary -->\n" + "\n".join(rows) + "\n<!-- /summary -->" + rest)
    print("\n".join(rows))
    return 0

if __name__ == "__main__":
    sys.exit(main())
