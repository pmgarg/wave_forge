"""Tamper-evident audit log of the agent layer (WF-SEC-05).

Every record appended to ``<project>/.wf/audit.jsonl`` carries three chain fields:

    seq   1, 2, 3, ... in the order of writing
    prev  the ``hash`` of the record before it (64 zeros for the first one)
    hash  sha256 over ``prev``, a newline and the canonical JSON of the record without ``hash``

A head file ``<project>/.wf/audit.head`` holds the ``seq`` and ``hash`` of the last record. ``verify``
recomputes the chain and reports a modified record (hash mismatch), a deleted or replayed record
(``seq`` gap, duplicate or ``prev`` mismatch), reordering (``prev`` mismatch) and a truncated tail (the
head file names a later record than the log has). Somebody who can write the project directory can
rewrite the whole chain and the head file together; ``--expect-head HASH`` checks the chain against a
head hash kept elsewhere (printed by ``wf agent audit verify``), which closes that gap.

Records never hold secrets: ``scrub`` replaces anything that looks like an API key, a bearer token or
the value of a secret-named environment variable with ``[redacted]`` before the record is written.
Records written before the chain existed (no ``seq``) are accepted only as a prefix of the file;
the first chained record then binds that prefix through ``prev`` = sha256 of its bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

try:
    import fcntl
except ImportError:          # pragma: no cover - not on Linux
    fcntl = None

GENESIS = "0" * 64
LOG_NAME = "audit.jsonl"
HEAD_NAME = "audit.head"
REDACTED = "[redacted]"
_LOCK = threading.Lock()

# Key-like strings. Kept broad on purpose: a false positive costs a word in the log, a miss leaks a key.
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),                       # OpenAI / Anthropic style keys
    re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-.=+/]{8,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                    # GitHub tokens
    re.compile(r"AKIA[0-9A-Z]{16}"),                              # AWS access key ids
    re.compile(r"xox[abpr]-[A-Za-z0-9\-]{10,}"),                  # Slack tokens
    re.compile(r"(?i)(api[_-]?key|access[_-]?token|secret|password)\s*[=:]\s*[^\s,;\"']{6,}"),
]
SECRET_KEY_NAMES = re.compile(r"(?i)^(x-)?(api[_-]?key|authorization|proxy-authorization|(access|refresh|auth|bearer|id)?"
                              r"[_-]?token|(client[_-]?)?secret|password|passwd|cookie|set-cookie|private[_-]?key)$")
SECRET_ENV_NAMES = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)")


def _secret_env_values() -> list[str]:
    return sorted({v for k, v in os.environ.items() if SECRET_ENV_NAMES.search(k) and isinstance(v, str)
                   and len(v) >= 8}, key=len, reverse=True)


def scrub(value, _env: list[str] | None = None):
    """A copy of ``value`` with key-like strings replaced by ``[redacted]`` (dict keys that name a secret too)."""
    env = _secret_env_values() if _env is None else _env
    if isinstance(value, str):
        out = value
        for secret in env:
            if secret in out:
                out = out.replace(secret, REDACTED)
        for pattern in SECRET_PATTERNS:
            out = pattern.sub(REDACTED, out)
        return out
    if isinstance(value, dict):
        return {k: (REDACTED if isinstance(k, str) and SECRET_KEY_NAMES.search(k) and isinstance(v, str)
                    else scrub(v, env)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v, env) for v in value]
    return value


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_hash(prev: str, body: dict) -> str:
    return hashlib.sha256((prev + "\n" + _canonical(body)).encode("utf-8")).hexdigest()


def _check_dir(state_dir: Path) -> None:
    if state_dir.is_symlink():
        raise OSError(f"{state_dir.name} is a symbolic link")
    state_dir.mkdir(exist_ok=True)
    for name in (LOG_NAME, HEAD_NAME):
        if (state_dir / name).is_symlink():
            raise OSError(f"{name} is a symbolic link")


def _last_link(fd: int) -> tuple[int, str]:
    """(seq, hash) of the last chained record in the open log, or the legacy-prefix binding."""
    size = os.fstat(fd).st_size
    if size == 0:
        return 0, GENESIS
    chunk = min(size, 1 << 20)
    os.lseek(fd, size - chunk, os.SEEK_SET)
    tail = os.read(fd, chunk)
    for line in reversed(tail.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue        # a damaged line stays in the log (verify reports it); the chain goes on past it
        if isinstance(row, dict) and isinstance(row.get("seq"), int) and isinstance(row.get("hash"), str):
            return row["seq"], row["hash"]
        break
    # No chained record at the end: the whole file so far is a legacy prefix; bind it by its digest.
    os.lseek(fd, 0, os.SEEK_SET)
    data = b""
    while True:
        piece = os.read(fd, 1 << 20)
        if not piece:
            break
        data += piece
    return 0, hashlib.sha256(data).hexdigest()


def append(state_dir: str | Path, record: dict) -> dict:
    """Scrub, chain and append one record; update the head file. Returns the record as written.

    Raises ``OSError`` when it cannot be written (callers decide whether that withholds a result).
    """
    state = Path(state_dir)
    _check_dir(state)
    body = {k: v for k, v in scrub(dict(record)).items() if k not in ("seq", "prev", "hash")}
    path = state / LOG_NAME
    with _LOCK:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o644)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            seq, prev = _last_link(fd)
            size = os.fstat(fd).st_size
            if size:
                os.lseek(fd, size - 1, os.SEEK_SET)
                if os.read(fd, 1) != b"\n":
                    os.write(fd, b"\n")         # never glue a record onto a partly written line
            body["seq"] = seq + 1
            body["prev"] = prev
            body["hash"] = record_hash(prev, body)
            os.write(fd, (json.dumps(body, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
            head = (json.dumps({"seq": body["seq"], "hash": body["hash"]}) + "\n").encode("utf-8")
            tmp = state / (HEAD_NAME + ".tmp")
            hfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
            try:
                os.write(hfd, head)
            finally:
                os.close(hfd)
            os.replace(tmp, state / HEAD_NAME)
        finally:
            os.close(fd)
    return body


def verify(state_dir: str | Path, expect_head: str | None = None) -> dict:
    """Check the chain. Returns ``{ok, records, legacy_records, head, problems: [...]}``."""
    state = Path(state_dir)
    path = state / LOG_NAME
    problems: list[str] = []
    result = {"ok": False, "log": str(path), "records": 0, "legacy_records": 0, "head": None, "problems": problems}
    if path.is_symlink() or (state / HEAD_NAME).is_symlink():
        problems.append("the audit log or its head file is a symbolic link")
        return result
    if not path.exists():
        result["ok"] = not (state / HEAD_NAME).exists()
        if not result["ok"]:
            problems.append("the audit log is missing but its head file exists (log deleted)")
        return result
    data = path.read_bytes()
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    else:
        problems.append("the last line is incomplete")
    offset = 0
    expected_seq, prev = 1, None
    chained = 0
    legacy = 0
    for number, raw in enumerate(lines, 1):
        try:
            row = json.loads(raw)
        except ValueError:
            problems.append(f"line {number}: not JSON")
            offset += len(raw) + 1
            continue
        if not isinstance(row, dict):
            problems.append(f"line {number}: not an object")
        elif "seq" not in row:
            if chained:
                problems.append(f"line {number}: an unchained record after the chain started (inserted)")
            else:
                legacy += 1
        else:
            if prev is None:
                prev = GENESIS if legacy == 0 else hashlib.sha256(data[:offset]).hexdigest()
            body = {k: v for k, v in row.items() if k != "hash"}
            if row.get("seq") != expected_seq:
                problems.append(f"line {number}: seq {row.get('seq')} where {expected_seq} was expected "
                                "(record deleted, inserted, replayed or reordered)")
            if row.get("prev") != prev:
                problems.append(f"line {number}: prev does not match the hash of the record before it "
                                "(record deleted, inserted, replayed or reordered)")
            if row.get("hash") != record_hash(str(row.get("prev")), body):
                problems.append(f"line {number}: hash mismatch (record modified)")
            prev = row.get("hash")
            expected_seq = (row.get("seq") if isinstance(row.get("seq"), int) else expected_seq) + 1
            chained += 1
        offset += len(raw) + 1
    result["records"] = chained
    result["legacy_records"] = legacy
    result["head"] = prev
    head_path = state / HEAD_NAME
    if head_path.exists():
        try:
            head = json.loads(head_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            head = None
            problems.append("the head file cannot be read")
        if isinstance(head, dict):
            if head.get("seq") != chained or head.get("hash") != prev:
                problems.append(f"the head file names record {head.get('seq')} but the log ends at record {chained} "
                                "(records deleted from the end, or the log was replaced)")
    elif chained:
        problems.append("the head file is missing")
    if expect_head is not None and expect_head != prev:
        problems.append("the last record does not match the expected head hash")
    result["ok"] = not problems
    return result


__all__ = ["append", "verify", "scrub", "record_hash", "GENESIS", "LOG_NAME", "HEAD_NAME", "REDACTED"]
