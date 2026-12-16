"""Catalogue of known building blocks: components, boards and transports.

Components come from the project's own model and from ``library/components/*.json``; boards
and transports come from the board packs. Every entry has a stable id and is fetched by
that id: tools and the assistant select from this catalogue, they do not invent parts.

Entry ids:
  ``component:<Id>``                      a component defined in the project model
  ``library:<name>``                      a library component (file stem)
  ``board:<id>``                          a board pack
  ``transport:<board>/<a>-<b>/<id>``      a transport offered between two domains of a board
"""
from __future__ import annotations

import re
from pathlib import Path

from wf.diagnostics import Diagnostics
from wf.model import list_packs, load_json, load_pack
from wf.paths import repo_root

MAX_LIBRARY_FILES = 500
MAX_LIBRARY_FILE_BYTES = 512 * 1024


def default_library_dirs() -> list[Path]:
    return [repo_root() / "library" / "components"]


def interface_messages(interface: dict) -> list[str]:
    """Ids of the messages an interface carries, whatever its style.

    A push interface names one ``message``; a request_reply interface a ``request`` and a ``reply``;
    an operations interface a request and an optional reply per operation.
    """
    names = [interface.get("message"), interface.get("request"), interface.get("reply")]
    ops = interface.get("operations")
    for op in ops if isinstance(ops, list) else []:
        if isinstance(op, dict):
            names += [op.get("request"), op.get("reply")]
    seen: list[str] = []
    for name in names:
        if isinstance(name, str) and name not in seen:
            seen.append(name)
    return seen


def _component_summary(comp: dict) -> dict:
    impls = comp.get("implementations", [])
    return {
        "component": comp.get("id"),
        "component_kind": comp.get("kind"),
        "description": comp.get("description", ""),
        "ports": [{"id": p.get("id"), "direction": p.get("direction"), "interface": p.get("interface"),
                   **({"optional": True} if p.get("optional") else {})} for p in comp.get("ports", [])],
        "properties": [_property_summary(p) for p in comp.get("properties", [])],
        "implementations": [{"id": i.get("id"), "target_kind": i.get("target_kind"), "language": i.get("language"),
                             "memory_profile": i.get("memory_profile")} for i in impls],
        "target_kinds": sorted({i["target_kind"] for i in impls if i.get("target_kind")}),
    }


_PROPERTY_KEYS = ("default", "kinds", "units", "range", "max_length", "elem", "max_count")


def _property_summary(prop: dict) -> dict:
    """Id, type and access of a property plus the keys its type has (scalar, string, struct or sequence)."""
    out = {"id": prop.get("id"), "type": prop.get("type"), "access": prop.get("access")}
    out.update({key: prop[key] for key in _PROPERTY_KEYS if key in prop})
    if isinstance(prop.get("fields"), list):
        out["fields"] = [{key: f[key] for key in ("id", "type", "default", "max_length") if key in f}
                         for f in prop["fields"] if isinstance(f, dict)]
    return out


def _read_library_file(path: Path) -> list[dict]:
    """Component packages in one library file.

    Accepted shapes: ``{"component": {...}, "messages": [...], "interfaces": [...]}``, a bare
    component definition, or a model-like object with a ``components`` array.
    """
    if path.is_symlink() or path.stat().st_size > MAX_LIBRARY_FILE_BYTES:
        return []
    try:
        doc = load_json(path)
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict):
        return []
    meta = {"title": doc.get("title", ""), "summary": doc.get("summary", ""), "tags": doc.get("tags", [])}
    messages = doc.get("messages", []) if isinstance(doc.get("messages"), list) else []
    interfaces = doc.get("interfaces", []) if isinstance(doc.get("interfaces"), list) else []
    if isinstance(doc.get("component"), dict):
        comps = [doc["component"]]
        # FIX-TOOLS n6: a library entry's name, version and content hash, recorded in the model copy.
        try:
            from wf.library import entry_record
            meta["library_record"] = entry_record(path.stem, doc)
        except (TypeError, ValueError, AttributeError):
            pass
    elif isinstance(doc.get("components"), list):
        comps = [c for c in doc["components"] if isinstance(c, dict)]
    elif {"id", "kind", "ports", "implementations"} <= set(doc):
        comps = [{k: v for k, v in doc.items() if k not in ("messages", "interfaces", "title", "summary", "tags",
                                                            "library_version")}]
    else:
        comps = []
    out = []
    for comp in comps:
        if not isinstance(comp.get("id"), str) or not isinstance(comp.get("ports"), list) \
                or not isinstance(comp.get("implementations"), list):
            continue
        out.append({"component": comp, "messages": messages, "interfaces": interfaces, **meta})
    return out


