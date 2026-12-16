"""Declared ranges of message fields (package WINNF-XCVR2, gap row T12).

A message field of a numeric scalar type, or an array of one, may declare ``"range": {"min": ..,
"max": ..}`` like a property does. The native generator turns it into
``<Message>_range_violation()`` and into a check in the receive shim of every provides port that
carries the message: an out-of-range message never reaches ``on_<port>``; the generated code
counts it and calls ``on_<port>_out_of_range`` instead (see docs/review/wp/WINNF-XCVR2.md).

Rules
  E-MSG-01  a field range that cannot be honoured: on a bool or bytes field (or an array of bool),
            min above max, or a bound of an integer field that is not a value of its type
"""
from __future__ import annotations

from wf.diagnostics import Diagnostics

INT_RANGES = {"u8": (0, 2**8 - 1), "u16": (0, 2**16 - 1), "u32": (0, 2**32 - 1), "u64": (0, 2**64 - 1),
              "i8": (-2**7, 2**7 - 1), "i16": (-2**15, 2**15 - 1), "i32": (-2**31, 2**31 - 1),
              "i64": (-2**63, 2**63 - 1)}
FLOAT_TYPES = ("f32", "f64")


def numeric_type(field: dict) -> str | None:
    """The scalar type a field range applies to (the element type of an array), or None."""
    ftype = field.get("elem") if field.get("type") == "array" else field.get("type")
    return ftype if ftype in INT_RANGES or ftype in FLOAT_TYPES else None


def check_field_ranges(model: dict, diags: Diagnostics) -> None:
    for mi, msg in enumerate(model.get("messages", [])):
        for fi, field in enumerate(msg.get("fields", [])):
            rng = field.get("range")
            if rng is None:
                continue
            path = f"/messages/{mi}/fields/{fi}/range"
            ftype = numeric_type(field)
            if ftype is None:
                what = field.get("elem") if field.get("type") == "array" else field.get("type")
                diags.error("E-MSG-01", path, f"'range' does not apply to field '{field.get('id')}' of type {what}",
                            "declare ranges on integer or floating-point fields (or arrays of them) only")
                continue
            bad = False
            for key in ("min", "max"):
                bound = rng.get(key)
                if bound is None:
                    continue
                if ftype in INT_RANGES:
                    lo, hi = INT_RANGES[ftype]
                    if isinstance(bound, bool) or (isinstance(bound, float) and not bound.is_integer()) \
                            or not lo <= bound <= hi:
                        diags.error("E-MSG-01", f"{path}/{key}",
                                    f"range {key} {bound!r} of field '{field.get('id')}' is not a value of {ftype}")
                        bad = True
            if not bad and "min" in rng and "max" in rng and rng["min"] > rng["max"]:
                diags.error("E-MSG-01", path,
                            f"range of field '{field.get('id')}' of message '{msg.get('id')}': min {rng['min']} is "
                            f"above max {rng['max']}")


__all__ = ["INT_RANGES", "check_field_ranges", "numeric_type"]
