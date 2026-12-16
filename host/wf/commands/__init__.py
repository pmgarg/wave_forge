"""CLI extension point: every module in this package that defines register(subparsers) is loaded."""
from __future__ import annotations

import importlib
import pkgutil


def register(subparsers) -> None:
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        module = importlib.import_module(f"{__name__}.{info.name}")
        hook = getattr(module, "register", None)
        if callable(hook):
            hook(subparsers)
