"""Load and structurally validate models and board packs."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from wf.diagnostics import Diagnostics
from wf.lower import lower_model
from wf.paths import packs_dir, schemas_dir

MAX_MODEL_BYTES = 8 * 1024 * 1024


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key '{key}'")
        seen[key] = value
    return seen


def _no_constants(name: str):
    raise ValueError(f"'{name}' is not a JSON number; write a finite number")


def load_json(path: Path) -> dict:
    """Parse JSON, rejecting oversized files, duplicate keys, NaN/Infinity and absurd nesting.

    A UTF-8 byte-order mark (written by some editors) is accepted and ignored.
    """
    data = Path(path).read_bytes()
    if len(data) > MAX_MODEL_BYTES:
        raise ValueError(f"{path}: file larger than {MAX_MODEL_BYTES} bytes")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("the file is encoded as UTF-16; save it as UTF-8")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicate_keys, parse_constant=_no_constants)
    except RecursionError:
        raise ValueError("the JSON is nested too deeply to be a model") from None


def read_error_text(path: Path, exc: Exception) -> str:
    """Plain words for what went wrong while reading and parsing a JSON file."""
    if isinstance(exc, FileNotFoundError):
        return f"file not found: {path}"
    if isinstance(exc, IsADirectoryError):
        return f"{path} is a directory, not a file"
    if isinstance(exc, PermissionError):
        return f"no permission to read {path}"
    if isinstance(exc, OSError):
        return f"{path} cannot be read ({exc.strerror or exc})"
    if isinstance(exc, UnicodeDecodeError):
        return f"the file is not UTF-8 text (byte {exc.start} cannot be decoded); save it as UTF-8"
    if isinstance(exc, json.JSONDecodeError):
        if not exc.doc.strip():
            return "the file is empty"
        return f"not valid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
    return str(exc)


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def _schema(name: str) -> dict:
    return load_json(schemas_dir() / name)


def _schema_errors(doc: dict, schema: dict, diags: Diagnostics, rule_id: str) -> None:
    validator = Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(doc), key=lambda e: (list(map(str, e.absolute_path)), e.message)):
        pointer = "/" + "/".join(str(p) for p in err.absolute_path)
        if err.validator == "pattern" and isinstance(err.instance, str):
            # Patterns keep model and pack text from reaching generated C, CMake, TCL or Markdown as code.
            diags.error(rule_id, pointer, f"value {err.instance[:60]!r} contains characters that are not allowed here",
                        "free text may not contain control characters, < \\ $ \" or the sequences /* and */; "
                        "names, tool names and flags use letters, digits and . _ + - = , : /")
            continue
        diags.error(rule_id, pointer, err.message[:300])


def validate_model_schema(model: dict, diags: Diagnostics) -> None:
    schema = _schema("model.schema.json")
    version = model.get("schema_version") if isinstance(model, dict) else None
    if isinstance(version, str) and _OLD_SCHEMA_RE.match(version):
        # Review 04 n1: one clear error with the way out instead of every 0.1 / 0.2 difference.
        current = schema["properties"]["schema_version"].get("const", "?")
        diags.error("E-SCHEMA-01", "/schema_version",
                    f"the model is written for schema {version}; this tool reads schema {current}",
                    "run `wf migrate <model.json> --out <new.json>` (or --in-place) to upgrade it; "
                    "`wf migrate --check` only tells whether a migration is needed")
        return
    _schema_errors(model, schema, diags, "E-SCHEMA-01")


_OLD_SCHEMA_RE = re.compile(r"^0\.1(\.[0-9]+)?$")   # schema versions `wf migrate` upgrades


def validate_pack_schema(pack: dict, diags: Diagnostics) -> None:
    _schema_errors(pack, _schema("board-pack.schema.json"), diags, "E-SCHEMA-02")


def load_model_source(path: Path, diags: Diagnostics) -> dict | None:
    """The schema-valid model as written in the file (what an editor shows and saves)."""
    try:
        model = load_json(path)
    except (OSError, ValueError) as exc:
        diags.error("E-PARSE-01", "/", f"cannot read model: {read_error_text(path, exc)}")
        return None
    if not isinstance(model, dict):
        diags.error("E-PARSE-01", "/", "model root must be an object")
        return None
    validate_model_schema(model, diags)
    return None if diags.has_errors else model


def load_model(path: Path, diags: Diagnostics) -> dict | None:
    """The model the compiler works on: schema-valid and lowered to push connections.

    Request/reply and multi-operation interfaces are lowered here (wf.lower), after schema
    validation of the model as written and before the semantic rules. A push-only model is
    returned exactly as written. None means the file cannot be parsed or fails the schema.
    When a lowering rule (E-IFACE-..) reports an error, the model is returned as written with
    the errors in `diags`, like a model with any other rule error; validate() and resolve()
    refuse it with the same diagnostics.
    """
    model = load_model_source(path, diags)
    if model is None:
        return None
    lowered = lower_model(model, diags)
    return model if lowered is None else lowered


def find_pack(board_id: str, extra_dirs: list[Path] | None = None) -> Path | None:
    for base in [*(extra_dirs or []), packs_dir() / "boards"]:
        candidate = Path(base) / f"{board_id}.json"
        if candidate.is_file():
            return candidate
    return None


def load_pack(board_id: str, diags: Diagnostics, extra_dirs: list[Path] | None = None) -> dict | None:
    path = find_pack(board_id, extra_dirs)
    if path is None:
        diags.error("E-PACK-01", "/deployments", f"board pack '{board_id}' not found",
                    "add packs/boards/<id>.json or pass --packs DIR")
        return None
    try:
        pack = load_json(path)
    except (OSError, ValueError) as exc:
        diags.error("E-PACK-02", str(path), f"cannot read board pack: {read_error_text(path, exc)}")
        return None
    local = Diagnostics()
    validate_pack_schema(pack, local)
    diags.extend(local)
    if local.has_errors:
        return None
    if pack["id"] != board_id:
        diags.error("E-PACK-03", str(path), f"pack id '{pack['id']}' does not match file name '{board_id}'")
        return None
    return pack


def list_packs(extra_dirs: list[Path] | None = None) -> list[str]:
    found = set()
    for base in [*(extra_dirs or []), packs_dir() / "boards"]:
        if Path(base).is_dir():
            found.update(p.stem for p in Path(base).glob("*.json"))
    return sorted(found)
