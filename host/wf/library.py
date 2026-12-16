"""Versioned library components (review 04, note n6).

A library file (``library/components/<name>.json``) carries a semantic ``version`` and a content
``hash`` of its component: SHA-256 over the canonical JSON of the component definition and of the
interfaces and messages its ports use (sorted by id). When a component is copied from the library
into a model (Studio palette, ``add_component_from_library`` of the agent tool kernel) the copy
records where it came from::

    "library": {"name": "stats_sink", "version": "1.0.0", "hash": "sha256:..."}

``wf library check <model>`` compares those records with the library as it is now and reports
components whose library version or hash changed since they were copied (drift, exit 1), copies
edited in the model since (local edits, reported, exit 0) and library files whose stored hash no
longer matches their content (stale stamp, exit 1). ``wf library stamp`` rewrites the stored hashes.

The record is optional: models without it stay valid and are simply not tracked.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from wf.model import canonical_json, load_json
from wf.paths import repo_root

HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")   # same pattern as the model schema
UNVERSIONED = "0.0.0"


def default_library_dirs() -> list[Path]:
    return [repo_root() / "library" / "components"]


def _interface_messages(interface: dict) -> list[str]:
    names = [interface.get("message"), interface.get("request"), interface.get("reply")]
    for op in interface.get("operations") or []:
        if isinstance(op, dict):
            names += [op.get("request"), op.get("reply")]
    return [n for n in names if isinstance(n, str)]


def needed_definitions(component: dict, interfaces: list, messages: list) -> tuple[list[dict], list[dict]]:
    """The interfaces the component's ports use and the messages those interfaces carry, sorted by id."""
    iface_ids = {p.get("interface") for p in component.get("ports", []) if isinstance(p, dict)}
    ifaces = sorted((i for i in interfaces if isinstance(i, dict) and i.get("id") in iface_ids),
                    key=lambda i: str(i.get("id")))
    msg_ids = {m for i in ifaces for m in _interface_messages(i)}
    msgs = sorted((m for m in messages if isinstance(m, dict) and m.get("id") in msg_ids), key=lambda m: str(m.get("id")))
    return ifaces, msgs


def content_hash(component: dict, interfaces: list, messages: list) -> str:
    """'sha256:<hex>' of the component (without its library record) and the definitions it needs."""
    comp = {k: v for k, v in component.items() if k != "library"}
    ifaces, msgs = needed_definitions(comp, interfaces, messages)
    text = canonical_json({"component": comp, "interfaces": ifaces, "messages": msgs})
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def entry_record(name: str, doc: dict) -> dict:
    """The provenance record a model copy of library entry `name` gets."""
    if not NAME_RE.match(name):
        raise ValueError(f"library entry name {name!r} cannot be recorded (letters, digits, _ . - only)")
    comp = doc["component"]
    version = doc.get("version")
    return {"name": name, "version": version if isinstance(version, str) and SEMVER_RE.match(version) else UNVERSIONED,
            "hash": content_hash(comp, doc.get("interfaces", []) or [], doc.get("messages", []) or [])}


def with_record(component: dict, record: dict | None) -> dict:
    """A copy of `component` carrying `record` (or none) as its library record."""
    out = {k: v for k, v in component.items() if k != "library"}
    if record:
        out["library"] = dict(record)
    return out


def same_definition(a: dict, b: dict) -> bool:
    """Two component definitions are the same apart from their library records."""
    strip = lambda c: {k: v for k, v in c.items() if k != "library"}   # noqa: E731
    return canonical_json(strip(a)) == canonical_json(strip(b))


