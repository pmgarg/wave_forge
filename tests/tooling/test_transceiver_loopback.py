"""The library Transceiver (WInnForum TS-0008-aligned transceiver, host loopback model) and the
examples/transceiver_loopback waveform that drives it: validate, generate, build and
`wf test --strict` (package WINNF-XCVR, docs/review/07 section 6)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tooling_support import REPO, generate, need_freertos, need_runtime, wf

from wf import compiler, library

EXAMPLE = REPO / "examples" / "transceiver_loopback"
MODEL = EXAMPLE / "model.json"
LIBRARY_ENTRY = REPO / "library" / "components" / "transceiver.json"
LIBRARY_USER = REPO / "library" / "user" / "Transceiver"
TEMPLATE = REPO / "library" / "templates" / "6_transceiver_loopback.json"


def test_example_uses_the_library_definitions_unchanged():
    fragment = json.loads(LIBRARY_ENTRY.read_text(encoding="utf-8"))
    model = json.loads(MODEL.read_text(encoding="utf-8"))
    for key in ("messages", "interfaces"):
        assert {m["id"]: m for m in model[key]} == {m["id"]: m for m in fragment[key]}, key
    component = next(c for c in model["components"] if c["id"] == "Transceiver")
    assert {k: v for k, v in component.items() if k != "library"} == fragment["component"]


def test_example_records_its_library_origin_without_drift():
    """The example's Transceiver carries the provenance record of the current library entry, and
    `wf library check` reports it as tracked, current and unmodified (FIX-TOOLS n6)."""
    fragment = json.loads(LIBRARY_ENTRY.read_text(encoding="utf-8"))
    model = json.loads(MODEL.read_text(encoding="utf-8"))
    component = next(c for c in model["components"] if c["id"] == "Transceiver")
    assert component["library"] == library.entry_record("transceiver", fragment)
    assert component["library"] == {"name": "transceiver", "version": fragment["version"], "hash": fragment["hash"]}
    proc = wf("library", "check", MODEL, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["drift"] is False and report["stale_library_entries"] == []
    [row] = [r for r in report["components"] if r["component"] == "Transceiver"]
    assert row["status"] == "current" and row["locally_modified"] is False
    assert "Transceiver" not in report["untracked"]


def test_example_ships_the_library_logic_unchanged():
    shipped = EXAMPLE / "user" / "Transceiver"
    names = sorted(p.name for p in LIBRARY_USER.iterdir() if p.is_file())
    assert names == sorted(p.name for p in shipped.iterdir() if p.is_file())
    for name in names:
        assert (LIBRARY_USER / name).read_bytes() == (shipped / name).read_bytes(), name


def test_library_entry_has_the_transceiver_surface():
    fragment = json.loads(LIBRARY_ENTRY.read_text(encoding="utf-8"))
    interfaces = {i["id"]: i for i in fragment["interfaces"]}
    assert set(interfaces) == {"XcvrSamples", "XcvrBurstControl", "XcvrTuning", "XcvrManagement", "XcvrTime",
                               "XcvrEvents", "XcvrErrors", "XcvrGain", "XcvrRxPacketControl"}
    assert [o["id"] for o in interfaces["XcvrBurstControl"]["operations"]] == ["create", "stop"]
    block = next(m for m in fragment["messages"] if m["id"] == "XcvrSampleBlock")
    assert {"time_ns", "first_sample", "flags", "burst_id", "count", "iq"} <= {f["id"] for f in block["fields"]}
    comp = fragment["component"]
    assert comp["kind"] == "device"
    assert {p["id"] for p in comp["ports"] if p.get("optional")} == {"events", "errors", "gain"}
    props = {p["id"]: p for p in comp["properties"]}
    for capability in ("tx_channels", "rx_channels", "full_duplex", "min_carrier_hz", "max_carrier_hz",
                       "max_sample_rate_hz", "min_gain_mdb", "max_gain_mdb", "tuning_duration_ns",
                       "min_lead_time_ns", "time_coupling", "time_uncertainty_ns"):
        assert capability in props, capability
    assert "allocation" not in props["full_duplex"].get("kinds", []), "allocation needs an integer property"
    assert {i["target_kind"] for i in comp["implementations"]} >= {"linux", "rtos"}
    # WINNF-XCVR2: strobes, configurable channel counts, reset/strobe timing, error policy, AGC
    assert [o["id"] for o in interfaces["XcvrManagement"]["operations"]] == ["reset", "silence", "strobe"]
    for channels in ("tx_channels", "rx_channels"):
        assert props[channels]["access"] == "readwrite" and props[channels]["default"] == 1
        assert props[channels]["range"] == {"min": 1, "max": 4} and "configure" in props[channels]["kinds"]
    for knob in ("reset_duration_ns", "strobe_timeout_ns", "strobe_period_ns", "error_policy", "agc_enabled",
                 "agc_target_mdbfs", "agc_attack_mdb", "agc_decay_mdb"):
        assert props[knob]["access"] == "readwrite", knob
    for counter in ("channel_states", "strobes", "strobe_timeouts", "policy_actions", "agc_changes"):
        assert props[counter]["access"] == "readonly", counter
    ranged = {m["id"] for m in fragment["messages"] if any("range" in f for f in m["fields"])}
    assert {"XcvrSampleBlock", "XcvrBurstReq", "XcvrTuneReq", "XcvrStrobe", "XcvrRxPacketLength"} <= ranged
    # XCVR-LAST: the received packet length (TS-0008 setRxPacketsLength), 1..256, read back as a property
    assert [o["id"] for o in interfaces["XcvrRxPacketControl"]["operations"]] == ["set_length"]
    length = next(m for m in fragment["messages"] if m["id"] == "XcvrRxPacketLength")
    assert [(f["id"], f.get("range")) for f in length["fields"]] == [("length", {"min": 1, "max": 256})]
    assert props["rx_packet_length"]["access"] == "readonly" and props["rx_packet_length"]["default"] == 256
    assert {p["id"]: p["interface"] for p in comp["ports"]}["rx_packets"] == "XcvrRxPacketControl"


def test_example_validates_without_diagnostics():
    checked, diags = compiler.validate_model_file(MODEL)
    assert checked is not None
    assert [d for d in diags.to_list() if d["severity"] in ("error", "warning")] == []


def test_template_points_at_the_example():
    doc = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    assert doc["example"] == "transceiver_loopback" and "model" not in doc


@pytest.fixture(scope="module", params=["host_linux", "host_split"])
def loopback_report(request, tmp_path_factory):
    """host_linux: one Linux process. host_split: the transceiver on the RTOS simulator (rtos_c)."""
    need_runtime()
    if request.param == "host_split":
        need_freertos()
    tmp = tmp_path_factory.mktemp("xcvr_" + request.param)
    shutil.copytree(EXAMPLE / "user", tmp / "user")
    out = tmp / "out"
    proc = generate(MODEL, request.param, out, tmp / "user")
    assert proc.returncode == 0, proc.stderr
    proc = wf("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    proc = wf("test", out, "--strict", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, json.dumps(report)[:6000]
    return report


def test_wf_test_strict_passes_with_no_heap_use(loopback_report):
    report = loopback_report
    assert report["verdict"] == "PASS" and report["heap_violations"] == 0
    tests = report["component_tests"]
    assert tests["failed"] == 0 and tests["passed"] == 2 and tests["heap_violations"] == 0
    summary = report["system"]["run"]["summary"]
    assert summary["dropped"] == 0 and summary["heap_violations"] == 0
    model = json.loads(MODEL.read_text(encoding="utf-8"))
    connections = summary["connections"]
    assert {c.split("__")[0] for c in connections} == {c["id"] for c in model["assembly"]["connections"]}
    for conn_id, counters in connections.items():
        assert counters["sent"] > 0 and counters["delivered"] == counters["sent"], (conn_id, counters)


def test_bursts_stamps_and_errors_in_the_run(loopback_report):
    instances = loopback_report["system"]["run"]["summary"]["instances"]
    app, xcvr = instances["app"]["properties"], instances["xcvr"]["properties"]
    assert app["done"] is True
    assert app["accepted"] == app["bursts"], "every absolute burst is accepted"
    assert app["refused_late"] == 1 and xcvr["late_requests"] == 1, "the request in the past is refused as late"
    assert app["underflows_seen"] >= 1 and xcvr["tx_underflows"] >= 1, "the late block is an underflow"
    assert app["stamp_errors"] == 0, "every receive stamp is planned start + index / rate + loopback delay"
    # absolute bursts and the relative one come back complete (2 blocks each); the probe may lose its first
    assert app["rx_blocks"] >= 2 * (app["bursts"] + 1) and xcvr["rx_overflows"] == 0


def test_strobe_states_and_policy_in_the_run(loopback_report):
    """WINNF-XCVR2: the strobed burst starts at strobe + delay, channel state events are published
    (including RESETTING during the reset), and the default policy only reports."""
    instances = loopback_report["system"]["run"]["summary"]["instances"]
    app, xcvr = instances["app"]["properties"], instances["xcvr"]["properties"]
    assert app["strobed_ok"] is True, "the strobed burst starts exactly strobe time + delay"
    assert xcvr["strobes"] == 1 and xcvr["strobe_timeouts"] == 0
    assert app["state_events_seen"] > 0
    assert xcvr["policy_actions"] == 0, "error_policy 0 reports and takes no action"
    assert xcvr["agc_changes"] == 0, "AGC is off by default"
    assert xcvr["tx_state"] == 0 and xcvr["rx_state"] == 0 and xcvr["channel_states"] == 0, "all idle at the end"


def test_receive_packets_in_the_run(loopback_report):
    """XCVR-LAST: set_length(100) is accepted and 0 refused (error 8, length unchanged); the next
    block of 256 samples comes back as 100 + 100 + 56 with per-packet stamps; the others stay whole."""
    instances = loopback_report["system"]["run"]["summary"]["instances"]
    app, xcvr = instances["app"]["properties"], instances["xcvr"]["properties"]
    assert app["packets_ok"] is True and app["stamp_errors"] == 0
    assert xcvr["rx_packet_length"] == 100, "the accepted length stays in force"
    assert app["rx_packets"] == app["rx_blocks"] + 4, "two blocks of three packets, the others whole"
    assert xcvr["rx_blocks"] == app["rx_blocks"] and xcvr["rx_overflows"] == 0
