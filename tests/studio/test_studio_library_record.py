"""Review 04 n6: the Studio palette copies a library component with its library record, and the record
does not make an otherwise identical definition a conflict (studio/src/modelOps.ts mergeLibrary)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MODEL_OPS = REPO / "studio" / "src" / "modelOps.ts"

SCRIPT = r"""
const { mergeLibrary } = await import(process.argv[2]);
const comp = { id: "C", kind: "service", ports: [], properties: [], implementations: [] };
const rec = { name: "c", version: "1.0.0", hash: "sha256:" + "a".repeat(64) };
const out = {};
const fresh = { messages: [], interfaces: [], components: [] };
out.fresh = mergeLibrary(fresh, { messages: [], interfaces: [], component: { ...comp, library: rec } }).conflicts;
out.copied = fresh.components[0].library;
const old = { messages: [], interfaces: [], components: [{ ...comp }] };
out.same_without_record = mergeLibrary(old, { messages: [], interfaces: [], component: { ...comp, library: rec } }).conflicts;
const edited = { messages: [], interfaces: [], components: [{ ...comp, description: "mine" }] };
out.different = mergeLibrary(edited, { messages: [], interfaces: [], component: { ...comp, library: rec } }).conflicts;
console.log(JSON.stringify(out));
"""


def test_merge_library_keeps_the_record_and_ignores_it_in_the_comparison(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "merge.mjs"
    script.write_text(SCRIPT)
    proc = subprocess.run([node, "--no-warnings", str(script), MODEL_OPS.as_uri()], capture_output=True, text=True,
                          timeout=60)
    if proc.returncode != 0 and ("ERR_UNKNOWN_FILE_EXTENSION" in proc.stderr or "strip-types" in proc.stderr):
        pytest.skip("this node cannot load TypeScript directly")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["fresh"] == []
    assert out["copied"] == {"name": "c", "version": "1.0.0", "hash": "sha256:" + "a" * 64}
    assert out["same_without_record"] == []
    assert len(out["different"]) == 1 and "already exists" in out["different"][0]
