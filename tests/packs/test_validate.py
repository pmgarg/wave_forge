"""`wf pack validate`: schema and every semantic rule, each with a passing and a failing pack."""
from __future__ import annotations

import copy
import json

import pytest

from wf import packsdk
from wf.model import load_json

from packsupport import FIXTURES, REPO, link_of, rule_ids, transport_of, write_pack

ALL = ["control", "data", "event"]


def _t(tid, classes=None, q="illustrative", **extra):
    return {"id": tid, "classes": classes or ALL, "qualification": q, **extra}


# --- mutations that must raise exactly the named rule ---------------------------------
def m_schema_missing_links(p):
    del p["links"]


def m_schema_unknown_key(p):
    # `hardware` was the example until contract request P-1 gave it a place in the schema.
    p["vendor_extras"] = {"address_map": []}


def m_schema_base_not_hex(p):
    p["memory_regions"][0]["base"] = "1234"


def m_dup_domain(p):
    p["domains"].append(copy.deepcopy(p["domains"][0]))


def m_link_unknown_endpoint(p):
    link_of(p, "apu", "pl")["b"] = "nowhere"


def m_dup_link_reversed(p):
    p["links"].append({"a": "rpu", "b": "apu", "transports": [_t("shm_ring", max_payload_bytes=1024)]})


def m_no_self_link(p):
    p["links"] = [link for link in p["links"] if not (link["a"] == "rpu" and link["b"] == "rpu")]


def m_self_link_without_in_process(p):
    link = link_of(p, "apu", "apu")
    link["transports"] = [t for t in link["transports"] if t["id"] not in ("direct", "local_queue")]


def m_local_queue_between_domains(p):
    link_of(p, "apu", "rpu")["transports"].append(_t("local_queue"))


def m_direct_between_domains(p):
    link_of(p, "apu", "pl")["transports"].append(_t("direct"))


def m_axi_lite_between_software(p):
    link_of(p, "apu", "rpu")["transports"].append(_t("axi_lite", ["control"]))


def m_axi_lite_fpga_to_fpga(p):
    link_of(p, "pl", "pl")["transports"].append(_t("axi_lite", ["control"]))


def m_axi_stream_between_software(p):
    link_of(p, "apu", "apu")["transports"].append(_t("axi_stream", ["data"]))


def m_rpmsg_linux_to_linux(p):
    link_of(p, "apu", "apu")["transports"].append(_t("rpmsg", ["control"], max_payload_bytes=496))


def m_rpmsg_to_fpga(p):
    link_of(p, "rpu", "pl")["transports"].append(_t("rpmsg", ["control"], max_payload_bytes=496))


def m_no_fpga_section(p):
    del p["fpga"]


def m_fpga_section_without_domain(p):
    p["domains"] = [d for d in p["domains"] if d["kind"] != "fpga"]
    p["links"] = [link for link in p["links"] if "pl" not in (link["a"], link["b"])]


def m_region_unknown_domain(p):
    p["memory_regions"][0]["shared_by"] = ["apu", "rpu", "ghost"]


def m_regions_overlap(p):
    p["memory_regions"][0]["base"] = "0x60000000"
    p["memory_regions"].append({"id": "second", "size_bytes": 1048576, "base": "0x603FF000",
                                "shared_by": ["apu", "rpu"]})


def m_transport_above_pack(p):
    transport_of(p, "apu", "apu", "local_queue")["qualification"] = "experimental"


def m_experimental_with_null_base(p):
    p["qualification"] = "experimental"


def m_no_compiler(p):
    del p["domains"][0]["toolchain"]["cc"]


def m_no_toolchain_at_all(p):
    del p["domains"][1]["toolchain"]


def m_rpmsg_for_data(p):
    transport_of(p, "apu", "rpu", "rpmsg")["classes"] = ["control", "data"]


