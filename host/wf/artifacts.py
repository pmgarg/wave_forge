"""Artifacts planned by generator backends and the writer that publishes them.

Ownership rules (the generation-gap contract):
  * "generated" files are rewritten on every generation, and only when their content
    changed, so an unchanged model leaves every time stamp alone and the next build is
    incremental. If one was edited by hand since the last generation the writer refuses
    to overwrite it (use force=True to discard edits).
  * "user" files are written once as a starting template and never touched again. When the
    model changes afterwards, the writer compares each existing user source with the hooks
    the current template defines and reports what is missing and what is no longer called
    (see `user_code_report`); the text of every missing hook is written next to the
    generated code of the component, never into the user file.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANIFEST_NAME = "wf-manifest.json"
MANIFEST_VERSION = "0.1.0"
C_SUFFIXES = (".c", ".cc", ".cpp", ".cxx")
NEW_HOOKS_SUFFIX = "_new_hooks"


@dataclass(frozen=True)
class Artifact:
    path: str            # POSIX path relative to the output directory
    content: str
    ownership: str = "generated"   # "generated" | "user"
    backend: str = ""
    origin: str = ""     # model element this file was derived from, e.g. "instance:mac"
    executable: bool = False


class GenerationConflict(Exception):
    """Generated files were edited by hand (exit code 4). `paths` lists every one of them."""

    def __init__(self, message: str, paths: list[str] | None = None):
        super().__init__(message)
        self.paths = list(paths or [])


class OutputError(GenerationConflict):
    """The output or user directory cannot be used as it is (exit code 2).

    A subclass of GenerationConflict so that callers which only know the older exception
    still report it instead of crashing.
    """


class ManifestError(OutputError):
    """wf-manifest.json exists and cannot be used."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_relative(path: str) -> PurePosixPath:
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise GenerationConflict(f"unsafe output path: {path!r}")
    return p


# --------------------------------------------------------------------------- manifest

def read_manifest(out_dir: Path) -> dict | None:
    """The manifest of an output directory, None when there is none. Raises ManifestError."""
    path = Path(out_dir) / MANIFEST_NAME
    if path.is_symlink():
        raise ManifestError(f"{path}: the manifest is a symbolic link; refusing to use it")
    if not path.exists():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ManifestError(f"{path}: the manifest of this output directory is damaged ({exc}). It is written by "
                            "`wf generate` and must not be edited; delete the output directory, or run "
                            "`wf generate` with --force to write everything again") from exc
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list) or not all(
            isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("sha256"), str)
            and f.get("ownership") in ("generated", "user") for f in files):
        raise ManifestError(f"{path}: the manifest of this output directory is damaged (it is not a WaveForge "
                            "manifest). Delete the output directory, or run `wf generate` with --force to write "
                            "everything again")
    return manifest


def stored_user_dir(out_dir: Path, user_dir: Path) -> tuple[str, str | None]:
    """(absolute path, path relative to the output directory or None).

    The relative form is recorded when the user directory is inside the output directory
    or next to it (at most two levels up), so the tree can be moved or checked out elsewhere.
    """
    out_abs, user_abs = Path(os.path.abspath(out_dir)), Path(os.path.abspath(user_dir))
    try:
        rel = PurePosixPath(Path(os.path.relpath(user_abs, out_abs)).as_posix())
    except ValueError:
        return str(user_abs), None
    ups = sum(1 for part in rel.parts if part == "..")
    return str(user_abs), (str(rel) if ups <= 2 else None)


def manifest_user_dir(out_dir: Path, manifest: dict) -> Path:
    """Where the user code of an output directory is: the relative record wins when it exists on disk."""
    out_abs = Path(os.path.abspath(out_dir))
    rel = manifest.get("user_dir_rel")
    if isinstance(rel, str) and rel:
        candidate = Path(os.path.normpath(out_abs / rel))
        if candidate.is_dir():
            return candidate
    recorded = manifest.get("user_dir")
    if isinstance(recorded, str) and recorded:
        path = Path(recorded)
        # Manifests written by older versions may hold a path relative to the directory
        # `wf generate` was started in; the output directory is the only stable anchor left.
        return path if path.is_absolute() else Path(os.path.normpath(out_abs / path))
    return out_abs / "user"


