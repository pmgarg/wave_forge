"""Artifacts planned by generator backends and the writer that publishes them.

Ownership rules (the generation-gap contract):
  * "generated" files are rewritten on every generation. If one was edited by hand since
    the last generation the writer refuses to overwrite it (use force=True to discard edits).
  * "user" files are written once as a starting template and never touched again.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANIFEST_NAME = "wf-manifest.json"


@dataclass(frozen=True)
class Artifact:
    path: str            # POSIX path relative to the output directory
    content: str
    ownership: str = "generated"   # "generated" | "user"
    backend: str = ""
    origin: str = ""     # model element this file was derived from, e.g. "instance:mac"
    executable: bool = False


class GenerationConflict(Exception):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_relative(path: str) -> PurePosixPath:
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise GenerationConflict(f"unsafe output path: {path!r}")
    return p


def write_artifacts(out_dir: Path, artifacts: list[Artifact], ir: dict, force: bool = False,
                    user_dir: Path | None = None) -> dict:
    """Publish artifacts and write the manifest. Returns a summary dict.

    Generated files go under out_dir. User-owned files have paths starting with "user/";
    they go under user_dir (default: out_dir/user) with that prefix removed, so user code
    can live next to the model and be shared by every deployment.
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

    previous = {}
    manifest_path = out_dir / MANIFEST_NAME
    if manifest_path.is_file():
        previous = {f["path"]: f for f in json.loads(manifest_path.read_text()).get("files", [])}

    # Refuse to overwrite hand-edited generated files.
    for rel, art in seen.items():
        target = target_of(rel, art.ownership)
        if target.is_symlink():
            raise GenerationConflict(f"{rel}: refusing to write through a symlink")
        if art.ownership == "generated" and target.is_file() and rel in previous and not force:
            if _sha(target.read_bytes()) != previous[rel]["sha256"]:
                raise GenerationConflict(
                    f"{rel}: generated file was edited by hand since the last generation; "
                    "move the change into a user file or re-run with --force")

    written, kept, files = [], [], []
    for rel in sorted(seen):
        art = seen[rel]
        target = target_of(rel, art.ownership)
        data = art.content.encode("utf-8")
        if art.ownership == "user" and target.exists():
            kept.append(rel)
            files.append({"path": rel, "ownership": "user", "backend": art.backend, "origin": art.origin,
                          "sha256": previous.get(rel, {}).get("sha256", _sha(data)), "template_sha256": _sha(data)})
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".wf-tmp")
        tmp.write_bytes(data)
        if art.executable:
            tmp.chmod(0o755)
        os.replace(tmp, target)
        written.append(rel)
        files.append({"path": rel, "ownership": art.ownership, "backend": art.backend, "origin": art.origin,
                      "sha256": _sha(data), "template_sha256": _sha(data)})

    # Generated files that are no longer produced are removed; user files never are.
    removed, orphans = [], []
    for rel, old in previous.items():
        if rel in seen:
            continue
        target = target_of(rel, old["ownership"])
        if old["ownership"] == "generated":
            if target.is_file() and (force or _sha(target.read_bytes()) == old["sha256"]):
                target.unlink()
                removed.append(rel)
        elif target.exists():
            orphans.append(rel)

    manifest = {
        "manifest_version": "0.1.0",
        "model_id": ir["model_id"], "deployment": ir["deployment"],
        "model_digest": ir["model_digest"], "ir_digest": ir["ir_digest"], "tool_version": ir["tool_version"],
        "user_dir": str(user_dir),
        "files": files,
        "orphan_user_files": sorted(orphans),
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return {"written": written, "kept_user_files": kept, "removed": removed, "orphan_user_files": sorted(orphans)}