def m_rpmsg_big_payload(p):
    transport_of(p, "apu", "rpu", "rpmsg")["max_payload_bytes"] = 497


def m_dup_transport(p):
    link_of(p, "apu", "pl")["transports"].append(_t("axi_lite", ["control"]))


def m_dup_region(p):
    p["memory_regions"].append(copy.deepcopy(p["memory_regions"][0]))


def m_os_kind_mismatch(p):
    p["domains"][0]["os"] = "freertos"


def m_fpga_with_os(p):
    p["domains"][2]["os"] = "linux"


def m_shm_without_region(p):
    del p["memory_regions"]


def m_region_only_fpga(p):
    p["memory_regions"].append({"id": "plram", "size_bytes": 65536, "base": None, "shared_by": ["pl"]})


def m_region_domain_twice(p):
    p["memory_regions"][0]["shared_by"] = ["apu", "rpu", "apu"]


def m_unknown_family(p):
    p["soc_family"] = "no_such_family"


def m_foreign_cluster(p):
    p["domains"][0]["cluster"] = "cortex-a72"


def m_placeholder_part(p):
    p["fpga"]["part"] = packsdk.PART_PLACEHOLDER


def m_qualified(p):
    p["qualification"] = "qualified"
    p["memory_regions"][0]["base"] = "0x60000000"


# WINNF-TIME: the optional timebases section
def _tb(**extra):
    return {"id": "terminal", "kind": "terminal", "source": "pl_counter", "readable_from": ["apu", "rpu", "pl"], **extra}


def m_timebase_unknown_domain(p):
    p["timebases"] = [_tb(readable_from=["apu", "nowhere"])]


def m_timebase_duplicate_id(p):
    p["timebases"] = [_tb(), _tb(source="soc_system_counter")]


def m_timebase_host_clock_on_board(p):
    p["timebases"] = [_tb(source="host_monotonic")]


def m_schema_timebase_bad_kind(p):
    p["timebases"] = [_tb(kind="wallclock")]


# WINNF-XCVR: the optional rf_frontends section
def _fe(**extra):
    return {"id": "fe0", "chip": "AD9361", "qualification": "illustrative", "values": "nominal",
            "control_path": "linux_iio", "control_domain": "apu", "stream_domain": "pl", **extra}


def m_rf_unknown_domain(p):
    p["rf_frontends"] = [_fe(stream_domain="nowhere")]


def m_rf_duplicate_id(p):
    p["rf_frontends"] = [_fe(), _fe(chip="AD9371")]


def m_rf_carrier_range_inverted(p):
    p["rf_frontends"] = [_fe(min_carrier_hz=6000000000, max_carrier_hz=70000000)]


def m_rf_measured_in_illustrative_pack(p):
    p["rf_frontends"] = [_fe(values="measured")]


def m_rf_host_model_on_board(p):
    p["rf_frontends"] = [_fe(values="host_model", control_path="host_loopback_model")]


def m_schema_rf_bad_control_path(p):
    p["rf_frontends"] = [_fe(control_path="magic")]