class Catalogue:
    """Searchable index over model components, library components, boards and transports."""

    def __init__(self, model: dict | None = None, library_dirs: list[Path] | None = None,
                 pack_dirs: list[Path] | None = None) -> None:
        self.entries: dict[str, dict] = {}
        self._packages: dict[str, dict] = {}     # entry id -> {"component", "messages", "interfaces"}
        if model:
            messages = model.get("messages", [])
            interfaces = model.get("interfaces", [])
            for comp in model.get("components", []):
                if not isinstance(comp, dict) or "id" not in comp:
                    continue
                eid = f"component:{comp['id']}"
                self.entries[eid] = {"id": eid, "kind": "component", "source": "model",
                                     "name": comp["id"], **_component_summary(comp)}
                self._packages[eid] = {"component": comp, "messages": messages, "interfaces": interfaces}
        for directory in (default_library_dirs() if library_dirs is None else library_dirs):
            directory = Path(directory)
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json"))[:MAX_LIBRARY_FILES]:
                self.add_file(path)
        for board_id in list_packs(pack_dirs):
            pack = load_pack(board_id, Diagnostics(), pack_dirs)
            if pack is None:
                continue
            bid = f"board:{board_id}"
            self.entries[bid] = {
                "id": bid, "kind": "board", "source": f"pack:{board_id}", "name": pack.get("name", board_id),
                "description": pack.get("description", ""), "soc_family": pack.get("soc_family"),
                "qualification": pack.get("qualification"),
                "domains": [{"id": d["id"], "kind": d["kind"], "os": d.get("os"), "cores": d.get("cores"),
                             "execution": d.get("execution", "target")} for d in pack.get("domains", [])],
                "target_kinds": sorted({d["kind"] for d in pack.get("domains", [])}),
                "links": [{"a": link["a"], "b": link["b"], "transports": [t["id"] for t in link["transports"]]}
                          for link in pack.get("links", [])],
            }
            kinds = {d["id"]: d["kind"] for d in pack.get("domains", [])}
            for link in pack.get("links", []):
                for t in link["transports"]:
                    tid = f"transport:{board_id}/{link['a']}-{link['b']}/{t['id']}"
                    self.entries[tid] = {
                        "id": tid, "kind": "transport", "source": f"pack:{board_id}", "name": t["id"],
                        "board": board_id, "between": [link["a"], link["b"]], "transport": t["id"],
                        "classes": t.get("classes", []), "qualification": t.get("qualification"),
                        "max_payload_bytes": t.get("max_payload_bytes"), "scope": t.get("scope"),
                        "implementation": t.get("implementation"),
                        "target_kinds": sorted({kinds.get(link["a"]), kinds.get(link["b"])} - {None}),
                    }

    def add_file(self, path: Path) -> int:
        """Offer the components of one library or model file; returns how many entries were added."""
        path = Path(path)
        try:
            packages = _read_library_file(path)
        except OSError:
            return 0
        added = 0
        for pkg in packages:
            eid = f"library:{path.stem}" if len(packages) == 1 else f"library:{path.stem}.{pkg['component']['id']}"
            if eid in self.entries:
                continue
            self.entries[eid] = {"id": eid, "kind": "component", "source": f"library/{path.name}",
                                 "name": pkg.get("title") or pkg["component"]["id"],
                                 "summary": pkg.get("summary", ""), "tags": list(pkg.get("tags", [])),
                                 **_component_summary(pkg["component"])}
            self._packages[eid] = {"component": pkg["component"], "messages": pkg["messages"],
                                   "interfaces": pkg["interfaces"], "library_record": pkg.get("library_record")}
            added += 1
        return added

    # -- lookup --------------------------------------------------------------
    def get(self, entry_id: str) -> dict | None:
        return self.entries.get(entry_id)

    def package(self, entry_id: str) -> dict | None:
        """The component definition with the messages and interfaces it needs."""
        pkg = self._packages.get(entry_id)
        if pkg is None:
            return None
        comp = pkg["component"]
        iface_ids = {p.get("interface") for p in comp.get("ports", []) if isinstance(p, dict)}
        interfaces = [i for i in pkg["interfaces"] if isinstance(i, dict) and i.get("id") in iface_ids]
        msg_ids = {name for i in interfaces for name in interface_messages(i)}
        messages = [m for m in pkg["messages"] if isinstance(m, dict) and m.get("id") in msg_ids]
        out = {"component": comp, "interfaces": interfaces, "messages": messages}
        if pkg.get("library_record"):
            out["library_record"] = dict(pkg["library_record"])   # FIX-TOOLS n6
        return out

    def component_ids(self) -> list[str]:
        return sorted(self._packages)

    def resolve_component(self, ref: str) -> str | None:
        """Entry id for a catalogue reference: an exact entry id, or a component id that is unique."""
        if ref in self._packages:
            return ref
        hits = sorted(eid for eid, e in self.entries.items()
                      if e["kind"] == "component" and e.get("component") == ref)
        if len(hits) == 1:
            return hits[0]
        model_hits = [h for h in hits if h.startswith("component:")]
        return model_hits[0] if len(model_hits) == 1 else None

    def search(self, query: str = "", kind: str | None = None, target_kind: str | None = None) -> list[dict]:
        """Entries matching every word of the query, best first; an empty query lists everything."""
        words = [w for w in re.split(r"[^A-Za-z0-9_]+", (query or "").lower()) if w]
        scored = []
        for entry in self.entries.values():
            if kind and entry["kind"] != kind:
                continue
            if target_kind and target_kind not in entry.get("target_kinds", []):
                continue
            head = " ".join(str(entry.get(k, "")) for k in ("id", "name", "component", "transport", "board")).lower()
            body = " ".join([
                str(entry.get("description", "")), str(entry.get("summary", "")), " ".join(entry.get("tags", [])),
                " ".join(f"{p['id']} {p['interface']}" for p in entry.get("ports", [])),
                " ".join(p["id"] for p in entry.get("properties", [])),
                " ".join(entry.get("classes", [])), str(entry.get("component_kind", "")),
                str(entry.get("soc_family", "")), " ".join(entry.get("target_kinds", [])),
                str(entry.get("qualification", "")),
            ]).lower()
            score = 0
            for word in words:
                if word in head:
                    score += 3
                elif word in body:
                    score += 1
                else:
                    score = -1
                    break
            if score >= 0:
                scored.append((-score, entry["kind"] != "component", entry["id"], entry))
        return [self.brief(e) for *_, e in sorted(scored, key=lambda s: s[:3])]

    @staticmethod
    def brief(entry: dict) -> dict:
        out = {"id": entry["id"], "kind": entry["kind"], "name": entry.get("name", ""), "source": entry.get("source", "")}
        if entry["kind"] == "component":
            out.update({"component": entry.get("component"), "component_kind": entry.get("component_kind"),
                        "summary": (entry.get("summary") or entry.get("description", ""))[:200],
                        "target_kinds": entry.get("target_kinds", []),
                        "ports": [f"{p['direction']} {p['id']}:{p['interface']}" for p in entry.get("ports", [])]})
        elif entry["kind"] == "board":
            out.update({"qualification": entry.get("qualification"), "target_kinds": entry.get("target_kinds", []),
                        "domains": [f"{d['id']}:{d['kind']}" for d in entry.get("domains", [])]})
        else:
            out.update({"board": entry.get("board"), "between": entry.get("between"), "classes": entry.get("classes"),
                        "qualification": entry.get("qualification"), "max_payload_bytes": entry.get("max_payload_bytes")})
        return out


__all__ = ["Catalogue", "default_library_dirs"]
