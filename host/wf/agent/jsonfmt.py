"""Rewrite a JSON document with new content while keeping its layout.

A model file is written by people: keys in a chosen order, short arrays and objects on one line,
an indentation of their choice. When an approved proposal changes one value, the file on disk
should change in that one place. ``rewrite`` therefore does not serialise the new value from
scratch. It reads the original text into a tree that remembers where every value, key and piece
of white space sits, and then writes the new value over it:

* a value that did not change is copied character for character;
* an object keeps the order of its keys; new keys are added after the existing ones;
* an array is matched element by element (by ``id`` where the elements have one), so removing or
  adding one element leaves the others alone;
* a value that is new takes the style of its neighbours (one line or several) and the file's
  indentation.

The result is parsed again and compared with the value that was asked for. If anything does not
match, or the original cannot be read this way, the caller gets plain indented JSON in the
original key order instead, and is told so. No input makes this module write something that
differs in content from the value it was given.

Standard library only.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field

__all__ = ["LayoutError", "rewrite", "reorder_like", "changed_lines"]

_WS = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()
_MAX_DEPTH = 200
_IDENTITY_KEYS = ("id", "connection", "instance")


class LayoutError(ValueError):
    """The original text cannot be rewritten in place; the caller falls back to plain output."""


@dataclass
class _Member:
    lead: str                 # white space before the key (object) or the value (array)
    key: str | None           # decoded key, None in an array
    key_text: str             # the key as written, with its quotes
    colon: str                # text between the key and the value, normally ": "
    node: "_Node"
    after: str = ""           # white space between the value and the following comma


@dataclass
class _Node:
    kind: str                 # "object", "array" or "scalar"
    start: int
    end: int
    value: object
    members: list[_Member] = field(default_factory=list)
    tail: str = ""            # white space before the closing bracket


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _skip(text: str, i: int) -> int:
    return _WS.match(text, i).end()


def _parse(text: str, i: int, depth: int) -> _Node:
    if depth > _MAX_DEPTH:
        raise LayoutError("nesting too deep")
    ch = text[i:i + 1]
    if ch in ("{", "["):
        is_obj = ch == "{"
        close = "}" if is_obj else "]"
        value: dict | list = {} if is_obj else []
        members: list[_Member] = []
        j = i + 1
        k = _skip(text, j)
        if text[k:k + 1] == close:
            return _Node("object" if is_obj else "array", i, k + 1, value, [], text[j:k])
        while True:
            k = _skip(text, j)
            lead = text[j:k]
            key, key_text, colon = None, "", ""
            if is_obj:
                if text[k:k + 1] != '"':
                    raise LayoutError("object key expected")
                try:
                    key, key_end = _DECODER.raw_decode(text, k)
                except ValueError as exc:
                    raise LayoutError(str(exc)) from None
                if key in value:
                    raise LayoutError("duplicate key")
                c = _skip(text, key_end)
                if text[c:c + 1] != ":":
                    raise LayoutError("':' expected")
                v = _skip(text, c + 1)
                key_text, colon = text[k:key_end], text[key_end:v]
                k = v
            node = _parse(text, k, depth + 1)
            members.append(_Member(lead, key, key_text, colon, node))
            if is_obj:
                value[key] = node.value
            else:
                value.append(node.value)
            a = _skip(text, node.end)
            nxt = text[a:a + 1]
            if nxt == ",":
                members[-1].after = text[node.end:a]
                j = a + 1
            elif nxt == close:
                return _Node("object" if is_obj else "array", i, a + 1, value, members, text[node.end:a])
            else:
                raise LayoutError("',' or closing bracket expected")
    try:
        value, end = _DECODER.raw_decode(text, i)
    except ValueError as exc:
        raise LayoutError(str(exc)) from None
    if isinstance(value, (dict, list)):
        raise LayoutError("unexpected container")
    return _Node("scalar", i, end, value)


def _is_inline(text: str, node: _Node) -> bool:
    return "\n" not in text[node.start:node.end]


def _is_leaf(value) -> bool:
    items = value.values() if isinstance(value, dict) else value
    return all(not isinstance(v, (dict, list)) for v in items)


def _kind(value) -> str:
    return "object" if isinstance(value, dict) else "array" if isinstance(value, list) else "scalar"


def _identity(value) -> str:
    """What makes an array element 'the same element' before and after: its id where it has one."""
    if isinstance(value, dict):
        for key in _IDENTITY_KEYS:
            if isinstance(value.get(key), str):
                return f"{key}={value[key]}"
    return _canon(value)


def _identities(values: list) -> list[str]:
    keys = [_identity(v) for v in values]
    return keys if len(set(keys)) == len(keys) else [_canon(v) for v in values]


class _Writer:
    def __init__(self, text: str, root: _Node) -> None:
        self.text = text
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.ascii_only = text.isascii()
        self.unit = "  "
        # How the file writes small containers (only scalars inside): on one line or over several.
        votes = {"object": [0, 0], "array": [0, 0]}
        unit_found = False
        stack = [root]
        while stack:
            node = stack.pop()
            if node.kind == "scalar":
                continue
            if node.members:
                if not unit_found and "\n" in node.members[0].lead:
                    own = self._line_indent(node.start)
                    inner = node.members[0].lead.rsplit("\n", 1)[1]
                    if inner.startswith(own) and len(inner) > len(own) and not inner[len(own):].strip(" \t"):
                        self.unit, unit_found = inner[len(own):], True
                if _is_leaf(node.value):
                    votes[node.kind][0 if _is_inline(text, node) else 1] += 1
            stack.extend(m.node for m in node.members)
        self.leaf_inline = {kind: one > several for kind, (one, several) in votes.items()}

    def _line_indent(self, pos: int) -> str:
        start = self.text.rfind("\n", 0, pos) + 1
        return re.match(r"[ \t]*", self.text[start:pos]).group(0)

    def scalar(self, value) -> str:
        return json.dumps(value, ensure_ascii=self.ascii_only)

    # -- a value that has a place in the original ------------------------------------------------
    def emit(self, node: _Node | None, new, indent: str, like: _Node | None = None) -> str:
        """Text for ``new`` at the place of ``node``; ``indent`` is the indentation of its line."""
        if node is not None:
            if _canon(node.value) == _canon(new):
                return self.text[node.start:node.end]
            if node.kind == "object" and isinstance(new, dict) and node.members:
                return self._container(node, indent, self._object_plan(node, new))
            if node.kind == "array" and isinstance(new, list) and node.members:
                return self._container(node, indent, self._array_plan(node, new))
            like = node if node.kind == _kind(new) else like
        return self.fresh(new, indent, like)

    @staticmethod
    def _object_plan(node: _Node, new: dict) -> list[tuple[_Member | None, str | None, object]]:
        old = {m.key: m for m in node.members}
        keys = [m.key for m in node.members if m.key in new] + [k for k in new if k not in old]
        return [(old.get(k), k, new[k]) for k in keys]

    @staticmethod
    def _array_plan(node: _Node, new: list) -> list[tuple[_Member | None, str | None, object]]:
        old_ids, new_ids = _identities([m.node.value for m in node.members]), _identities(new)
        plan: list[tuple[_Member | None, str | None, object]] = []
        matcher = difflib.SequenceMatcher(None, old_ids, new_ids, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "delete":
                continue
            for offset, j in enumerate(range(j1, j2)):
                paired = tag in ("equal", "replace") and i1 + offset < i2
                plan.append((node.members[i1 + offset] if paired else None, None, new[j]))
        return plan

    def _container(self, node: _Node, indent: str, plan: list) -> str:
        opener, closer = ("{", "}") if node.kind == "object" else ("[", "]")
        if not plan:
            return opener + closer
        first = node.members[0]
        first_lead = first.lead
        if len(node.members) > 1:
            # The white space most members after the first are written with (the last one decides a tie).
            leads = [m.lead for m in node.members[1:]]
            rest_lead = max(reversed(leads), key=leads.count)
        else:
            rest_lead = first_lead if "\n" in first_lead else " "
        parts = []
        previous: _Member | None = None
        for position, (member, key, value) in enumerate(plan):
            if member is not None and (position == 0) == (member is first):
                lead = member.lead
            else:
                lead = first_lead if position == 0 else rest_lead
            child_indent = lead.rsplit("\n", 1)[1] if "\n" in lead else indent
            if member is not None:
                body = member.key_text + member.colon + self.emit(member.node, value, child_indent)
                after = member.after
                previous = member
            else:
                like = self._sibling(node, previous, value)
                head = (self.scalar(key) + node.members[-1].colon) if node.kind == "object" else ""
                body = head + self.fresh(value, child_indent, like)
                after = ""
            parts.append(lead + body + after)
        return opener + ",".join(parts) + node.tail + closer

    @staticmethod
    def _sibling(node: _Node, previous: _Member | None, value) -> _Node | None:
        """A neighbour of the same kind whose style a new value takes."""
        kind = _kind(value)
        if kind == "scalar":
            return None
        if previous is not None and previous.node.kind == kind and previous.node.members:
            return previous.node
        return next((m.node for m in node.members if m.node.kind == kind and m.node.members), None)

    # -- a value that is new ----------------------------------------------------------------------------
    def fresh(self, value, indent: str, like: _Node | None = None, inline: bool | None = None) -> str:
        kind = _kind(value)
        if kind == "scalar":
            return self.scalar(value)
        opener, closer = ("{", "}") if kind == "object" else ("[", "]")
        if not value:
            return opener + closer
        if like is not None and (like.kind != kind or not like.members):
            like = None
        if inline is None:
            if like is not None:
                inline = _is_inline(self.text, like)
            else:
                inline = _is_leaf(value) and self.leaf_inline[kind]
        items = list(value.items()) if kind == "object" else [(None, v) for v in value]
        like_by_key = {m.key: m.node for m in like.members} if like is not None and kind == "object" else {}
        like_first = like.members[0].node if like is not None and kind == "array" else None

        def child_like(key) -> _Node | None:
            return like_by_key.get(key) if kind == "object" else like_first

        if inline:
            pad_open = like.members[0].lead if like is not None and _is_inline(self.text, like) else ""
            pad_close = like.tail if like is not None and _is_inline(self.text, like) else ""
            parts = [(self.scalar(k) + ": " if kind == "object" else "") + self.fresh(v, indent, child_like(k), True)
                     for k, v in items]
            return opener + pad_open + ", ".join(parts) + pad_close + closer
        child = indent + self.unit
        parts = [child + (self.scalar(k) + ": " if kind == "object" else "") + self.fresh(v, child, child_like(k))
                 for k, v in items]
        return opener + self.newline + ("," + self.newline).join(parts) + self.newline + indent + closer


def reorder_like(new, old):
    """``new`` with the keys of every object in the order ``old`` has them; keys new to it come last."""
    if isinstance(new, dict):
        if not isinstance(old, dict):
            return {k: reorder_like(v, None) for k, v in new.items()}
        keys = [k for k in old if k in new] + [k for k in new if k not in old]
        return {k: reorder_like(new[k], old.get(k)) for k in keys}
    if isinstance(new, list):
        if not isinstance(old, list):
            return [reorder_like(v, None) for v in new]
        old_ids = _identities(old)
        by_id = dict(zip(old_ids, old)) if any(isinstance(v, dict) for v in old) else {}
        out = []
        for index, item in enumerate(new):
            match = by_id.get(_identity(item))
            if match is None and index < len(old):
                match = old[index]
            out.append(reorder_like(item, match))
        return out
    return new


def _plain(new, old) -> str:
    return json.dumps(reorder_like(new, old), indent=2, sort_keys=False, ensure_ascii=True) + "\n"


def rewrite(original: str | bytes, new) -> tuple[str, bool]:
    """Text of ``new`` laid out like ``original``. Returns ``(text, layout_kept)``.

    ``layout_kept`` is False when the original could not be rewritten in place; the text is then
    plain indented JSON with the keys in their original order. In both cases the text parses to
    exactly ``new``.
    """
    old_value = None
    try:
        text = original.decode("utf-8") if isinstance(original, (bytes, bytearray)) else original
        bom = "﻿" if text.startswith("﻿") else ""
        text = text[len(bom):]
        old_value = json.loads(text)
        start = _skip(text, 0)
        root = _parse(text, start, 0)
        if text[root.end:].strip(" \t\r\n") or _canon(root.value) != _canon(old_value):
            raise LayoutError("the original did not read back as itself")
        out = bom + text[:root.start] + _Writer(text, root).emit(root, new, "") + text[root.end:]
        if _canon(json.loads(out[len(bom):])) != _canon(new):
            raise LayoutError("the rewritten text does not match the new value")
        return out, True
    except (ValueError, RecursionError, UnicodeError):
        return _plain(new, old_value), False


def changed_lines(before: str, after: str) -> dict:
    """How many lines a rewrite removed and added (what ``diff`` would show)."""
    removed = added = 0
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith("-") and not line.startswith("---"):
            removed += 1
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
    return {"removed": removed, "added": added}