NEGATIVE = [
    ("P-001", "error", m_schema_missing_links),
    ("P-001", "error", m_schema_unknown_key),
    ("P-001", "error", m_schema_base_not_hex),
    ("P-010", "error", m_dup_domain),
    ("P-011", "error", m_link_unknown_endpoint),
    ("P-012", "error", m_dup_link_reversed),
    ("P-013", "error", m_no_self_link),
    ("P-013", "error", m_self_link_without_in_process),
    ("P-014", "error", m_local_queue_between_domains),
    ("P-014", "error", m_direct_between_domains),
    ("P-015", "error", m_axi_lite_between_software),
    ("P-015", "error", m_axi_lite_fpga_to_fpga),
    ("P-015", "error", m_axi_stream_between_software),
    ("P-016", "error", m_rpmsg_linux_to_linux),
    ("P-016", "error", m_rpmsg_to_fpga),
    ("P-017", "error", m_no_fpga_section),
    ("P-017", "error", m_fpga_section_without_domain),
    ("P-018", "error", m_region_unknown_domain),
    ("P-019", "error", m_regions_overlap),
    ("P-020", "error", m_transport_above_pack),
    ("P-021", "error", m_experimental_with_null_base),
    ("P-022", "error", m_no_compiler),
    ("P-022", "error", m_no_toolchain_at_all),
    ("P-023", "warning", m_rpmsg_for_data),
    ("P-024", "warning", m_rpmsg_big_payload),
    ("P-025", "error", m_dup_transport),
    ("P-026", "error", m_dup_region),
    ("P-027", "error", m_os_kind_mismatch),
    ("P-027", "error", m_fpga_with_os),
    ("P-028", "error", m_shm_without_region),
    ("P-029", "warning", m_region_only_fpga),
    ("P-029", "warning", m_region_domain_twice),
    ("P-030", "warning", m_unknown_family),
    ("P-031", "warning", m_foreign_cluster),
    ("P-032", "warning", m_placeholder_part),
    ("P-033", "info", m_qualified),
    ("P-001", "error", m_schema_timebase_bad_kind),
    ("P-040", "error", m_timebase_unknown_domain),
    ("P-040", "error", m_timebase_duplicate_id),
    ("P-041", "error", m_timebase_host_clock_on_board),
    ("P-001", "error", m_schema_rf_bad_control_path),
    ("P-042", "error", m_rf_unknown_domain),
    ("P-042", "error", m_rf_duplicate_id),
    ("P-042", "error", m_rf_carrier_range_inverted),
    ("P-043", "error", m_rf_measured_in_illustrative_pack),
    ("P-043", "error", m_rf_host_model_on_board),
]


def test_valid_timebases_raise_no_rule(zynq_pack, host_pack):
    """WINNF-TIME: a complete timebase entry on a board pack and on a host pack is accepted."""
    zynq_pack["timebases"] = [_tb(resolution_ns=4, rate_uncertainty_ppb=20000, counter_hz=250000000,
                                  mmio_base=None, sync="pps")]
    host_pack["timebases"] = [_tb(source="host_monotonic", readable_from=[d["id"] for d in host_pack["domains"]])]
    for pack in (zynq_pack, host_pack):
        diags = packsdk.validate_pack(pack, file_stem=pack["id"])
        assert diags.items == [], [d.format() for d in diags.items]


def test_positive_fixture_raises_no_rule(zynq_pack, host_pack):
    """The valid packs are the positive fixture of every rule: nothing fires on them."""
    for pack in (zynq_pack, host_pack):
        diags = packsdk.validate_pack(pack, file_stem=pack["id"])
        assert diags.items == [], [d.format() for d in diags.items]


@pytest.mark.parametrize("rule,severity,mutate", NEGATIVE, ids=[f"{r}-{m.__name__[2:]}" for r, _, m in NEGATIVE])
def test_negative_fixture_raises_its_rule(zynq_pack, rule, severity, mutate):
    assert rule not in rule_ids(packsdk.validate_pack(zynq_pack, file_stem="tboard"))   # positive
    broken = copy.deepcopy(zynq_pack)
    mutate(broken)
    diags = packsdk.validate_pack(broken, file_stem="tboard")
    hits = [d for d in diags.items if d.rule_id == rule]
    assert hits, f"{rule} did not fire; got {[d.format() for d in diags.items]}"
    assert {d.severity for d in hits} == {severity}
    if severity == "error":
        # The mutation is minimal: no unrelated error rule fires.
        assert rule_ids(diags, "error") == {rule}, [d.format() for d in diags.items]


def test_every_rule_in_the_catalogue_has_a_negative_case():
    covered = {rule for rule, _, _ in NEGATIVE} | {"P-002", "P-003", "P-034"}   # the file rules are below
    assert covered == set(packsdk.RULES)
    for rule, severity, _ in NEGATIVE:
        assert packsdk.RULES[rule][0] == severity


