"""Architecture rules A-ARCH-01..13: one positive and one negative fixture per rule.

Fixtures are small mutations of the reference model. The rules run on a tolerant view, so a
mutation does not have to leave the model compilable.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from agent_support import binding_of, by_rule, conn_of, dep_of, impl_of, rule_ids

from wf.agent import checks


def arch(model: dict, dep: str, **thresholds) -> list:
    return checks.check_architecture(model, [dep], thresholds=thresholds or None)


def test_rule_table_is_complete_and_stable() -> None:
    ids = sorted(checks.RULES)
    assert ids == [f"A-ARCH-{n:02d}" for n in range(1, 18)] + [f"A-CODE-{n:02d}" for n in range(1, 11)]
    for row in checks.rule_table():
        assert row["severity"] in ("error", "warning", "info")
        assert row["rationale"] and "\n" not in row["rationale"]
        assert row["fix"]
    assert checks.explain_rule("A-ARCH-01")["source"] == "check"
    assert checks.explain_rule("E-LINK-01")["source"] == "compiler"
    assert checks.explain_rule("X-NOPE-99") is None


def test_every_finding_has_the_documented_shape(ref) -> None:
    findings = arch(ref, "zcu102")
    assert findings
    for f in findings:
        d = f.to_dict()
        assert set(d) == {"rule_id", "severity", "subject", "message", "evidence", "suggestion"}
        assert d["rule_id"] in checks.RULES and d["suggestion"]
        json.dumps(d)


# -- A-ARCH-01 ------------------------------------------------------------------
def test_arch01_rpmsg_on_data_link(ref) -> None:
    binding_of(ref, "zcu102", "c_app_mac")["transport"] = "rpmsg"
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-01")
    assert [f.subject for f in hits] == ["connection:c_app_mac"]
    assert hits[0].evidence["alternatives"] == ["shm_ring"]


def test_arch01_negative_shm_ring_and_control_over_rpmsg(ref) -> None:
    assert "A-ARCH-01" not in rule_ids(arch(ref, "zcu102"))
    binding_of(ref, "zcu102", "c_app_mac")["transport"] = "rpmsg"
    conn_of(ref, "c_app_mac")["class"] = "control"
    assert "A-ARCH-01" not in rule_ids(arch(ref, "zcu102"))


# -- A-ARCH-02 ------------------------------------------------------------------
def test_arch02_deadline_shorter_than_receiver_timer(ref) -> None:
    period = impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"]
    conn_of(ref, "c_app_mac")["deadline_us"] = period - 1
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-02")
    assert [f.subject for f in hits] == ["connection:c_app_mac"]
    assert hits[0].evidence["timer_period_us"] == period


def test_arch02_negative_deadline_not_shorter(ref) -> None:
    period = impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"]
    conn_of(ref, "c_app_mac")["deadline_us"] = period
    assert "A-ARCH-02" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-03 ------------------------------------------------------------------
def test_arch03_cross_domain_data_link_without_deadline(ref) -> None:
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-03")
    assert "connection:c_app_mac" in [f.subject for f in hits]
    assert all(f.severity == "info" for f in hits)


def test_arch03_negative_with_deadline_or_same_domain(ref) -> None:
    for conn in ref["assembly"]["connections"]:
        conn["deadline_us"] = 5000
    assert "A-ARCH-03" not in rule_ids(arch(ref, "zcu102"))
    for conn in ref["assembly"]["connections"]:
        conn.pop("deadline_us")
    assert "A-ARCH-03" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-04 ------------------------------------------------------------------
def test_arch04_queue_too_shallow_for_rates(ref) -> None:
    impl_of(ref, "AppSource", "linux_c")["timers"][0]["period_us"] = 1000
    impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"] = 100000
    conn_of(ref, "c_app_mac")["queue_depth"] = 64
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-04")
    assert [f.subject for f in hits] == ["connection:c_app_mac"]
    assert hits[0].evidence["needed"] == 100 and hits[0].evidence["queue_depth"] == 64


def test_arch04_negative_deep_enough(ref) -> None:
    impl_of(ref, "AppSource", "linux_c")["timers"][0]["period_us"] = 1000
    impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"] = 100000
    conn_of(ref, "c_app_mac")["queue_depth"] = 100
    assert "A-ARCH-04" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-05 ------------------------------------------------------------------
def test_arch05_receiver_below_sender_on_tight_deadline(ref) -> None:
    # mac.sched (sender) outranks app.rxc (receiver of c_mac_app) in the same process.
    impl_of(ref, "MacScheduler", "linux_c")["contexts"][0]["priority"] = 50
    impl_of(ref, "AppSource", "linux_c")["contexts"][1]["priority"] = 30
    conn_of(ref, "c_mac_app")["deadline_us"] = 1000
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-05")
    assert [f.subject for f in hits] == ["connection:c_mac_app"]
    assert hits[0].evidence["receiver_priority"] == 30 and hits[0].evidence["sender_priority"] == 50


def test_arch05_negative_no_tight_deadline_or_receiver_higher(ref) -> None:
    conn_of(ref, "c_mac_app")["deadline_us"] = 500000        # not tight
    assert "A-ARCH-05" not in rule_ids(arch(ref, "host_linux"))
    conn_of(ref, "c_mac_app")["deadline_us"] = 1000
    impl_of(ref, "AppSource", "linux_c")["contexts"][1]["priority"] = 90     # receiver now outranks the sender
    assert "connection:c_mac_app" not in [f.subject for f in by_rule(arch(ref, "host_linux"), "A-ARCH-05")]


# -- A-ARCH-06 ------------------------------------------------------------------
def test_arch06_several_high_rate_sources_on_one_context(ref) -> None:
    impl_of(ref, "AppSource", "linux_c")["timers"][0]["period_us"] = 1000
    impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"] = 500
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-06")
    assert [f.subject for f in hits] == ["context:mac.sched"]
    assert {s["kind"] for s in hits[0].evidence["sources"]} == {"timer", "port"}


def test_arch06_negative_slow_sources(ref) -> None:
    impl_of(ref, "AppSource", "linux_c")["timers"][0]["period_us"] = 50000
    impl_of(ref, "MacScheduler", "linux_c")["timers"][0]["period_us"] = 50000
    assert "A-ARCH-06" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-07 ------------------------------------------------------------------
def test_arch07_managed_feeds_strict(ref) -> None:
    impl_of(ref, "AppSource", "linux_c")["memory_profile"] = "MANAGED"
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-07")
    assert {f.subject for f in hits} == {"instance:app"}
    assert {f.evidence["strict_instance"] for f in hits} == {"mac", "phy"}


def test_arch07_negative_no_managed_instance(ref) -> None:
    assert "A-ARCH-07" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-08 ------------------------------------------------------------------
def _set_pdu_payload(model: dict, size: int) -> None:
    pdu = next(m for m in model["messages"] if m["id"] == "Pdu")
    next(f for f in pdu["fields"] if f["id"] == "payload")["max_bytes"] = size


def test_arch08_message_near_and_over_the_payload_limit(ref) -> None:
    _set_pdu_payload(ref, 3600)          # shm_ring between apu and rpu carries 4096
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-08")
    assert {f.subject for f in hits} == {"connection:c_app_mac", "connection:c_mac_app"}
    assert all(f.severity == "warning" and 0.8 < f.evidence["ratio"] <= 1 for f in hits)
    _set_pdu_payload(ref, 8000)
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-08")
    assert hits and all(f.severity == "error" and "does not fit" in f.message for f in hits)


def test_arch08_negative_small_message(ref) -> None:
    assert "A-ARCH-08" not in rule_ids(arch(ref, "zcu102"))


# -- A-ARCH-09 ------------------------------------------------------------------
def test_arch09_illustrative_pack_and_transports(ref) -> None:
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-09")
    assert {f.subject for f in hits} == {"board:zcu102", "board:zcu102/transports"}
    assert next(f for f in hits if f.subject == "board:zcu102").severity == "warning"


def test_arch09_negative_experimental_host_pack(ref) -> None:
    assert "A-ARCH-09" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-10 ------------------------------------------------------------------
def test_arch10_unused_message_interface_component(ref) -> None:
    ref["messages"].append({"id": "Spare", "version": "1.0.0", "fields": [{"id": "x", "type": "u8"}]})
    ref["interfaces"].append({"id": "SparePush", "version": "1.0.0", "style": "push", "message": "Spare"})
    ref["assembly"]["instances"] = [i for i in ref["assembly"]["instances"] if i["id"] != "phy"]
    subjects = {f.subject for f in by_rule(arch(ref, "host_linux"), "A-ARCH-10")}
    assert subjects == {"interface:SparePush", "component:PhyLoopback"}
    ref["interfaces"].pop()
    assert "message:Spare" in {f.subject for f in by_rule(arch(ref, "host_linux"), "A-ARCH-10")}


def test_arch10_negative_everything_used(ref) -> None:
    assert "A-ARCH-10" not in rule_ids(arch(ref, "host_linux"))


# -- A-ARCH-11 ------------------------------------------------------------------
def test_arch11_stack_below_floor(ref) -> None:
    impl_of(ref, "MacScheduler", "rtos_c")["contexts"][0]["stack_bytes"] = 512
    impl_of(ref, "AppSource", "linux_c")["contexts"][0]["stack_bytes"] = 4096
    hits = by_rule(arch(ref, "zcu102"), "A-ARCH-11")
    assert {f.subject for f in hits} == {"context:mac.sched", "context:app.gen"}
    assert {f.evidence["floor_bytes"] for f in hits} == {2048, 32768}


def test_arch11_negative_reference_stacks(ref) -> None:
    assert "A-ARCH-11" not in rule_ids(arch(ref, "zcu102"))


# -- A-ARCH-12 ------------------------------------------------------------------
def test_arch12_fan_in_above_threshold(ref) -> None:
    impl = impl_of(ref, "MacScheduler", "linux_c")
    impl["timers"].extend({"id": f"t{n}", "period_us": 100000, "overrun": "skip", "context": "sched"} for n in range(8))
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-12")
    assert [f.subject for f in hits] == ["context:mac.sched"]
    assert hits[0].evidence["fan_in"] == 2 + 9 and hits[0].evidence["limit"] == 8


def test_arch12_negative_and_threshold_is_configurable(ref) -> None:
    assert "A-ARCH-12" not in rule_ids(arch(ref, "host_linux"))
    assert "A-ARCH-12" in rule_ids(arch(ref, "host_linux", fan_in_max=2))


# -- A-ARCH-13 ------------------------------------------------------------------
def test_arch13_other_deployment_needs_missing_implementation(ref) -> None:
    # AppSource only has a linux implementation; another deployment puts it on the RTOS domain.
    next(p for p in dep_of(ref, "zcu102")["placements"] if p["instance"] == "app")["domain"] = "rpu"
    hits = by_rule(arch(ref, "host_linux"), "A-ARCH-13")
    assert [f.subject for f in hits] == ["component:AppSource"]
    assert hits[0].evidence["deployment"] == "zcu102" and hits[0].evidence["needed_target_kind"] == "rtos"


def test_arch13_negative_reference_model(ref) -> None:
    assert "A-ARCH-13" not in rule_ids(arch(ref, "host_linux"))


# -- whole report -----------------------------------------------------------------
def test_run_checks_report_on_reference_model(project: Path) -> None:
    report = checks.run_checks(project, "zcu102", cppcheck="off")
    assert report["compiler"]["ok"] and report["summary"]["errors"] == 0
    assert {f["rule_id"] for f in report["findings"]} == {"A-ARCH-03", "A-ARCH-06", "A-ARCH-09"}
    assert report["code_scan"]["user_dir_exists"] is False
    text = checks.format_report(report)
    assert "A-ARCH-09" in text and text.rstrip().endswith("note(s)")
    assert not (project.parent / ".wf").exists(), "the analysers must not write into the project"


def test_run_checks_never_raises_on_a_broken_model(tmp_path: Path) -> None:
    bad = tmp_path / "model.json"
    bad.write_text("{ not json", encoding="utf-8")
    report = checks.run_checks(bad, cppcheck="off")
    assert report["compiler"]["ok"] is False and report["findings"] == []
    half = tmp_path / "half.json"
    half.write_text(json.dumps({"schema_version": "0.2.0", "id": "X", "components": []}), encoding="utf-8")
    assert checks.run_checks(half, cppcheck="off")["compiler"]["ok"] is False


@pytest.mark.parametrize("dep", ["host_linux", "host_split", "host_full", "zcu102"])
def test_reference_deployments_have_no_error_findings(project: Path, dep: str) -> None:
    report = checks.run_checks(project, dep, cppcheck="off")
    assert report["summary"]["errors"] == 0
