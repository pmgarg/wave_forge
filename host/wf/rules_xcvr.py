"""Deployment rule for transceivers against the board's RF front ends (package WINNF-XCVR2).

A board pack may describe its RF front ends in ``rf_frontends[]`` (WINNF-XCVR, rules P-042 and
P-043 of wf.packsdk). A transceiver instance states what it offers through the standard
transceiver properties of the library ``Transceiver`` (aligned with WInnForum TS-0008 section 4:
channel counts, carrier range, sample rate, gain range, duplex). This module checks, per
deployment, that every such instance asks no more of the board's front end than the front end
offers ("expectations versus capabilities"). ``check_deployment`` in wf.rules_deploy calls
``check`` once per deployment; everything here only adds diagnostics.

Which instances: those of a component of kind ``device`` that declares both ``tx_channels`` and
``rx_channels`` (the WaveForge transceiver property convention). The values checked are the
instance's resolved property values: the assembly override of a readwrite property (the channel
counts), else the default (the readonly capabilities the component declares).

Which front end: the entry whose ``control_domain`` or ``stream_domain`` is the domain the
instance is placed on; otherwise, when the pack has exactly one entry, that entry (a host model
or a single front end serves every domain of the board). With several entries and none on the
instance's domain the instance is not judged (I-XCVR-01). A front-end value that is null
(not yet imported) is not judged either.

Rules
  E-XCVR-01  a transceiver property exceeds the board's front end: more transmit or receive
             channels, a carrier range or gain range reaching outside the front end's, a higher
             sample rate, or full duplex on a half-duplex front end; or a port of the transceiver
             on a stream interface (wf.streams) whose rate_hz is above the front end's sample rate
  I-XCVR-01  the pack has several RF front ends and none is on the instance's domain: the
             instance's properties are not checked
"""
from __future__ import annotations

from wf.diagnostics import Diagnostics

#: (property, front-end key, comparison) — "max": the instance value may not exceed the front
#: end's; "min": it may not be below it; "duplex": true needs a full-duplex front end.
CHECKS: tuple[tuple[str, str, str], ...] = (
    ("tx_channels", "tx_channels", "max"),
    ("rx_channels", "rx_channels", "max"),
    ("min_carrier_hz", "min_carrier_hz", "min"),
    ("max_carrier_hz", "max_carrier_hz", "max"),
    ("max_sample_rate_hz", "max_sample_rate_hz", "max"),
    ("min_gain_mdb", "min_gain_mdb", "min"),
    ("max_gain_mdb", "max_gain_mdb", "max"),
    ("full_duplex", "full_duplex", "duplex"),
)


def is_transceiver(component: dict) -> bool:
    props = {p.get("id") for p in component.get("properties", [])}
    return component.get("kind") == "device" and {"tx_channels", "rx_channels"} <= props


def _prop(component: dict, prop_id: str) -> dict | None:
    return next((p for p in component.get("properties", []) if p.get("id") == prop_id), None)


def _value(component: dict, instance: dict, prop_id: str):
    prop = _prop(component, prop_id)
    if prop is None:
        return None
    overrides = instance.get("properties", {})
    return overrides[prop_id] if prop_id in overrides else prop.get("default")


def _fix(component: dict, inst_id: str, prop_id: str, wanted: str) -> str:
    """How to fix: a readwrite property is set on the instance; a readonly one is the
    component's declared capability."""
    prop = _prop(component, prop_id) or {}
    if prop.get("access") == "readwrite":
        return (f"set {prop_id} of instance '{inst_id}' to {wanted} (assembly instance properties), or deploy on "
                "a board whose rf_frontends entry offers it")
    return (f"{prop_id} is a readonly capability of component '{component.get('id')}': use a transceiver component "
            f"(or implementation) that declares {wanted}, or deploy on a board whose rf_frontends entry offers it")


def frontend_for(pack: dict, domain_id: str) -> tuple[dict | None, bool]:
    """The front end that serves an instance on `domain_id`, and whether the choice was
    ambiguous (several entries, none on that domain)."""
    entries = [fe for fe in pack.get("rf_frontends", []) if isinstance(fe, dict)]
    on_domain = [fe for fe in entries if domain_id in (fe.get("control_domain"), fe.get("stream_domain"))]
    if on_domain:
        return on_domain[0], False
    if len(entries) == 1:
        return entries[0], False
    return None, len(entries) > 1


