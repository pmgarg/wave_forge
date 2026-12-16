"""Deterministic diagnostics with stable rule identifiers."""
from __future__ import annotations

from dataclasses import dataclass, asdict

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass(frozen=True)
class Diagnostic:
    rule_id: str      # e.g. "E-REF-01"
    severity: str     # error | warning | info
    path: str         # JSON-pointer-like location in the model
    message: str
    hint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def format(self) -> str:
        hint = f" (hint: {self.hint})" if self.hint else ""
        return f"{self.severity.upper():7} {self.rule_id:10} {self.path}: {self.message}{hint}"


def _path_key(path: str) -> list[tuple[int, int, str]]:
    """Sort key of a model path: numeric segments in numeric order (/bindings/2 before /bindings/10)."""
    return [(0, int(seg), "") if seg.isascii() and seg.isdigit() else (1, 0, seg) for seg in path.split("/")]


class Diagnostics:
    """Collects diagnostics; output order is deterministic."""

    def __init__(self) -> None:
        self._items: list[Diagnostic] = []

    def error(self, rule_id: str, path: str, message: str, hint: str = "") -> None:
        self._items.append(Diagnostic(rule_id, "error", path, message, hint))

    def warning(self, rule_id: str, path: str, message: str, hint: str = "") -> None:
        self._items.append(Diagnostic(rule_id, "warning", path, message, hint))

    def info(self, rule_id: str, path: str, message: str, hint: str = "") -> None:
        self._items.append(Diagnostic(rule_id, "info", path, message, hint))

    def extend(self, other: "Diagnostics") -> None:
        self._items.extend(other._items)

    @property
    def items(self) -> list[Diagnostic]:
        return sorted(set(self._items),
                      key=lambda d: (SEVERITY_ORDER[d.severity], d.rule_id, _path_key(d.path), d.message))

    @property
    def has_errors(self) -> bool:
        return any(d.severity == "error" for d in self._items)

    def to_list(self) -> list[dict]:
        return [d.to_dict() for d in self.items]
