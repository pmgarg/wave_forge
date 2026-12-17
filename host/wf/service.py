"""WaveForge Studio local service.

A small HTTP service (Python standard library only) that serves the Studio user interface
and a JSON API around one model file. The model file is the single source of truth: the
service reads it, validates edits with the real compiler (`wf.compiler`) and writes it back
atomically. Node positions live in a sidecar `<model>.layout.json`, never in the model.

Security posture (this is a developer tool bound to loopback, not a network service):
  * binds to 127.0.0.1 unless told otherwise;
  * rejects requests whose Host header is not a loopback name (DNS-rebinding guard);
  * rejects cross-origin requests (Origin header) and requires a per-session token plus
    `Content-Type: application/json` on every state-changing request (CSRF guard);
  * request bodies are capped at 8 MiB and parsed with duplicate keys rejected;
  * subprocesses are started with argv lists, never through a shell;
  * file reads are confined to `<model dir>/out` and `<model dir>/user`; traversal and
    symlinks are rejected.
"""
from __future__ import annotations

import copy
import hashlib
import json
import mimetypes
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlsplit

from wf import __version__, compiler, generators
from wf.artifacts import GenerationConflict
from wf.diagnostics import Diagnostics
from wf.model import digest as model_digest, list_packs, load_pack, validate_model_schema
from wf.paths import repo_root, schemas_dir
from wf import resolve as _resolve
from wf.resolve import FPGA_TRANSPORTS, IN_PROCESS_TRANSPORTS, _link_transports, message_layout, resolve

MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_FILE_BYTES = 512 * 1024
MAX_TREE_ENTRIES = 4000
MAX_LAYOUT_NODES = 8192
TAIL_BYTES = 64 * 1024
REPORT_SCAN_BYTES = 2 * 1024 * 1024
BUILD_TIMEOUT_S = 900
RUN_TIMEOUT_MARGIN_S = 60
RUN_MAX_DURATION_MS = 600_000
PROBE_TIMEOUT_S = 30
TEST_TIMEOUT_S = 1200
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
JS_SAFE_INTEGER = 2**53 - 1
# Errors that resolve() reports while (or after) it checks bindings. When a trial resolve
# reports only these, every binding was evaluated and the compiler's verdict is complete.
_BINDING_STAGE_RULES = {"E-LINK-01", "E-LINK-02", "E-LINK-03", "E-LINK-04", "E-LINK-05", "E-LINK-06", "E-DEP-05", "E-DEP-06"}
# Rules about `direct` bindings depend on how the OTHER connections are bound, so they are judged one
# connection at a time ("what if only this one were direct"), not in the all-at-once trial rounds.
_DIRECT_RULES = {"E-LINK-04", "E-LINK-05"}


class ApiError(Exception):
    """An error with an HTTP status that is reported to the client as JSON."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key '{key}'")
        seen[key] = value
    return seen


def _reject_constant(name: str):
    raise ValueError(f"non-finite number '{name}' is not allowed")


def parse_json(data: bytes):
    """Strict JSON: UTF-8, no duplicate keys, no NaN/Infinity."""
    return json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)


def format_model(model: dict) -> str:
    """The stable on-disk formatting of a model: 2-space indent, trailing newline."""
    return json.dumps(model, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _with_library_record(name: str, frag: dict) -> dict:
    """FIX-TOOLS n6: the library component with its provenance record (name, version, content hash)."""
    from wf.library import entry_record, with_record
    try:
        return with_record(frag["component"], entry_record(name, frag))
    except (TypeError, ValueError, AttributeError):
        return frag["component"]


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".wf-tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _counts(diag_list: list[dict]) -> dict:
    return {sev: sum(1 for d in diag_list if d["severity"] == sev) for sev in ("error", "warning", "info")}


def _unsafe_integers(node, path: str = "") -> list[str]:
    """Paths of integers a browser cannot represent exactly (beyond 2**53 - 1)."""
    found: list[str] = []
    if isinstance(node, bool):
        return found
    if isinstance(node, int):
        if abs(node) > JS_SAFE_INTEGER:
            found.append(path or "/")
    elif isinstance(node, dict):
        for key, value in node.items():
            found.extend(_unsafe_integers(value, f"{path}/{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_unsafe_integers(value, f"{path}/{index}"))
    return found


def _direct_problems(model: dict, deployment: str, dep_index: int, connection: str) -> list:
    """What the compiler's rules about `direct` say if this one connection were bound to it and every other
    connection stayed as it is bound now (wf.rules_deploy.direct_diagnostics)."""
    try:
        from wf.rules_deploy import direct_diagnostics
    except ImportError:      # a core without these rules
        return []
    dep = model["deployments"][dep_index]
    bindings = [b for b in dep["bindings"] if b.get("connection") != connection]
    bindings.append({"connection": connection, "transport": "direct"})
    trial = {**model, "deployments": [*model["deployments"][:dep_index], {**dep, "bindings": bindings},
                                      *model["deployments"][dep_index + 1:]]}
    path = f"/deployments/{dep_index}/bindings/{len(bindings) - 1}"
    return [d for d in direct_diagnostics(trial, deployment).items if d.severity == "error" and d.path == path]


def _link_operations(iface: dict) -> list[dict]:
    """Operations of a request/reply or operations interface, in the compiler's own terms (wf.lower)."""
    from .lower import operations_of
    return [op for op in operations_of(iface) if isinstance(op.get("id"), str) and isinstance(op.get("request"), str)]


def _link_message(iface: dict | None, messages: dict) -> dict | None:
    """What a connection carries: the message of a push interface, or the request and reply messages of a
    request/reply or operations interface with the largest wire size among them (each direction is checked
    against the transport by the compiler on its own lowered connection)."""
    if not iface:
        return None
    if iface.get("style") == "stream":   # XCVR2 hook: the generated sample block message (wf.streams)
        from .streams import block_message
        try:
            block = block_message(iface)
        except (KeyError, TypeError, ValueError):
            return None
        return {"id": block["id"], "max_wire_bytes": message_layout(block)["max_wire_bytes"]}
    if iface.get("style", "push") == "push":
        message = messages.get(iface.get("message"))
        return {"id": message["id"], "max_wire_bytes": message_layout(message)["max_wire_bytes"]} if message else None
    ops = _link_operations(iface)
    names = [n for op in ops for n in (op["request"], op.get("reply")) if isinstance(n, str)]
    known = [messages[n] for n in dict.fromkeys(names) if n in messages]
    if not ops or len(known) != len(dict.fromkeys(names)):
        return None
    label = "; ".join(op["request"] + (f" -> {op['reply']}" if op.get("reply") else "") for op in ops)
    return {"id": label, "max_wire_bytes": max(message_layout(m)["max_wire_bytes"] for m in known),
            "messages": [m["id"] for m in known]}


def _link_interface(iface: dict | None) -> dict | None:
    if not iface:
        return None
    out = {"id": iface.get("id"), "style": iface.get("style", "push")}
    if out["style"] == "stream":   # XCVR2 hook: a stream is one-way, like push
        out.update({k: iface[k] for k in ("sample_type", "block_samples", "rate_hz") if k in iface})
    elif out["style"] != "push":
        out["operations"] = [{"id": op["id"], "request": op["request"], "reply": op.get("reply")}
                             for op in _link_operations(iface)]
    return out


def _default_process(domain: dict) -> str:
    """Default process name of a domain; mirrors the naming in wf.resolve.resolve()."""
    if domain["kind"] != "fpga":
        return f"{domain['id']}_main"
    if domain.get("execution") == "verilated_process":
        return f"{domain['id']}_sim"
    return f"{domain['id']}_top"


def _pack_rule_verdict(offered: dict, conn_class: str, scope: str, fpga_sides: int, wire_bytes: int | None) -> str:
    """Why a pack transport cannot carry a link, or "" when it can.

    Fallback used only while the model does not resolve far enough for the compiler to
    judge bindings (for example an instance is not placed yet). It applies the same checks
    as wf.resolve.resolve(), in the same order, with the constants imported from there; a
    test compares its verdicts with the compiler's.
    """
    tid = offered["id"]
    if conn_class not in offered["classes"]:
        return f"does not carry {conn_class} links (it carries: {', '.join(offered['classes'])})"
    if tid in IN_PROCESS_TRANSPORTS and scope != "intra_process":
        return f"only works inside one process; this link is {scope}"
    if tid not in IN_PROCESS_TRANSPORTS and tid not in FPGA_TRANSPORTS and scope == "intra_process":
        return "is for links between processes or domains (use local_queue or direct inside one process)"
    if (tid in FPGA_TRANSPORTS) != (fpga_sides > 0):
        return "AXI transports are used exactly when an endpoint is on the FPGA"
    limit = offered.get("max_payload_bytes")
    # Links between processes carry the frame header in front of the encoded message.
    framed = scope != "intra_process" and tid not in FPGA_TRANSPORTS
    needed = None if wire_bytes is None else wire_bytes + (getattr(_resolve, "FRAME_HEADER_BYTES", 0) if framed else 0)
    if limit is not None and needed is not None and needed > limit:
        return (f"message needs up to {needed} bytes{' including the frame header' if framed else ''} "
                f"but '{tid}' carries at most {limit}")
    return ""


