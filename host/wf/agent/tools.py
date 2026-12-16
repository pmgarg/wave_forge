"""The tool kernel: one set of typed tools behind three front ends.

Direct Python calls, the MCP server (``wf mcp``) and the built-in assistant (``wf agent ask``)
all go through ``ToolKernel.call``. Each tool has a name, a description, JSON Schemas for its
input and output, an effect class and a handler:

    read     reads project data
    compute  runs the compiler or the analysers
    propose  writes a proposal under .wf/proposals; never the model or a user file
    apply    changes the model or a user file; needs a human approval and allow_apply
    job      generates, builds or runs; needs allow_apply

There is no shell tool, no general file tool and no network tool. Every call is validated
against the input schema, bounded in time and output size, and recorded in
``<project>/.wf/audit.jsonl``. A pinned manifest of tool definitions is verified at start-up.
"""
from __future__ import annotations

import contextvars
import copy
import datetime
import hashlib
import importlib.util
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator

from wf import compiler
from wf.agent import audit as audit_log
from wf.agent import approvals, checks, runner
from wf.agent.catalogue import Catalogue
from wf.agent.project import (MAX_USER_FILE_BYTES, STATE_DIR_NAME, USER_FILE_SUFFIXES, PathRejected, Project,
                              canonical_json, digest, sha256_bytes)
from wf.agent.proposals import MODEL_OPERATIONS, OpError, ProposalStore, evaluate_transports
from wf.artifacts import GenerationConflict
from wf.diagnostics import Diagnostics
from wf.model import load_json, validate_model_schema
from wf.resolve import message_layout

HARD_RESULT_CAP = 20 * 1024          # bytes of JSON per tool result
MIN_RESULT_CAP = 1024
DEFAULT_TIMEOUT_S = 30
MANIFEST_PATH = Path(__file__).with_name("tools.manifest.json")
EFFECTS = ("read", "compute", "propose", "apply", "job")
SAFE_EFFECTS = ("read", "compute", "propose")
APPROVAL_SOURCES = ("cli", "studio")       # front ends where a person approves an apply or a job
RESERVED_KEYS = ("total", "offset", "truncated", "next_offset", "truncated_fields")


class ToolError(Exception):
    """A tool call failed in a way the caller can act on."""

    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **({"details": self.details} if self.details else {})}


class ManifestError(Exception):
    """The registered tool definitions do not match the pinned manifest."""


@dataclass(frozen=True)
class Tool:
    name: str
    effect: str
    description: str
    input_schema: dict
    output_schema: dict
    handler: object
    page_field: str | None = None
    elide_order: tuple = ()
    timeout_s: int = DEFAULT_TIMEOUT_S

    def fingerprint(self) -> str:
        return hashlib.sha256(canonical_json({
            "name": self.name, "effect": self.effect, "description": self.description,
            "input_schema": self.input_schema, "output_schema": self.output_schema}).encode("utf-8")).hexdigest()


_REGISTRY: dict[str, Tool] = {}

# -- schema helpers ----------------------------------------------------------
ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"}
ENDPOINT = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}\\.[A-Za-z][A-Za-z0-9_]{0,63}$",
            "description": "<instance>.<port>"}
PROPOSAL_ID = {"type": "string", "pattern": "^p[0-9a-f]{12}$"}
TRANSPORT = {"enum": ["direct", "local_queue", "shm_ring", "unix_socket", "rpmsg", "axi_lite", "axi_stream"]}
PAGING = {"offset": {"type": "integer", "minimum": 0, "maximum": 10000000,
                     "description": "First item (or character) to return; use next_offset from a truncated result."},
          "limit": {"type": "integer", "minimum": 1, "maximum": 100000,
                    "description": "Maximum items (or characters) to return."}}
EXTEND = {"proposal_id": {**PROPOSAL_ID, "description": "Extend this pending proposal instead of starting a new one."}}
DIAG_LIST = {"type": "array", "items": {"type": "object", "required": ["rule_id", "severity", "message"],
                                        "properties": {"rule_id": {"type": "string"}, "severity": {"type": "string"},
                                                       "path": {"type": "string"}, "message": {"type": "string"}}}}
PAGE_OUT = {"total": {"type": "integer"}, "offset": {"type": "integer"}, "truncated": {"type": "boolean"},
            "next_offset": {"type": "integer"}, "truncated_fields": {"type": "array", "items": {"type": "string"}}}


def _in(properties: dict, required: tuple = (), paging: bool = False) -> dict:
    props = dict(properties)
    if paging:
        props.update(PAGING)
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(required)}


def _out(properties: dict, required: tuple = ()) -> dict:
    return {"type": "object", "properties": {**properties, **PAGE_OUT}, "required": list(required)}


# What the proposal tools cover, stated once and shown wherever a model or a client reads about them, so that
# a request outside it is answered with "no tool does that" instead of a search for one.
EDIT_SCOPE = (
    "What the proposal tools can change: instances and their property overrides (add_instance, remove_instance, "
    "set_property); connections and their delivery settings (connect_ports, disconnect, set_connection_qos); "
    "placement and transport binding per deployment (place_instance, bind_transport); a new deployment "
    "(add_deployment); a component copied from the catalogue (add_component_from_library); the contexts of an "
    "implementation and which context runs each port handler and timer (add_context, set_handler_context, "
    "set_timer_context, remove_context); the C++ API and pmr arena of a language 'cpp' implementation "
    "(set_cpp_memory); and a user source file by patch (propose_user_patch). "
    "What they cannot change: messages, interfaces, the ports and property declarations of a component, timer "
    "periods and overrun policy, adding or removing timers, memory profile and language of an implementation, "
    "removing a component or a deployment, board packs, generated code, and anything outside this project. "
    "If a request needs one of these, say that no tool covers it and describe the manual edit; do not look "
    "for another tool."
)


# An instance override: scalar, string, sequence (list of scalars) or struct (object of scalars and strings).
# The compiler checks it against the property's declaration; the schema only bounds its size and shape.
PROPERTY_VALUE = {"anyOf": [
    {"type": ["number", "boolean", "null"]},
    {"type": "string", "maxLength": 255},
    {"type": "array", "maxItems": 256, "items": {"type": ["number", "boolean"]}},
    {"type": "object", "maxProperties": 32, "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"},
     "additionalProperties": {"anyOf": [{"type": ["number", "boolean"]}, {"type": "string", "maxLength": 255}]}},
]}

PROPOSAL_OUT = _out({
    "id": PROPOSAL_ID, "kind": {"enum": ["model_edit", "user_patch"]}, "target": {"type": "string"},
    "base_model_digest": {"type": "string"},
    "operations": {"type": "array", "items": {"type": "object", "required": ["op", "args"]}},
    "resulting_model": {"type": "object"}, "resulting_content": {"type": "string"},
    "diff": {"type": "string"}, "diagnostics_before": DIAG_LIST, "diagnostics_after": DIAG_LIST,
    "new_diagnostics": DIAG_LIST, "resolved_diagnostics": DIAG_LIST, "new_errors": DIAG_LIST,
    "status": {"enum": ["pending", "applied", "stale"]}, "ok": {"type": "boolean"}, "revision": {"type": "integer"},
    "shared_state": {"type": "array", "items": {"type": "object", "required": ["rule_id", "message"]},
                     "description": "A-CODE-11: user state that callbacks moved onto different contexts share; "
                                    "they will run concurrently. Applying needs an explicit acknowledgement."},
    "needs_acknowledgement": {"enum": ["shared_state"]},
    "content_sha256": {"type": "string", "description": "What a person approves (WF-SEC-06): an approval is bound to "
                                                        "this hash and becomes stale when the proposal changes."},
}, ("id", "kind", "base_model_digest", "operations", "diff", "new_errors", "status", "ok"))
PROPOSAL_ELIDE = ("resulting_model", "resulting_content", "diagnostics_before", "resolved_diagnostics",
                  "diagnostics_after", "new_diagnostics", "diff")


def tool(name: str, effect: str, description: str, input_schema: dict, output_schema: dict,
         page_field: str | None = None, elide_order: tuple = (), timeout_s: int = DEFAULT_TIMEOUT_S):
    def register(fn):
        assert effect in EFFECTS and name not in _REGISTRY
        _REGISTRY[name] = Tool(name, effect, description, input_schema, output_schema, fn, page_field,
                               elide_order, timeout_s)
        return fn
    return register


