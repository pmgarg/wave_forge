"""Applying a proposal keeps the model file as its author laid it out (audit finding M7).

The reference model is hand formatted: 124 lines, keys in a chosen order, short objects and arrays
on one line. A change of one value must change one line of it.
"""
from __future__ import annotations

import difflib
import json
import random
from pathlib import Path

import pytest
from agent_support import REF_MODEL, approve

import wf.cli as cli
from wf.agent import jsonfmt


def diff_lines(before: str, after: str) -> list[str]:
    return [line for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
            if line[:1] in "+-" and not line.startswith(("---", "+++"))]


def key_orders(value, path: str = "") -> dict[str, list[str]]:
    """Key order of every object in a document, by path (array elements by their id where they have one)."""
    out: dict[str, list[str]] = {}
    if isinstance(value, dict):
        out[path] = list(value)
        for key, child in value.items():
            out.update(key_orders(child, f"{path}/{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            name = child.get("id", index) if isinstance(child, dict) else index
            out.update(key_orders(child, f"{path}/{name}"))
    return out


# -- through the kernel and the command line -----------------------------------------------------
def test_one_value_change_is_a_one_line_diff_of_the_hand_formatted_model(project: Path, make_kernel) -> None:
    before = project.read_text(encoding="utf-8")
    assert before == REF_MODEL.read_text(encoding="utf-8") and len(before.splitlines()) < 200
    assert '{"id": "app", "component": "AppSource", "properties": {"total_pdus": 2000}}' in before, \
        "the reference model is expected to keep short objects on one line"
    kernel = make_kernel(allow_apply=True)
    pid = kernel.call("set_property", {"instance_id": "app", "property": "total_pdus", "value": 3000})["id"]
    approve(kernel, pid)
    result = kernel.call("apply_proposal", {"id": pid, "approved_by": "Reviewer"})
    after = project.read_text(encoding="utf-8")
    assert result["layout_kept"] is True and result["lines_changed"] == {"removed": 1, "added": 1}
    assert diff_lines(before, after) == [
        '-      {"id": "app", "component": "AppSource", "properties": {"total_pdus": 2000}},',
        '+      {"id": "app", "component": "AppSource", "properties": {"total_pdus": 3000}},']
    assert len(after.splitlines()) == len(before.splitlines())
    assert key_orders(json.loads(after)) == key_orders(json.loads(before))
    # The backup is the file as it was, byte for byte.
    assert (project.parent / result["backup"]).read_text(encoding="utf-8") == before


def test_command_line_apply_reports_the_size_of_the_change(project: Path, capsys) -> None:
    before = project.read_text(encoding="utf-8")
    model = str(project)
    assert cli.main(["agent", "call", model, "set_connection_qos", '{"connection_id": "c_mac_phy", "deadline_us": 2500}']) == 0
    pid = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["agent", "apply", model, pid, "--approve", "--by", "Reviewer"]) == 0
    assert "model.json: 1 line(s) removed, 1 added (layout kept)" in capsys.readouterr().out
    changed = diff_lines(before, project.read_text(encoding="utf-8"))
    assert len(changed) == 2 and '"deadline_us": 2500' in changed[1] and '"deadline_us": 2000' in changed[0]


def test_structural_edits_touch_only_their_own_lines(project: Path, make_kernel) -> None:
    before = project.read_text(encoding="utf-8")
    kernel = make_kernel(allow_apply=True)
    pid = kernel.call("add_instance", {"instance_id": "app2", "component": "AppSource"})["id"]
    pid = kernel.call("connect_ports", {"from": "app2.tx", "to": "mac.from_app", "connection_id": "c_app2_mac",
                                        "proposal_id": pid})["id"]
    approve(kernel, pid)
    result = kernel.call("apply_proposal", {"id": pid, "approved_by": "Reviewer", "accept_new_errors": True})
    after = project.read_text(encoding="utf-8")
    changed = diff_lines(before, after)
    removed = [line[1:] for line in changed if line.startswith("-")]
    added = [line[1:] for line in changed if line.startswith("+")]
    # One instance, one connection, and a placement and a binding in each of the four deployments: ten new
    # one-line elements, each after an element that gains a comma. Nothing else moves.
    assert result["layout_kept"] is True and result["lines_changed"] == {"removed": 10, "added": 20}
    new_lines = [line for line in added if "app2" in line]
    assert len(new_lines) == 10 and all(line.lstrip().startswith("{") and line.count("\n") == 0 for line in new_lines)
    for line in removed:
        assert any(other.endswith(",") and line.startswith(other[:-1]) for other in added if "app2" not in other), line
    # New elements are written like their neighbours, keys in the order the tool set them.
    assert '      {"id": "app2", "component": "AppSource"}],' in added
    assert any(line.startswith('      {"id": "c_app2_mac", "from": "app2.tx", "to": "mac.from_app", "class": ')
               for line in added)
    orders_before, orders_after = key_orders(json.loads(before)), key_orders(json.loads(after))
    assert all(orders_after[path] == order for path, order in orders_before.items())


def test_removing_an_element_removes_its_lines_only(project: Path, make_kernel) -> None:
    before = project.read_text(encoding="utf-8")
    kernel = make_kernel(allow_apply=True)
    pid = kernel.call("disconnect", {"connection_id": "c_mac_phy"})["id"]
    approve(kernel, pid)
    kernel.call("apply_proposal", {"id": pid, "approved_by": "Reviewer", "accept_new_errors": True})
    changed = diff_lines(before, project.read_text(encoding="utf-8"))
    assert changed and all(line.startswith("-") and "c_mac_phy" in line for line in changed), changed


# -- the writer on its own ----------------------------------------------------------------------------
SAMPLE = """{
    "name": "demo",   "version": 3,
    "tags": ["a", "b", "c"],
    "limits": { "low": 1, "high": 2 },
    "items": [
        {"id": "one", "value": 1.50, "on": true},
        {"id": "two", "value": 2e3, "on": false}
    ],
    "nested": {
        "deep": {
            "list": [
                1,
                2
            ]
        }
    },
    "empty": {}, "none": null
}
"""


def rewrite(text: str, edit) -> tuple[str, list[str]]:
    new = json.loads(text)
    edit(new)
    out, kept = jsonfmt.rewrite(text, new)
    assert kept is True and json.loads(out) == new
    return out, diff_lines(text, out)


def test_unchanged_document_is_returned_byte_for_byte() -> None:
    for text in (SAMPLE, REF_MODEL.read_text(encoding="utf-8"), "[]", '  {"a":1}  ', "3\n"):
        assert jsonfmt.rewrite(text, json.loads(text)) == (text, True)
    # Also when the new value arrives with its keys in another order, as a stored proposal may have them.
    shuffled = json.loads(json.dumps(json.loads(SAMPLE), sort_keys=True))
    assert jsonfmt.rewrite(SAMPLE, shuffled) == (SAMPLE, True)


def test_number_spelling_and_spacing_of_untouched_values_survive() -> None:
    out, changed = rewrite(SAMPLE, lambda d: d["items"][1].update(on=True))
    assert changed == ['-        {"id": "two", "value": 2e3, "on": false}', '+        {"id": "two", "value": 2e3, "on": true}']
    assert '"value": 1.50' in out and '"name": "demo",   "version": 3,' in out


def test_new_keys_and_elements_follow_their_neighbours() -> None:
    def edit(d: dict) -> None:
        d["limits"]["mid"] = 5
        d["tags"].append("d")
        d["items"].append({"id": "three", "value": 3, "on": True})
        d["nested"]["deep"]["list"].append(3)
        d["nested"]["deep"]["more"] = {"x": 1}
        d["empty"]["first"] = [1, 2]
        d["extra"] = "last"

    out, _ = rewrite(SAMPLE, edit)
    assert '"limits": { "low": 1, "high": 2, "mid": 5 },' in out
    assert '"tags": ["a", "b", "c", "d"],' in out
    assert '        {"id": "two", "value": 2e3, "on": false},\n        {"id": "three", "value": 3, "on": true}\n    ],' in out
    assert "                2,\n                3\n            ]," in out
    assert '            "more": {"x": 1}\n        }' in out
    # A new block where the file gives no example is written over several lines with the file's indent;
    # a new key goes on its own line, as most keys of that object are.
    assert ('    "empty": {\n        "first": [\n            1,\n            2\n        ]\n    }, "none": null,\n'
            '    "extra": "last"\n}\n') in out
    assert list(json.loads(out)) == ["name", "version", "tags", "limits", "items", "nested", "empty", "none", "extra"]


def test_removed_keys_and_elements_leave_no_trace() -> None:
    def edit(d: dict) -> None:
        del d["name"], d["limits"]["low"], d["items"][0], d["nested"]["deep"]["list"][1]
        d["tags"].clear()

    out, _ = rewrite(SAMPLE, edit)
    assert out.startswith('{\n    "version": 3,\n    "tags": [],\n    "limits": { "high": 2 },\n    "items": [\n'
                          '        {"id": "two", "value": 2e3, "on": false}\n    ],')
    assert "            \"list\": [\n                1\n            ]" in out


def test_array_elements_are_matched_by_id_not_by_position() -> None:
    def edit(d: dict) -> None:
        d["items"].insert(0, {"id": "zero", "value": 0, "on": False})
        d["items"][2]["value"] = 9

    out, changed = rewrite(SAMPLE, edit)
    assert changed == ['+        {"id": "zero", "value": 0, "on": false},',
                       '-        {"id": "two", "value": 2e3, "on": false}',
                       '+        {"id": "two", "value": 9, "on": false}']


@pytest.mark.parametrize("unit", ["  ", "    ", "\t", " "])
def test_indent_width_of_the_file_is_used_for_new_blocks(unit: str) -> None:
    text = json.dumps({"a": {"b": [{"id": "x", "v": [1, 2]}]}, "c": 1}, indent=4).replace("    ", unit)
    new = json.loads(text)
    new["a"]["b"].append({"id": "y", "v": [3]})
    new["d"] = {"e": {"f": 1}}
    out, kept = jsonfmt.rewrite(text, new)
    assert kept and json.loads(out) == new
    indents = {line[:len(line) - len(line.lstrip(" \t"))] for line in out.splitlines()}
    assert all(indent == unit * (len(indent) // len(unit)) for indent in indents), indents
    assert f'\n{unit * 3}{{\n{unit * 4}"id": "y",' in out


def test_line_endings_byte_order_mark_and_non_ascii_text_survive() -> None:
    crlf = SAMPLE.replace("\n", "\r\n")
    new = json.loads(SAMPLE)
    new["nested"]["deep"]["extra"] = {"k": [1]}
    out, kept = jsonfmt.rewrite(crlf.encode("utf-8"), new)
    assert kept and "\n" not in out.replace("\r\n", "") and json.loads(out) == new
    marked = "﻿" + '{"name": "Funkgerät", "n": 1}\n'
    out, kept = jsonfmt.rewrite(marked.encode("utf-8"), {"name": "Funkgerät", "n": 2, "note": "größer"})
    assert kept and out == "﻿" + '{"name": "Funkgerät", "n": 2, "note": "größer"}\n'
    out, kept = jsonfmt.rewrite('{"name": "plain"}\n', {"name": "größer"})
    assert kept and out == '{"name": "gr\\u00f6\\u00dfer"}\n', "an ASCII file stays ASCII"


def test_type_changes_and_whole_value_replacement() -> None:
    out, _ = rewrite(SAMPLE, lambda d: d.update(tags={"k": "v"}, limits=[1, 2], version="three", none={"a": None}))
    assert json.loads(out)["limits"] == [1, 2]
    out, kept = jsonfmt.rewrite(SAMPLE, [1, {"a": 2}])
    assert kept and json.loads(out) == [1, {"a": 2}] and out.endswith("\n")
    out, kept = jsonfmt.rewrite(SAMPLE, {})
    assert (out, kept) == ("{}\n", True)


def test_fallback_keeps_content_and_key_order_when_the_layout_cannot_be_kept() -> None:
    new = {"b": {"y": 1, "x": 2}, "a": 1, "c": 3}
    for original in ('{"a": 1, "a": 2, "b": {"x": 0, "y": 0}}', "not json at all", b"\xff\xfe{}", ""):
        out, kept = jsonfmt.rewrite(original, new)
        assert kept is False and json.loads(out) == new and out.endswith("}\n")
    out, _ = jsonfmt.rewrite('{"a": 1, "a": 2, "b": {"x": 0, "y": 0}}', new)
    assert list(json.loads(out)) == ["a", "b", "c"] and list(json.loads(out)["b"]) == ["x", "y"]
    assert jsonfmt.reorder_like({"z": 1, "items": [{"v": 1, "id": "b"}, {"v": 2, "id": "a"}]},
                                {"items": [{"id": "a", "v": 0}, {"id": "b", "v": 0}], "z": 0}) == {
        "items": [{"id": "b", "v": 1}, {"id": "a", "v": 2}], "z": 1}
    assert [list(i) for i in jsonfmt.reorder_like([{"v": 1, "id": "b"}], [{"id": "b", "v": 0}])] == [["id", "v"]]
    assert jsonfmt.changed_lines("a\nb\nc\n", "a\nB\nc\nd\n") == {"removed": 1, "added": 2}


def test_any_edit_of_any_layout_reads_back_as_the_new_value() -> None:
    """Randomised: whatever the original layout and the edit, the text parses to exactly the new value."""
    rng = random.Random(20260412)
    words = ["id", "name", "kind", "v", "items", "über", "a b", "q\"uote", "back\\slash", ""]

    def value(depth: int):
        roll = rng.random()
        if depth > 3 or roll < 0.35:
            return rng.choice([0, 1, -7, 2.5, 1e20, True, False, None, "text", "ünï", "line\nbreak", ""])
        if roll < 0.7:
            return {rng.choice(words) + str(rng.randrange(4)): value(depth + 1) for _ in range(rng.randrange(5))}
        if rng.random() < 0.4:
            return [{"id": f"e{n}", "v": value(depth + 2)} for n in rng.sample(range(8), rng.randrange(5))]
        return [value(depth + 1) for _ in range(rng.randrange(5))]

    def layout(doc) -> str:
        style = rng.randrange(4)
        if style == 0:
            return json.dumps(doc, indent=rng.choice([1, 2, 3, 4, "\t"]), ensure_ascii=rng.random() < 0.5) + "\n"
        if style == 1:
            return json.dumps(doc, separators=(",", ":"))
        if style == 2:
            return json.dumps(doc, ensure_ascii=False)
        # Ragged: indented, with some line breaks removed and odd spacing added.
        lines = json.dumps(doc, indent=2).split("\n")
        return "".join(line + rng.choice(["\n", "\n", " ", "  \n\n"]) for line in lines)

    def mutate(doc, depth: int = 0):
        if isinstance(doc, dict):
            out = {k: (mutate(v, depth + 1) if rng.random() < 0.6 else v) for k, v in doc.items() if rng.random() > 0.15}
            if rng.random() < 0.3:
                out[rng.choice(words) + "new"] = value(depth + 1)
            if rng.random() < 0.2:
                out = dict(sorted(out.items()))
            return out
        if isinstance(doc, list):
            out = [mutate(v, depth + 1) if rng.random() < 0.5 else v for v in doc if rng.random() > 0.15]
            if rng.random() < 0.3:
                out.insert(rng.randrange(len(out) + 1), value(depth + 1))
            if rng.random() < 0.1:
                rng.shuffle(out)
            return out
        return value(3) if rng.random() < 0.5 else doc

    kept_count = 0
    for _ in range(400):
        original = value(0)
        text = layout(original)
        new = mutate(original)
        out, kept = jsonfmt.rewrite(text, new)
        assert json.loads(out) == new, (text, new, out)
        assert json.dumps(json.loads(out), sort_keys=True) == json.dumps(new, sort_keys=True)
        kept_count += kept
        if kept and json.dumps(original, sort_keys=True) == json.dumps(new, sort_keys=True):
            assert out == text
    assert kept_count == 400, "the layout-keeping path handles every well-formed original"