# --------------------------------------------------------------------------- C text helpers

_C_NOISE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
_C_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_C_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"\n]+)"', re.M)
_C_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)", re.M)
_C_KEYWORDS = frozenset(("if", "for", "while", "switch", "return", "sizeof", "do", "else", "defined",
                         "_Alignof", "_Static_assert", "__attribute__", "catch"))


def blank_c_noise(text: str) -> str:
    """Comments, string and character literals replaced by spaces; every offset stays the same."""
    return _C_NOISE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _close_paren(text: str, start: int, opener: str = "(", closer: str = ")") -> int:
    """Offset just after the bracket that closes the one at `start`, or -1."""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def c_function_definitions(text: str, external_only: bool = False) -> dict[str, tuple[int, int]]:
    """Functions defined in a C or C++ text: name -> (offset of the name, offset after the body).

    A definition is `name ( ... ) {` outside comments and strings. That is what a hook looks
    like however it is formatted; a hook built by a macro is not seen (use --no-hook-check).
    With external_only, functions declared `static` are left out: nothing outside the file
    can call them, so they are helpers, not hooks.
    """
    clean = blank_c_noise(text)
    found: dict[str, tuple[int, int]] = {}
    for m in _C_CALL.finditer(clean):
        name = m.group(1)
        if name in _C_KEYWORDS or name in found:
            continue
        after = _close_paren(clean, m.end() - 1)
        if after < 0:
            continue
        rest = re.match(r"\s*", clean[after:])
        brace = after + (rest.end() if rest else 0)
        if brace >= len(clean) or clean[brace] != "{":
            continue
        end = _close_paren(clean, brace, "{", "}")
        if external_only:
            head = max(clean.rfind(";", 0, m.start(1)), clean.rfind("}", 0, m.start(1)),
                       clean.rfind("{", 0, m.start(1)))
            if re.search(r"\bstatic\b", clean[head + 1:m.start(1)]):
                continue
        found[name] = (m.start(1), end if end > 0 else len(clean))
    return found


def _definition_block(text: str, span: tuple[int, int]) -> str:
    """The source text of one function with the comment directly above it."""
    lines = text.split("\n")
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1
    first = max(i for i, off in enumerate(offsets) if off <= span[0])
    last = max(i for i, off in enumerate(offsets) if off < max(span[1], span[0] + 1))
    clean_lines = blank_c_noise(text).split("\n")
    while first > 0 and lines[first - 1].strip() and not clean_lines[first - 1].strip():
        first -= 1          # a comment line (nothing left of it once comments are blanked)
    return "\n".join(lines[first:last + 1]).rstrip() + "\n"


def _with_local_includes(path: Path, root: Path, limit: int = 64) -> list[tuple[Path, str]]:
    """A user source and the files it includes with quotes, as far as they are inside `root`."""
    todo, seen, out = [path], set(), []
    root_abs = Path(os.path.abspath(root))
    while todo and len(out) < limit:
        current = Path(os.path.abspath(todo.pop(0)))
        if current in seen:
            continue
        seen.add(current)
        try:
            if current.is_symlink() or not current.is_file() or current.stat().st_size > 4 * 1024 * 1024:
                continue
            text = current.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out.append((current, text))
        for name in _C_INCLUDE.findall(text):
            candidate = Path(os.path.normpath(current.parent / name))
            if candidate == root_abs or root_abs in candidate.parents:
                todo.append(candidate)
    return out


