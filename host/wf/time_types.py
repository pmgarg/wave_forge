"""WINNF-TIME2: the model type ``time``.

A ``time`` is the runtime's ``wf_time`` (runtime/include/wf/wf.h, "WINNF-TIME"): a signed count
of nanoseconds, its uncertainty in ns, the id of the timebase it is counted in, and flags.

- A message field ``{"id": "at", "type": "time"}`` is a ``wf_time`` member of the C message and
  16 bytes on the wire: i64 ns, u32 uncertainty_ns, u16 timebase, u16 flags (little endian).
- A property ``{"id": "start_at", "type": "time", "access": ..., "default": {"ns": 0,
  "timebase": "tai", "uncertainty_ns": 1000}}`` is lowered here, before the semantic rules, to a
  struct property with the members of ``wf_time`` in its order (ns i64, uncertainty_ns u32,
  tb u16, flags u16), marked ``"time": true``. Every backend that handles struct properties
  (SCA descriptors, --set, reports) handles it as such; the native generator gives it the C type
  ``wf_time`` (same layout, checked by a static assertion in the generated code). Values in the
  model name the timebase (``timebase``); ``uncertainty_ns`` is optional (0). Without a default
  the property is unknown: ns 0, timebase terminal, uncertainty WF_TIME_UNCERTAINTY_UNKNOWN.

Rule E-PROP-07 reports a time value or declaration that cannot be lowered. Pure; never changes
its input; a model without time properties is returned as the same object.
"""
from __future__ import annotations

import copy

from wf.diagnostics import Diagnostics

#: Timebase names and ids, as wf_time_timebase_str / WF_TB_* in wf.h.
TIMEBASES: dict[str, int] = {"monotonic": 0, "terminal": 1, "tai": 2, "utc": 3}
TIMEBASES.update({f"specific{n}": 16 + n for n in range(16)})
TIMEBASES.update({f"xcvr{n}": 32 + n for n in range(16)})
TIMEBASE_NAMES: dict[int, str] = {v: k for k, v in TIMEBASES.items()}

#: Reserved uncertainty code (wf.h): no reference, the value means nothing.
UNCERTAINTY_UNKNOWN = 0xFFFFFFFE
UNCERTAINTY_MAX = 0xFFFFFFFF
#: Bytes of a time on the wire and in C (sizeof(wf_time)).
TIME_WIRE_BYTES = 16
#: The members of wf_time, in order: (id, model scalar type).
TIME_FIELDS = (("ns", "i64"), ("uncertainty_ns", "u32"), ("tb", "u16"), ("flags", "u16"))

_I64 = (-2**63, 2**63 - 1)
_VALUE_KEYS = {"ns", "timebase", "uncertainty_ns"}
_NOT_FOR_TIME = ("range", "max_length", "fields", "elem", "max_count", "units")


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def time_value(value, path: str, diags: Diagnostics) -> dict | None:
    """The struct value of a time written in the model, or None (E-PROP-07 reported)."""
    if not isinstance(value, dict):
        diags.error("E-PROP-07", path, f"a time value is an object, not {value!r}",
                    'write {"ns": <integer>, "timebase": "tai"} (uncertainty_ns is optional)')
        return None
    unknown = sorted(set(value) - _VALUE_KEYS)
    if unknown:
        diags.error("E-PROP-07", path, f"unknown key(s) in a time value: {', '.join(unknown)}",
                    "a time value has ns, timebase and optionally uncertainty_ns")
        return None
    ok = True
    ns = value.get("ns")
    if not _int(ns) or not _I64[0] <= ns <= _I64[1]:
        diags.error("E-PROP-07", f"{path}/ns", f"ns must be an integer of 64 bits, not {ns!r}")
        ok = False
    tb = value.get("timebase")
    if tb not in TIMEBASES:
        diags.error("E-PROP-07", f"{path}/timebase", f"unknown timebase {tb!r}",
                    "monotonic, terminal, tai, utc, specific0..specific15 or xcvr0..xcvr15")
        ok = False
    unc = value.get("uncertainty_ns", 0)
    if not _int(unc) or not 0 <= unc <= UNCERTAINTY_MAX:
        diags.error("E-PROP-07", f"{path}/uncertainty_ns",
                    f"uncertainty_ns must be an integer from 0 to {UNCERTAINTY_MAX}, not {unc!r}")
        ok = False
    if not ok:
        return None
    return {"ns": ns, "uncertainty_ns": unc, "tb": TIMEBASES[tb], "flags": 0}


def _lower_property(prop: dict, path: str, diags: Diagnostics) -> dict | None:
    bad = [k for k in _NOT_FOR_TIME if k in prop]
    if bad:
        diags.error("E-PROP-07", path, f"a time property has no {', '.join(bad)}",
                    "remove the key(s); the value names its timebase")
        return None
    if "default" in prop:
        default = time_value(prop["default"], f"{path}/default", diags)
        if default is None:
            return None
    else:
        default = {"ns": 0, "uncertainty_ns": UNCERTAINTY_UNKNOWN, "tb": TIMEBASES["terminal"], "flags": 0}
    out = {k: copy.deepcopy(v) for k, v in prop.items() if k != "default"}
    out["type"] = "struct"
    out["time"] = True
    out["fields"] = [{"id": fid, "type": ftype, "default": default[fid]} for fid, ftype in TIME_FIELDS]
    return out


def has_time_properties(model: dict) -> bool:
    return any(p.get("type") == "time" for c in model.get("components", []) for p in c.get("properties", []))


def lower_time_properties(model: dict | None, diags: Diagnostics) -> dict | None:
    """The model with every time property lowered to its struct form (see the module text).
    None passes through; a model without time properties is returned as the same object."""
    if model is None or not has_time_properties(model):
        return model
    local = Diagnostics()
    out = dict(model)
    out["components"] = []
    time_props: dict[str, set[str]] = {}
    for ci, comp in enumerate(model["components"]):
        props = []
        for pi, prop in enumerate(comp.get("properties", [])):
            if prop.get("type") == "time":
                lowered = _lower_property(prop, f"/components/{ci}/properties/{pi}", local)
                time_props.setdefault(comp["id"], set()).add(prop["id"])
                props.append(lowered if lowered is not None else copy.deepcopy(prop))
            else:
                props.append(copy.deepcopy(prop))
        out["components"].append({**copy.deepcopy({k: v for k, v in comp.items() if k != "properties"}),
                                  "properties": props})
    # Instance values in the assembly are written as time values too.
    assembly = copy.deepcopy(model.get("assembly", {}))
    for ii, inst in enumerate(assembly.get("instances", [])):
        names = time_props.get(inst.get("component"), set())
        for pid, value in list(inst.get("properties", {}).items()):
            if pid in names:
                lowered = time_value(value, f"/assembly/instances/{ii}/properties/{pid}", local)
                if lowered is not None:
                    inst["properties"][pid] = lowered
    if "assembly" in model:
        out["assembly"] = assembly
    diags.extend(local)
    return None if local.has_errors else out


__all__ = ["TIMEBASES", "TIMEBASE_NAMES", "TIME_FIELDS", "TIME_WIRE_BYTES", "UNCERTAINTY_UNKNOWN",
           "time_value", "lower_time_properties", "has_time_properties"]
