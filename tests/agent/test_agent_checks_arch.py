"""Architecture rules A-ARCH-01..13 and A-ARCH-17: one positive and one negative fixture per rule.

A-ARCH-14..16 (the SCA-completion shapes) are in test_agent_shapes.py.

Fixtures are small mutations of the reference model. The rules run on a tolerant view, so a
mutation does not have to leave the model compilable.
"""
from __future__ import annotations

import copy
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


# -- A-ARCH-17 ------------------------------------------------------------------
def direct(model: dict, *conn_ids: str, dep: str = "host_linux") -> dict:
    for conn_id in conn_ids:
        binding_of(model, dep, conn_id)["transport"] = "direct"
    return model


def direct_reasons(model: dict, conn_id: str) -> list[str]:
    hit = [f for f in by_rule(arch(model, "host_linux"), "A-ARCH-17") if f.subject == f"connection:{conn_id}"]
    return hit[0].evidence["reasons"] if hit else []


def test_arch17_direct_into_a_single_sender_component_without_timers_is_safe(ref) -> None:
    # phy has no timer, one input, and its sender (mac) has one context.
    assert "A-ARCH-17" not in rule_ids(arch(direct(ref, "c_mac_phy"), "host_linux"))
    assert "A-ARCH-17" not in rule_ids(arch(ref, "host_split"))


def test_arch17_direct_into_a_component_with_timers_and_other_inputs(ref) -> None:
    hits = by_rule(arch(direct(ref, "c_app_mac"), "host_linux"), "A-ARCH-17")
    assert [f.subject for f in hits] == ["connection:c_app_mac"]
    f = hits[0]
    assert f.severity == "error" and "has timer(s) slot" in f.message
    ev = f.evidence
    assert ev["receiver_timers"] == ["slot"] and ev["senders"] == ["app", "phy"] and ev["sender_contexts"] == 2
    assert ev["receiver_inputs"] == ["c_app_mac", "c_phy_mac"] and ev["cycle"] == []
    assert len(ev["reasons"]) == 4
    assert any("c_phy_mac (local_queue)" in r for r in ev["reasons"])
    assert any("several senders (app, phy)" in r for r in ev["reasons"])
    assert any("'app' has 2 contexts" in r for r in ev["reasons"])
    # The finding carries the typed proposal that removes it, and the suggestion names it.
    assert ev["proposal"] == {"tool": "bind_transport", "arguments": {
        "deployment": "host_linux", "connection_id": "c_app_mac", "transport": "local_queue"}}
    assert "local_queue" in f.suggestion and "bind_transport" in f.suggestion


def test_arch17_each_condition_alone(ref) -> None:
    # Timer in the receiver: app has one input, from mac, which has one context.
    timer = direct_reasons(direct(copy.deepcopy(ref), "c_mac_app"), "c_mac_app")
    assert len(timer) == 1 and "receiver 'app' has timer(s) tick" in timer[0]

    # From here on mac has no timer and app has one context, so only the bindings decide.
    base = copy.deepcopy(ref)
    impl_of(base, "MacScheduler", "linux_c")["timers"] = []
    app = impl_of(base, "AppSource", "linux_c")
    app["contexts"] = app["contexts"][:1]
    app["handlers"] = [{"port": "rx", "context": "gen"}]
    several = direct_reasons(direct(copy.deepcopy(base), "c_app_mac", "c_phy_mac"), "c_app_mac")
    assert len(several) == 1 and "several senders (app, phy)" in several[0]
    mixed = direct_reasons(direct(copy.deepcopy(base), "c_app_mac"), "c_app_mac")
    assert len(mixed) == 2 and "not direct: c_phy_mac (local_queue)" in mixed[0]

    # Sender with two contexts: app -> a mac without timer whose only input is this connection.
    lone = copy.deepcopy(ref)
    impl_of(lone, "MacScheduler", "linux_c")["timers"] = []
    lone["assembly"]["connections"] = [c for c in lone["assembly"]["connections"] if c["id"] != "c_phy_mac"]
    dep = dep_of(lone, "host_linux")
    dep["bindings"] = [b for b in dep["bindings"] if b["connection"] != "c_phy_mac"]
    two = direct_reasons(direct(lone, "c_app_mac"), "c_app_mac")
    assert len(two) == 1 and "sender 'app' has 2 contexts" in two[0]


def test_arch17_cycle_of_direct_connections(ref) -> None:
    impl_of(ref, "MacScheduler", "linux_c")["timers"] = []
    hits = {f.subject: f for f in by_rule(arch(direct(ref, "c_mac_phy", "c_phy_mac"), "host_linux"), "A-ARCH-17")}
    assert sorted(hits) == ["connection:c_mac_phy", "connection:c_phy_mac"]
    assert hits["connection:c_mac_phy"].evidence["cycle"] == ["mac", "phy", "mac"]
    assert hits["connection:c_phy_mac"].evidence["cycle"] == ["phy", "mac", "phy"]
    # c_mac_phy has the cycle as its only reason: without the way back it is the safe case.
    assert len(hits["connection:c_mac_phy"].evidence["reasons"]) == 1
    assert "form a cycle (mac -> phy -> mac)" in hits["connection:c_mac_phy"].evidence["reasons"][0]


def test_arch17_proposal_from_the_finding_removes_it(project: Path, make_kernel) -> None:
    model = json.loads(project.read_text(encoding="utf-8"))
    direct(model, "c_app_mac")
    project.write_text(json.dumps(model, indent=2), encoding="utf-8")
    kernel = make_kernel()
    report = kernel.call("run_checks", {"deployment": "host_linux"})
    finding = next(f for f in report["findings"] if f["rule_id"] == "A-ARCH-17")
    proposal = finding["evidence"]["proposal"]
    result = kernel.call(proposal["tool"], proposal["arguments"])
    assert result["ok"] is True and result["new_errors"] == []
    after = kernel.proposals.load(result["id"])["resulting_model"]
    assert "A-ARCH-17" not in rule_ids(checks.check_architecture(after, ["host_linux"]))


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