def user_code_report(rel: str, template: str, user_file: Path, user_root: Path,
                     generated_text: str = "") -> dict | None:
    """Compare one existing user source with what the current model needs from it.

    `template` is the starting template the generator would write today: the functions it
    defines are the hooks generated code calls. Returns None when nothing is to report, else
    {"path", "file", "missing_hooks", "unused_hooks", "stale_calls", "new_hooks_text"}.
    """
    parts = PurePosixPath(rel).parts
    if len(parts) < 3 or not rel.endswith(C_SUFFIXES):
        return None
    component = parts[1]
    required = c_function_definitions(template, external_only=True)
    if generated_text:
        # Only what generated code really refers to is required; anything else the template
        # defines is an example the user may have deleted.
        required = {name: span for name, span in required.items()
                    if re.search(rf"\b{re.escape(name)}\b", generated_text)}
    sources = _with_local_includes(user_file, user_root)
    if not sources:
        return None
    defined: set[str] = set()
    exported: set[str] = set()
    macros: set[str] = set()
    called: set[str] = set()
    for _path, text in sources:
        clean = blank_c_noise(text)
        defined |= set(c_function_definitions(text))
        exported |= set(c_function_definitions(text, external_only=True))
        macros |= set(_C_DEFINE.findall(clean))
        called |= {m.group(1) for m in _C_CALL.finditer(clean)}
    missing = [name for name in required if name not in defined and name not in macros]
    hook = re.compile(rf"^{re.escape(component)}_on_\w+$")
    unused = sorted(name for name in exported if hook.match(name) and name not in required)
    stale: list[str] = []
    if generated_text:
        provided = set(re.findall(rf"\b{re.escape(component)}_\w+", generated_text))
        prefix = component + "_"
        stale = sorted(name for name in called if name.startswith(prefix) and name not in provided
                       and name not in defined and name not in macros and name not in required)
    if not missing and not unused and not stale:
        return None
    blocks = [_definition_block(template, required[name]) for name in missing]
    return {"path": rel, "file": str(user_file), "missing_hooks": missing, "unused_hooks": unused,
            "stale_calls": stale, "new_hooks_text": "\n".join(blocks)}


def new_hooks_path(rel: str) -> str:
    """Where the template text of the missing hooks of user file `rel` is written."""
    p = PurePosixPath(rel)
    return f"gen/components/{p.parts[1]}/{p.stem}{NEW_HOOKS_SUFFIX}{p.suffix}.txt"


def _new_hooks_file(rel: str, report: dict) -> str:
    names = ", ".join(report["missing_hooks"])
    return ("/* Generated by WaveForge. DO NOT EDIT: this file is written again by `wf generate`\n"
            " * and removed once nothing is missing.\n"
            " *\n"
            f" * The model now needs these hooks and {rel} does not define them yet:\n"
            f" *   {names}\n"
            " * Copy them into that file and fill them in. Until then `wf build` stops with the same list.\n"
            " */\n\n" + report["new_hooks_text"])


def check_user_code(artifacts: list[Artifact], user_dir: Path) -> list[dict]:
    """`user_code_report` for every user source of `artifacts` that exists in `user_dir`."""
    generated_by_origin: dict[str, list[str]] = {}
    for art in artifacts:
        if art.ownership == "generated" and art.origin.startswith("component:"):
            generated_by_origin.setdefault(art.origin, []).append(art.content)
    reports = []
    for art in artifacts:
        if art.ownership != "user" or not art.path.endswith(C_SUFFIXES):
            continue
        target = Path(user_dir) / PurePosixPath(*PurePosixPath(art.path).parts[1:])
        if target.is_symlink() or not target.is_file():
            continue
        report = user_code_report(art.path, art.content, target, Path(user_dir),
                                  "\n".join(generated_by_origin.get(art.origin, [])))
        if report is not None:
            reports.append(report)
    return sorted(reports, key=lambda r: r["path"])


def format_user_code_report(reports: list[dict], out_dir: Path | None = None) -> list[str]:
    """Lines for people: one block per user file."""
    lines = []
    for rep in reports:
        if rep["missing_hooks"]:
            lines.append(f"{rep['file']}: {len(rep['missing_hooks'])} hook(s) the model now requires are missing: "
                         + ", ".join(rep["missing_hooks"]))
            hint = rep.get("new_hooks_file")
            if hint:
                shown = (Path(out_dir) / hint) if out_dir is not None else hint
                lines.append(f"    their template text is in {shown}: copy it into your file")
        if rep["unused_hooks"]:
            lines.append(f"{rep['file']}: {len(rep['unused_hooks'])} hook(s) are defined but no longer called "
                         f"(the port or timer was renamed or removed): " + ", ".join(rep["unused_hooks"]))
        if rep["stale_calls"]:
            lines.append(f"{rep['file']}: calls {len(rep['stale_calls'])} function(s) the generated code no longer "
                         f"provides: " + ", ".join(rep["stale_calls"]))
    return lines