def load_library(dirs: list[Path] | None = None) -> tuple[dict[str, dict], list[dict]]:
    """name -> {"path", "doc", "record", "stored_hash"}; plus the problems of unreadable entries.

    The first directory that has a name wins (like --packs: extra directories before the default).
    """
    entries: dict[str, dict] = {}
    problems: list[dict] = []
    for directory in (dirs if dirs is not None else default_library_dirs()):
        directory = Path(directory)
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            if path.stem in entries:
                continue
            try:
                doc = load_json(path)
                if not isinstance(doc, dict) or not isinstance(doc.get("component"), dict):
                    raise ValueError("a library entry is an object with a 'component'")
                record = entry_record(path.stem, doc)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                problems.append({"file": str(path), "message": str(exc)})
                continue
            entries[path.stem] = {"path": path, "doc": doc, "record": record, "stored_hash": doc.get("hash")}
    return entries, problems


def check_model(model: dict, dirs: list[Path] | None = None) -> dict:
    """Drift report of every component of `model` that records a library origin."""
    library, problems = load_library(dirs)
    messages = model.get("messages", []) if isinstance(model.get("messages"), list) else []
    interfaces = model.get("interfaces", []) if isinstance(model.get("interfaces"), list) else []
    rows, untracked = [], []
    for comp in model.get("components", []):
        if not isinstance(comp, dict):
            continue
        rec = comp.get("library")
        if not isinstance(rec, dict):
            untracked.append(comp.get("id"))
            continue
        row = {"component": comp.get("id"), "library": rec.get("name"), "copied_version": rec.get("version"),
               "copied_hash": rec.get("hash"), "status": "current", "drift": False, "notes": []}
        local_hash = content_hash(comp, interfaces, messages)
        row["locally_modified"] = local_hash != rec.get("hash")
        if row["locally_modified"]:
            row["notes"].append("the model's copy was edited after it was copied from the library")
        entry = library.get(rec.get("name"))
        if entry is None:
            row.update(status="missing", drift=True)
            row["notes"].append(f"library entry '{rec.get('name')}' no longer exists")
        else:
            now = entry["record"]
            row["library_version"], row["library_hash"] = now["version"], now["hash"]
            version_changed = now["version"] != rec.get("version")
            hash_changed = now["hash"] != rec.get("hash")
            if version_changed or hash_changed:
                row.update(status="updated", drift=True)
                what = []
                if version_changed:
                    what.append(f"version {rec.get('version')} -> {now['version']}")
                if hash_changed:
                    what.append("content hash changed")
                row["notes"].append("library " + ", ".join(what))
                if hash_changed and not version_changed:
                    row["notes"].append("the library content changed without a version bump")
        rows.append(row)
    used = {r["library"] for r in rows}
    stale = sorted(name for name, e in library.items() if name in used
                   and e["stored_hash"] is not None and e["stored_hash"] != e["record"]["hash"])
    return {"components": rows, "untracked": untracked, "stale_library_entries": stale,
            "library_problems": problems,
            "drift": any(r["drift"] for r in rows) or bool(stale)}


_HASH_LINE = re.compile(r'^(\s*)"hash"\s*:\s*"[^"]*"(,?)\s*$', re.M)
_VERSION_LINE = re.compile(r'^(\s*)"version"\s*:\s*"[^"]*",\s*$', re.M)


def stamp_text(text: str, hash_value: str) -> str:
    """The library file text with its top-level "hash" set; the rest of the text is kept as written.

    Library files keep "version" and "hash" as their first keys, one per line (see library/components).
    """
    head_end = text.find('"component"')
    head = text if head_end < 0 else text[:head_end]
    tail = "" if head_end < 0 else text[head_end:]
    if _HASH_LINE.search(head):
        head = _HASH_LINE.sub(lambda m: f'{m.group(1)}"hash": "{hash_value}"{m.group(2)}', head, count=1)
    else:
        m = _VERSION_LINE.search(head)
        if m is None:
            raise ValueError('no top-level "version" line to put the hash after; add "version": "1.0.0" first')
        head = head[:m.end()] + f'\n{m.group(1)}"hash": "{hash_value}",' + head[m.end():]
    return head + tail


__all__ = ["HASH_RE", "UNVERSIONED", "check_model", "content_hash", "default_library_dirs", "entry_record",
           "load_library", "needed_definitions", "same_definition", "stamp_text", "with_record"]