# --- positive cases that sit close to a rule's edge -------------------------------------
def test_axi_stream_fpga_to_fpga_is_allowed(zynq_pack):
    assert transport_of(zynq_pack, "pl", "pl", "axi_stream")
    assert "P-015" not in rule_ids(packsdk.validate_pack(zynq_pack))


def test_adjacent_regions_do_not_overlap(zynq_pack):
    zynq_pack["memory_regions"][0]["base"] = "0x60000000"   # 4 MiB
    zynq_pack["memory_regions"].append({"id": "second", "size_bytes": 4096, "base": "0x60400000",
                                        "shared_by": ["apu", "rpu"]})
    assert "P-019" not in rule_ids(packsdk.validate_pack(zynq_pack))
    zynq_pack["memory_regions"][1]["base"] = "0x603FFFFF"
    assert "P-019" in rule_ids(packsdk.validate_pack(zynq_pack))


def test_null_bases_never_count_as_overlap(zynq_pack):
    zynq_pack["memory_regions"].append({"id": "second", "size_bytes": 4096, "base": None,
                                        "shared_by": ["apu", "rpu"]})
    assert "P-019" not in rule_ids(packsdk.validate_pack(zynq_pack))


def test_transport_may_be_below_the_pack(zynq_pack):
    zynq_pack["qualification"] = "experimental"
    zynq_pack["memory_regions"][0]["base"] = "0x60000000"
    assert rule_ids(packsdk.validate_pack(zynq_pack), "error") == set()


def test_experimental_needs_bases_only_outside_host_simulation(zynq_pack, host_pack):
    zynq_pack["qualification"] = "experimental"
    assert "P-021" in rule_ids(packsdk.validate_pack(zynq_pack))
    zynq_pack["memory_regions"][0]["base"] = "0x60000000"
    assert "P-021" not in rule_ids(packsdk.validate_pack(zynq_pack))
    host_pack["qualification"] = "experimental"
    assert host_pack["memory_regions"][0]["base"] is None
    assert rule_ids(packsdk.validate_pack(host_pack), "error") == set()


def test_region_not_behind_an_inter_domain_ring_may_stay_null(zynq_pack):
    zynq_pack["qualification"] = "experimental"
    zynq_pack["memory_regions"][0]["base"] = "0x60000000"
    zynq_pack["memory_regions"].append({"id": "scratch", "size_bytes": 4096, "base": None, "shared_by": ["apu"]})
    assert "P-021" not in rule_ids(packsdk.validate_pack(zynq_pack))


def test_host_execution_domain_needs_no_compiler(host_pack):
    for dom in host_pack["domains"]:
        dom.pop("toolchain", None)
    assert "P-022" not in rule_ids(packsdk.validate_pack(host_pack))


def test_host_shm_ring_needs_no_region(host_pack):
    del host_pack["memory_regions"]
    assert "P-028" not in rule_ids(packsdk.validate_pack(host_pack))


def test_rpmsg_at_default_payload_is_quiet(zynq_pack):
    assert transport_of(zynq_pack, "apu", "rpu", "rpmsg")["max_payload_bytes"] == 496
    assert not {"P-023", "P-024"} & rule_ids(packsdk.validate_pack(zynq_pack))


def test_pack_without_fpga_and_without_rtos_is_valid(zynq_pack):
    zynq_pack["domains"] = zynq_pack["domains"][:1]
    zynq_pack["links"] = [link_of(zynq_pack, "apu", "apu")]
    del zynq_pack["fpga"], zynq_pack["memory_regions"]
    zynq_pack["soc_family"] = "no_such_family"
    assert rule_ids(packsdk.validate_pack(zynq_pack), "error") == set()