# --------------------------------------------------------------------------- writer

def _refuse_symlinked_parents(root: Path, target: Path, shown: str) -> None:
    """No directory between `root` (not included) and `target` (included) may be a symbolic link."""
    current = target
    while current != root and root in current.parents:
        if current.is_symlink():
            raise OutputError(f"{shown}: {current} is a symbolic link; refusing to write through it "
                              "(generated and user files are only written inside the directories you named)")
        current = current.parent


def _writable_anchor(path: Path) -> Path:
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _check_directory(path: Path, what: str, need_write: bool = True) -> None:
    if path.exists() and not path.is_dir():
        raise OutputError(f"{what} {path} exists and is not a directory")
    anchor = _writable_anchor(path)
    if not anchor.is_dir():
        raise OutputError(f"{what} {path}: {anchor} is not a directory")
    if need_write and not os.access(anchor, os.W_OK | os.X_OK):
        raise OutputError(f"{what} {path}: no permission to write in {anchor}")


def _orphan_component_dirs(user_dir: Path, component_ids: set[str]) -> list[str]:
    """Directories of the user tree that look like a component of an earlier model."""
    found = []
    try:
        entries = sorted(user_dir.iterdir())
    except OSError:
        return found
    for entry in entries:
        if entry.is_dir() and not entry.is_symlink() and entry.name not in component_ids \
                and (entry / f"{entry.name}_state.h").is_file():
            found.append(f"user/{entry.name}")
    return found