def _units(prop_id: str) -> str:
    if prop_id.endswith("_hz"):
        return " Hz"
    if prop_id.endswith("_mdb"):
        return " mdB"
    return ""


def check(model: dict, dep: dict, dpath: str, pack: dict, placed: dict, ppaths: dict[str, str],
          diags: Diagnostics) -> None:
    if not pack.get("rf_frontends"):
        return
    components = {c.get("id"): c for c in model.get("components", [])}
    instances = {i.get("id"): i for i in model.get("assembly", {}).get("instances", [])}
    board = pack.get("id", dep.get("board", "?"))
    for inst_id in sorted(placed):
        instance = instances.get(inst_id, {})
        component = components.get(instance.get("component"), {})
        if not is_transceiver(component):
            continue
        domain_id = placed[inst_id]["domain"]["id"]
        path = ppaths.get(inst_id, dpath)
        fe, ambiguous = frontend_for(pack, domain_id)
        if fe is None:
            if ambiguous:
                names = ", ".join(f"'{e.get('id')}'" for e in pack.get("rf_frontends", []))
                diags.info("I-XCVR-01", path,
                           f"transceiver instance '{inst_id}' on domain '{domain_id}': board '{board}' has several RF "
                           f"front ends ({names}) and none is on that domain, so its properties are not checked "
                           "against one (E-XCVR-01)",
                           "set control_domain or stream_domain of the front end it uses to that domain")
            continue
        for prop_id, fe_key, how in CHECKS:
            have = fe.get(fe_key)
            want = _value(component, instance, prop_id)
            if have is None or want is None or isinstance(want, (dict, list, str)):
                continue
            units = _units(prop_id)
            what = f"transceiver instance '{inst_id}' ({component.get('id')})"
            where = f"RF front end '{fe.get('id')}' of board '{board}'"
            if how == "max" and want > have:
                diags.error("E-XCVR-01", path,
                            f"{what} declares {prop_id} {want}{units}, above the {where} ({fe_key} {have}{units})",
                            _fix(component, inst_id, prop_id, f"at most {have}"))
            elif how == "min" and want < have:
                diags.error("E-XCVR-01", path,
                            f"{what} declares {prop_id} {want}{units}, below the {where} ({fe_key} {have}{units})",
                            _fix(component, inst_id, prop_id, f"at least {have}"))
            elif how == "duplex" and want is True and have is False:
                diags.error("E-XCVR-01", path,
                            f"{what} declares full_duplex true, but the {where} is half duplex",
                            _fix(component, inst_id, prop_id, "full_duplex false (transmit and receive bursts "
                                                              "never at the same time)"))
        _check_stream_rates(model, component, inst_id, fe, board, path, diags)


def _check_stream_rates(model: dict, component: dict, inst_id: str, fe: dict, board: str, path: str,
                        diags: Diagnostics) -> None:
    """A port of the transceiver on a stream interface (wf.streams) carries samples at its
    rate_hz: no faster than the front end's max_sample_rate_hz."""
    have = fe.get("max_sample_rate_hz")
    if have is None:
        return
    interfaces = {i.get("id"): i for i in model.get("interfaces", [])}
    for port in component.get("ports", []):
        rate = interfaces.get(port.get("interface"), {}).get("rate_hz")
        if isinstance(rate, (int, float)) and not isinstance(rate, bool) and rate > have:
            diags.error("E-XCVR-01", path,
                        f"port '{port.get('id')}' of transceiver instance '{inst_id}' streams interface "
                        f"'{port.get('interface')}' at rate_hz {rate:g} Hz, above the RF front end '{fe.get('id')}' "
                        f"of board '{board}' (max_sample_rate_hz {have} Hz)",
                        f"lower rate_hz of stream interface '{port.get('interface')}' to at most {have}, or deploy on "
                        "a board whose rf_frontends entry offers it")


__all__ = ["CHECKS", "check", "frontend_for", "is_transceiver"]
