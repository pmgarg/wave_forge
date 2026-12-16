"""Rule A-CODE-10: calls outside an SCA 4.1 Application Environment Profile function list.

The lists are data (``aep_profiles.json``): the function names of the SCA 4.1 Appendix B tables
(B.6, Tables 1-27) with the MAN entries of each profile column -- the AEP, the Lightweight AEP
(LwAEP) and the Ultra-Lightweight AEP (ULwAEP) -- plus POSIX option groups that no profile
allows, so that a finding can name the group of a call. Only names and MAN/NRQ classes are kept.
The check is deterministic and never contacts anything.

What is scanned: the C/C++ sources of one component, user-owned (``user/<Component>/``) and, when
a generated tree is given, generated (``gen/components/<Component>/``). Unit-test files
(``test_*``) are host-side harness code and are left out.

Which profile applies: the Lightweight AEP for an implementation with target kind ``rtos``, the
full AEP for ``linux``; the Ultra-Lightweight AEP (``ulw_aep``) only when selected. A selection
can override this per board domain or per target kind (``{"rpu": "ulw_aep", "rtos": "off"}``).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from wf.agent import cscan

DATA_PATH = Path(__file__).with_name("aep_profiles.json")
LABEL = ("SCA 4.1 Appendix B profile function lists (AEP, LwAEP, ULwAEP): MAN functions are allowed, "
         "NRQ and unlisted functions are not")
OFF = "off"
ANY = "*"
MAX_LINES_PER_FINDING = 20
_DEFINE_RE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_][A-Za-z0-9_]*)\(", re.MULTILINE)
_HEADER_SUFFIXES = (".h", ".hpp", ".hh", ".hxx")
_CPP_SUFFIXES = (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")


class AepDataError(ValueError):
    """The profile data file is missing or malformed."""


def _names(value, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(n, str) and n for n in value):
        raise AepDataError(f"{what} must be a list of names")
    return value


@lru_cache(maxsize=4)
def _load(path_text: str) -> dict:
    path = Path(path_text)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AepDataError(f"cannot read the AEP profile data {path.name}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("groups"), dict) or not isinstance(doc.get("profiles"), dict):
        raise AepDataError("the AEP profile data needs 'groups' and 'profiles' objects")
    if doc.get("label") != LABEL:
        raise AepDataError("the AEP profile data must carry the Appendix B label unchanged")
    groups = {g: frozenset(_names(names, f"group {g}")) for g, names in doc["groups"].items()}
    by_name: dict[str, list[str]] = {}
    for group, names in sorted(groups.items()):
        for name in names:
            by_name.setdefault(name, []).append(group)
    profiles: dict[str, dict] = {}
    for pid, spec in doc["profiles"].items():
        if not isinstance(spec, dict) or pid in (OFF, ANY):
            raise AepDataError(f"profile {pid!r} is malformed")
        allowed: set[str] = set()
        for group in _names(spec.get("groups", []), f"profile {pid} groups"):
            if group not in groups:
                raise AepDataError(f"profile {pid} names unknown group {group}")
            allowed |= groups[group]
        partial = spec.get("partial", {})
        if not isinstance(partial, dict):
            raise AepDataError(f"profile {pid} 'partial' must be an object")
        for group, names in partial.items():
            if group not in groups or not set(_names(names, f"profile {pid} partial {group}")) <= groups[group]:
                raise AepDataError(f"profile {pid} partial group {group} lists a function the group does not have")
            allowed |= set(names)
        profiles[pid] = {"id": pid, "title": str(spec.get("title", pid)), "allowed": frozenset(allowed),
                         "default_for": tuple(_names(spec.get("default_for", []), f"profile {pid} default_for")),
                         "groups": tuple(spec.get("groups", [])), "partial": {g: tuple(n) for g, n in partial.items()}}
    always = doc.get("always_allowed", {})
    elsewhere = doc.get("reported_elsewhere", {})
    return {"label": LABEL, "notes": list(doc.get("notes", [])), "groups": groups, "by_name": by_name,
            "profiles": profiles,
            "allowed_prefixes": tuple(_names(always.get("prefixes", []), "always_allowed.prefixes")),
            "allowed_names": frozenset(_names(always.get("names", []), "always_allowed.names")),
            "reported_elsewhere": frozenset(_names(elsewhere.get("names", []), "reported_elsewhere.names"))}


def load_profiles(path: Path | None = None) -> dict:
    """The parsed profile data: groups, profiles (with their allowed function sets) and the label."""
    return _load(str(Path(path or DATA_PATH)))


def default_profile(data: dict, target_kind: str | None) -> str | None:
    for pid, profile in sorted(data["profiles"].items()):
        if target_kind in profile["default_for"]:
            return pid
    return None


def parse_selection(items: list[str] | None, data: dict | None = None) -> dict[str, str]:
    """``["rpu=sca_aep", "rtos=off"]`` -> ``{"rpu": "sca_aep", "rtos": "off"}``; a bare ``off`` means ``*=off``."""
    data = data or load_profiles()
    out: dict[str, str] = {}
    for item in items or []:
        key, sep, value = str(item).partition("=")
        if not sep:
            key, value = ANY, key
        key, value = key.strip(), value.strip()
        if not key or (value != OFF and value not in data["profiles"]):
            raise ValueError(f"bad AEP selection {item!r}: use DOMAIN_OR_KIND=PROFILE with PROFILE one of "
                             f"{', '.join(sorted(data['profiles']))} or off")
        out[key] = value
    return out


def check_selection(selection: dict | None, data: dict) -> dict[str, str]:
    selection = dict(selection or {})
    for key, value in selection.items():
        if not isinstance(key, str) or (value != OFF and value not in data["profiles"]):
            raise ValueError(f"bad AEP selection {key!r}={value!r}")
    return selection


def _pick(selection: dict[str, str], data: dict, domain: str | None, target_kind: str | None) -> str | None:
    for key in (domain, target_kind, ANY):
        if key is not None and key in selection:
            return None if selection[key] == OFF else selection[key]
    return default_profile(data, target_kind)


def component_profiles(model: dict, component: dict, implementation: str | None, deployments: list[str] | None,
                       selection: dict[str, str], data: dict) -> dict[str, list[str]]:
    """Profiles that apply to one file of a component: ``{profile id: [why, ...]}``.

    A file named after an implementation (``<Component>_<impl>.c``) follows that implementation;
    any other file of the component (shared headers, helpers, generated code) follows every software
    implementation that is placed in the selected deployments, or all of them when none is placed.
    """
    software = {i.get("id"): i for i in component.get("implementations", []) if i.get("target_kind") != "fpga"}
    wanted = [implementation] if implementation in software else sorted(k for k in software if k)
    instances = {i.get("id") for i in model.get("assembly", {}).get("instances", [])
                 if i.get("component") == component.get("id")}
    placed: dict[str, set[tuple[str, str]]] = {}      # implementation -> {(deployment, domain)}
    for dep in model.get("deployments", []):
        if deployments is not None and dep.get("id") not in deployments:
            continue
        for pl in dep.get("placements", []):
            if pl.get("instance") in instances and pl.get("implementation") in software:
                placed.setdefault(pl["implementation"], set()).add((str(dep.get("id")), str(pl.get("domain"))))
    if implementation not in software and placed:
        wanted = sorted(placed)
    out: dict[str, list[str]] = {}
    for impl_id in wanted:
        kind = software[impl_id].get("target_kind")
        spots = sorted(placed.get(impl_id, set())) or [(None, None)]
        for dep_id, domain in spots:
            pid = _pick(selection, data, domain, kind)
            if pid is None:
                continue
            why = f"implementation '{impl_id}' ({kind})" + (f" in domain '{domain}' of '{dep_id}'" if domain else "")
            if why not in out.setdefault(pid, []):
                out[pid].append(why)
    return out


def declared_names(text: str) -> set[str]:
    """Functions defined or declared in a source text, and its function-like macros."""
    tokens = cscan.tokenize(text)
    names = {fn.name for fn in cscan.functions(tokens)}
    names.update(cscan.prototypes(tokens))
    names.update(_DEFINE_RE.findall(text))
    return names


def _locals(fn: cscan.Function) -> set[str]:
    """Parameters and simple local declarations of a function (a call through one is not a library call)."""
    names = set(fn.param_names)
    body = fn.body
    for k in range(1, len(body) - 1):
        tok = body[k]
        # `type name =`, `type name;`, `type *name)` ... : an identifier right after a type-like identifier or '*'.
        if tok.is_id and tok.text not in cscan.KEYWORDS and body[k + 1].text in ("=", ";", ",", ")", "[") \
                and (body[k - 1].text == "*" or (body[k - 1].is_id and body[k - 1].text not in ("return", "goto", "case"))):
            names.add(tok.text)
    return names


def scan_calls(text: str, is_cpp: bool = False) -> tuple[dict[str, list[tuple[int, str]]], int]:
    """Call sites inside function bodies: ``{callee: [(line, calling function), ...]}`` and the call count.

    Member calls (``a.f()``, ``a->f()``), calls through parameters and locals, and in C++ qualified
    calls (``ns::f()``) are left out: none of them is a call to a C library function by name.
    """
    tokens = cscan.tokenize(text)
    calls: dict[str, list[tuple[int, str]]] = {}
    total = 0
    for fn in cscan.functions(tokens):
        local = _locals(fn)
        body = fn.body
        for name, idx in cscan.calls_in(body):
            if name in local:
                continue
            if is_cpp and idx and body[idx - 1].text == "::":
                continue
            total += 1
            calls.setdefault(name, []).append((body[idx].line, fn.name))
    return calls, total


def check_file(text: str, label: str, own_names: set[str], own_prefixes: tuple[str, ...],
               profiles: dict[str, list[str]], data: dict, is_cpp: bool = False,
               generated: bool = False) -> tuple[list[dict], int]:
    """Calls in one file that are outside the applicable profiles.

    Returns ``(items, calls checked)``; an item is ``{name, line, lines, function, kind, groups,
    outside, checked, why}`` with ``kind`` "outside_profile" (a known POSIX function the profile
    does not list) or "unknown" (not a POSIX function in the data, not a function of the
    component, not the runtime API). In C++ files only "outside_profile" is reported, because a
    call-shaped name there is often a constructor or a template.
    """
    calls, total = scan_calls(text, is_cpp)
    items: list[dict] = []
    for name in sorted(calls):
        if name in data["allowed_names"] or name in data["reported_elsewhere"] or name in own_names \
                or name.startswith(data["allowed_prefixes"]) or name.startswith(own_prefixes):
            continue
        groups = data["by_name"].get(name, [])
        outside = sorted(pid for pid in profiles if name not in data["profiles"][pid]["allowed"])
        if not outside:
            continue
        if not groups and is_cpp:
            continue
        sites = sorted(set(calls[name]))
        items.append({"name": name, "line": sites[0][0], "lines": [s[0] for s in sites][:MAX_LINES_PER_FINDING],
                      "function": sites[0][1], "kind": "outside_profile" if groups else "unknown", "groups": groups,
                      "outside": outside, "checked": sorted(profiles),
                      "why": {pid: profiles[pid] for pid in outside}, "file": label, "generated": generated})
    return items, total


def describe(data: dict | None = None) -> dict:
    """A JSON-serialisable summary of the profile data (for `wf agent aep` and the documentation)."""
    data = data or load_profiles()
    return {"label": data["label"], "notes": data["notes"], "data_file": DATA_PATH.name,
            "always_allowed": {"prefixes": list(data["allowed_prefixes"]), "names": sorted(data["allowed_names"])},
            "reported_elsewhere": sorted(data["reported_elsewhere"]),
            "profiles": {pid: {"title": p["title"], "default_for": list(p["default_for"]), "groups": list(p["groups"]),
                               "partial": {g: list(n) for g, n in p["partial"].items()},
                               "functions": len(p["allowed"])}
                         for pid, p in sorted(data["profiles"].items())},
            "groups": {g: sorted(names) for g, names in sorted(data["groups"].items())}}


def is_header(name: str) -> bool:
    return name.lower().endswith(_HEADER_SUFFIXES)


def is_cpp_file(name: str) -> bool:
    return name.lower().endswith(_CPP_SUFFIXES)


__all__ = ["LABEL", "DATA_PATH", "OFF", "AepDataError", "load_profiles", "default_profile", "parse_selection",
           "check_selection", "component_profiles", "declared_names", "scan_calls", "check_file", "describe",
           "is_header", "is_cpp_file"]