# ---------------------------------------------------------------------------
# Result bounding
# ---------------------------------------------------------------------------

def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _shrink(value, budget: int):
    """Largest prefix of a list or string whose JSON fits in ``budget`` bytes; returns (prefix, kept)."""
    lo, hi = 0, len(value)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _size(value[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return value[:lo], lo


def fit_result(result: dict, cap: int, page_field: str | None = None, offset: int = 0, limit: int | None = None,
               elide_order: tuple = ()) -> dict:
    """Page and, if needed, truncate a tool result so its JSON is at most ``cap`` bytes.

    The page field (a list or a string) is sliced by offset/limit. If the result is still too
    large, other oversized fields are cut first (in ``elide_order``, then largest first) and
    the page is shrunk to what fits. Truncation is always marked: ``truncated``,
    ``next_offset`` for the page and ``truncated_fields`` for everything else.
    """
    out = dict(result)
    paged = page_field is not None and isinstance(out.get(page_field), (list, str))
    if paged:
        full = out[page_field]
        total = len(full)
        start = min(offset, total)
        end = total if limit is None else min(total, start + limit)
        out[page_field] = full[start:end]
        out["total"], out["offset"] = total, start
        if end < total:
            out["truncated"], out["next_offset"] = True, end
    if _size(out) <= cap:
        return out

    labels: dict[str, str] = {}
    lengths = {k: len(v) for k, v in out.items() if isinstance(v, (list, str))}

    def shrink_field(key: str, budget: float) -> None:
        value = out[key]
        if isinstance(value, dict):
            out[key] = {"_truncated": True, "omitted_bytes": _size(value), "keys": sorted(map(str, value))[:40]}
            labels[key] = key
        else:
            out[key], kept = _shrink(value, max(int(budget), 2))
            unit = "characters" if isinstance(value, str) else "items"
            labels[key] = f"{key} ({kept} of {lengths[key]} {unit} kept)"

    def victims() -> list[str]:
        skip = page_field if paged else None
        rest = sorted((k for k in out if k not in elide_order and k not in RESERVED_KEYS and k != skip),
                      key=lambda k: -_size(out[k]))
        ordered = [k for k in elide_order if k in out and k != skip] + rest
        return [k for k in ordered if isinstance(out[k], (dict, list, str)) and _size(out[k]) > 200]

    for _ in range(48):
        overhead = _size({"truncated": True, "next_offset": 10 ** 9, "truncated_fields": list(labels.values())}) + 32
        target = cap - overhead
        if _size(out) <= target:
            break
        page_size = _size(out[page_field]) if paged else 0
        non_page = _size(out) - page_size
        queue = victims()
        if queue and (not paged or non_page > target * 0.6):
            goal = target * 0.6 if paged else target
            shrink_field(queue[0], goal - (non_page - _size(out[queue[0]])))
            continue
        if paged:
            before = len(out[page_field])
            out[page_field], kept = _shrink(out[page_field], max(target - non_page, 2))
            out["truncated"], out["next_offset"] = True, out["offset"] + kept
            if kept < before:
                continue
        if not queue:
            break
        shrink_field(queue[0], target - (_size(out) - _size(out[queue[0]])))
    if labels:
        out["truncated"] = True
        out["truncated_fields"] = list(labels.values())
    if _size(out) > cap:
        return {"truncated": True, "truncated_fields": ["*"],
                "error": f"result exceeds the {cap}-byte cap even after truncation; narrow the request"}
    return out


# ---------------------------------------------------------------------------
# Manifest (tool-definition tampering guard)
# ---------------------------------------------------------------------------

PINNED_MODULES = ("tools.py", "proposals.py", "project.py", "catalogue.py", "jsonfmt.py", "approvals.py", "audit.py",
                  "runner.py", "_sandbox_exec.py")


def module_digests() -> dict[str, str]:
    """sha256 of the source of the modules that hold the tool handlers (line endings normalised)."""
    here = Path(__file__).resolve().parent
    return {name: hashlib.sha256((here / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for name in PINNED_MODULES}


def build_manifest() -> dict:
    return {"manifest_version": 2,
            "note": "Pinned sha256 of each tool's definition (name, effect, description, input and output schema) "
                    "and of the source files that hold the handlers. Regenerate with `wf agent manifest --write` "
                    "after a reviewed change.",
            "tools": {name: {"effect": t.effect, "sha256": t.fingerprint()} for name, t in sorted(_REGISTRY.items())},
            "modules": module_digests()}


def load_manifest(path: Path | None = None) -> dict | None:
    path = Path(path or MANIFEST_PATH)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(path: Path | None = None) -> Path:
    path = Path(path or MANIFEST_PATH)
    path.write_text(json.dumps(build_manifest(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def verify_manifest(tools: list[Tool], manifest: dict | None) -> list[str]:
    """Problems found; an empty list means every tool definition and handler module matches its pin."""
    if manifest is None:
        return ["tool manifest not found"]
    pinned = manifest.get("tools", {})
    problems = []
    for t in tools:
        entry = pinned.get(t.name)
        if entry is None:
            problems.append(f"tool '{t.name}' is not in the manifest")
        elif entry.get("sha256") != t.fingerprint() or entry.get("effect") != t.effect:
            problems.append(f"tool '{t.name}' does not match its pinned definition")
    pinned_modules = manifest.get("modules")
    if not isinstance(pinned_modules, dict):
        problems.append("the manifest does not pin the handler modules (written by an older version)")
    else:
        for name, value in module_digests().items():
            if pinned_modules.get(name) != value:
                problems.append(f"handler module '{name}' differs from its pinned source")
    return problems


# ---------------------------------------------------------------------------
# Kernel
# ---------------------------------------------------------------------------

class ToolKernel:
    def __init__(self, model_path: str | Path, *, allow_apply: bool = False, read_only: bool = False,
                 allow_unpinned: bool = False, user_dir: str | Path | None = None,
                 pack_dirs: list[Path] | None = None, library_dirs: list[Path] | None = None,
                 caller: str = "python", manifest_path: Path | None = None, cppcheck: str = "auto",
                 max_result_bytes: int = HARD_RESULT_CAP, approval_source: str | None = None) -> None:
        """``allow_apply`` registers the apply and job tools. It is for front ends where a person gives the
        go-ahead, and must come with ``approval_source`` naming that front end: "cli" (`wf agent apply
        --approve`) or "studio" (a click in the Studio). The MCP server and the assistant never pass it."""
        if allow_apply and read_only:
            raise ValueError("allow_apply and read_only are mutually exclusive")
        if allow_apply and approval_source not in APPROVAL_SOURCES:
            raise ValueError("allow_apply needs approval_source='cli' or 'studio': apply and job tools are only "
                             "for front ends where a person approves each action")
        if approval_source is not None and not allow_apply:
            raise ValueError("approval_source is only meaningful together with allow_apply")
        self.approval_source = approval_source
        self.project = Project(model_path, user_dir, pack_dirs)
        self.library_dirs = library_dirs
        self.caller = caller
        self.cppcheck = cppcheck
        self.allow_apply = allow_apply
        self.read_only = read_only
        self.max_result_bytes = max(MIN_RESULT_CAP, min(int(max_result_bytes), HARD_RESULT_CAP))
        allowed = ("read", "compute") if read_only else SAFE_EFFECTS + (("apply", "job") if allow_apply else ())
        self.tools: dict[str, Tool] = {n: t for n, t in sorted(_REGISTRY.items()) if t.effect in allowed}
        self.manifest_problems = verify_manifest(list(self.tools.values()), load_manifest(manifest_path))
        if self.manifest_problems and not allow_unpinned:
            raise ManifestError("tool definitions do not match the pinned manifest: "
                                + "; ".join(self.manifest_problems[:5])
                                + " (review the change, then `wf agent manifest --write`, or pass --allow-unpinned)")
        self.proposals = ProposalStore(self.project, self.catalogue)
        self._validators: dict[str, Draft202012Validator] = {}
        self._audit_lock = threading.Lock()

    # -- helpers used by handlers ---------------------------------------------
    def catalogue(self, model: dict | None = None) -> Catalogue:
        if model is None:
            try:
                model = self.project.load_raw()
            except (OSError, ValueError):
                model = None
        return Catalogue(model, self.library_dirs, self.project.pack_dirs)

    def model(self) -> dict:
        try:
            return self.project.load_raw()
        except (OSError, ValueError) as exc:
            raise ToolError("invalid_model", f"cannot read the model: {exc}") from exc

    def out_dir(self, deployment: str) -> Path:
        return self.project.project_path(f"out/{deployment}")

    # -- public API -------------------------------------------------------------
    def list_tools(self, effects: tuple | None = None) -> list[Tool]:
        return [t for t in self.tools.values() if effects is None or t.effect in effects]

    def call(self, name: str, arguments: dict | None = None, *, caller: str | None = None,
             max_bytes: int | None = None, effects: tuple | None = None) -> dict:
        """Validate, run, bound and audit one tool call. Raises ``ToolError`` on failure."""
        started = time.monotonic()
        args = {} if arguments is None else arguments
        who = caller or self.caller
        tool_def = self.tools.get(name) if isinstance(name, str) else None
        effect = tool_def.effect if tool_def else "none"
        try:
            if tool_def is None:
                raise ToolError("unknown_tool", f"no tool named {str(name)[:80]!r} is available here")
            if effects is not None and tool_def.effect not in effects:
                raise ToolError("not_permitted", f"tool '{name}' ({tool_def.effect}) is not available to this caller")
            if not isinstance(args, dict):
                raise ToolError("invalid_input", "arguments must be a JSON object")
            validator = self._validators.get(name)
            if validator is None:
                validator = self._validators[name] = Draft202012Validator(tool_def.input_schema)
            errors = sorted(validator.iter_errors(args), key=lambda e: list(map(str, e.absolute_path)))
            if errors:
                raise ToolError("invalid_input", "; ".join(
                    f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message[:160]}" for e in errors[:3]))
            result = self._run(tool_def, args, who)
            cap = self.max_result_bytes if max_bytes is None else max(MIN_RESULT_CAP, min(int(max_bytes), self.max_result_bytes))
            bounded = fit_result(result, cap, tool_def.page_field, int(args.get("offset", 0) or 0),
                                 args.get("limit"), tool_def.elide_order)
        except ToolError as err:
            self._audit(name, effect, who, args, None, err, started)
            raise
        self._audit(name, effect, who, args, bounded, None, started)
        return bounded

    def call_safe(self, name: str, arguments: dict | None = None, **kwargs) -> dict:
        """Like ``call`` but returns ``{"ok": False, "error": {...}}`` instead of raising."""
        try:
            return {"ok": True, "result": self.call(name, arguments, **kwargs)}
        except ToolError as err:
            return {"ok": False, "error": err.to_dict()}

    # -- internals ----------------------------------------------------------------
    def _run(self, tool_def: Tool, args: dict, caller: str) -> dict:
        box: dict = {}

        def target() -> None:
            try:
                box["result"] = tool_def.handler(self, copy.deepcopy(args), caller)
            except ToolError as err:
                box["error"] = err
            except PathRejected as err:
                box["error"] = ToolError("path_rejected", str(err))
            except OpError as err:
                box["error"] = ToolError(err.code, err.message)
            except GenerationConflict as err:
                box["error"] = ToolError("conflict", str(err))
            except Exception as err:  # noqa: BLE001 - a tool bug must not take the front end down
                box["error"] = ToolError("internal", f"{type(err).__name__}: {str(err)[:300]}")

        ctx = contextvars.copy_context()     # an agent context (no approvals, WF-SEC-06) follows the call
        thread = threading.Thread(target=ctx.run, args=(target,), name=f"wf-tool-{tool_def.name}", daemon=True)
        thread.start()
        thread.join(tool_def.timeout_s)
        if thread.is_alive():
            raise ToolError("timeout", f"tool '{tool_def.name}' did not finish in {tool_def.timeout_s} s")
        if "error" in box:
            raise box["error"]
        result = box.get("result")
        if not isinstance(result, dict):
            raise ToolError("internal", "tool returned a non-object result")
        return result

    def _audit(self, name, effect, caller, args, result, error, started) -> None:
        try:
            args_digest = sha256_bytes(canonical_json(args).encode("utf-8"))
        except (TypeError, ValueError):
            args_digest = sha256_bytes(repr(args).encode("utf-8"))
        payload = result if error is None else error.to_dict()
        record = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "tool": str(name)[:80], "effect": effect, "caller": str(caller)[:80],
            "args_sha256": args_digest,
            "result_sha256": sha256_bytes(canonical_json(payload).encode("utf-8")),
            "ok": error is None, "duration_ms": int((time.monotonic() - started) * 1000),
        }
        if error is not None:
            record["error_code"] = error.code
        if result is not None and result.get("truncated"):
            record["truncated"] = True
        if effect in ("apply", "job"):
            record["approval_source"] = self.approval_source
        if effect in ("propose", "apply") and result is not None and "id" in result:
            record["proposal"] = result["id"]
            if "approved_by" in result:
                record["approved_by"] = result["approved_by"]
        try:
            with self._audit_lock:
                audit_log.append(self.project.state_dir, record)      # hash-chained and scrubbed (WF-SEC-05)
        except (OSError, PathRejected) as exc:
            if error is None:
                raise ToolError("audit_failed", f"the call was not recorded, so its result is withheld: {exc}") from exc


# ---------------------------------------------------------------------------
# Read and compute tools
# ---------------------------------------------------------------------------

def _counts(diags: list[dict]) -> dict:
    return {s: sum(d["severity"] == s for d in diags) for s in ("error", "warning", "info")}


@tool("project_summary", "read",
      "Overview of the project: model id, element counts, components with their implementations, instances, "
      "deployments with their validation status, the user-code directory and pending proposals. Call this first. "
      + EDIT_SCOPE,
      _in({}),
      _out({"model_id": {"type": "string"}, "model_digest": {"type": "string"}, "counts": {"type": "object"},
            "components": {"type": "array"}, "instances": {"type": "array"}, "deployments": {"type": "array"},
            "user_code": {"type": "object"}, "pending_proposals": {"type": "integer"}},
           ("model_id", "model_digest", "counts", "deployments")))
def _project_summary(k: ToolKernel, args: dict, caller: str) -> dict:
    model = k.model()
    deployments = []
    for dep in model.get("deployments", []):
        _, diags = k.project.validate(dep.get("id"))
        c = _counts(diags.to_list())
        deployments.append({"id": dep.get("id"), "board": dep.get("board"), "description": dep.get("description", "")[:160],
                            "valid": c["error"] == 0, "errors": c["error"], "warnings": c["warning"]})
    files, _ = checks.list_user_sources(k.project.user_dir)
    asm = model.get("assembly", {})
    return {
        "model_id": model.get("id", ""), "description": model.get("description", "")[:400],
        "standard": model.get("standard", {}), "model_digest": digest(model), "model_file": k.project.model_path.name,
        "counts": {key: len(model.get(key, [])) for key in ("messages", "interfaces", "components", "deployments")}
                  | {"instances": len(asm.get("instances", [])), "connections": len(asm.get("connections", []))},
        "components": [{"id": c.get("id"), "kind": c.get("kind"),
                        "implementations": [{"id": i.get("id"), "target_kind": i.get("target_kind"),
                                             "memory_profile": i.get("memory_profile"),
                                             # PMR hook (REQ-07): the C++ API and arena, when set
                                             **{k: i[k] for k in ("cpp_api", "memory") if k in i}}
                                            for i in c.get("implementations", [])]}
                       for c in model.get("components", [])],
        "instances": [{"id": i.get("id"), "component": i.get("component")} for i in asm.get("instances", [])],
        "connections": [{"id": c.get("id"), "from": c.get("from"), "to": c.get("to"), "class": c.get("class")}
                        for c in asm.get("connections", [])],
        "deployments": deployments,
        "user_code": {"directory": k.project.relative(k.project.user_dir), "exists": k.project.user_dir.is_dir(),
                      "files": len(files)},
        "pending_proposals": sum(1 for p in k.proposals.list() if p["status"] == "pending"),
    }


@tool("catalogue_search", "read",
      "Search the catalogue of known building blocks: components (from this model and from the component library), "
      "board packs and the transports each board offers. Use it before adding anything; parts are selected by "
      "catalogue id, never invented. An empty query lists everything of the given kind.",
      _in({"query": {"type": "string", "maxLength": 200, "description": "Words that must all match."},
           "kind": {"enum": ["component", "board", "transport"]},
           "target_kind": {"enum": ["linux", "rtos", "fpga", "baremetal"],   # BAREMETAL
                           "description": "Only entries that support this target kind."}}, ("query",), paging=True),
      _out({"items": {"type": "array", "items": {"type": "object", "required": ["id", "kind"]}}}, ("items",)),
      page_field="items")
def _catalogue_search(k: ToolKernel, args: dict, caller: str) -> dict:
    return {"items": k.catalogue().search(args.get("query", ""), args.get("kind"), args.get("target_kind"))}


@tool("catalogue_get", "read",
      "Full catalogue entry by id (as returned by catalogue_search): a component's ports, properties and "
      "implementations, a board's domains and links, or a transport's classes and limits.",
      _in({"id": {"type": "string", "minLength": 3, "maxLength": 200}}, ("id",)),
      _out({"entry": {"type": "object", "required": ["id", "kind"]}}, ("entry",)))
def _catalogue_get(k: ToolKernel, args: dict, caller: str) -> dict:
    entry = k.catalogue().get(args["id"])
    if entry is None:
        raise ToolError("not_found", f"no catalogue entry '{args['id']}' (use catalogue_search)")
    return {"entry": entry}


_ELEMENT_KINDS = {"message": ("messages",), "interface": ("interfaces",), "component": ("components",),
                  "instance": ("assembly", "instances"), "connection": ("assembly", "connections"),
                  "deployment": ("deployments",)}


@tool("model_slice", "read",
      "One part of the model instead of the whole file. Give either 'path' (a JSON pointer such as "
      "/components/0/ports or /assembly/connections) or 'element' (kind:id, for example component:MacScheduler, "
      "instance:mac, connection:c_mac_phy, message:Pdu, interface:PduPush, deployment:zcu102).",
      _in({"path": {"type": "string", "maxLength": 300, "pattern": "^(/[^/]*)*$"},
           "element": {"type": "string", "pattern": "^(message|interface|component|instance|connection|deployment):[A-Za-z][A-Za-z0-9_]{0,63}$"}},
          paging=True),
      _out({"path": {"type": "string"}, "type": {"type": "string"}, "value": {}}, ("path", "type", "value")),
      page_field="value")
def _model_slice(k: ToolKernel, args: dict, caller: str) -> dict:
    model = k.model()
    if ("path" in args) == ("element" in args):
        raise ToolError("invalid_input", "give exactly one of 'path' or 'element'")
    if "element" in args:
        kind, _, ident = args["element"].partition(":")
        node, pointer = model, ""
        for key in _ELEMENT_KINDS[kind]:
            node = node.get(key, {}) if isinstance(node, dict) else {}
            pointer += f"/{key}"
        index = next((i for i, item in enumerate(node or []) if isinstance(item, dict) and item.get("id") == ident), None)
        if index is None:
            raise ToolError("not_found", f"the model has no {kind} '{ident}'")
        value, pointer = node[index], f"{pointer}/{index}"
    else:
        value, pointer = model, args["path"]
        for raw in [p for p in pointer.split("/")[1:]]:
            part = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            elif isinstance(value, dict) and part in value:
                value = value[part]
            else:
                raise ToolError("not_found", f"nothing at {pointer!r} (failed at {part!r})")
    kind_name = {dict: "object", list: "array", str: "string", bool: "boolean", int: "number", float: "number"}.get(type(value), "null")
    return {"path": pointer or "/", "type": kind_name, "value": value}


@tool("validate", "compute",
      "Run the real WaveForge compiler on the model (every deployment unless one is named) and return its "
      "diagnostics. This is the authority on whether the model is correct.",
      _in({"deployment": ID}, paging=True),
      _out({"ok": {"type": "boolean"}, "errors": {"type": "integer"}, "warnings": {"type": "integer"},
            "infos": {"type": "integer"}, "diagnostics": DIAG_LIST}, ("ok", "errors", "diagnostics")),
      page_field="diagnostics")
def _validate(k: ToolKernel, args: dict, caller: str) -> dict:
    _, diags = k.project.validate(args.get("deployment"))
    items = diags.to_list()
    c = _counts(items)
    return {"ok": c["error"] == 0, "errors": c["error"], "warnings": c["warning"], "infos": c["info"],
            "deployment": args.get("deployment"), "diagnostics": items}


@tool("plan_summary", "compute",
      "Compact view of the resolved plan of one deployment: processes, execution contexts with their timers and "
      "handled ports, connections with scope and transport, and the memory ledger. Not the whole IR.",
      _in({"deployment": ID}, ("deployment",)),
      _out({"ok": {"type": "boolean"}, "deployment": {"type": "string"}, "board": {"type": "object"},
            "processes": {"type": "array"}, "contexts": {"type": "array"}, "connections": {"type": "array"},
            "memory_ledger": {"type": "array"}, "start_order": {"type": "array"}, "diagnostics": DIAG_LIST},
           ("ok", "deployment")))
def _plan_summary(k: ToolKernel, args: dict, caller: str) -> dict:
    ir, diags = k.project.compile(args["deployment"])
    if ir is None:
        return {"ok": False, "deployment": args["deployment"],
                "diagnostics": [d for d in diags.to_list() if d["severity"] == "error"][:40]}
    sizes = {m["id"]: m["max_wire_bytes"] for m in ir["messages"]}
    contexts = []
    for inst in ir["instances"]:
        for ctx in inst["contexts"]:
            contexts.append({
                "instance": inst["id"], "process": inst["process"], "context": ctx["id"], "priority": ctx["priority"],
                "stack_bytes": ctx["stack_bytes"],
                "timers": [{"id": t["id"], "period_us": t["period_us"]} for t in inst["timers"] if t["context"] == ctx["id"]],
                "handles": sorted(p for p, c in inst["handlers"].items() if c == ctx["id"])})
    return {
        "ok": True, "deployment": ir["deployment"], "ir_digest": ir["ir_digest"],
        "board": {"id": ir["board"]["id"], "qualification": ir["board"]["qualification"],
                  "soc_family": ir["board"]["soc_family"]},
        "processes": [{"id": p["id"], "domain": p["domain"], "kind": p["kind"], "os": p["os"],
                       "execution": p["execution"], "instances": p["instances"]} for p in ir["processes"]],
        "instances": [{"id": i["id"], "component": i["component"], "implementation": i["implementation"],
                       "memory_profile": i["memory_profile"], "domain": i["domain"], "process": i["process"]}
                      for i in ir["instances"]],
        "contexts": contexts,
        "connections": [{"id": c["id"], "class": c["class"], "from": f"{c['from']['instance']}.{c['from']['port']}",
                         "to": f"{c['to']['instance']}.{c['to']['port']}", "scope": c["scope"],
                         "transport": c["transport"]["id"], "qualification": c["transport"]["qualification"],
                         "queue_depth": c["queue_depth"], "overflow": c["overflow"], "deadline_us": c["deadline_us"],
                         "message": c["message"], "max_wire_bytes": sizes.get(c["message"]),
                         "max_payload_bytes": c["transport"]["max_payload_bytes"]} for c in ir["connections"]],
        "memory_ledger": ir["memory_ledger"], "start_order": ir["start_order"],
        "notes": _counts(diags.to_list()),
    }


@tool("list_transports", "compute",
      "Transports the board offers for one connection in one deployment, each tried with the real compiler and "
      "marked valid or not with the reason, plus the recommended default. Use before bind_transport.",
      _in({"deployment": ID, "connection": ID}, ("deployment", "connection")),
      _out({"deployment": {"type": "string"}, "connection": {"type": "string"}, "current": {"type": ["string", "null"]},
            "recommended": {"type": ["string", "null"]},
            "candidates": {"type": "array", "items": {"type": "object", "required": ["id", "valid", "reasons"]}}},
           ("deployment", "connection", "candidates")))
def _list_transports(k: ToolKernel, args: dict, caller: str) -> dict:
    return evaluate_transports(k.model(), args["deployment"], args["connection"], k.project.pack_dirs)


@tool("run_checks", "compute",
      "Run the deterministic analysers: architecture rules (A-ARCH-*) on the model and deployment, and code rules "
      "(A-CODE-*) on user-owned sources. Returns findings with rule id, severity, subject, evidence and a suggestion. "
      "Generated code is never analysed.",
      _in({"deployment": ID, "scope": {"enum": ["all", "architecture", "code"]}}, paging=True),
      _out({"summary": {"type": "object"}, "compiler": {"type": "object"}, "code_scan": {"type": "object"},
            "findings": {"type": "array", "items": {"type": "object", "required": ["rule_id", "severity", "subject", "message"]}}},
           ("summary", "findings")),
      page_field="findings", timeout_s=90)
def _run_checks(k: ToolKernel, args: dict, caller: str) -> dict:
    dep = args.get("deployment")
    out_dir = k.out_dir(dep) if dep else None
    return checks.run_checks(k.project.model_path, dep, out_dir if out_dir and out_dir.is_dir() else None,
                             k.project.user_dir, k.project.pack_dirs, args.get("scope", "all"), k.cppcheck)


@tool("explain_rule", "read",
      "What a rule id means and how to fix it. Covers compiler diagnostics (E-*, W-*, I-*) and analyser rules "
      "(A-ARCH-*, A-CODE-*).",
      _in({"rule_id": {"type": "string", "pattern": "^[A-Z]-[A-Z]+-[0-9]{2}$"}}, ("rule_id",)),
      _out({"rule_id": {"type": "string"}, "source": {"type": "string"}, "severity": {"type": "string"},
            "title": {"type": "string"}, "rationale": {"type": "string"}, "fix": {"type": "string"}},
           ("rule_id", "source", "severity", "rationale", "fix")))
def _explain_rule(k: ToolKernel, args: dict, caller: str) -> dict:
    row = checks.explain_rule(args["rule_id"])
    if row is None:
        raise ToolError("not_found", f"unknown rule '{args['rule_id']}'")
    return row


def _component_arg() -> dict:
    return {**ID, "description": "Component id; user files live in user/<component>/."}


_FILE_ARG = {"type": "string", "pattern": "^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$",
             "description": "File name inside the component's user directory, for example MacScheduler_linux_c.c."}


@tool("list_user_files", "read",
      "User-owned source files (C/C++ sources and headers under the user directory), optionally for one component.",
      _in({"component": _component_arg()}, paging=True),
      _out({"files": {"type": "array", "items": {"type": "object", "required": ["component", "file", "size_bytes"]}}},
           ("files",)),
      page_field="files")
def _list_user_files(k: ToolKernel, args: dict, caller: str) -> dict:
    files, skipped = checks.list_user_sources(k.project.user_dir)
    out = []
    for path in files:
        rel = path.relative_to(k.project.user_dir)
        comp = rel.parts[0] if len(rel.parts) > 1 else ""
        if args.get("component") and comp != args["component"]:
            continue
        out.append({"component": comp, "file": "/".join(rel.parts[1:]) or rel.name, "size_bytes": path.stat().st_size})
    return {"files": out, "skipped": skipped, "user_directory": k.project.relative(k.project.user_dir)}


@tool("read_user_file", "read",
      "Read one user-owned source file (user/<component>/<file>), at most 256 KiB, paged by character offset. "
      "Only the user directory is served; generated code and other paths are refused.",
      _in({"component": _component_arg(), "file": _FILE_ARG}, ("component", "file"), paging=True),
      _out({"path": {"type": "string"}, "size_bytes": {"type": "integer"}, "sha256": {"type": "string"},
            "content": {"type": "string"}}, ("path", "size_bytes", "sha256", "content")),
      page_field="content")
def _read_user_file(k: ToolKernel, args: dict, caller: str) -> dict:
    path = k.project.user_path(args["component"], args["file"])
    if not path.is_file() or path.is_symlink():
        raise ToolError("not_found", f"no user file user/{args['component']}/{args['file']}")
    size = path.stat().st_size
    if size > MAX_USER_FILE_BYTES:
        raise ToolError("limit", f"the file is {size} bytes; at most {MAX_USER_FILE_BYTES} are served")
    data = path.read_bytes()
    return {"path": f"user/{args['component']}/{args['file']}", "size_bytes": size, "sha256": sha256_bytes(data),
            "content": data.decode("utf-8", errors="replace")}


def _by_id(items) -> dict:
    return {i["id"]: i for i in items or [] if isinstance(i, dict) and "id" in i}


def _diff_section(old: dict, new: dict, describe) -> dict:
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = []
    for key in sorted(set(old) & set(new)):
        if canonical_json(old[key]) != canonical_json(new[key]):
            changed.append({"id": key, **describe(old[key], new[key])})
    return {"added": added, "removed": removed, "changed": changed}


def _delta(keys: tuple):
    """Describe a changed element by the names of its changed keys and the before/after of a few type-like keys."""
    def describe(a: dict, b: dict) -> dict:
        out: dict = {"changed_keys": sorted(k for k in set(a) | set(b) if canonical_json(a.get(k)) != canonical_json(b.get(k)))}
        for key in keys:
            if a.get(key) != b.get(key) and all(isinstance(x.get(key), (str, int, bool, type(None))) for x in (a, b)):
                out[key] = [a.get(key), b.get(key)]
        return out
    return describe


@tool("interface_diff", "compute",
      "Compare the messages, interfaces and component ports/properties of this model with another WaveForge model "
      "file inside the project directory (not under .wf/ or out/), and say which differences break the wire format "
      "or the generated component API. Reports ids added, removed and changed with the changed field names and "
      "types; it does not return the other file's content.",
      _in({"other_model_path": {"type": "string", "minLength": 1, "maxLength": 300,
                                "description": "Path of the other model file, relative to the project directory."}},
          ("other_model_path",)),
      _out({"other": {"type": "string"}, "messages": {"type": "object"}, "interfaces": {"type": "object"},
            "components": {"type": "object"}, "breaking": {"type": "array", "items": {"type": "string"}},
            "identical": {"type": "boolean"}}, ("messages", "interfaces", "components", "breaking", "identical")))
def _interface_diff(k: ToolKernel, args: dict, caller: str) -> dict:
    relative = args["other_model_path"]
    segments = relative.replace("\\", "/").split("/")
    if segments[0] in (STATE_DIR_NAME, "out") or any(part.startswith(".") for part in segments):
        raise ToolError("path_rejected", "only a model file of the project can be compared; files under .wf/, out/ "
                                         "or a hidden directory are not served")
    path = k.project.project_path(relative)
    if not path.is_file() or path.is_symlink() or not path.name.endswith(".json"):
        raise ToolError("not_found", f"no model file at {relative!r}")
    try:
        other = load_json(path)
    except (OSError, ValueError) as exc:
        raise ToolError("invalid_model", f"cannot read the other model: {str(exc)[:200]}") from exc
    if not isinstance(other, dict):
        raise ToolError("invalid_model", "the other file is not a WaveForge model")
    schema_diags = Diagnostics()
    validate_model_schema(other, schema_diags)
    if schema_diags.has_errors:
        # Say that it failed, not what the file holds: this tool only compares models.
        n = sum(d["severity"] == "error" for d in schema_diags.to_list())
        raise ToolError("invalid_model", f"{relative!r} is not a valid WaveForge model ({n} schema error(s)); "
                                         "it was not compared")
    mine = k.model()
    breaking: list[str] = []
    field_delta = _delta(("type", "max_bytes", "max_items", "element"))
    port_delta = _delta(("direction", "interface", "optional"))
    prop_delta = _delta(("type", "access"))
    impl_delta = _delta(("target_kind", "language", "memory_profile", "cpp_api"))   # PMR hook: cpp_api

    def msg_change(a: dict, b: dict) -> dict:
        try:
            wire = message_layout(a)["type_hash"] != message_layout(b)["type_hash"]
            sizes = [message_layout(a)["max_wire_bytes"], message_layout(b)["max_wire_bytes"]]
        except (KeyError, TypeError):
            wire, sizes = True, [None, None]
        if wire:
            breaking.append(f"message {a['id']}: wire layout or version differs (type hash changes)")
        fields_a, fields_b = _by_id(a.get("fields")), _by_id(b.get("fields"))
        fields = _diff_section(fields_a, fields_b, field_delta)
        fields["order_changed"] = [f for f in fields_a if f in fields_b] != [f for f in fields_b if f in fields_a]
        return {"wire_breaking": wire, "max_wire_bytes": sizes, "version": [a.get("version"), b.get("version")],
                "fields": fields}

    def iface_ops(i: dict) -> dict[str, dict]:
        """Operations by id: one ``call`` for request_reply, none for a push interface."""
        if i.get("style") == "request_reply":
            return {"call": {"request": i.get("request"), "reply": i.get("reply")}}
        ops = i.get("operations")
        return {str(o.get("id")): {"request": o.get("request"), "reply": o.get("reply")}
                for o in (ops if isinstance(ops, list) else []) if isinstance(o, dict)}

    def iface_change(a: dict, b: dict) -> dict:
        ops_a, ops_b = iface_ops(a), iface_ops(b)
        ops = {"added": sorted(set(ops_b) - set(ops_a)), "removed": sorted(set(ops_a) - set(ops_b)),
               "changed": [{"id": o, "request": [ops_a[o]["request"], ops_b[o]["request"]],
                            "reply": [ops_a[o]["reply"], ops_b[o]["reply"]]}
                           for o in sorted(set(ops_a) & set(ops_b)) if ops_a[o] != ops_b[o]]}
        if a.get("message") != b.get("message") or a.get("style") != b.get("style"):
            breaking.append(f"interface {a['id']}: message or style differs")
        elif ops["removed"] or ops["changed"]:
            breaking.append(f"interface {a['id']}: operations removed or their messages changed")
        out = {"style": [a.get("style"), b.get("style")], "version": [a.get("version"), b.get("version")]}
        if a.get("message") is not None or b.get("message") is not None:
            out["message"] = [a.get("message"), b.get("message")]
        if ops_a or ops_b:
            out["operations"] = ops
        return out

    def comp_change(a: dict, b: dict) -> dict:
        ports = _diff_section(_by_id(a.get("ports")), _by_id(b.get("ports")), port_delta)
        props = _diff_section(_by_id(a.get("properties")), _by_id(b.get("properties")), prop_delta)
        impls = _diff_section(_by_id(a.get("implementations")), _by_id(b.get("implementations")), impl_delta)
        api_keys = {"direction", "interface", "optional"}
        if ports["removed"] or any(api_keys & set(c["changed_keys"]) for c in ports["changed"]) or props["removed"] \
                or any("type" in c["changed_keys"] for c in props["changed"]):
            breaking.append(f"component {a['id']}: ports or properties removed or changed (generated API changes)")
        return {"ports": ports, "properties": props, "implementations": impls}

    result = {
        "other": relative,
        "messages": _diff_section(_by_id(mine.get("messages")), _by_id(other.get("messages")), msg_change),
        "interfaces": _diff_section(_by_id(mine.get("interfaces")), _by_id(other.get("interfaces")), iface_change),
        "components": _diff_section(_by_id(mine.get("components")), _by_id(other.get("components")), comp_change),
    }
    for kind in ("messages", "interfaces", "components"):
        for ident in result[kind]["removed"]:
            breaking.append(f"{kind[:-1]} {ident}: present here, missing in the other model")
    result["breaking"] = sorted(set(breaking))
    result["identical"] = not any(result[s][c] for s in ("messages", "interfaces", "components")
                                  for c in ("added", "removed", "changed"))
    return result


@tool("proposal_list", "read", "Stored proposals with their status (pending, applied or stale).",
      _in({}, paging=True),
      _out({"proposals": {"type": "array", "items": {"type": "object", "required": ["id", "status"]}}}, ("proposals",)),
      page_field="proposals")
def _proposal_list(k: ToolKernel, args: dict, caller: str) -> dict:
    return {"proposals": k.proposals.list()}


@tool("proposal_get", "read",
      "One field of a stored proposal, paged: use it when a propose tool marked a field as truncated. Fields: diff, "
      "resulting_model (as text), resulting_content, diagnostics_after, diagnostics_before, operations.",
      _in({"id": PROPOSAL_ID,
           "field": {"enum": ["diff", "resulting_model", "resulting_content", "diagnostics_after", "diagnostics_before",
                              "new_diagnostics", "operations"]}}, ("id", "field"), paging=True),
      _out({"id": PROPOSAL_ID, "field": {"type": "string"}, "status": {"type": "string"}, "value": {}},
           ("id", "field", "status", "value")),
      page_field="value")
def _proposal_get(k: ToolKernel, args: dict, caller: str) -> dict:
    proposal = k.proposals.load(args["id"])
    value = proposal.get(args["field"])
    if value is None:
        raise ToolError("not_found", f"proposal '{args['id']}' has no field '{args['field']}'")
    if isinstance(value, dict):
        value = json.dumps(value, indent=1, sort_keys=True)
    return {"id": args["id"], "field": args["field"], "status": proposal.get("status", ""), "value": value}


# ---------------------------------------------------------------------------
# Propose tools: typed edits that never write the model
# ---------------------------------------------------------------------------

def _proposal_view(proposal: dict) -> dict:
    view = {key: proposal[key] for key in (
        "id", "kind", "target", "base_model_digest", "operations", "revision", "resulting_model", "resulting_content",
        "diff", "diagnostics_before", "diagnostics_after", "new_diagnostics", "resolved_diagnostics", "new_errors",
        "status", "shared_state", "needs_acknowledgement") if key in proposal}
    view["ok"] = not proposal["new_errors"]
    view["errors_before"] = sum(d["severity"] == "error" for d in proposal["diagnostics_before"])
    view["errors_after"] = sum(d["severity"] == "error" for d in proposal["diagnostics_after"])
    view["how_to_apply"] = ("a person reviews the diff and runs `wf agent apply MODEL "
                            f"{proposal['id']} --approve` (not available to the assistant)")
    view["content_sha256"] = approvals.content_sha256(proposal)
    return view


def _model_edit(op: str):
    def handler(k: ToolKernel, args: dict, caller: str) -> dict:
        return _proposal_view(k.proposals.propose_model_edit(op, args, args.get("proposal_id"), caller))
    return handler


_PROPOSE_NOTE = (" Returns a proposal (id, diff, diagnostics before and after, new_errors); nothing is written to "
                 "the model. new_errors lists compiler errors the edit introduces so you can repair it by passing "
                 "proposal_id to a further edit.")
_PLACEMENT = {"type": "object", "additionalProperties": False, "required": ["deployment", "domain", "implementation"],
              "properties": {"deployment": ID, "domain": ID, "implementation": ID, "process": ID}}
_VALUE = {"type": ["number", "boolean"]}

_PRIORITY = {"type": "integer", "minimum": 0, "maximum": 99, "description": "A larger number is a higher priority."}
_STACK = {"type": "integer", "minimum": 1024, "maximum": 16777216}
_AFFINITY = {"type": "array", "maxItems": 64, "items": {"type": "integer", "minimum": 0, "maximum": 255},
             "description": "CPU cores the context may run on (optional)."}
_IMPL_ARGS = {"component": {**ID, "description": "Component id from the model (not an instance id)."},
              "implementation": {**ID, "description": "Implementation id of that component, for example linux_c."}}
_NEW_CONTEXT = {"type": "object", "additionalProperties": False, "required": ["priority", "stack_bytes"],
                "properties": {"priority": _PRIORITY, "stack_bytes": _STACK, "affinity": _AFFINITY},
                "description": "Create the context with these settings if the implementation does not have it yet."}

_PROPOSE_SPECS = {
    "add_instance": (
        "Propose a new instance of a component that is already in the model. Unless placements are given, each "
        "deployment gets a default placement on the first domain whose kind the component implements.",
        _in({"instance_id": ID, "component": {**ID, "description": "Component id from the model."},
             "properties": {"type": "object", "maxProperties": 256, "additionalProperties": _VALUE},
             "placements": {"type": "array", "maxItems": 64, "items": _PLACEMENT},
             "auto_place": {"type": "boolean"}, **EXTEND}, ("instance_id", "component"))),
    "remove_instance": (
        "Propose removing an instance together with its connections, bindings and placements.",
        _in({"instance_id": ID, **EXTEND}, ("instance_id",))),
    "connect_ports": (
        "Propose a connection from a uses port to a provides port of the same interface. Unless transports are "
        "given, each deployment gets the recommended transport for the link (see list_transports).",
        _in({"from": ENDPOINT, "to": ENDPOINT, "connection_id": ID, "class": {"enum": ["control", "data", "event"]},
             "queue_depth": {"type": "integer", "minimum": 1, "maximum": 65535},
             "overflow": {"enum": ["return_full", "drop_new", "drop_oldest", "keep_latest"]},
             "deadline_us": {"type": "integer", "minimum": 1, "maximum": 1000000000},
             "transports": {"type": "object", "maxProperties": 64, "additionalProperties": TRANSPORT,
                            "description": "Deployment id to transport id."},
             "auto_bind": {"type": "boolean"}, **EXTEND}, ("from", "to"))),
    "disconnect": (
        "Propose removing a connection and its transport bindings.",
        _in({"connection_id": ID, **EXTEND}, ("connection_id",))),
    "set_property": (
        "Propose an instance override of a read-write component property (value null removes the override). "
        "A scalar property takes a number or boolean, a string property text, a sequence property a list, and a "
        "struct property an object with the fields to override.",
        _in({"instance_id": ID, "property": ID, "value": PROPERTY_VALUE, **EXTEND},
            ("instance_id", "property", "value"))),
    "set_connection_qos": (
        "Propose new delivery settings for a connection: queue depth, overflow policy, deadline (null removes it) "
        "or link class.",
        _in({"connection_id": ID, "queue_depth": {"type": "integer", "minimum": 1, "maximum": 65535},
             "overflow": {"enum": ["return_full", "drop_new", "drop_oldest", "keep_latest"]},
             "deadline_us": {"type": ["integer", "null"], "minimum": 1, "maximum": 1000000000},
             "class": {"enum": ["control", "data", "event"]}, **EXTEND}, ("connection_id",))),
    "place_instance": (
        "Propose placing an instance on a domain of a deployment's board with one of its implementations. "
        "Bindings that the move makes invalid are re-bound to the recommended transport unless rebind is false.",
        _in({"deployment": ID, "instance_id": ID, "domain": ID, "implementation": ID, "process": ID,
             "rebind": {"type": "boolean"}, **EXTEND}, ("deployment", "instance_id", "domain", "implementation"))),
    "bind_transport": (
        "Propose binding a connection to a transport in one deployment (see list_transports for valid choices).",
        _in({"deployment": ID, "connection_id": ID, "transport": TRANSPORT,
             "config": {"type": "object", "maxProperties": 64}, **EXTEND}, ("deployment", "connection_id", "transport"))),
    "add_component_from_library": (
        "Propose copying a component definition, with the messages and interfaces it needs, from the catalogue into "
        "the model, optionally with a first instance. The id comes from catalogue_search.",
        _in({"library_id": {"type": "string", "minLength": 3, "maxLength": 200,
                            "description": "Catalogue id such as library:tdma_mac."},
             "instance_id": ID, **EXTEND}, ("library_id",))),
    "add_deployment": (
        "Propose a new deployment on a board pack. Placements are copied from copy_from, given explicitly, or "
        "chosen by default; connections are bound to the recommended transports unless auto_bind is false.",
        _in({"deployment_id": ID, "board": {**ID, "description": "Board pack id (catalogue kind=board)."},
             "description": {"type": "string", "maxLength": 2000}, "copy_from": ID,
             "placements": {"type": "array", "minItems": 1, "maxItems": 4096, "items": {
                 "type": "object", "additionalProperties": False, "required": ["instance", "domain", "implementation"],
                 "properties": {"instance": ID, "domain": ID, "implementation": ID, "process": ID}}},
             "bindings": {"type": "array", "maxItems": 16384, "items": {
                 "type": "object", "additionalProperties": False, "required": ["connection", "transport"],
                 "properties": {"connection": ID, "transport": TRANSPORT, "config": {"type": "object", "maxProperties": 64}}}},
             "auto_bind": {"type": "boolean"}, **EXTEND}, ("deployment_id", "board"))),
    "add_context": (
        "Propose a new execution context (a thread on Linux, a task on an RTOS) in one implementation of a "
        "component. The context is empty until a handler or timer is assigned to it with set_handler_context or "
        "set_timer_context. The change is to the component definition: every instance placed with that "
        "implementation gets it.",
        _in({**_IMPL_ARGS, "id": {**ID, "description": "Id of the new context."}, "priority": _PRIORITY,
             "stack_bytes": _STACK, "affinity": _AFFINITY, **EXTEND},
            ("component", "implementation", "id", "priority", "stack_bytes"))),
    "set_handler_context": (
        "Propose running the handler of a provides port on another context of the implementation, for example to "
        "separate a port handler from a timer that shares its context (finding A-ARCH-06, A-ARCH-02 or A-ARCH-12). "
        "The context must exist, or give create_context to add it in the same step. For a request_reply or "
        "operations port use the lowered port id (port_op, port_op_reply).",
        _in({**_IMPL_ARGS, "port": {**ID, "description": "Provides port whose handler moves."},
             "context": {**ID, "description": "Context that will run the handler."},
             "create_context": _NEW_CONTEXT, **EXTEND}, ("component", "implementation", "port", "context"))),
    "set_timer_context": (
        "Propose running a timer of the implementation on another of its contexts. The context must exist, or give "
        "create_context to add it in the same step. Timer periods and overrun policy cannot be changed with the "
        "proposal tools.",
        _in({**_IMPL_ARGS, "timer": {**ID, "description": "Timer id."},
             "context": {**ID, "description": "Context that will run the timer."},
             "create_context": _NEW_CONTEXT, **EXTEND}, ("component", "implementation", "timer", "context"))),
    "remove_context": (
        "Propose removing a context that no handler and no timer uses. A context that is still in use is refused "
        "with the list of its users.",
        _in({**_IMPL_ARGS, "id": {**ID, "description": "Id of the context to remove."}, **EXTEND},
            ("component", "implementation", "id"))),
    # PMR hook (REQ-07)
    "set_cpp_memory": (
        "Propose the C++ API and the pmr arena of a language 'cpp' implementation (other languages are refused). "
        "cpp_api 'class' gives the user code a generated base class and a std::pmr memory resource over a static "
        "arena of pmr_bytes per instance (pool or monotonic resource); 'hooks' uses extern \"C\" hook functions and "
        "has no arena, so its memory settings are removed. A value null removes the setting (its default "
        "applies: hooks, 16384 bytes, pool). Changing cpp_api means rewriting the user code of the implementation.",
        _in({**_IMPL_ARGS, "cpp_api": {"enum": ["hooks", "class", None]},
             "pmr_bytes": {"type": ["integer", "null"], "minimum": 256, "maximum": 268435456,
                           "description": "Bytes of the static arena per instance."},
             "pmr_resource": {"enum": ["pool", "monotonic", None]}, **EXTEND},
            ("component", "implementation"))),
}
assert tuple(_PROPOSE_SPECS) == MODEL_OPERATIONS
for _op, (_desc, _schema) in _PROPOSE_SPECS.items():
    tool(_op, "propose", _desc + _PROPOSE_NOTE, _schema, PROPOSAL_OUT, elide_order=PROPOSAL_ELIDE)(_model_edit(_op))


@tool("propose_user_patch", "propose",
      "Propose a change to one user-owned source file as a unified diff (context and removed lines must match the "
      "file exactly). Only files under user/<component>/ can be targeted. Returns a proposal with the code-rule "
      "findings before and after; nothing is written to the file.",
      _in({"component": _component_arg(), "file": _FILE_ARG,
           "unified_diff": {"type": "string", "minLength": 1, "maxLength": 200000}},
          ("component", "file", "unified_diff")),
      PROPOSAL_OUT, elide_order=PROPOSAL_ELIDE)
def _propose_user_patch(k: ToolKernel, args: dict, caller: str) -> dict:
    return _proposal_view(k.proposals.propose_user_patch(args["component"], args["file"], args["unified_diff"], caller))


# ---------------------------------------------------------------------------
# Apply and job tools (registered only with allow_apply)
# ---------------------------------------------------------------------------

@tool("apply_proposal", "apply",
      "Apply a pending proposal after a person has approved it in the command line or the Studio. Refuses a stale "
      "proposal (the model or file changed since), re-validates with the compiler, writes atomically and keeps a "
      "backup under .wf/backups. Never available to an MCP client or to the assistant.",
      _in({"id": PROPOSAL_ID,
           "approved_by": {"type": "string", "minLength": 1, "maxLength": 200,
                           "description": "Name of the person who reviewed and approved the change."},
           "accept_new_errors": {"type": "boolean",
                                 "description": "Apply even though the result has compiler errors the model did not have."},
           "accept_shared_state": {"type": "boolean",
                                   "description": "Apply a context change although callbacks that share user state "
                                                  "(rule A-CODE-11) will then run concurrently; the person takes "
                                                  "responsibility for protecting that state."}},
          ("id", "approved_by")),
      _out({"id": PROPOSAL_ID, "status": {"const": "applied"}, "approved_by": {"type": "string"},
            "approval_source": {"enum": list(APPROVAL_SOURCES)},
            "target": {"type": "string"}, "backup": {"type": ["string", "null"]}, "new_errors": DIAG_LIST,
            "layout_kept": {"type": "boolean",
                            "description": "True when the model file kept its layout and only the changed places were rewritten."},
            "lines_changed": {"type": "object", "properties": {"removed": {"type": "integer"}, "added": {"type": "integer"}}}},
           ("id", "status", "approved_by", "target")))
def _apply_proposal(k: ToolKernel, args: dict, caller: str) -> dict:
    if k.approval_source not in APPROVAL_SOURCES:
        raise ToolError("not_permitted", "this front end cannot approve a proposal")
    return k.proposals.apply(args["id"], args["approved_by"], args.get("accept_new_errors", False),
                             approval_source=k.approval_source,
                             accept_shared_state=args.get("accept_shared_state", False))


_JOB_OUT = _out({"available": {"type": "boolean"}, "ok": {"type": "boolean"}, "reason": {"type": "string"},
                 "exit_code": {"type": ["integer", "null"]}, "stdout_tail": {"type": "string"},
                 "stderr_tail": {"type": "string"}, "out_dir": {"type": "string"}, "report": {}},
                ("available", "ok"))


@tool("generate", "job",
      "Generate code and descriptors for one deployment into out/<deployment> inside the project. User files are "
      "created once and never overwritten.",
      _in({"deployment": ID, "backends": {"type": "array", "maxItems": 8, "uniqueItems": True,
                                          "items": {"enum": ["native", "sca", "fpga", "docs"]}},
           "force": {"type": "boolean", "description": "Overwrite hand-edited generated files."}}, ("deployment",)),
      _out({"ok": {"type": "boolean"}, "out_dir": {"type": "string"}, "backends": {"type": "array"},
            "written": {"type": "integer"}, "kept_user_files": {"type": "integer"}, "removed": {"type": "integer"},
            "files": {"type": "array", "items": {"type": "string"}}, "diagnostics": DIAG_LIST}, ("ok",)),
      page_field="files", timeout_s=120)
def _generate(k: ToolKernel, args: dict, caller: str) -> dict:
    from wf import generators
    ir, diags = k.project.compile(args["deployment"])
    if ir is None:
        return {"ok": False, "diagnostics": [d for d in diags.to_list() if d["severity"] == "error"][:40]}
    available = generators.available_backends()
    backends = args.get("backends")
    if backends:
        missing = [b for b in backends if b not in available]
        if missing:
            raise ToolError("not_available", f"backend(s) not installed: {', '.join(missing)}")
    out_dir = k.out_dir(args["deployment"])
    try:
        summary = compiler.generate(ir, out_dir, backends, force=args.get("force", False), user_dir=k.project.user_dir)
    except GenerationConflict:
        raise
    except Exception as exc:  # noqa: BLE001 - a backend failure is reported, not raised through the front end
        raise ToolError("generator_failed", f"a generator backend failed: {type(exc).__name__}: {str(exc)[:300]}") from exc
    return {"ok": True, "out_dir": k.project.relative(out_dir), "backends": summary["backends"],
            "written": len(summary["written"]), "kept_user_files": len(summary["kept_user_files"]),
            "removed": len(summary["removed"]), "files": summary["written"],
            "note": "no generator backend is installed" if not summary["backends"] else ""}


def _wf_cli(k: ToolKernel, command: str, deployment: str, extra: list[str], timeout_s: int) -> dict:
    if importlib.util.find_spec(f"wf.commands.{command}") is None:
        return {"available": False, "ok": False,
                "reason": f"the `wf {command}` command is not installed in this checkout"}
    out_dir = k.out_dir(deployment)
    if not (out_dir / "wf-manifest.json").is_file():
        return {"available": True, "ok": False, "reason": "nothing generated for this deployment yet; run generate first",
                "out_dir": k.project.relative(out_dir)}
    # WF-SEC-02: through the isolated runner (allow-listed program, argv without a shell, minimal environment
    # without secrets, cwd and path arguments confined to the project's out/ tree, rlimits, no network).
    try:
        proc = runner.run("wf", [command, str(out_dir), *extra], cwd=out_dir, confine=k.project.root / "out",
                          timeout_s=timeout_s)
    except runner.RunnerError as exc:
        return {"available": True, "ok": False, "reason": f"refused by the tool runner: {exc.code}: {exc.message}",
                "exit_code": None, "out_dir": k.project.relative(out_dir)}
    if proc.timed_out:
        return {"available": True, "ok": False, "reason": f"`wf {command}` did not finish in {timeout_s} s",
                "exit_code": None, "out_dir": k.project.relative(out_dir)}
    if proc.isolation_failed:
        return {"available": True, "ok": False, "exit_code": proc.returncode, "out_dir": k.project.relative(out_dir),
                "reason": "the tool runner could not isolate the job (no network namespace); set "
                          "WF_AGENT_RUNNER_NETWORK=allow to run it with network access",
                "stderr_tail": proc.stderr.decode("utf-8", errors="replace")[-4000:]}
    stdout = proc.stdout.decode("utf-8", errors="replace")
    result = {"available": True, "ok": proc.returncode == 0, "exit_code": proc.returncode,
              "stdout_tail": stdout[-4000:], "stderr_tail": proc.stderr.decode("utf-8", errors="replace")[-4000:],
              "out_dir": k.project.relative(out_dir)}
    if proc.returncode == 3:
        result["reason"] = "a tool chain or capability this deployment needs is missing on this machine"
    if command == "run":
        try:
            result["report"] = json.loads(stdout)
            result["stdout_tail"] = ""
        except ValueError:
            pass
    return result


@tool("build", "job",
      "Build the generated tree of one deployment with `wf build` (strict links the heap-guard wrappers). "
      "Reports 'not available' when the build command is not installed.",
      _in({"deployment": ID, "strict": {"type": "boolean"}}, ("deployment",)), _JOB_OUT,
      elide_order=("stdout_tail", "stderr_tail"), timeout_s=620)
def _build(k: ToolKernel, args: dict, caller: str) -> dict:
    return _wf_cli(k, "build", args["deployment"], ["--strict"] if args.get("strict") else [], 600)


@tool("run", "job",
      "Run the built deployment on the host with `wf run` for a bounded time and return its JSON report. "
      "Host simulation shows function, not timing.",
      _in({"deployment": ID, "duration_ms": {"type": "integer", "minimum": 1, "maximum": 600000}}, ("deployment",)),
      _JOB_OUT, elide_order=("stdout_tail", "stderr_tail", "report"), timeout_s=680)
def _run(k: ToolKernel, args: dict, caller: str) -> dict:
    duration = int(args.get("duration_ms", 2000))
    return _wf_cli(k, "run", args["deployment"], ["--duration-ms", str(duration), "--json"], duration // 1000 + 60)


def all_tools() -> list[Tool]:
    """Every tool definition, including apply and job tools (for the manifest and documentation)."""
    return [t for _, t in sorted(_REGISTRY.items())]


__all__ = ["ToolKernel", "ToolError", "ManifestError", "Tool", "all_tools", "fit_result", "build_manifest",
           "load_manifest", "write_manifest", "verify_manifest", "HARD_RESULT_CAP", "MANIFEST_PATH", "SAFE_EFFECTS", "EDIT_SCOPE",
           "APPROVAL_SOURCES", "PINNED_MODULES", "module_digests", "USER_FILE_SUFFIXES"]