class StudioService:
    """The API behind the Studio UI. Methods take and return plain JSON-serialisable values."""

    def __init__(self, model_path: Path, pack_dirs: list[Path] | None = None, dist_dir: Path | None = None,
                 library_dir: Path | None = None, templates_dir: Path | None = None) -> None:
        self._bind(Path(model_path))
        self.templates_dir = Path(templates_dir).resolve() if templates_dir else repo_root() / "library" / "templates"
        self.examples_dir = repo_root() / "examples"
        self.ai_enabled = False            # the agent layer is off until the user switches it on
        self._kernel = None
        self.pack_dirs = [Path(p).resolve() for p in (pack_dirs or [])]
        self.dist_dir = Path(dist_dir).resolve() if dist_dir else repo_root() / "studio" / "dist"
        self.library_dir = Path(library_dir).resolve() if library_dir else repo_root() / "library" / "components"
        self.token = secrets.token_urlsafe(24)
        self._save_lock = threading.Lock()
        self._job_lock = threading.Lock()

    def _bind(self, model_path: Path) -> None:
        """Point the service at a model file; everything else is derived from its location."""
        self.model_path = Path(model_path).resolve()
        self.model_dir = self.model_path.parent
        name = self.model_path.name
        stem = name[:-5] if name.lower().endswith(".json") else name
        self.layout_path = self.model_dir / f"{stem}.layout.json"
        self.backup_path = self.model_dir / f"{name}.bak"
        self.out_root = self.model_dir / "out"
        self.user_root = self.model_dir / "user"
        self._kernel = None

    # ------------------------------------------------------------------ helpers

    def _validate_candidate(self, model, deployment: str | None = None) -> tuple[dict | None, Diagnostics]:
        """Run the real compiler on an in-memory model by way of a temporary file."""
        with tempfile.TemporaryDirectory(prefix="wf-studio-") as tmp:
            candidate = Path(tmp) / "model.json"
            candidate.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
            return compiler.validate_model_file(candidate, deployment, self.pack_dirs or None)

    def _read_model_file(self) -> tuple[dict | None, list[dict], str | None]:
        try:
            data = self.model_path.read_bytes()
        except OSError as exc:
            return None, [{"rule_id": "E-PARSE-01", "severity": "error", "path": "/",
                           "message": f"cannot read model: {exc.strerror or exc}", "hint": ""}], None
        sha = _sha256(data)
        try:
            model = parse_json(data)
        except (ValueError, UnicodeDecodeError) as exc:
            return None, [{"rule_id": "E-PARSE-01", "severity": "error", "path": "/",
                           "message": f"cannot parse model: {exc}", "hint": ""}], sha
        if not isinstance(model, dict):
            return None, [{"rule_id": "E-PARSE-01", "severity": "error", "path": "/",
                           "message": "model root must be an object", "hint": ""}], sha
        # The editor only opens models that have the schema's shape; anything else is reported.
        diags = Diagnostics()
        validate_model_schema(model, diags)
        if diags.has_errors:
            return None, diags.to_list(), sha
        return model, [], sha

    def _read_layout(self) -> dict:
        try:
            layout = parse_json(self.layout_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError):
            return {"version": 1, "nodes": {}}
        try:
            return self._clean_layout(layout)
        except ApiError:
            return {"version": 1, "nodes": {}}

    @staticmethod
    def _clean_positions(layout) -> dict:
        if not isinstance(layout, dict) or not isinstance(layout.get("nodes", {}), dict):
            raise ApiError(400, "bad_layout", "layout must be an object with a 'nodes' object")
        nodes = {}
        for node_id, pos in layout.get("nodes", {}).items():
            if not ID_RE.match(str(node_id)) or not isinstance(pos, dict):
                continue
            x, y = pos.get("x"), pos.get("y")
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e7 for v in (x, y)):
                nodes[node_id] = {"x": round(float(x), 1), "y": round(float(y), 1)}
        if len(nodes) > MAX_LAYOUT_NODES:
            raise ApiError(400, "bad_layout", "layout has too many nodes")
        return {"version": 1, "nodes": dict(sorted(nodes.items()))}

    @classmethod
    def _clean_layout(cls, layout) -> dict:
        """Keep only what the sidecar is allowed to hold: node positions per layout mode and the mode."""
        clean = cls._clean_positions(layout)
        if isinstance(layout.get("lane_nodes"), dict):
            lanes = cls._clean_positions({"nodes": layout["lane_nodes"]})["nodes"]
            if lanes:
                clean["lane_nodes"] = lanes
        if layout.get("mode") in ("free", "lanes"):
            clean["mode"] = layout["mode"]
        return clean

    def _write_layout(self, layout) -> None:
        clean = self._clean_layout(layout)
        _atomic_write(self.layout_path, (json.dumps(clean, indent=2) + "\n").encode("utf-8"))

    def _pack_summary(self, pack_id: str) -> dict:
        diags = Diagnostics()
        pack = load_pack(pack_id, diags, self.pack_dirs or None)
        if pack is None:
            return {"id": pack_id, "valid": False, "diagnostics": diags.to_list()}
        domains = [{key: dom[key] for key in ("id", "kind", "os", "cluster", "arch", "cores", "execution") if key in dom}
                   for dom in pack["domains"]]
        return {"id": pack["id"], "valid": True, "name": pack["name"], "description": pack.get("description", ""),
                "soc_family": pack["soc_family"], "qualification": pack["qualification"],
                "provenance": pack.get("provenance", ""), "domains": domains, "links": pack["links"],
                "memory_regions": pack.get("memory_regions", []), "fpga": pack.get("fpga", {})}

    def _library(self) -> tuple[list[dict], list[dict]]:
        """Component definitions offered by the palette: model fragments {messages, interfaces, component}."""
        entries, problems = [], []
        if not self.library_dir.is_dir():
            return entries, problems
        try:
            defs = parse_json((schemas_dir() / "model.schema.json").read_bytes())["$defs"]
        except (OSError, ValueError, KeyError):
            defs = None
        from jsonschema import Draft202012Validator  # same dependency the compiler core uses
        for path in sorted(self.library_dir.glob("*.json")):
            try:
                frag = parse_json(path.read_bytes())
                if not isinstance(frag, dict) or not isinstance(frag.get("component"), dict):
                    raise ValueError("a library entry is an object with a 'component'")
                if not isinstance(frag.get("messages", []), list) or not isinstance(frag.get("interfaces", []), list):
                    raise ValueError("'messages' and 'interfaces' must be arrays")
                if defs is not None:
                    for kind, items in (("message", frag.get("messages", [])), ("interface", frag.get("interfaces", [])),
                                        ("component", [frag["component"]])):
                        validator = Draft202012Validator({"$ref": f"#/$defs/{kind}", "$defs": defs})
                        for item in items:
                            err = next(iter(validator.iter_errors(item)), None)
                            if err is not None:
                                where = "/".join(str(p) for p in err.absolute_path)
                                raise ValueError(f"{kind} /{where}: {err.message[:200]}")
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                problems.append({"file": path.name, "message": str(exc)})
                continue
            entries.append({"file": path.name,
                            "title": str(frag.get("title", frag["component"]["id"]))[:120],
                            "summary": str(frag.get("summary", frag["component"].get("description", "")))[:500],
                            "tags": [str(t)[:32] for t in frag.get("tags", [])][:8] if isinstance(frag.get("tags", []), list) else [],
                            "messages": frag.get("messages", []), "interfaces": frag.get("interfaces", []),
                            # FIX-TOOLS n6: the palette copies this component as it is, so the copy in the
                            # model carries the library name, version and content hash (`wf library check`).
                            "component": _with_library_record(path.stem, frag)})
        return entries, problems

    def _wf_argv(self, *args: str) -> list[str]:
        argv = [sys.executable, "-m", "wf"]
        for pack_dir in self.pack_dirs:
            argv += ["--packs", str(pack_dir)]
        return [*argv, *args]

    def _command_available(self, command: str) -> bool:
        """`wf build` / `wf run` belong to another package; probe instead of assuming."""
        try:
            proc = subprocess.run(self._wf_argv(command, "--help"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=PROBE_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0

    def _deployment_id(self, body: dict) -> str:
        dep = body.get("deployment")
        if not isinstance(dep, str) or not ID_RE.match(dep):
            raise ApiError(400, "bad_request", "'deployment' must be a deployment id")
        return dep

    def _out_dir(self, body: dict, deployment: str) -> Path:
        """Output directory for a deployment; always inside <model dir>/out."""
        raw = body.get("out")
        if raw is None or raw == "":
            rel = PurePosixPath(deployment)
        else:
            if not isinstance(raw, str) or "\x00" in raw or len(raw) > 1024:
                raise ApiError(400, "bad_request", "'out' must be a path")
            candidate = Path(raw)
            if candidate.is_absolute():
                try:
                    rel = PurePosixPath(candidate.relative_to(self.out_root).as_posix())
                except ValueError:
                    raise ApiError(403, "forbidden_path", "'out' must be inside <model dir>/out") from None
            else:
                rel = PurePosixPath(raw)
                if rel.parts and rel.parts[0] == "out":
                    rel = PurePosixPath(*rel.parts[1:])
        if not rel.parts or any(part in ("..", ".") for part in rel.parts):
            raise ApiError(403, "forbidden_path", "'out' must name a directory inside <model dir>/out")
        target = self.out_root
        self._reject_symlink(target)
        for part in rel.parts:
            target = target / part
            self._reject_symlink(target)
        return target

    @staticmethod
    def _reject_symlink(path: Path) -> None:
        if path.is_symlink():
            raise ApiError(403, "forbidden_path", "symbolic links are not followed")

    def _confined(self, raw: str, must_exist: bool = True) -> tuple[Path, str]:
        """Map a client path onto a real path under <model dir>/out or <model dir>/user."""
        if not isinstance(raw, str) or not raw or "\x00" in raw or len(raw) > 2048:
            raise ApiError(400, "bad_request", "'path' is required")
        candidate = Path(raw) if Path(raw).is_absolute() else self.model_dir / raw
        if ".." in candidate.parts:
            raise ApiError(403, "forbidden_path", "path traversal is not allowed")
        for root in (self.out_root, self.user_root):
            try:
                rel = candidate.relative_to(root)
            except ValueError:
                continue
            current = root
            self._reject_symlink(current)
            for part in rel.parts:
                current = current / part
                self._reject_symlink(current)
            if must_exist:
                try:
                    resolved = current.resolve(strict=True)
                except OSError:
                    raise ApiError(404, "not_found", "no such file") from None
                # Belt and braces: the resolved path must still be under the resolved root.
                try:
                    resolved.relative_to(root.resolve())
                except ValueError:
                    raise ApiError(403, "forbidden_path", "path escapes the output directories") from None
            return current, current.relative_to(self.model_dir).as_posix()
        raise ApiError(403, "forbidden_path", "only files under <model dir>/out and <model dir>/user can be read")

    # ------------------------------------------------------------------ API

    def session(self) -> dict:
        missing = not self.model_path.exists()
        model, diags, sha = (None, [], None) if missing else self._read_model_file()
        library, library_errors = self._library()
        warnings = []
        if model is not None:
            unsafe = _unsafe_integers(model)
            if unsafe:
                warnings.append({"code": "unsafe_integer", "paths": unsafe[:20],
                                 "message": "the model holds integers beyond 2^53 - 1, which a browser cannot "
                                            "represent exactly; saving from the editor is disabled to protect them"})
        return {
            "model_path": str(self.model_path),
            "model_name": self.model_path.name,
            "model": model,
            "model_sha256": sha,
            "diagnostics": diags,
            "layout": self._read_layout(),
            "layout_path": str(self.layout_path),
            "packs": [self._pack_summary(p) for p in list_packs(self.pack_dirs or None)],
            "library": library,
            "library_errors": library_errors,
            "backends": generators.available_backends(),
            "known_backends": list(generators.KNOWN_BACKENDS),
            "missing": missing,
            "capabilities": {"build": self._command_available("build"), "run": self._command_available("run"),
                             "test": self._command_available("test")},
            "agent": self.agent_status(),
            "warnings": warnings,
            "tool_version": __version__,
            "token": self.token,
        }

    def status(self) -> dict:
        """Cheap poll target: lets the UI notice that the model file changed on disk."""
        try:
            return {"model_sha256": _sha256(self.model_path.read_bytes())}
        except OSError:
            return {"model_sha256": None}

    def save_model(self, body: dict) -> dict:
        model = body.get("model")
        if not isinstance(model, dict):
            raise ApiError(400, "bad_request", "'model' must be an object")
        result: dict = {"saved": False, "layout_saved": False, "conflict": False}
        with self._save_lock:
            if "layout" in body and body["layout"] is not None:
                self._write_layout(body["layout"])
                result["layout_saved"] = True
            checked, diags = self._validate_candidate(model)
            diag_list = diags.to_list()
            result["diagnostics"] = diag_list
            result["counts"] = _counts(diag_list)
            try:
                previous = self.model_path.read_bytes()
            except OSError:
                previous = None
            result["model_sha256"] = _sha256(previous) if previous is not None else None
            if checked is None:
                result["message"] = "not saved: the model does not pass schema validation"
                return result
            base = body.get("base_sha256")
            if isinstance(base, str) and previous is not None and base != _sha256(previous) and not body.get("force"):
                result["conflict"] = True
                result["message"] = "not saved: the model file changed on disk since it was loaded"
                return result
            data = format_model(model).encode("utf-8")
            if previous != data:
                if previous is not None:
                    _atomic_write(self.backup_path, previous)
                _atomic_write(self.model_path, data)
            result["saved"] = True
            result["model_sha256"] = _sha256(data)
            result["seeded"] = self._seed_user_logic(model)
            return result

    def save_layout(self, body: dict) -> dict:
        with self._save_lock:
            self._write_layout(body.get("layout"))
        return {"layout_saved": True}

    def validate(self, body: dict) -> dict:
        model = body.get("model")
        deployment = body.get("deployment")
        if deployment is not None and not isinstance(deployment, str):
            raise ApiError(400, "bad_request", "'deployment' must be a string")
        checked, diags = self._validate_candidate(model, deployment or None)
        diag_list = diags.to_list()
        return {"diagnostics": diag_list, "counts": _counts(diag_list), "schema_valid": checked is not None,
                "ok": not diags.has_errors}

    def plan(self, body: dict) -> dict:
        deployment = self._deployment_id(body)
        with tempfile.TemporaryDirectory(prefix="wf-studio-") as tmp:
            candidate = Path(tmp) / "model.json"
            candidate.write_text(json.dumps(body.get("model"), ensure_ascii=False), encoding="utf-8")
            ir, diags = compiler.compile_file(candidate, deployment, self.pack_dirs or None)
        return {"ir": ir, "diagnostics": diags.to_list()}

    def transports(self, body: dict) -> dict:
        """Transports the board offers for one connection (or all), with the compiler's verdict."""
        model = body.get("model")
        deployment = self._deployment_id(body)
        wanted = body.get("connection")
        if wanted is not None and not isinstance(wanted, str):
            raise ApiError(400, "bad_request", "'connection' must be a connection id")
        diags = Diagnostics()
        if not isinstance(model, dict):
            diags.error("E-PARSE-01", "/", "model root must be an object")
        else:
            validate_model_schema(model, diags)
        if diags.has_errors:
            return {"deployment": deployment, "connections": {}, "diagnostics": diags.to_list(),
                    "message": "the model does not pass schema validation"}
        dep_index = next((i for i, d in enumerate(model["deployments"]) if d["id"] == deployment), None)
        if dep_index is None:
            raise ApiError(404, "unknown_deployment", f"unknown deployment '{deployment}'")
        dep = model["deployments"][dep_index]
        pack = load_pack(dep["board"], diags, self.pack_dirs or None)
        if pack is None:
            return {"deployment": deployment, "connections": {}, "diagnostics": diags.to_list(),
                    "message": f"board pack '{dep['board']}' cannot be loaded"}
        connections = model["assembly"]["connections"]
        if wanted is not None and not any(c["id"] == wanted for c in connections):
            raise ApiError(404, "unknown_connection", f"unknown connection '{wanted}'")

        domains = {d["id"]: d for d in pack["domains"]}
        placements = {}
        for pl in dep["placements"]:
            placements.setdefault(pl["instance"], pl)
        instances = {}
        for inst in model["assembly"]["instances"]:
            instances.setdefault(inst["id"], inst)
        components = {}
        for comp in model["components"]:
            components.setdefault(comp["id"], comp)
        interfaces = {i["id"]: i for i in model["interfaces"]}
        messages = {m["id"]: m for m in model["messages"]}
        current = {}
        for b in dep["bindings"]:
            current.setdefault(b["connection"], b)

        info: dict[str, dict] = {}
        for conn in connections:
            entry: dict = {"connection": conn["id"], "class": conn["class"], "available": False, "transports": [],
                           "selected": current.get(conn["id"], {}).get("transport")}
            info[conn["id"]] = entry
            ends = []
            for side in ("from", "to"):
                inst_id, port_id = conn[side].split(".")
                pl = placements.get(inst_id)
                dom = domains.get(pl["domain"]) if pl else None
                if dom is None:
                    entry["reason"] = (f"instance '{inst_id}' is not placed in deployment '{deployment}'" if pl is None
                                       else f"board '{pack['id']}' has no domain '{pl['domain']}'")
                    break
                comp = components.get(instances.get(inst_id, {}).get("component"))
                port = next((p for p in comp["ports"] if p["id"] == port_id), None) if comp else None
                ends.append((dom, pl.get("process", _default_process(dom)), port))
            if len(ends) != 2:
                continue
            (f_dom, f_proc, f_port), (t_dom, t_proc, _t_port) = ends
            if f_dom["id"] != t_dom["id"]:
                scope = "inter_domain"
            elif f_proc != t_proc:
                scope = "inter_process"
            else:
                scope = "intra_process"
            iface = interfaces.get(f_port["interface"]) if f_port else None
            entry.update({
                "available": True,
                "link": {"from_domain": f_dom["id"], "to_domain": t_dom["id"], "scope": scope},
                "message": _link_message(iface, messages),
                "interface": _link_interface(iface),
                "_fpga_sides": (f_dom["kind"] == "fpga") + (t_dom["kind"] == "fpga"),
                "_offered": _link_transports(pack, f_dom["id"], t_dom["id"]),
            })
            if not entry["_offered"]:
                entry["reason"] = f"board '{pack['id']}' offers no transport between '{f_dom['id']}' and '{t_dom['id']}'"

        # One trial resolve per candidate rank: in round k every connection is bound to its
        # k-th offered transport. resolve() judges each binding on its own, so one round
        # yields the compiler's verdict for all connections at once.
        rounds = max((len(e.get("_offered", [])) for e in info.values()), default=0)
        verdicts: dict[tuple[str, int], dict] = {}
        source = "compiler"
        for rank in range(rounds):
            trial = copy.deepcopy(model)
            trial_bindings, index_of = [], {}
            for conn in connections:
                offered = info[conn["id"]].get("_offered", [])
                if not offered:
                    continue
                pick = offered[rank] if rank < len(offered) else offered[0]
                binding = {"connection": conn["id"], "transport": pick["id"]}
                existing = current.get(conn["id"])
                if existing and existing["transport"] == pick["id"] and "config" in existing:
                    binding["config"] = existing["config"]
                index_of[conn["id"]] = len(trial_bindings)
                trial_bindings.append(binding)
            trial["deployments"][dep_index]["bindings"] = trial_bindings
            trial_diags = Diagnostics()
            ir = resolve(trial, deployment, pack, trial_diags)
            items = trial_diags.items
            errors = [d for d in items if d.severity == "error"]
            if ir is None and (not errors or any(d.rule_id not in _BINDING_STAGE_RULES for d in errors)):
                source = "pack_rules"   # the model does not resolve far enough; use the fallback for everything
                break
            for cid, bindex in index_of.items():
                offered = info[cid]["_offered"]
                if rank >= len(offered):
                    continue
                bpath = f"/deployments/{dep_index}/bindings/{bindex}"
                mine = [d for d in items if d.path == bpath and d.rule_id not in _DIRECT_RULES]
                blocking = [d for d in mine if d.severity == "error"]
                verdicts[(cid, rank)] = {
                    "legal": not blocking,
                    "reason": "; ".join(d.message + (f" ({d.hint})" if d.hint else "") for d in blocking),
                    "rule_ids": sorted({d.rule_id for d in blocking}),
                    "notes": [{"rule_id": d.rule_id, "severity": d.severity, "message": d.message, "hint": d.hint}
                              for d in mine if d.severity != "error"],
                }

        for cid, entry in info.items():
            offered = entry.pop("_offered", [])
            fpga_sides = entry.pop("_fpga_sides", 0)
            for rank, t in enumerate(offered):
                if source == "compiler":
                    verdict = verdicts[(cid, rank)]
                else:
                    wire = entry["message"]["max_wire_bytes"] if entry.get("message") else None
                    reason = _pack_rule_verdict(t, entry["class"], entry["link"]["scope"], fpga_sides, wire)
                    verdict = {"legal": not reason, "reason": f"transport '{t['id']}' {reason}" if reason else "",
                               "rule_ids": [], "notes": []}
                if t["id"] == "direct":
                    problems = _direct_problems(model, deployment, dep_index, cid)
                    if problems:
                        texts = [verdict["reason"]] if verdict["reason"] else []
                        texts += [d.message + (f" ({d.hint})" if d.hint else "") for d in problems]
                        verdict = {**verdict, "legal": False, "reason": "; ".join(texts),
                                   "rule_ids": sorted(set(verdict["rule_ids"]) | {d.rule_id for d in problems})}
                entry["transports"].append({
                    "id": t["id"], "classes": t["classes"], "qualification": t["qualification"],
                    "max_payload_bytes": t.get("max_payload_bytes"), "implementation": t.get("implementation"),
                    "scope": t.get("scope"), "selected": entry["selected"] == t["id"], **verdict})
            if entry["available"] and entry["selected"] and not any(t["selected"] for t in entry["transports"]):
                entry["selected_reason"] = (f"board '{pack['id']}' offers no '{entry['selected']}' transport between "
                                            f"'{entry['link']['from_domain']}' and '{entry['link']['to_domain']}'")
        result = {"deployment": deployment, "board": pack["id"], "board_qualification": pack["qualification"],
                  "source": source, "connections": info if wanted is None else {wanted: info[wanted]}}
        if wanted is not None:
            result.update(info[wanted])
        return result

    def generate(self, body: dict) -> dict:
        deployment = self._deployment_id(body)
        out_dir = self._out_dir(body, deployment)
        backends = body.get("backends")
        if backends is not None:
            if not isinstance(backends, list) or not all(isinstance(b, str) for b in backends):
                raise ApiError(400, "bad_request", "'backends' must be a list of backend names")
            unknown = [b for b in backends if b not in generators.available_backends()]
            if unknown:
                return {"ok": False, "diagnostics": [], "message": f"backend(s) not available: {', '.join(unknown)}"}
        if not self._job_lock.acquire(blocking=False):
            raise ApiError(409, "busy", "another generate, build or run is in progress")
        try:
            ir, diags = compiler.compile_file(self.model_path, deployment, self.pack_dirs or None)
            diag_list = diags.to_list()
            base = {"deployment": deployment, "out": out_dir.relative_to(self.model_dir).as_posix(),
                    "user_dir": self.user_root.relative_to(self.model_dir).as_posix(), "diagnostics": diag_list}
            if ir is None:
                return {**base, "ok": False, "message": "the saved model has errors; nothing was generated"}
            saved_model = self._read_model_file()[0]
            base["seeded"] = self._seed_user_logic(saved_model) if isinstance(saved_model, dict) else []
            try:
                summary = compiler.generate(ir, out_dir, backends or None, force=bool(body.get("force")),
                                            user_dir=self.user_root)
            except GenerationConflict as exc:
                return {**base, "ok": False, "conflict": str(exc), "message": f"generation conflict: {exc}"}
            message = ""
            if not summary["backends"]:
                message = "no generator backend is installed; only the manifest was written"
            return {**base, "ok": True, "summary": summary, "ir_digest": ir["ir_digest"],
                    "board_qualification": ir["board"]["qualification"], "message": message}
        finally:
            self._job_lock.release()

    def _run_tool(self, argv: list[str], timeout_s: float) -> dict:
        """Run a wf subcommand; bounded output, hard timeout, whole process group killed on expiry."""
        started = time.monotonic()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(self.model_dir),
                                    start_new_session=True)
            timed_out = False
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(proc.pid, sig)
                    except (ProcessLookupError, PermissionError):
                        break
                    try:
                        proc.wait(timeout=5)
                        break
                    except subprocess.TimeoutExpired:
                        continue

            def tail(handle, limit: int) -> tuple[str, bool]:
                size = handle.seek(0, os.SEEK_END)
                handle.seek(max(0, size - limit))
                return handle.read(limit).decode("utf-8", errors="replace"), size > limit

            stdout_tail, stdout_cut = tail(out, TAIL_BYTES)
            stderr_tail, stderr_cut = tail(err, TAIL_BYTES)
            scan, _ = tail(out, REPORT_SCAN_BYTES)
        return {"exit_code": proc.returncode, "timed_out": timed_out, "duration_s": round(time.monotonic() - started, 3),
                "stdout_tail": stdout_tail, "stderr_tail": stderr_tail,
                "stdout_truncated": stdout_cut, "stderr_truncated": stderr_cut, "_scan": scan}

    def _job(self, command: str, body: dict, extra: list[str], timeout_s: float) -> dict:
        deployment = self._deployment_id(body)
        out_dir = self._out_dir(body, deployment)
        if not self._command_available(command):
            return {"available": False,
                    "message": f"`wf {command}` is not available in this installation (the native build package "
                               "is not installed); nothing was run"}
        if not (out_dir / "wf-manifest.json").is_file():
            return {"available": True, "exit_code": None, "stdout_tail": "", "stderr_tail": "",
                    "message": f"nothing generated in {out_dir.relative_to(self.model_dir).as_posix()} yet; run Generate first"}
        if not self._job_lock.acquire(blocking=False):
            raise ApiError(409, "busy", "another generate, build or run is in progress")
        try:
            argv = self._wf_argv(command, str(out_dir), *extra)
            result = self._run_tool(argv, timeout_s)
        except OSError as exc:
            return {"available": True, "exit_code": None, "stdout_tail": "", "stderr_tail": "",
                    "message": f"could not start `wf {command}`: {exc}"}
        finally:
            self._job_lock.release()
        result["available"] = True
        result["command"] = " ".join(["wf", command, out_dir.relative_to(self.model_dir).as_posix(), *extra])
        result["deployment"] = deployment
        return result

    def build(self, body: dict) -> dict:
        extra = ["--strict"] if body.get("strict") else []
        result = self._job("build", body, extra, BUILD_TIMEOUT_S)
        result.pop("_scan", None)
        return result

    def run(self, body: dict) -> dict:
        duration = body.get("duration_ms")
        extra = ["--json"]
        timeout_s = float(RUN_TIMEOUT_MARGIN_S + RUN_MAX_DURATION_MS // 1000)
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, int) or not 0 <= duration <= RUN_MAX_DURATION_MS:
                raise ApiError(400, "bad_request", f"'duration_ms' must be an integer from 0 to {RUN_MAX_DURATION_MS}")
            extra = ["--duration-ms", str(duration), "--json"]
            if duration:
                timeout_s = duration / 1000.0 + RUN_TIMEOUT_MARGIN_S
        result = self._job("run", body, extra, timeout_s)
        scan = result.pop("_scan", "")
        report = extract_report(scan)
        if report is not None:
            result["report"] = report
        return result

    def test(self, body: dict) -> dict:
        """`wf test OUT --json`: build, component tests and the system run in one step."""
        extra = ["--json"] + (["--strict"] if body.get("strict") else [])
        result = self._job("test", body, extra, TEST_TIMEOUT_S)
        scan = result.pop("_scan", "")
        report = extract_report(scan)
        if report is not None:
            result["report"] = report
        return result

    def output_state(self, deployment: str | None) -> dict:
        """Whether a deployment has been generated and whether that output matches the saved model."""
        dep = self._deployment_id({"deployment": deployment})
        out_dir = self._out_dir({}, dep)
        state = {"deployment": dep, "out": out_dir.relative_to(self.model_dir).as_posix(),
                 "user_dir": self.user_root.relative_to(self.model_dir).as_posix(),
                 "generated": False, "stale": False, "built": False}
        try:
            manifest = parse_json((out_dir / "wf-manifest.json").read_bytes())
        except (OSError, ValueError, UnicodeDecodeError):
            return state
        if not isinstance(manifest, dict):
            return state
        state["generated"] = True
        state["built"] = (out_dir / "build").is_dir()
        state["generated_model_digest"] = manifest.get("model_digest")
        model, _diags, _sha = self._read_model_file()
        if model is not None:
            # DEMO-AUDIT: the manifest holds the digest of the model the compiler worked on, which is
            # lowered (wf.model.load_model: request/reply, operations, stream and time properties).
            # Compare like with like, or a model with such interfaces always reads as stale.
            from .lower import lower_model
            lowered = lower_model(copy.deepcopy(model), Diagnostics())
            state["model_digest"] = model_digest(lowered if lowered is not None else model)
            state["stale"] = state["model_digest"] != manifest.get("model_digest")
        return state

    # ------------------------------------------------------------------ agent layer (optional)

    # The agent layer (wf.agent) is imported only inside these methods and only after the user has switched it
    # on. Each UI action maps to one fixed kernel tool; the browser never names a tool.

    def agent_status(self) -> dict:
        provider = os.environ.get("WF_AGENT_PROVIDER", "").strip().lower()
        if provider in ("", "off", "none"):
            provider = None
        return {"enabled": self.ai_enabled, "provider": provider, "model": os.environ.get("WF_AGENT_MODEL") or None}

    def _agent_on(self) -> None:
        if not self.ai_enabled:
            raise ApiError(409, "agent_off", "the agent layer is off; switch AI on in the toolbar first")

    def _agent_kernels(self):
        """(kernel for the Studio's own buttons, kernel for the assistant). Only the first can apply."""
        self._agent_on()
        if self._kernel is None:
            from wf.agent.tools import ManifestError, ToolKernel
            common = {"pack_dirs": self.pack_dirs or None, "library_dirs": [self.library_dir]}
            try:
                self._kernel = (
                    ToolKernel(self.model_path, allow_apply=True, approval_source="studio", caller="studio", **common),
                    ToolKernel(self.model_path, caller="assistant", **common))
            except ManifestError as exc:
                raise ApiError(409, "agent_unavailable", str(exc)) from None
        return self._kernel

    def _agent_call(self, tool: str, args: dict) -> dict:
        self._agent_on()   # before any import of wf.agent
        from wf.agent.tools import ToolError
        kernel, _assistant = self._agent_kernels()
        try:
            return kernel.call(tool, args, caller="studio")
        except ToolError as exc:
            status = 404 if exc.code == "not_found" else 400 if exc.code == "invalid_input" else 409
            raise ApiError(status, f"agent_{exc.code}", exc.message) from None

    def agent_switch(self, body: dict) -> dict:
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise ApiError(400, "bad_request", "'enabled' must be true or false")
        self.ai_enabled = enabled
        self._kernel = None
        if enabled:
            try:
                self._agent_kernels()          # load the layer now so a problem shows at the switch, not later
            except ApiError:
                self.ai_enabled = False
                raise
        return self.agent_status()

    def _finding_fix(self, finding: dict, deployment: str) -> dict | None:
        """A fix the typed propose tools can express for one finding; None when there is none."""
        rule, subject = finding.get("rule_id"), str(finding.get("subject", ""))
        evidence = finding.get("evidence") if isinstance(finding.get("evidence"), dict) else {}
        if not subject.startswith("connection:"):
            return None
        conn = subject.split(":", 1)[1]
        if not ID_RE.match(conn):
            return None
        if rule == "A-ARCH-03":
            return {"label": "Propose a 5 ms deadline", "action": "set_deadline",
                    "args": {"connection": conn, "deadline_us": 5000}}
        if rule == "A-ARCH-04" and isinstance(evidence.get("needed"), int):
            return {"label": f"Propose queue depth {evidence['needed']}", "action": "set_queue_depth",
                    "args": {"connection": conn, "queue_depth": evidence["needed"]}}
        if rule == "A-ARCH-01":
            try:
                options = self._agent_call("list_transports", {"deployment": deployment, "connection": conn})
            except ApiError:
                return None
            pick = next((c["id"] for c in options.get("candidates", []) if c.get("valid") and c["id"] != "rpmsg"), None)
            if pick:
                return {"label": f"Propose rebinding to {pick}", "action": "rebind",
                        "args": {"deployment": deployment, "connection": conn, "transport": pick}}
        return None

    def agent_checks(self, body: dict) -> dict:
        deployment = self._deployment_id(body)
        report = self._agent_call("run_checks", {"deployment": deployment, "scope": "all", "limit": 200})
        findings = []
        for finding in report.get("findings", []):
            item = {key: finding.get(key) for key in ("rule_id", "severity", "subject", "message", "suggestion")}
            evidence = finding.get("evidence")
            item["evidence"] = json.dumps(evidence, ensure_ascii=False)[:600] if evidence else ""
            item["fix"] = self._finding_fix(finding, deployment)
            findings.append(item)
        scan = report.get("code_scan") if isinstance(report.get("code_scan"), dict) else {}
        notes = [f"user code: {scan.get('files', 0)} file(s), {scan.get('functions', 0)} function(s) scanned"
                 if scan.get("user_dir_exists") else "user code: no user directory yet (Generate creates the skeletons)",
                 f"cppcheck: {scan.get('cppcheck', 'not run')}"]
        return {"deployment": deployment, "findings": findings, "counts": report.get("summary", {}),
                "total": report.get("total", len(findings)), "compiler": report.get("compiler", {}), "notes": notes}

    def agent_explain(self, body: dict) -> dict:
        rule = body.get("rule_id")
        if not isinstance(rule, str) or not re.fullmatch(r"[A-Z]-[A-Z]+-[0-9]{2}", rule):
            raise ApiError(400, "bad_request", "'rule_id' must look like E-LINK-01 or A-ARCH-03")
        try:
            row = self._agent_call("explain_rule", {"rule_id": rule})
        except ApiError as exc:
            if exc.status == 404:
                return {"rule_id": rule, "found": False, "text": f"No description is recorded for {rule}.", "fields": {}}
            raise
        fields = {key: str(row[key]) for key in ("source", "severity", "title", "rationale", "fix") if row.get(key)}
        return {"rule_id": rule, "found": True, "fields": fields,
                "text": f"{rule}: {fields.get('title') or fields.get('rationale', '')}"}

    @staticmethod
    def _proposal_card(proposal: dict, current_digest: str | None = None) -> dict:
        card = {key: proposal.get(key) for key in ("id", "kind", "status", "target", "revision", "created", "caller")}
        ops = proposal.get("operations", [])
        card["operations"] = [{"op": o.get("op"), "args": o.get("args", {}), "notes": o.get("notes", [])}
                              if isinstance(o, dict) else {"op": str(o)} for o in ops]
        card["summary"] = "; ".join(
            f"{o['op']}({', '.join(f'{k}={v}' for k, v in list(o.get('args', {}).items())[:4])})" for o in card["operations"])[:300]
        card["diff"] = str(proposal.get("diff", ""))[:60000]
        before, after = proposal.get("diagnostics_before", []), proposal.get("diagnostics_after", [])
        count = lambda diags, sev: sum(1 for d in diags if isinstance(d, dict) and d.get("severity") == sev)  # noqa: E731
        card["before"] = {sev: count(before, sev) for sev in ("error", "warning", "info")}
        card["after"] = {sev: count(after, sev) for sev in ("error", "warning", "info")}
        card["new_diagnostics"] = proposal.get("new_diagnostics", [])[:50]
        card["resolved_diagnostics"] = proposal.get("resolved_diagnostics", [])[:50]
        new_errors = proposal.get("new_errors", [])
        card["new_errors"] = len(new_errors) if isinstance(new_errors, list) else int(new_errors or 0)
        # Rule A-CODE-11: a context change that makes callbacks sharing user state run concurrently. The card
        # carries the list and the warning so the Studio can show them and ask for an explicit acknowledgement.
        shared = proposal.get("shared_state")
        if isinstance(shared, list) and shared:
            card["shared_state"] = [s for s in shared if isinstance(s, dict)][:50]
            card["needs_acknowledgement"] = proposal.get("needs_acknowledgement", "shared_state")
            card["warning"] = next((n for o in card["operations"] for n in o.get("notes", [])
                                    if isinstance(n, str) and n.startswith("WARNING")), None)
        try:        # AGENT-SEC hook (WF-SEC-06): what a person approves when clicking Apply
            from wf.agent.approvals import content_sha256
            # A stored proposal (it has created_by) is hashed here; a tool result carries the kernel's hash.
            card["content_sha256"] = (proposal["content_sha256"] if "created_by" not in proposal
                                      and isinstance(proposal.get("content_sha256"), str) else content_sha256(proposal))
        except Exception:  # noqa: BLE001
            pass
        card["stale"] = bool(current_digest and proposal.get("status") == "pending" and proposal.get("kind") == "model_edit"
                             and proposal.get("base_model_digest") != current_digest)
        return card

    def _current_digest(self) -> str | None:
        model, _diags, _sha = self._read_model_file()
        return model_digest(model) if model is not None else None

    _PROPOSE_ACTIONS = {
        # UI action -> (kernel tool, {body argument: tool argument})
        "set_deadline": ("set_connection_qos", {"connection": "connection_id", "deadline_us": "deadline_us"}),
        "set_queue_depth": ("set_connection_qos", {"connection": "connection_id", "queue_depth": "queue_depth"}),
        "rebind": ("bind_transport", {"deployment": "deployment", "connection": "connection_id", "transport": "transport"}),
        "place": ("place_instance", {"deployment": "deployment", "instance": "instance_id", "domain": "domain",
                                     "implementation": "implementation"}),
    }

    def agent_propose(self, body: dict) -> dict:
        action, args = body.get("action"), body.get("args")
        mapping = self._PROPOSE_ACTIONS.get(action) if isinstance(action, str) else None
        if mapping is None or not isinstance(args, dict):
            raise ApiError(400, "bad_request", "'action' must be one of: " + ", ".join(sorted(self._PROPOSE_ACTIONS)))
        tool, names = mapping
        if set(args) != set(names):
            raise ApiError(400, "bad_request", f"'{action}' takes exactly: {', '.join(sorted(names))}")
        proposal = self._agent_call(tool, {names[key]: value for key, value in args.items()})
        return {"proposal": self._proposal_card(proposal, self._current_digest())}

    def _proposal_id(self, body: dict) -> str:
        pid = body.get("id")
        if not isinstance(pid, str) or not re.fullmatch(r"p[0-9a-f]{6,40}", pid):
            raise ApiError(400, "bad_request", "'id' must be a proposal id")
        return pid

    def _load_proposal(self, pid: str) -> dict:
        self._agent_on()   # before any import of wf.agent
        from wf.agent.proposals import OpError
        kernel, _assistant = self._agent_kernels()
        try:
            return kernel.proposals.load(pid)
        except OpError as exc:
            raise ApiError(404, "not_found", exc.message) from None
        except (OSError, ValueError):
            raise ApiError(409, "bad_proposal", "the proposal file cannot be read") from None

    def agent_proposals(self, body: dict) -> dict:
        """Stored proposals (from the Studio, `wf agent call` or an MCP client) and the tail of the audit log."""
        kernel, _assistant = self._agent_kernels()
        digest = self._current_digest()
        cards = []
        for entry in kernel.proposals.list():
            try:
                card = self._proposal_card(kernel.proposals.load(entry["id"]), digest)
            except Exception:  # noqa: BLE001 - one unreadable file must not hide the others
                continue
            card.pop("diff", None)
            cards.append(card)
        cards.sort(key=lambda c: (c["status"] != "pending", c["id"]))
        audit = []
        try:
            lines = kernel.project.audit_path.read_text(encoding="utf-8").splitlines()[-40:]
        except OSError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                audit.append({key: row.get(key) for key in ("ts", "tool", "effect", "caller", "ok", "error_code",
                                                            "proposal_id", "approved_by", "approval_source", "duration_ms")
                              if row.get(key) is not None})
        return {"proposals": cards, "audit": audit[::-1], "audit_path": ".wf/audit.jsonl"}

    def agent_proposal(self, body: dict) -> dict:
        return {"proposal": self._proposal_card(self._load_proposal(self._proposal_id(body)), self._current_digest())}

    def _agent_grant(self, pid: str, approved_by: str, expected: str | None) -> None:
        """Record the Studio user's approval of proposal ``pid`` (WF-SEC-06). Raises ``ApiError``."""
        from wf.agent import approvals
        from wf.agent.project import PathRejected
        kernel, _assistant = self._agent_kernels()
        try:
            proposal = self._load_proposal(pid)
        except ApiError as exc:
            raise ApiError(exc.status, f"agent_{exc.code}", exc.message) from None
        try:
            approvals.grant(kernel.project, proposal, approved_by, "studio", expected)
        except approvals.ApprovalError as exc:
            raise ApiError(409, f"agent_{exc.code}", exc.message) from None
        except (OSError, PathRejected) as exc:
            raise ApiError(409, "agent_approval_failed", f"the approval could not be recorded: {exc}") from None

    def agent_apply(self, body: dict) -> dict:
        """Apply one proposal. The click in the Studio is the approval: it must arrive as approved=true."""
        pid = self._proposal_id(body)
        self._agent_on()
        if body.get("approved") is not True:
            raise ApiError(400, "not_approved", "applying a proposal needs an explicit 'approved': true from the user")
        accept = body.get("accept_shared_state", False)
        if not isinstance(accept, bool):
            raise ApiError(400, "bad_request", "'accept_shared_state' must be true or false")
        expected = body.get("content_sha256")
        if expected is not None and (not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise ApiError(400, "bad_request", "'content_sha256' must be the sha256 shown on the proposal card")
        args = {"id": pid, "approved_by": "studio user"}
        if accept:
            # The user ticked "I have made this state safe or accept the risk" for a proposal that needs it.
            args["accept_shared_state"] = True
        with self._save_lock:
            try:
                # AGENT-SEC hook (WF-SEC-06): the click is recorded as a human approval bound to the proposal
                # content (exactly the content the card showed when the browser sends content_sha256); the
                # kernel refuses to apply without it.
                self._agent_grant(pid, args["approved_by"], expected)
                result = self._agent_call("apply_proposal", args)
            except ApiError as exc:
                if exc.status == 400:
                    raise
                return {"applied": False, "message": exc.message, "code": exc.code}
        return {"applied": True, "id": pid, "backup": result.get("backup"), "approved_by": result.get("approved_by"),
                "model_sha256": self.status()["model_sha256"]}

    def agent_discard(self, body: dict) -> dict:
        """Remove a proposal that was not applied. The model is not touched."""
        pid = self._proposal_id(body)
        proposal = self._load_proposal(pid)
        if proposal.get("status") == "applied":
            raise ApiError(409, "already_applied", "an applied proposal is kept as a record")
        kernel, _assistant = self._agent_kernels()
        path = kernel.project.proposals_dir / f"{pid}.json"
        if path.is_symlink() or path.parent.resolve() != (self.model_dir / ".wf" / "proposals").resolve():
            raise ApiError(403, "forbidden_path", "the proposal store is not inside the project")
        path.unlink(missing_ok=True)
        try:        # keep the audit trail complete; the kernel has no discard tool of its own
            kernel._audit("discard_proposal", "propose", "studio", {"id": pid}, {"id": pid, "status": "discarded"}, None,
                          time.monotonic())
        except Exception:  # noqa: BLE001
            pass
        return {"discarded": True, "id": pid}

    def agent_ask(self, body: dict) -> dict:
        question = body.get("question")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            raise ApiError(400, "bad_request", "'question' must be a text of at most 4000 characters")
        deployment = body.get("deployment")
        if deployment is not None and (not isinstance(deployment, str) or not ID_RE.match(deployment)):
            raise ApiError(400, "bad_request", "'deployment' must be a deployment id")
        _kernel, assistant_kernel = self._agent_kernels()
        from wf.agent import assistant
        from wf.agent.providers import ProviderError
        from wf.agent.tools import ToolError
        status = self.agent_status()
        try:
            reply = assistant.ask(self.model_path, question, deployment, kernel=assistant_kernel)
        except (ProviderError, ToolError) as exc:
            return {"answer": f"The assistant could not answer: {exc}", "mode": "error", "provider": status["provider"],
                    "proposals": [], "usage": {}}
        note = ""
        if reply.get("mode") == "off":
            note = ("The language model is off. Deterministic answers only: ask 'validate', 'checks', 'summary' or "
                    "'explain E-LINK-01'. To enable free-form questions, set WF_AGENT_PROVIDER (and the provider's key) "
                    "in the environment before starting `wf studio`.")
        elif reply.get("mode") == "deterministic":
            note = "Answered by the deterministic tools; no language model was contacted."
        return {"answer": str(reply.get("answer", "")), "mode": reply.get("mode"), "provider": status["provider"],
                "note": note, "ok": reply.get("ok"), "proposals": list(reply.get("pending_proposals", [])),
                "usage": reply.get("usage", {}), "budgets": assistant.Budgets.from_env().to_dict(),
                "stopped": reply.get("stopped"),
                "tool_calls": [{"tool": c.get("tool"), "ok": c.get("ok")} for c in reply.get("tool_calls", [])][:40]}

    def agent_draft(self, body: dict) -> dict:
        """Draft a NEW model from prose with the configured provider; never touches the open model."""
        description = body.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > 4000:
            raise ApiError(400, "bad_request", "'description' must be a text of at most 4000 characters")
        self._agent_on()
        if self.agent_status()["provider"] is None:
            return {"created": False, "provider": None, "diagnostics": [],
                    "message": "No language model is configured (WF_AGENT_PROVIDER is not set), so nothing was drafted. "
                               "Use the template suggestion instead: it picks the closest template by keywords."}
        from wf.agent import assistant
        from wf.agent.providers import ProviderError
        with self._save_lock:
            target = self._new_target(body.get("name"))
            if target.exists() or (target.parent.exists() and target != self.model_path and any(target.parent.iterdir())):
                raise ApiError(409, "exists", f"{target.parent} already exists; nothing was written")
            made_dir = not target.parent.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                result = assistant.draft(description, target, pack_dirs=self.pack_dirs or None,
                                         catalogue_paths=[self.model_path] if self.model_path.is_file() else None)
            except (assistant.DraftError, ProviderError) as exc:
                if made_dir and not any(target.parent.iterdir()):
                    target.parent.rmdir()
                return {"created": False, "provider": self.agent_status()["provider"], "diagnostics": [],
                        "message": f"Nothing was drafted: {exc}"}
            self._bind(target)
            drafted = self._read_model_file()[0]
            seeded = self._seed_user_logic(drafted) if isinstance(drafted, dict) else []
        return {"created": True, "model_path": str(self.model_path), "ok": result.get("ok"), "seeded": seeded,
                "diagnostics": result.get("diagnostics", []), "counts": result.get("counts", {}),
                "notes": [str(n)[:300] for n in result.get("notes", [])][:30], "provider": result.get("provider"),
                "missing": result.get("missing", []), "unknown_component_ids": result.get("unknown_component_ids", []),
                "message": "This is a draft: review it before relying on it."}

    # ------------------------------------------------------------------ templates

    # ---- reference user logic -----------------------------------------------------------
    @staticmethod
    def _component_shape(comp: dict):
        """What user code depends on: ports, properties and the hooks of every implementation."""
        try:
            return (comp["id"],
                    sorted((p["id"], p["direction"], p["interface"]) for p in comp.get("ports", [])),
                    sorted((p["id"], p["type"], p.get("access", "readwrite")) for p in comp.get("properties", [])),
                    sorted((i["id"], i.get("language", ""),
                            tuple(sorted(c["id"] for c in i.get("contexts", []))),
                            tuple(sorted(t["id"] for t in i.get("timers", []))),
                            tuple(sorted(h["port"] for h in i.get("handlers", []))))
                           for i in comp.get("implementations", [])))
        except (KeyError, TypeError):
            return None

    def _reference_logic(self) -> dict:
        """Component id -> [(shape, directory, source label)] for every reference user-logic directory shipped
        with the library (library/user/<Component>) and with the templates (library/templates/user/<id>/<Component>,
        or examples/<name>/user/<Component> for a template that points at an example)."""
        found: dict[str, list] = {}
        for entry in self._library()[0]:
            comp = entry["component"]
            folder = self.library_dir.parent / "user" / str(comp.get("id"))
            if folder.is_dir() and not folder.is_symlink():
                found.setdefault(comp["id"], []).append((self._component_shape(comp), folder, f"library component {comp['id']}"))
        for entry in self._templates()[0]:
            for comp in entry["model"]["components"]:
                root = (self.examples_dir / entry["example"] / "user" if entry.get("example")
                        else self.templates_dir / "user" / entry["id"])
                folder = root / str(comp.get("id"))
                if folder.is_dir() and not folder.is_symlink():
                    found.setdefault(comp["id"], []).append((self._component_shape(comp), folder, f"template {entry['id']}"))
        return found

    def _seed_user_logic(self, model: dict) -> list[dict]:
        """Copy shipped reference logic for components that have no user code yet. A component qualifies when
        its definition has the same ports, properties and hooks as the shipped one. A user directory that
        already holds any file is left alone, and no existing file is ever overwritten."""
        seeded: list[dict] = []
        try:
            reference = self._reference_logic()
            if not reference or self.user_root.is_symlink() or self.model_dir.is_symlink():
                return seeded
            for comp in model.get("components", []):
                if not isinstance(comp, dict) or not NAME_RE.match(str(comp.get("id", ""))):
                    continue
                shape = self._component_shape(comp)
                match = next((item for item in reference.get(comp["id"], []) if item[0] is not None and item[0] == shape), None)
                if match is None:
                    continue
                target = self.user_root / comp["id"]
                if target.is_symlink() or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
                    continue
                files = []
                for src in sorted(match[1].iterdir()):
                    if src.is_symlink() or not src.is_file() or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", src.name):
                        continue
                    target.mkdir(parents=True, exist_ok=True)
                    try:
                        fd = os.open(target / src.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                    except FileExistsError:
                        continue
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(src.read_bytes())
                    files.append(src.name)
                if files:
                    seeded.append({"component": comp["id"], "source": match[2], "files": files,
                                   "dir": target.relative_to(self.model_dir).as_posix()})
        except OSError as exc:
            seeded.append({"component": "", "source": "", "files": [], "error": f"reference logic not copied: {exc.strerror or exc}"})
        return seeded

    def _templates(self) -> tuple[list[dict], list[dict]]:
        """Starter models under library/templates: {id, title, description, thumbnail, keywords, model}."""
        entries, problems = [], []
        if not self.templates_dir.is_dir():
            return entries, problems
        for path in sorted(self.templates_dir.glob("*.json")):
            try:
                doc = parse_json(path.read_bytes())
                example = doc.get("example") if isinstance(doc, dict) else None
                if example is not None:
                    # A template may point at an example of this checkout (examples/<name>/model.json with its
                    # user code) instead of carrying a copy. It is offered only while that example exists.
                    if not isinstance(example, str) or not NAME_RE.match(example):
                        raise ValueError("'example' must be the name of a directory under examples/")
                    source = self.examples_dir / example / "model.json"
                    if not source.is_file() or source.is_symlink():
                        continue
                    doc = {**doc, "model": parse_json(source.read_bytes())}
                if not isinstance(doc, dict) or not isinstance(doc.get("model"), dict):
                    raise ValueError("a template is an object with a 'model' or an 'example'")
                diags = Diagnostics()
                validate_model_schema(doc["model"], diags)
                if diags.has_errors:
                    first = next(d for d in diags.to_list() if d["severity"] == "error")
                    raise ValueError(f"{first['path']}: {first['message'][:200]}")
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                problems.append({"file": path.name, "message": str(exc)})
                continue
            model = doc["model"]
            thumb = doc.get("thumbnail") if isinstance(doc.get("thumbnail"), dict) else {}
            entries.append({
                "id": str(doc.get("id") or path.stem)[:64], "file": path.name,
                "title": str(doc.get("title", model.get("id", path.stem)))[:120],
                "description": str(doc.get("description", model.get("description", "")))[:800],
                "thumbnail": {"domains": [str(d) for d in thumb.get("domains", []) if d in ("linux", "rtos", "fpga", "baremetal")],
                              "chain": [str(c)[:40] for c in thumb.get("chain", [])][:12] if isinstance(thumb.get("chain", []), list) else []},
                "keywords": [str(k)[:32].lower() for k in doc.get("keywords", [])][:24] if isinstance(doc.get("keywords", []), list) else [],
                "counts": {"components": len(model["components"]), "instances": len(model["assembly"]["instances"]),
                           "connections": len(model["assembly"]["connections"]), "deployments": len(model["deployments"])},
                "deployments": [{"id": d["id"], "board": d["board"]} for d in model["deployments"]],
                "example": example, "model": model})
        return entries, problems

    def templates(self) -> dict:
        entries, problems = self._templates()
        return {"templates": entries, "errors": problems}

    def suggest_template(self, body: dict) -> dict:
        """Pick the closest template for a prose description by keyword overlap. No language model."""
        text = body.get("description")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ApiError(400, "bad_request", "'description' must be a short text")
        words = set(re.findall(r"[a-z0-9]+", text.lower()))
        scored = []
        for entry in self._templates()[0]:
            hits = sorted(k for k in entry["keywords"] if set(k.split()) <= words)
            scored.append((len(hits), entry, hits))
        scored.sort(key=lambda item: -item[0])
        if not scored:
            return {"method": "keywords", "template": None, "matched": [], "ranking": []}
        best = scored[0]
        return {"method": "keywords", "template": best[1]["id"] if best[0] else None, "matched": best[2],
                "ranking": [{"template": e["id"], "title": e["title"], "score": n, "matched": hits} for n, e, hits in scored]}

    def _new_target(self, name) -> Path:
        """Where a new model goes: the bound path if it is still free, else a named sibling project directory."""
        if not self.model_path.exists():
            return self.model_path
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise ApiError(400, "bad_request", "'name' must be a new project directory name (letters, digits, '_' and '-')")
        return self.model_dir.parent / name / "model.json"

    def _create_model(self, model: dict, name) -> dict:
        checked, diags = self._validate_candidate(model)
        if checked is None:
            return {"created": False, "diagnostics": diags.to_list(), "message": "the model does not pass schema validation"}
        with self._save_lock:
            target = self._new_target(name)
            if target.exists() or target.is_symlink():
                raise ApiError(409, "exists", f"{target} already exists; nothing was written")
            if target.parent.is_symlink():
                raise ApiError(403, "forbidden_path", "the project directory is a symbolic link")
            if target != self.model_path and target.parent.exists() and any(target.parent.iterdir()):
                raise ApiError(409, "exists", f"directory {target.parent} already exists and is not empty")
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(format_model(model).encode("utf-8"))
            except OSError as exc:
                raise ApiError(409, "not_created", f"cannot create {target}: {exc.strerror or exc}") from None
            self._bind(target)
            seeded = self._seed_user_logic(model)
        return {"created": True, "model_path": str(self.model_path), "diagnostics": diags.to_list(),
                "counts": _counts(diags.to_list()), "seeded": seeded}

    def new_model(self, body: dict) -> dict:
        """Create a model file from a template and make it the model of this session."""
        wanted = body.get("template")
        entry = next((e for e in self._templates()[0] if e["id"] == wanted), None)
        if entry is None:
            raise ApiError(404, "not_found", "no such template")
        result = self._create_model(copy.deepcopy(entry["model"]), body.get("name"))
        result["template"] = entry["id"]
        return result

    def read_file(self, raw_path: str) -> dict:
        path, rel = self._confined(raw_path)
        if not path.is_file():
            raise ApiError(404, "not_found", "no such file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError:
            raise ApiError(403, "forbidden_path", "the file cannot be opened") from None
        with os.fdopen(fd, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            data = handle.read(MAX_FILE_BYTES)
        binary = b"\x00" in data
        return {"path": rel, "size": size, "truncated": size > len(data), "binary": binary,
                "content": "" if binary else data.decode("utf-8", errors="replace")}

    def tree(self, raw_root: str | None) -> dict:
        """Regular files under out/ and user/ (or one sub-directory of them); symlinks are skipped."""
        roots = []
        if raw_root:
            roots.append(self._confined(raw_root, must_exist=False)[0])
        else:
            roots += [self.out_root, self.user_root]
        files, truncated = [], False
        for root in roots:
            if root.is_symlink() or not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
                for name in sorted(filenames):
                    full = Path(dirpath) / name
                    if full.is_symlink() or not full.is_file():
                        continue
                    if len(files) >= MAX_TREE_ENTRIES:
                        truncated = True
                        break
                    files.append({"path": full.relative_to(self.model_dir).as_posix(), "size": full.stat().st_size})
                if truncated:
                    break
        return {"files": files, "truncated": truncated}


def extract_report(stdout: str):
    """The JSON report of `wf run --json`, or the WF_RESULT lines of the processes as a fallback."""
    text = stdout.strip()
    if not text:
        return None
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole
    except ValueError:
        pass
    results = []
    last_object = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("WF_RESULT "):
            try:
                results.append(json.loads(line[len("WF_RESULT "):]))
            except ValueError:
                continue
        elif line.startswith("{") and line.endswith("}"):
            try:
                candidate = json.loads(line)
                if isinstance(candidate, dict):
                    last_object = candidate
            except ValueError:
                continue
    if last_object is not None:
        return last_object
    if results:
        return {"processes": results}
    return None


# ---------------------------------------------------------------------- HTTP

_STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2", ".map": "application/json",
                 ".txt": "text/plain; charset=utf-8"}
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
_NOT_BUILT = """<!doctype html><html lang="en"><meta charset="utf-8"><title>WaveForge Studio</title>
<body style="font-family: system-ui, sans-serif; margin: 3rem; max-width: 40rem">
<h1>WaveForge Studio</h1>
<p>The service is running, but the user interface has not been built: <code>studio/dist/index.html</code> is missing.</p>
<p>Build it once with <code>cd studio &amp;&amp; npm install &amp;&amp; npm run build</code>, then reload this page.</p>
<p>The JSON API is available under <code>/api/</code>.</p></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    server_version = "WaveForgeStudio/" + __version__
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    # --- plumbing ---------------------------------------------------------

    @property
    def service(self) -> StudioService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:  # noqa: D401 - quiet unless asked
        if getattr(self.server, "verbose", False):
            sys.stderr.write("studio: %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _error(self, status: int, code: str, message: str) -> None:
        self._json(status, {"error": {"code": code, "message": message}})

    def _host_allowed(self) -> bool:
        """DNS-rebinding guard: the Host header must name this machine's loopback (or the bind address)."""
        raw = self.headers.get("Host", "")
        if not raw or len(self.headers.get_all("Host", [])) != 1:
            return False
        host = raw.strip().lower()
        if host.startswith("["):
            end = host.find("]")
            if end < 0:
                return False
            name, rest = host[1:end], host[end + 1:]
        else:
            name, sep, port = host.partition(":")
            rest = sep + port
        if rest and not re.fullmatch(r":[0-9]{1,5}", rest):
            return False
        return name in self.server.allowed_hosts  # type: ignore[attr-defined]

    def _origin_allowed(self) -> bool:
        """A browser sends Origin on cross-origin (and on same-origin non-GET) requests; it must be us."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        parts = urlsplit(origin)
        return parts.scheme == "http" and parts.netloc.lower() == self.headers.get("Host", "").strip().lower()

    def _read_body(self) -> dict:
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "unsupported_media_type", "the request body must be application/json")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None or not raw_length.isdigit():
            self.close_connection = True
            raise ApiError(411, "length_required", "Content-Length is required")
        length = int(raw_length)
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise ApiError(413, "too_large", f"request body larger than {MAX_BODY_BYTES} bytes")
        data = self.rfile.read(length)
        if len(data) != length:
            self.close_connection = True
            raise ApiError(400, "bad_request", "incomplete request body")
        try:
            body = parse_json(data)
        except (ValueError, UnicodeDecodeError, RecursionError) as exc:
            raise ApiError(400, "bad_json", f"invalid JSON body: {exc}") from None
        if not isinstance(body, dict):
            raise ApiError(400, "bad_json", "the JSON body must be an object")
        return body

    # --- dispatch ---------------------------------------------------------

    def _dispatch(self) -> None:
        try:
            if not self._host_allowed():
                self.close_connection = True
                self._error(403, "forbidden_host", "requests must be addressed to localhost")
                return
            url = urlsplit(self.path)
            if url.path.startswith("/api/"):
                self._api(url)
            elif self.command in ("GET", "HEAD"):
                self._static(url.path)
            else:
                self.close_connection = True
                self._error(405, "method_not_allowed", "method not allowed")
        except ApiError as exc:
            self._error(exc.status, exc.code, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001 - last resort: never leak a traceback to the client
            self.close_connection = True
            self.log_error("internal error: %r", exc)
            try:
                self._error(500, "internal_error", f"internal error: {type(exc).__name__}")
            except OSError:
                pass

    def _api(self, url) -> None:
        if not self._origin_allowed():
            self.close_connection = True
            raise ApiError(403, "forbidden_origin", "cross-origin requests are not accepted")
        service = self.service
        route = (self.command, url.path)
        query = parse_qs(url.query, max_num_fields=8)
        if route == ("GET", "/api/session"):
            self._json(200, service.session())
            return
        if route == ("GET", "/api/status"):
            self._json(200, service.status())
            return
        if route == ("GET", "/api/file"):
            self._json(200, service.read_file(query.get("path", [""])[0]))
            return
        if route == ("GET", "/api/tree"):
            self._json(200, service.tree(query.get("root", [None])[0]))
            return
        if route == ("GET", "/api/templates"):
            self._json(200, service.templates())
            return
        if route == ("GET", "/api/output"):
            self._json(200, service.output_state(query.get("deployment", [None])[0]))
            return
        handlers = {
            ("PUT", "/api/model"): service.save_model,
            ("PUT", "/api/layout"): service.save_layout,
            ("POST", "/api/validate"): service.validate,
            ("POST", "/api/plan"): service.plan,
            ("POST", "/api/transports"): service.transports,
            ("POST", "/api/generate"): service.generate,
            ("POST", "/api/build"): service.build,
            ("POST", "/api/run"): service.run,
            ("POST", "/api/test"): service.test,
            ("POST", "/api/new"): service.new_model,
            ("POST", "/api/templates/suggest"): service.suggest_template,
            ("POST", "/api/agent/switch"): service.agent_switch,
            ("POST", "/api/agent/checks"): service.agent_checks,
            ("POST", "/api/agent/explain"): service.agent_explain,
            ("POST", "/api/agent/propose"): service.agent_propose,
            ("POST", "/api/agent/proposals"): service.agent_proposals,
            ("POST", "/api/agent/proposal"): service.agent_proposal,
            ("POST", "/api/agent/apply"): service.agent_apply,
            ("POST", "/api/agent/discard"): service.agent_discard,
            ("POST", "/api/agent/ask"): service.agent_ask,
            ("POST", "/api/agent/draft"): service.agent_draft,
        }
        handler = handlers.get(route)
        if handler is None:
            known = {path for _method, path in handlers} | {
                "/api/session", "/api/status", "/api/file", "/api/tree", "/api/templates", "/api/output"}
            self.close_connection = True
            if url.path in known:
                raise ApiError(405, "method_not_allowed", "method not allowed")
            raise ApiError(404, "not_found", "no such endpoint")
        token = self.headers.get("X-WF-Token", "")
        if not secrets.compare_digest(token.encode("utf-8"), service.token.encode("utf-8")):
            self.close_connection = True
            raise ApiError(403, "bad_token", "missing or wrong session token (X-WF-Token; see GET /api/session)")
        self._json(200, handler(self._read_body()))

    def _static(self, raw_path: str) -> None:
        dist = self.service.dist_dir
        index = dist / "index.html"
        rel = PurePosixPath(raw_path.lstrip("/") or "index.html")
        if ".." in rel.parts or "\x00" in raw_path or "\\" in raw_path:
            raise ApiError(403, "forbidden_path", "path traversal is not allowed")
        target = dist.joinpath(*rel.parts)
        if not index.is_file():
            self._send(200, _NOT_BUILT.encode("utf-8"), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            return
        if not target.is_file() or target.is_symlink():
            if rel.suffix:
                raise ApiError(404, "not_found", "no such file")
            target = index   # single-page application: unknown routes get the shell
        try:
            target.resolve().relative_to(dist)
        except ValueError:
            raise ApiError(403, "forbidden_path", "path escapes the UI directory") from None
        content_type = _STATIC_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] \
            or "application/octet-stream"
        headers = {"Cache-Control": "no-cache"}
        if target.suffix.lower() == ".html":
            headers["Content-Security-Policy"] = _CSP
            headers["X-Frame-Options"] = "DENY"
        self._send(200, target.read_bytes(), content_type, headers)

    do_GET = _dispatch
    do_HEAD = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_DELETE = _dispatch
    do_PATCH = _dispatch
    do_OPTIONS = _dispatch


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], service: StudioService, verbose: bool = False) -> None:
        import socket
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, _Handler)
        self.service = service
        self.verbose = verbose
        bind_host = address[0].lower()
        self.allowed_hosts = set(LOOPBACK_HOSTS)
        if bind_host not in ("", "0.0.0.0", "::"):
            self.allowed_hosts.add(bind_host)

    @property
    def url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        return f"http://[{host}]:{port}/" if ":" in host else f"http://{host}:{port}/"


def make_server(model_path: Path, host: str = "127.0.0.1", port: int = 8765, pack_dirs: list[Path] | None = None,
                dist_dir: Path | None = None, library_dir: Path | None = None, verbose: bool = False) -> StudioServer:
    """Create (but do not start) the Studio server; port 0 picks a free port."""
    service = StudioService(model_path, pack_dirs=pack_dirs, dist_dir=dist_dir, library_dir=library_dir)
    return StudioServer((host, port), service, verbose=verbose)


def is_loopback(host: str) -> bool:
    return host.lower() in LOOPBACK_HOSTS or host.startswith("127.")


__all__ = ["StudioService", "StudioServer", "make_server", "ApiError", "format_model", "parse_json",
           "extract_report", "is_loopback", "MAX_BODY_BYTES"]
