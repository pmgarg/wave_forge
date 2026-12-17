#!/usr/bin/env python3
"""The CI test shards: one place that says which tests run in which parallel job.

The GitHub Actions workflow (.github/workflows/tests.yml) asks this script for its job matrix,
so the shards are defined here only. Each shard is a list of pytest arguments (directories,
files, --ignore options). The shards are balanced by measured run time (see the times above
SHARDS) so that the slowest shard, not the sum, sets how long a CI run takes.

Before it prints anything the script checks that the shards cover the suite: every directory
under tests/ and every test file named in an --ignore is run by exactly one shard, and nothing
is run twice. A new test directory that no shard names fails the CI's first job rather than
being skipped in silence.

Usage:
    python scripts/ci_shards.py            # print the matrix as JSON (for the workflow)
    python scripts/ci_shards.py --list     # print the shards, one per line, for a reader
    python scripts/ci_shards.py --check    # check the coverage only (exit 1 on a gap)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# name -> (pytest arguments, needs the browser). Keep the names short: they show in the GitHub
# checks list. Measured times in seconds (one runner, the whole suite run serially):
#   runtime 228, native 282, sca_framework 255, fpga 313 (test_fpga_sim 95,
#   test_transceiver_fpga 55), studio 313 (test_studio_v2 166), tooling 181, sca_corba 97,
#   sca 81, baremetal 75, agent 45, core 25, packs/docs/compiler < 5.
SHARDS: dict[str, list[str]] = {
    "runtime": ["tests/runtime"],
    "native": ["tests/native"],
    "sca-framework": ["tests/sca_framework"],
    "sca-and-fpga-sim": [
        "tests/sca",
        "tests/fpga/test_fpga_sim.py",
        "tests/fpga/test_transceiver_fpga.py",
    ],
    "fpga-and-baremetal": [
        "tests/fpga",
        "--ignore=tests/fpga/test_fpga_sim.py",
        "--ignore=tests/fpga/test_transceiver_fpga.py",
        "tests/baremetal",
    ],
    "tooling": ["tests/tooling"],
    "studio-v2-and-corba": ["tests/studio/test_studio_v2.py", "tests/sca_corba"],
    "studio-agent-core": [
        "tests/studio",
        "--ignore=tests/studio/test_studio_v2.py",
        "tests/agent",
        "tests/core",
        "tests/compiler",
        "tests/docs",
        "tests/packs",
    ],
}

# Shards that run the Studio browser tests (Playwright and Chromium are installed only there).
BROWSER_SHARDS = {"studio-agent-core"}

# The shard that also runs the plan tracker (quick checks): any one shard will do.
PLAN_TRACKER_SHARD = "studio-agent-core"


def _units() -> set[str]:
    """What must be run: every tests/ directory, with the files split out of one counted alone."""
    units = {f"tests/{d.name}" for d in TESTS.iterdir() if d.is_dir() and not d.name.startswith((".", "_"))}
    for args in SHARDS.values():
        for a in args:
            if a.startswith("--ignore="):
                units.add(a.split("=", 1)[1])
    return units


def _covered_by(args: list[str]) -> set[str]:
    """The units one shard runs: its paths (a file it --ignores is a unit of another shard)."""
    return {a for a in args if not a.startswith("-")}


def check() -> list[str]:
    """Return the coverage problems (empty when every unit runs exactly once)."""
    problems: list[str] = []
    runs: dict[str, list[str]] = {}
    for name, args in SHARDS.items():
        for a in args:
            if a.startswith("-") and not a.startswith("--ignore="):
                problems.append(f"shard {name}: option {a!r} is not allowed (paths and --ignore only)")
                continue
            p = a.split("=", 1)[1] if a.startswith("--ignore=") else a
            if not (ROOT / p).exists():
                problems.append(f"shard {name}: {p} does not exist")
        for p in _covered_by(args):
            runs.setdefault(p, []).append(name)
    for unit in sorted(_units()):
        who = runs.get(unit, [])
        if not who:
            problems.append(f"{unit} is run by no shard: add it to SHARDS in scripts/ci_shards.py")
        elif len(who) > 1:
            problems.append(f"{unit} is run by more than one shard: {', '.join(who)}")
    # A file split out of a directory must be ignored by the shard that runs the directory.
    for name, args in SHARDS.items():
        dirs = [a for a in args if not a.startswith("-") and (ROOT / a).is_dir()]
        ignored = {a.split("=", 1)[1] for a in args if a.startswith("--ignore=")}
        for other, oargs in SHARDS.items():
            if other == name:
                continue
            for f in (a for a in oargs if not a.startswith("-") and (ROOT / a).is_file()):
                if any(f.startswith(d.rstrip("/") + "/") for d in dirs) and f not in ignored:
                    problems.append(f"{f} runs in {other} and again in {name} (missing --ignore)")
    return problems


def main(argv: list[str]) -> int:
    problems = check()
    if problems:
        for p in problems:
            print(f"ci_shards: {p}", file=sys.stderr)
        return 1
    if "--check" in argv:
        print(f"ci_shards: {len(SHARDS)} shards cover the {len(_units())} test units, each once")
        return 0
    if "--list" in argv:
        for name, args in SHARDS.items():
            print(f"{name:22s} {' '.join(args)}")
        return 0
    matrix = {
        "include": [
            {
                "name": name,
                "args": " ".join(args),
                "browser": name in BROWSER_SHARDS,
                "plan_tracker": name == PLAN_TRACKER_SHARD,
            }
            for name, args in SHARDS.items()
        ]
    }
    print(json.dumps(matrix, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
