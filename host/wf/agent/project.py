"""Project scope: one model file, its directory, and nothing outside it.

Every path a tool touches is resolved here. A path is rejected when it is absolute, climbs
with "..", passes through a symbolic link, or resolves outside the directory it was meant
to stay in.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path, PurePosixPath

from wf import compiler
from wf.diagnostics import Diagnostics
from wf.model import canonical_json, digest, load_json, validate_model_schema
from wf.resolve import validate as validate_semantics

STATE_DIR_NAME = ".wf"
USER_DIR_NAME = "user"
MAX_USER_FILE_BYTES = 256 * 1024
USER_FILE_SUFFIXES = (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")


class PathRejected(Exception):
    """A path left the project scope or went through a symbolic link."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pretty_json(obj) -> str:
    """Stable, human-readable JSON used for model files written by the agent layer."""
    return json.dumps(obj, indent=2, sort_keys=False, ensure_ascii=True) + "\n"


def sorted_json_lines(obj) -> list[str]:
    """Canonical (sorted keys, indented) JSON as lines; the basis of every model diff."""
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True).splitlines()


def safe_join(base: Path, relative: str) -> Path:
    """Join ``relative`` under ``base`` and refuse anything that could leave it."""
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise PathRejected("empty or malformed path")
    if "\\" in relative:
        raise PathRejected(f"backslash in path: {relative!r}")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or relative.startswith("~"):
        raise PathRejected(f"absolute path not allowed: {relative!r}")
    if any(part in ("..", "") for part in rel.parts) or not rel.parts:
        raise PathRejected(f"path traversal not allowed: {relative!r}")
    base = Path(base)
    if base.is_symlink():
        raise PathRejected(f"{base.name}: directory is a symbolic link")
    current = base
    for part in rel.parts:
        if part == ".":
            continue
        current = current / part
        if current.is_symlink():
            raise PathRejected(f"symbolic link in path: {relative!r}")
    base_real = Path(os.path.realpath(base))
    target_real = Path(os.path.realpath(current))
    if target_real != base_real and base_real not in target_real.parents:
        raise PathRejected(f"path resolves outside its directory: {relative!r}")
    return current


def atomic_write(path: Path, data: bytes) -> None:
    """Write through a temporary file in the same directory, refusing to follow links."""
    path = Path(path)
    if path.is_symlink():
        raise PathRejected(f"{path.name}: refusing to write through a symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".wf-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def validate_model_obj(model: dict, deployment: str | None = None,
                       pack_dirs: list[Path] | None = None) -> tuple[dict[str, dict | None], Diagnostics]:
    """Validate an in-memory model exactly as ``wf.compiler.validate_model_file`` validates a file.

    Uses the compiler's own schema check, semantic check and resolver; nothing is re-implemented.
    Returns ``({deployment id: IR or None}, diagnostics)``.
    """
    diags = Diagnostics()
    irs: dict[str, dict | None] = {}
    if not isinstance(model, dict):
        diags.error("E-PARSE-01", "/", "model root must be an object")
        return irs, diags
    validate_model_schema(model, diags)
    if diags.has_errors:
        return irs, diags
    targets = [deployment] if deployment else [d["id"] for d in model["deployments"]]
    if not targets:
        validate_semantics(model, diags)
    for dep_id in targets:
        irs[dep_id] = compiler.plan_ir(model, dep_id, diags, pack_dirs)
    return irs, diags


_AUDIT_LOCK = threading.Lock()


def append_audit(root: Path, record: dict) -> None:
    """Append one record to ``<root>/.wf/audit.jsonl``. Raises ``OSError`` or ``PathRejected``.

    Used for records that are not tool calls (a provider run and its token usage); tool calls are
    recorded by the kernel in the same file. Symbolic links are refused, as everywhere else.
    """
    state = Path(root) / STATE_DIR_NAME
    if state.is_symlink():
        raise PathRejected(f"{STATE_DIR_NAME} is a symbolic link")
    state.mkdir(exist_ok=True)
    path = state / "audit.jsonl"
    if path.is_symlink():
        raise PathRejected("audit log is a symbolic link")
    line = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
    with _AUDIT_LOCK:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o644)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)