def test_schema_errors_suppress_semantic_rules(zynq_pack):
    zynq_pack["domains"].append(copy.deepcopy(zynq_pack["domains"][0]))
    zynq_pack["bogus"] = 1
    assert rule_ids(packsdk.validate_pack(zynq_pack)) == {"P-001"}


# --- the two rules about the file itself ---------------------------------------------
def test_p002_id_must_match_file_name(tmp_path, zynq_pack, cli):
    good = write_pack(tmp_path, zynq_pack)
    assert cli("validate", str(good))[0] == 0
    bad = write_pack(tmp_path, zynq_pack, name="other_name")
    code, out, err = cli("validate", str(bad))
    assert code == 2 and "P-002" in err and "INVALID" in out


def test_p003_unreadable_or_duplicate_keys(tmp_path, cli):
    broken = tmp_path / "broken.json"
    broken.write_text('{"id": "broken", ')
    code, out, _ = cli("validate", str(broken), "--json")
    report = json.loads(out)
    assert code == 2 and report["valid"] is False and report["diagnostics"][0]["rule_id"] == "P-003"
    dup = tmp_path / "dup.json"
    dup.write_text('{"id": "dup", "id": "dup"}')
    code, out, _ = cli("validate", str(dup), "--json")
    assert code == 2 and "duplicate key" in json.loads(out)["diagnostics"][0]["message"]


def test_p034_a_base_needs_an_import_record(tmp_path, zynq_pack, cli):
    """The rule against invented addresses: a hand-typed base is rejected, an imported one is accepted."""
    path = write_pack(tmp_path, zynq_pack)
    assert cli("validate", str(path))[0] == 0                                    # null base: fine

    typed = copy.deepcopy(zynq_pack)
    typed["memory_regions"][0]["base"] = "0x60400000"                            # typed by hand
    write_pack(tmp_path, typed)
    code, _, err = cli("validate", str(path))
    assert code == 2 and "P-034" in err and "no import record" in err

    write_pack(tmp_path, zynq_pack)                                              # back to null, then import
    assert cli("import", "tboard", "--dts", str(FIXTURES / "synthetic_2cell.dts"), "--region",
               "ipc_shm=wf_ipc_shm", "--write", packs=tmp_path)[0] == 0
    assert load_json(path)["memory_regions"][0]["base"] == "0x60400000"
    assert cli("validate", str(path))[0] == 0

    edited = load_json(path)                                                     # edited after the import
    edited["memory_regions"][0]["base"] = "0x70000000"
    write_pack(tmp_path, edited)
    code, _, err = cli("validate", str(path))
    assert code == 2 and "P-034" in err

    (tmp_path / "hw" / "tboard.hw.json").write_text("{ not json")                # unreadable sidecar
    assert cli("validate", str(path))[0] == 2


def test_p034_does_not_apply_to_host_simulation(tmp_path, host_pack, cli):
    host_pack["memory_regions"][0]["base"] = "0x1000"
    path = write_pack(tmp_path, host_pack)
    code, _, err = cli("validate", str(path))
    assert code == 0 and "P-034" not in err


# --- command behaviour ----------------------------------------------------------------
def test_validate_exit_codes_and_json(tmp_path, zynq_pack, cli):
    path = write_pack(tmp_path, zynq_pack)
    code, out, _ = cli("validate", str(path), "--json")
    report = json.loads(out)
    assert code == 0 and report["valid"] is True and report["counts"] == {"error": 0, "warning": 0, "info": 0}

    m_rpmsg_for_data(zynq_pack)                 # a warning alone keeps exit code 0
    write_pack(tmp_path, zynq_pack)
    code, out, _ = cli("validate", str(path), "--json")
    assert code == 0 and json.loads(out)["counts"]["warning"] == 1

    m_local_queue_between_domains(zynq_pack)    # an error gives exit code 2
    write_pack(tmp_path, zynq_pack)
    code, out, _ = cli("validate", str(path), "--json")
    report = json.loads(out)
    assert code == 2 and report["valid"] is False
    assert {d["rule_id"] for d in report["diagnostics"] if d["severity"] == "error"} == {"P-014"}
    assert all(set(d) == {"rule_id", "severity", "path", "message", "hint"} for d in report["diagnostics"])