def write_artifacts(out_dir: Path, artifacts: list[Artifact], ir: dict, force: bool = False,
                    user_dir: Path | None = None, backends: list[str] | None = None,
                    prune: bool = False) -> dict:
    """Publish artifacts and write the manifest. Returns a summary dict.

    Generated files go under out_dir. User-owned files have paths starting with "user/";
    they go under user_dir (default: out_dir/user) with that prefix removed, so user code
    can live next to the model and be shared by every deployment.

    `backends` names the backends that ran. Files that other backends wrote in an earlier
    generation are then left alone and stay in the manifest (prune=True removes them).
    Without `backends` every generated file of the previous manifest that is not produced
    now is removed.
    """
    out_dir = Path(out_dir)
    user_dir = Path(user_dir) if user_dir else out_dir / "user"

    def target_of(rel: str, ownership: str) -> Path:
        if ownership == "user":
            return user_dir / PurePosixPath(*PurePosixPath(rel).parts[1:])
        return out_dir / rel
    seen: dict[str, Artifact] = {}
    for art in artifacts:
        rel = str(_safe_relative(art.path))
        if rel in seen:
            raise GenerationConflict(f"two backends produce '{rel}' ({seen[rel].backend} and {art.backend})")
        if art.ownership not in ("generated", "user"):
            raise GenerationConflict(f"{rel}: unknown ownership '{art.ownership}'")
        if (art.ownership == "user") != (PurePosixPath(rel).parts[0] == "user") or len(PurePosixPath(rel).parts) < 2:
            raise GenerationConflict(f"{rel}: user-owned files, and only those, live under 'user/'")
        seen[rel] = art

    # The two directories must be usable before anything is written.
    _check_directory(out_dir, "output directory")
    user_targets = [target_of(rel, "user") for rel, a in seen.items() if a.ownership == "user"]
    if user_targets:
        _check_directory(user_dir, "user code directory", need_write=not all(t.exists() for t in user_targets))
    if (out_dir / "gen").is_symlink():
        raise OutputError(f"{out_dir / 'gen'} is a symbolic link; refusing to generate through it. "
                          "Remove the link or choose another output directory")
    if (out_dir / "gen").exists() and not (out_dir / "gen").is_dir():
        raise OutputError(f"{out_dir / 'gen'} exists and is not a directory")

    try:
        old_manifest = read_manifest(out_dir)
    except ManifestError:
        if not force:
            raise
        old_manifest = None
    previous = {f["path"]: f for f in (old_manifest or {}).get("files", [])}
    if old_manifest is None and not force:
        gen_dir = out_dir / "gen"
        if gen_dir.is_dir() and any(gen_dir.iterdir()):
            raise OutputError(f"{gen_dir} is not empty and {out_dir} has no {MANIFEST_NAME}: these files were not "
                              "written by `wf generate` (or the manifest was deleted), so they could be yours. "
                              "Choose an empty output directory, or re-run with --force to overwrite them")

    # Model evolution: what the existing user sources lack. The text of the missing hooks
    # becomes one more generated file next to the component's generated code.
    user_code = check_user_code(list(seen.values()), user_dir)
    by_path = {a.path: a for a in seen.values()}
    for rep in user_code:
        rep_text = rep.pop("new_hooks_text")
        if rep["missing_hooks"]:
            hint = new_hooks_path(rep["path"])
            if hint not in seen:
                src = by_path[rep["path"]]
                seen[hint] = Artifact(path=hint, content=_new_hooks_file(rep["path"], {**rep, "new_hooks_text": rep_text}),
                                      ownership="generated", backend=src.backend, origin=src.origin)
                rep["new_hooks_file"] = hint

    # Refuse to write through links, and to overwrite hand-edited generated files: all of them in one message.
    edited: list[str] = []
    for rel, art in seen.items():
        target = target_of(rel, art.ownership)
        root = user_dir if art.ownership == "user" else out_dir
        if target.is_symlink():
            raise OutputError(f"{rel}: {target} is a symbolic link; refusing to write through it")
        _refuse_symlinked_parents(root, target.parent, rel)
        if target.exists() and not target.is_file():
            raise OutputError(f"{rel}: {target} exists and is not a regular file")
        if art.ownership == "generated" and target.is_file() and rel in previous and not force:
            if _sha(target.read_bytes()) != previous[rel]["sha256"]:
                edited.append(rel)
    if edited:
        edited.sort()
        listing = "".join(f"\n  {rel}" for rel in edited)
        raise GenerationConflict(
            f"{len(edited)} generated file(s) were edited by hand since the last generation:{listing}\n"
            "move the changes into user files, or re-run with --force to discard them", paths=edited)

    written, kept, files = [], [], []
    updated, unchanged, created_user, restored = [], [], [], []
    try:
        for rel in sorted(seen):
            art = seen[rel]
            target = target_of(rel, art.ownership)
            data = art.content.encode("utf-8")
            if art.ownership == "user" and target.exists():
                kept.append(rel)
                files.append({"path": rel, "ownership": "user", "backend": art.backend, "origin": art.origin,
                              "sha256": previous.get(rel, {}).get("sha256", _sha(data)), "template_sha256": _sha(data)})
                continue
            files.append({"path": rel, "ownership": art.ownership, "backend": art.backend, "origin": art.origin,
                          "sha256": _sha(data), "template_sha256": _sha(data)})
            written.append(rel)
            if art.ownership == "user":
                created_user.append(rel)
            # Same bytes (and mode) already there: leave the file and its time stamp alone.
            if target.is_file() and target.read_bytes() == data \
                    and (not art.executable or os.access(target, os.X_OK)):
                unchanged.append(rel)
                continue
            if art.ownership == "generated" and rel in previous and not target.exists():
                restored.append(rel)    # listed in the last manifest, deleted since: said, not silent (F-21)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".wf-tmp")
            if tmp.is_symlink():
                tmp.unlink()
            tmp.write_bytes(data)
            if art.executable:
                tmp.chmod(0o755)
            os.replace(tmp, target)
            updated.append(rel)

        # Generated files that are no longer produced are removed; user files never are.
        ran = set(backends) if backends is not None else None
        removed, orphans, kept_other = [], [], []
        for rel, old in previous.items():
            if rel in seen:
                continue
            try:
                _safe_relative(rel)
            except GenerationConflict:
                continue        # a manifest entry that points outside the tree is never followed
            target = target_of(rel, old["ownership"])
            other_backend = ran is not None and bool(old.get("backend")) and old["backend"] not in ran
            if other_backend and (old["ownership"] == "user" or not prune):
                # Written by a backend that did not run this time: not stale, not an orphan.
                if target.is_file():
                    files.append(dict(old))
                    if old["ownership"] == "generated":
                        kept_other.append(rel)
                continue
            if old["ownership"] == "generated":
                if target.is_file() and not target.is_symlink() \
                        and (force or _sha(target.read_bytes()) == old["sha256"]):
                    target.unlink()
                    removed.append(rel)
                    _remove_empty_dirs(target.parent, out_dir / "gen")
            elif target.exists():
                orphans.append(rel)
        files.sort(key=lambda f: f["path"])

        listed = {f["path"] for f in files}
        unknown = _unlisted_files(out_dir / "gen", out_dir, listed)
        orphan_dirs = _orphan_component_dirs(user_dir, {c["id"] for c in ir.get("components", [])}) \
            if user_dir.is_dir() else []

        old_backends = (old_manifest or {}).get("backends") or {}
        backend_state = {name: state for name, state in old_backends.items()
                         if any(f.get("backend") == name for f in files)}
        for name in sorted({a.backend for a in seen.values() if a.backend}):
            backend_state[name] = {"ir_digest": ir["ir_digest"]}
        user_abs, user_rel = stored_user_dir(out_dir, user_dir)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "model_id": ir["model_id"], "deployment": ir["deployment"],
            "model_digest": ir["model_digest"], "ir_digest": ir["ir_digest"], "tool_version": ir["tool_version"],
            "user_dir": user_abs,
            "user_dir_rel": user_rel,
            "backends": dict(sorted(backend_state.items())),
            "files": files,
            "orphan_user_files": sorted(orphans),
        }
        manifest_path = out_dir / MANIFEST_NAME
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(manifest, indent=2) + "\n"
        if not (manifest_path.is_file() and not manifest_path.is_symlink()
                and manifest_path.read_text(encoding="utf-8", errors="replace") == text):
            if manifest_path.is_symlink():
                manifest_path.unlink()
            tmp = manifest_path.with_name(manifest_path.name + ".wf-tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, manifest_path)
    except OSError as exc:
        raise OutputError(f"cannot write the output of this generation: {exc}") from exc

    stale_backends = sorted(name for name, state in backend_state.items()
                            if state.get("ir_digest") != ir["ir_digest"])
    return {"written": written, "updated": updated, "unchanged": unchanged,
            "kept_user_files": kept, "created_user_files": created_user,
            "removed": removed, "orphan_user_files": sorted(orphans), "orphan_user_dirs": orphan_dirs,
            "kept_other_backends": sorted(kept_other), "stale_backends": stale_backends,
            "backends_with_files": sorted({a.backend for a in seen.values() if a.backend}),
            "unknown_files": unknown, "user_code": user_code,
            "restored": restored, "user_dir": user_abs}


def _remove_empty_dirs(start: Path, stop: Path) -> None:
    """Remove `start` and its parents while they are empty, never `stop` itself or anything above it."""
    current = start
    while current != stop and stop in current.parents:
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def _unlisted_files(gen_dir: Path, out_dir: Path, listed: set[str], limit: int = 50) -> list[str]:
    """Files under gen/ that no manifest entry accounts for (left alone, but worth a word)."""
    found: list[str] = []
    if not gen_dir.is_dir() or gen_dir.is_symlink():
        return found
    for root, dirs, names in os.walk(gen_dir, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            rel = (Path(root) / name).relative_to(out_dir).as_posix()
            if rel not in listed and not name.endswith(".wf-tmp"):
                found.append(rel)
                if len(found) >= limit:
                    return found
    return found
