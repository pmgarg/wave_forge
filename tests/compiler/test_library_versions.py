"""Versioned library components and `wf library check` (review 04, note n6)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from wf import compiler, library
from wf.agent.catalogue import Catalogue
from wf.agent.proposals import Editor
from wf.cli import main
from wf.paths import repo_root

LIB = repo_root() / "library" / "components"
REF = repo_root() / "examples" / "ref_waveform" / "model.json"


def _model_with_stats_sink(tmp_path: Path) -> Path:
    model = json.loads(REF.read_text())
    editor = Editor(model, Catalogue(model, [LIB]))
    notes = editor.add_component_from_library("library:stats_sink")
    assert any("library stats_sink 1.0.0" in n for n in notes)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(editor.model, indent=2))
    return path


@pytest.mark.parametrize("path", sorted(LIB.glob("*.json")), ids=lambda p: p.stem)
def test_every_library_entry_has_a_semver_version_and_a_current_hash(path: Path) -> None:
    doc = json.loads(path.read_text())
    assert re.match(r"^[0-9]+\.[0-9]+\.[0-9]+$", doc.get("version", "")), "add \"version\": \"1.0.0\""
    assert doc.get("hash") == library.entry_record(path.stem, doc)["hash"], \
        "the component changed: bump \"version\" and run `wf library stamp`"


def test_stamp_check_is_clean(capsys) -> None:
    assert main(["library", "stamp", "--check"]) == 0


def test_hash_covers_the_definitions_the_component_needs_and_ignores_its_record() -> None:
    doc = json.loads((LIB / "stats_sink.json").read_text())
    base = library.content_hash(doc["component"], doc["interfaces"], doc["messages"])
    with_rec = library.with_record(doc["component"], {"name": "x", "version": "9.9.9", "hash": base})
    assert library.content_hash(with_rec, doc["interfaces"], doc["messages"]) == base
    unrelated = [*doc["messages"], {"id": "Other", "version": "1.0.0", "fields": [{"id": "a", "type": "u8"}]}]
    assert library.content_hash(doc["component"], doc["interfaces"], unrelated) == base
    doc["messages"][0]["fields"][0]["type"] = "u64"
    assert library.content_hash(doc["component"], doc["interfaces"], doc["messages"]) != base


def test_agent_copy_records_name_version_and_hash_and_stays_valid(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    model = json.loads(path.read_text())
    comp = next(c for c in model["components"] if c["id"] == "StatsSink")
    doc = json.loads((LIB / "stats_sink.json").read_text())
    assert comp["library"] == {"name": "stats_sink", "version": "1.0.0", "hash": doc["hash"]}
    _, diags = compiler.validate_model_file(path)
    assert not diags.has_errors, diags.to_list()
    assert main(["library", "check", str(path)]) == 0
    out = capsys.readouterr().out
    assert "StatsSink" in out and "CURRENT" in out
    # adding it again is not a conflict: the definitions are the same apart from the record
    editor = Editor(model, Catalogue(model, [LIB]))
    assert any("already in the model" in n for n in editor.add_component_from_library("library:stats_sink"))


def test_studio_palette_serves_the_record_the_copy_keeps(tmp_path: Path) -> None:
    from wf.service import StudioService
    model_path = tmp_path / "model.json"
    model_path.write_text(REF.read_text())
    entries, problems = StudioService(model_path)._library()
    assert problems == []
    by_name = {Path(e["file"]).stem: e for e in entries}
    for name, entry in by_name.items():
        doc = json.loads((LIB / f"{name}.json").read_text())
        assert entry["component"]["library"] == {"name": name, "version": doc["version"], "hash": doc["hash"]}


def _changed_library(tmp_path: Path, bump: bool) -> Path:
    lib = tmp_path / "lib"
    lib.mkdir()
    shutil.copy(LIB / "stats_sink.json", lib / "stats_sink.json")
    doc = json.loads((lib / "stats_sink.json").read_text())
    doc["component"]["description"] = "Counts PDUs (new wording)."
    if bump:
        doc["version"] = "1.1.0"
    doc["hash"] = library.entry_record("stats_sink", doc)["hash"]
    (lib / "stats_sink.json").write_text(json.dumps(doc, indent=2))
    return lib


def test_library_update_is_reported_as_drift(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    lib = _changed_library(tmp_path, bump=True)
    assert main(["library", "check", str(path), "--library", str(lib)]) == 1
    out = capsys.readouterr().out
    assert "UPDATED" in out and "version 1.0.0 -> 1.1.0" in out and "content hash changed" in out
    assert main(["library", "check", str(path), "--library", str(lib), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    row = report["components"][0]
    assert row["component"] == "StatsSink" and row["drift"] and row["library_version"] == "1.1.0"
    assert "AppSource" in report["untracked"]


def test_content_change_without_version_bump_is_drift(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    lib = _changed_library(tmp_path, bump=False)
    assert main(["library", "check", str(path), "--library", str(lib)]) == 1
    assert "without a version bump" in capsys.readouterr().out


def test_stale_stamp_in_a_used_library_entry_is_drift(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    doc = json.loads((LIB / "stats_sink.json").read_text())
    doc["component"]["description"] = "edited by hand, not stamped"
    (lib / "stats_sink.json").write_text(json.dumps(doc, indent=2))
    assert main(["library", "check", str(path), "--library", str(lib)]) == 1
    assert "stored hash does not match" in capsys.readouterr().out
    assert main(["library", "stamp", "--check", "--library", str(lib)]) == 1
    assert main(["library", "stamp", "--library", str(lib)]) == 0
    assert main(["library", "stamp", "--check", "--library", str(lib)]) == 0


def test_local_edit_is_reported_but_is_not_library_drift(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    model = json.loads(path.read_text())
    comp = next(c for c in model["components"] if c["id"] == "StatsSink")
    comp["description"] = "my own wording"
    path.write_text(json.dumps(model))
    assert main(["library", "check", str(path)]) == 0
    assert "edited in the model" in capsys.readouterr().out


def test_missing_library_entry_is_drift(tmp_path: Path, capsys) -> None:
    path = _model_with_stats_sink(tmp_path)
    model = json.loads(path.read_text())
    comp = next(c for c in model["components"] if c["id"] == "StatsSink")
    comp["library"]["name"] = "no_such_entry"
    path.write_text(json.dumps(model))
    assert main(["library", "check", str(path)]) == 1
    assert "no longer exists" in capsys.readouterr().out


def test_models_without_records_stay_valid_and_untracked(tmp_path: Path, capsys) -> None:
    assert main(["validate", str(REF)]) == 0
    assert main(["library", "check", str(REF)]) == 0
    assert "not from the library" in capsys.readouterr().out


def test_stamp_text_keeps_the_file_layout() -> None:
    text = '{\n  "library_version": "1",\n  "version": "2.0.0",\n  "title": "T",\n  "component": {"id": "X"}\n}\n'
    stamped = library.stamp_text(text, "sha256:" + "a" * 64)
    assert stamped.splitlines()[3] == f'  "hash": "sha256:{"a" * 64}",'
    again = library.stamp_text(stamped, "sha256:" + "b" * 64)
    assert json.loads(again)["hash"] == "sha256:" + "b" * 64 and again.count('"hash"') == 1


def test_entry_names_that_cannot_be_recorded_are_refused() -> None:
    doc = json.loads((LIB / "stats_sink.json").read_text())
    with pytest.raises(ValueError, match="cannot be recorded"):
        library.entry_record("bad name!", doc)
    del doc["version"]
    assert library.entry_record("ok_name", doc)["version"] == library.UNVERSIONED


def test_broken_library_files_are_reported_not_fatal(tmp_path: Path, capsys) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "broken.json").write_text("{nope")
    (lib / "no_component.json").write_text('{"version": "1.0.0"}')
    shutil.copy(LIB / "stats_sink.json", lib / "stats_sink.json")
    entries, problems = library.load_library([lib])
    assert set(entries) == {"stats_sink"}
    assert sorted(Path(p["file"]).name for p in problems) == ["broken.json", "no_component.json"]
    assert main(["library", "list", "--library", str(lib), "--json"]) == 0
    listing = json.loads(capsys.readouterr().out)
    names = [e["name"] for e in listing["entries"]]
    assert "stats_sink" in names and names == sorted(names) and len(listing["problems"]) == 2
    assert all(e["stamped"] for e in listing["entries"])


def test_first_library_directory_wins(tmp_path: Path) -> None:
    lib = _changed_library(tmp_path, bump=True)
    entries, _ = library.load_library([lib, LIB])
    assert entries["stats_sink"]["record"]["version"] == "1.1.0"
    assert entries["tdma_mac"]["path"].parent == LIB


def test_check_refuses_an_unreadable_model(tmp_path: Path, capsys) -> None:
    assert main(["library", "check", str(tmp_path / "missing.json")]) == 2
    (tmp_path / "list.json").write_text("[]")
    assert main(["library", "check", str(tmp_path / "list.json")]) == 2


def test_stamp_needs_a_version_line_and_leaves_other_text_alone(tmp_path: Path, capsys) -> None:
    with pytest.raises(ValueError, match="version"):
        library.stamp_text('{\n  "title": "T",\n  "component": {"id": "X"}\n}\n', "sha256:" + "c" * 64)
    lib = tmp_path / "lib"
    lib.mkdir()
    text = (LIB / "stats_sink.json").read_text()
    assert "Counts the PDUs it receives" in text
    text = text.replace("Counts the PDUs it receives", "Counts every PDU it receives")
    (lib / "stats_sink.json").write_text(text)
    assert main(["library", "stamp", "--check", "--library", str(lib)]) == 1
    assert main(["library", "stamp", "--library", str(lib)]) == 0
    new = (lib / "stats_sink.json").read_text()
    old_lines, new_lines = text.splitlines(), new.splitlines()
    assert [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b] == [3] and len(old_lines) == len(new_lines)
    assert json.loads(new)["hash"] == library.entry_record("stats_sink", json.loads(new))["hash"] != json.loads(text)["hash"]


def test_rejected_record_shapes_in_the_model(tmp_path: Path) -> None:
    model = json.loads(REF.read_text())
    model["components"][0]["library"] = {"name": "x", "version": "1", "hash": "sha256:" + "0" * 64}
    path = tmp_path / "m.json"
    path.write_text(json.dumps(model))
    _, diags = compiler.validate_model_file(path)
    assert any(d.rule_id == "E-SCHEMA-01" and "/library/version" in d.path for d in diags.items)
    model["components"][0]["library"] = {"name": "x", "version": "1.0.0", "hash": "md5:abc"}
    path.write_text(json.dumps(model))
    _, diags = compiler.validate_model_file(path)
    assert any(d.rule_id == "E-SCHEMA-01" and "/library/hash" in d.path for d in diags.items)
