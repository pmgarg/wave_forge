"""Interface style ``stream``: baseband sample blocks (package WINNF-XCVR2, gap row T3).

A stream interface declares the samples it carries instead of a message::

    {"id": "RxIq", "version": "1.0.0", "style": "stream",
     "sample_type": "ci16", "block_samples": 256, "rate_hz": 1920000}

It is lowered, before every other lowering step and the semantic rules, to a push interface of
the same id (ports and connections are unchanged: a stream is one-way, like push) and a
generated message ``<interface id>Block``, the transceiver sample block convention of
WInnForum TS-0008 section 3.1.8 (SamplesTransmission / SamplesReception) as used by the library
``XcvrSampleBlock``:

    channel u8, flags u8 (1 burst start, 2 burst end, 4 time_ns valid), burst_id u32,
    block_seq u32, first_sample u64, time_ns u64, count u16 (range 1 .. block_samples),
    iq: array of 2 * block_samples interleaved I/Q values

``sample_type`` gives the element type of ``iq``: ``ci16`` i16, ``ci32`` i32, ``cf32`` f32. The
lowered push interface keeps ``sample_type``, ``block_samples`` and ``rate_hz``, so the IR and
the rules after lowering (E-XCVR-01 compares ``rate_hz`` with the board's RF front end) still
see them; the message id it names is the generated one. Lowering is idempotent: a push
interface with those keys is checked to name the generated message, unchanged.

Every backend sees an ordinary push interface and message: the generated range check of
``count`` (WINNF-XCVR2, T12) refuses a block that claims more samples than it holds.

Rule
  E-STREAM-01  a stream interface that cannot be lowered: it also names a message, request,
               reply or operations; the generated message id is taken or too long; or a push
               interface that carries stream keys does not name its generated message, or that
               message is not the generated one; or stream keys on a request_reply or operations
               interface

Pure: never changes its input; a model without stream keys is returned as the same object.
"""
from __future__ import annotations

import copy
import re

from wf.diagnostics import Diagnostics

STREAM_KEYS = ("sample_type", "block_samples", "rate_hz")
SAMPLE_ELEM = {"ci16": "i16", "ci32": "i32", "cf32": "f32"}
#: The C-name rule of model ids (schemas/model.schema.json $defs/id).
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_OTHER_KEYS = ("message", "request", "reply", "operations")


def block_message_id(interface_id: str) -> str:
    return f"{interface_id}Block"


def block_message(iface: dict) -> dict:
    """The message a stream interface is lowered to."""
    n = int(iface["block_samples"])
    sample_type = iface["sample_type"]
    rate = iface["rate_hz"]
    return {
        "id": block_message_id(iface["id"]),
        "version": iface["version"],
        "description": (f"Sample block of stream interface {iface['id']}: up to {n} {sample_type} samples "
                        f"({rate:g} samples/s), iq holds count interleaved I/Q pairs. first_sample: index of "
                        "the first sample in its burst; time_ns: its transceiver time. flags: 1 burst start, "
                        "2 burst end, 4 time_ns valid")[:500],
        "fields": [
            {"id": "channel", "type": "u8"},
            {"id": "flags", "type": "u8"},
            {"id": "burst_id", "type": "u32"},
            {"id": "block_seq", "type": "u32"},
            {"id": "first_sample", "type": "u64"},
            {"id": "time_ns", "type": "u64"},
            {"id": "count", "type": "u16", "range": {"min": 1, "max": n}},
            {"id": "iq", "type": "array", "elem": SAMPLE_ELEM[sample_type], "count": 2 * n},
        ],
    }


def has_streams(model: dict) -> bool:
    return any(isinstance(i, dict) and (i.get("style") == "stream" or any(k in i for k in STREAM_KEYS))
               for i in model.get("interfaces", []))


def lower_streams(model: dict | None, diags: Diagnostics) -> dict | None:
    """The model with every stream interface lowered to push and its block message added
    (see the module text). None passes through, and None is returned on E-STREAM-01."""
    if model is None or not has_streams(model):
        return model
    local = Diagnostics()
    messages = {m.get("id"): m for m in model.get("messages", [])}
    out_interfaces, added = [], []
    for ii, iface in enumerate(model["interfaces"]):
        path = f"/interfaces/{ii}"
        style = iface.get("style")
        if style in ("request_reply", "operations"):
            for key in STREAM_KEYS:
                if key in iface:
                    local.error("E-STREAM-01", f"{path}/{key}",
                                f"interface '{iface.get('id')}' has style '{style}', which has no '{key}'",
                                "sample_type, block_samples and rate_hz belong to a stream interface")
            out_interfaces.append(copy.deepcopy(iface))
            continue
        if style == "push" and not any(k in iface for k in STREAM_KEYS):
            out_interfaces.append(copy.deepcopy(iface))
            continue
        missing = [k for k in STREAM_KEYS if k not in iface]
        if missing:   # the schema requires them on a stream; a push interface with only some of them
            local.error("E-STREAM-01", path, f"interface '{iface.get('id')}' has stream keys but lacks "
                                             f"{', '.join(missing)}", "a stream needs sample_type, block_samples "
                                                                      "and rate_hz")
            continue
        wanted = block_message(iface)
        if style == "stream":
            for key in _OTHER_KEYS:
                if key in iface:
                    local.error("E-STREAM-01", f"{path}/{key}",
                                f"stream interface '{iface['id']}' has '{key}': its message is generated "
                                f"('{wanted['id']}')", "remove the key")
            if not _ID.match(wanted["id"]):
                local.error("E-STREAM-01", path, f"the message id '{wanted['id']}' generated for stream interface "
                                                 f"'{iface['id']}' is longer than 64 characters",
                            "shorten the interface id")
            elif wanted["id"] in messages or any(m["id"] == wanted["id"] for m in added):
                local.error("E-STREAM-01", path, f"the message id '{wanted['id']}' generated for stream interface "
                                                 f"'{iface['id']}' is already used by a message",
                            "rename the message or the interface")
            else:
                added.append(wanted)
            lowered = {k: copy.deepcopy(v) for k, v in iface.items() if k not in _OTHER_KEYS}
            lowered.update(style="push", message=wanted["id"])
            out_interfaces.append(lowered)
            continue
        # a push interface with stream keys: the lowered form, kept as it is when it matches
        have = messages.get(iface.get("message"))
        if iface.get("message") != wanted["id"] or have is None or \
                {k: have.get(k) for k in ("version", "fields")} != {k: wanted[k] for k in ("version", "fields")}:
            local.error("E-STREAM-01", path,
                        f"push interface '{iface.get('id')}' carries stream keys but does not name the generated "
                        f"message '{wanted['id']}' with its fields",
                        "write it as style stream, or remove sample_type, block_samples and rate_hz")
        out_interfaces.append(copy.deepcopy(iface))
    diags.extend(local)
    if local.has_errors:
        return None
    if not added and out_interfaces == model["interfaces"]:
        return model
    out = dict(model)
    out["messages"] = [*copy.deepcopy(model.get("messages", [])), *added]
    out["interfaces"] = out_interfaces
    return out


__all__ = ["SAMPLE_ELEM", "STREAM_KEYS", "block_message", "block_message_id", "has_streams", "lower_streams"]