def diag_key(d: dict) -> tuple:
    return (d.get("rule_id"), d.get("severity"), d.get("path"), d.get("message"))


class Project:
    """A model file and the directory that contains it."""

    def __init__(self, model_path: str | Path, user_dir: str | Path | None = None,
                 pack_dirs: list[Path] | None = None) -> None:
        raw = Path(model_path)
        if raw.is_symlink():
            raise PathRejected(f"{raw.name}: the model file is a symbolic link")
        self.model_path = raw.resolve()
        if not self.model_path.is_file():
            raise FileNotFoundError(f"model file not found: {model_path}")
        self.root = self.model_path.parent
        if user_dir is None:
            self.user_dir = self.root / USER_DIR_NAME
        else:
            candidate = Path(user_dir).resolve()
            if candidate != self.root and self.root not in candidate.parents:
                raise PathRejected("the user directory must be inside the project directory")
            self.user_dir = candidate
        self.pack_dirs = [Path(p) for p in (pack_dirs or [])]

    # -- state directory ---------------------------------------------------
    @property
    def state_dir(self) -> Path:
        path = self.root / STATE_DIR_NAME
        if path.is_symlink():
            raise PathRejected(f"{STATE_DIR_NAME} is a symbolic link")
        return path

    @property
    def proposals_dir(self) -> Path:
        path = self.state_dir / "proposals"
        if path.is_symlink():
            raise PathRejected("proposals directory is a symbolic link")
        return path

    @property
    def backups_dir(self) -> Path:
        path = self.state_dir / "backups"
        if path.is_symlink():
            raise PathRejected("backups directory is a symbolic link")
        return path

    @property
    def audit_path(self) -> Path:
        return self.state_dir / "audit.jsonl"

    # -- model -------------------------------------------------------------
    def read_model_bytes(self) -> bytes:
        if self.model_path.is_symlink():
            raise PathRejected("the model file is a symbolic link")
        return self.model_path.read_bytes()

    def load_raw(self) -> dict:
        """Parse the model file without validating it (duplicate keys still rejected)."""
        model = load_json(self.model_path)
        if not isinstance(model, dict):
            raise ValueError("model root must be an object")
        return model

    def model_digest(self) -> str:
        return digest(self.load_raw())

    def validate(self, deployment: str | None = None) -> tuple[dict | None, Diagnostics]:
        return compiler.validate_model_file(self.model_path, deployment, self.pack_dirs)

    def compile(self, deployment: str) -> tuple[dict | None, Diagnostics]:
        return compiler.compile_file(self.model_path, deployment, self.pack_dirs)

    # -- paths -------------------------------------------------------------
    def project_path(self, relative: str) -> Path:
        return safe_join(self.root, relative)

    def user_path(self, component: str, file: str) -> Path:
        """Path of a user-owned source file; the component is one path segment."""
        if not isinstance(component, str) or not component or "/" in component or component.startswith("."):
            raise PathRejected(f"bad component name: {component!r}")
        if not isinstance(file, str) or any(part.startswith(".") for part in file.split("/")):
            raise PathRejected(f"bad file name: {file!r}")
        if not str(file).lower().endswith(USER_FILE_SUFFIXES):
            raise PathRejected(f"only C/C++ sources and headers are served ({', '.join(USER_FILE_SUFFIXES)})")
        if self.user_dir.is_symlink():
            raise PathRejected("the user directory is a symbolic link")
        if not self.user_dir.exists():
            # Nothing to resolve yet; still validate the shape of the request.
            safe_join(self.root, f"{component}/{file}")
            return self.user_dir / component / file
        return safe_join(self.user_dir, f"{component}/{file}")

    def relative(self, path: Path) -> str:
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return Path(path).name


__all__ = ["Project", "PathRejected", "safe_join", "atomic_write", "validate_model_obj", "diag_key",
           "sha256_bytes", "append_audit", "pretty_json", "sorted_json_lines", "canonical_json", "digest",
           "MAX_USER_FILE_BYTES", "USER_FILE_SUFFIXES", "STATE_DIR_NAME"]