def test_validate_by_id_and_unknown_id(packs_tmp, cli):
    assert cli("validate", "zcu102", packs=packs_tmp)[0] == 0
    code, _, err = cli("validate", "no_such_board", packs=packs_tmp)
    assert code == 2 and "not found" in err


def test_rules_command_lists_the_catalogue(cli):
    code, out, _ = cli("rules", "--json")
    rules = json.loads(out)["rules"]
    assert code == 0 and [r["id"] for r in rules] == sorted(packsdk.RULES)


def test_soc_family_templates_are_valid_and_carry_no_addresses():
    assert {"zynqmp", "host", "linux_fpga"} <= set(packsdk.list_families())
    for family in packsdk.list_families():
        template = packsdk.load_family(family)
        text = json.dumps(template)
        assert '"base"' not in text and '"qualification"' not in text
        assert "part" not in template.get("fpga", {})
    schema = load_json(REPO / "packs" / "soc" / "schema" / "soc-family.schema.json")
    region = schema["properties"]["memory_regions"]["items"]
    assert "base" not in region["properties"] and region["additionalProperties"] is False


def test_fixture_directory_is_marked_synthetic():
    for path in FIXTURES.iterdir():
        if path.is_file():
            assert "SYNTHETIC FIXTURE" in path.read_text(), path.name


# --------------------------------------------------------------------------- contract requests P-1 and P-3

def _schema_rules(pack: dict) -> list[str]:
    from wf.diagnostics import Diagnostics
    from wf.model import validate_pack_schema
    diags = Diagnostics()
    validate_pack_schema(pack, diags)
    return [f"{d.rule_id} {d.path}" for d in diags.items]


P1_HARDWARE = {"device": "xczu9eg", "address_map": [
    {"instance": "axi_dma_0", "base": "0xA0000000", "size_bytes": 65536, "master_bus_interface": "M_AXI_HPM0_FPD",
     "mem_type": "REGISTER"}]}
P1_IMPORTS = [{"kind": "hwh", "file": "design_1.hwh", "sha256": "0" * 64}]


def test_pack_schema_p1_p3_fields_are_accepted_and_frozen_packs_stay_valid():
    for name in ("host_sim", "zcu102"):
        frozen = load_json(REPO / "packs" / "boards" / f"{name}.json")
        assert _schema_rules(frozen) == [], name
    pack = copy.deepcopy(load_json(REPO / "packs" / "boards" / "zcu102.json"))
    pack["hardware"] = P1_HARDWARE
    pack["imports"] = P1_IMPORTS
    pack["soc_family_version"] = "1.0.2"
    if pack.get("memory_regions"):
        pack["memory_regions"][0]["source"] = "reserved-memory/vdev0buffer@3ed40000"
    assert _schema_rules(pack) == []


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(imports=[{**P1_IMPORTS[0], "sha256": "xyz"}]),
    lambda p: p.update(imports=[{**P1_IMPORTS[0], "kind": "bit"}]),
    lambda p: p.update(hardware={**P1_HARDWARE, "extra": 1}),
    lambda p: p.update(hardware={"address_map": [{"instance": "x", "base": "A000", "size_bytes": 1}]}),
    lambda p: p.update(hardware={"device": "<script>"}),
    lambda p: p.update(soc_family_version="1.0 beta"),
])
def test_pack_schema_p1_p3_fields_are_checked(mutate):
    pack = copy.deepcopy(load_json(REPO / "packs" / "boards" / "zcu102.json"))
    mutate(pack)
    assert any(r.startswith("E-SCHEMA-02") for r in _schema_rules(pack))
