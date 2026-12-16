"""`wf pack new`: scaffolding from SoC family templates, and proof that new boards need no core change."""
from __future__ import annotations

import json

import pytest

from wf import compiler, packsdk
from wf.model import load_json

from packsupport import REF_MODEL, REPO, retargeted_model, rule_ids

BOARDS = REPO / "packs" / "boards"


def test_new_scaffolds_a_valid_illustrative_pack(tmp_path, cli):
    code, out, err = cli("new", "myboard", "--family", "zynqmp", "--name", "My board",
                         "--part", "xczu9eg-ffvb1156-2-e", "--out", str(tmp_path))
    assert code == 0, err
    path = tmp_path / "myboard.json"
    assert f"created {path}" in out
    pack = load_json(path)
    assert pack["id"] == "myboard" and pack["soc_family"] == "zynqmp" and pack["qualification"] == "illustrative"
    assert all(t["qualification"] == "illustrative" for link in pack["links"] for t in link["transports"])
    assert all(r["base"] is None for r in pack["memory_regions"])      # no invented address
    assert "zynqmp" in pack["provenance"] and "not imported" in pack["provenance"]
    assert cli("validate", str(path))[0] == 0
    assert packsdk.validate_pack(pack, file_stem="myboard").items == []


def test_new_refuses_to_overwrite(tmp_path, cli):
    args = ("new", "myboard", "--family", "zynqmp", "--name", "My board", "--out", str(tmp_path))
    assert cli(*args)[0] == 0
    before = (tmp_path / "myboard.json").read_bytes()
    code, _, err = cli(*args)
    assert code == 2 and "already exists" in err
    assert (tmp_path / "myboard.json").read_bytes() == before


def test_new_default_output_is_the_board_directory(tmp_path, monkeypatch, cli):
    monkeypatch.setattr(packsdk, "boards_dir", lambda: tmp_path / "boards")
    assert cli("new", "defboard", "--family", "host", "--name", "Default dir")[0] == 0
    assert (tmp_path / "boards" / "defboard.json").is_file()


@pytest.mark.parametrize("argv,needle", [
    (("new", "9bad", "--family", "zynqmp", "--name", "x"), "must match"),
    (("new", "ok", "--family", "nope", "--name", "x"), "not found"),
    (("new", "ok", "--family", "zynqmp", "--name", "x", "--part", "bad part!"), "plausible"),
    (("new", "ok", "--family", "zynqmp", "--name", "x", "--toolchain", "ghost=gcc"), "unknown domain"),
    (("new", "ok", "--family", "zynqmp", "--name", "x", "--toolchain", "pl=gcc"), "FPGA domain"),
    (("new", "ok", "--family", "zynqmp", "--name", "x", "--toolchain", "apu"), "DOMAIN=CC"),
])
def test_new_rejects_bad_arguments(tmp_path, cli, argv, needle):
    code, _, err = cli(*argv, "--out", str(tmp_path))
    assert code == 2 and needle in err
    assert list(tmp_path.iterdir()) == []


def test_new_into_an_unwritable_place_is_an_error_not_a_traceback(tmp_path, cli):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    code, _, err = cli("new", "x", "--family", "zynqmp", "--name", "x", "--out", str(blocker / "sub"))
    assert code == 5 and "error:" in err


def test_new_without_part_marks_a_placeholder(tmp_path, cli):
    code, _, err = cli("new", "nopart", "--family", "zynqmp", "--name", "No part", "--out", str(tmp_path))
    pack = load_json(tmp_path / "nopart.json")
    assert code == 0 and "P-032" in err
    assert pack["fpga"]["part"] == packsdk.PART_PLACEHOLDER
    assert next(d for d in pack["domains"] if d["kind"] == "fpga")["arch"] == "unspecified"
    assert "placeholder" in pack["provenance"]


def test_new_toolchain_override(tmp_path, cli):
    assert cli("new", "tc", "--family", "linux_fpga", "--name", "tc", "--toolchain",
               "apu=arm-linux-gnueabihf-gcc,arm-linux-gnueabihf-g++", "--out", str(tmp_path))[0] == 0
    apu = load_json(tmp_path / "tc.json")["domains"][0]
    assert apu["toolchain"]["cc"] == "arm-linux-gnueabihf-gcc" and apu["toolchain"]["cxx"] == "arm-linux-gnueabihf-g++"


def test_zynqmp_template_reproduces_the_zcu102_structure():
    """The family template is the structure of the frozen zcu102 pack, field for field."""
    reference = load_json(BOARDS / "zcu102.json")
    scaffold = packsdk.scaffold_pack("zcu102", "zynqmp", reference["name"], part=reference["fpga"]["part"])
    for key in ("pack_version", "soc_family", "qualification", "domains", "memory_regions", "links", "fpga"):
        assert scaffold[key] == reference[key], key
    # same key order, so files diff cleanly; the optional `timebases` (WINNF-TIME) and
    # `rf_frontends` (WINNF-XCVR) are board data a scaffold does not invent
    assert list(scaffold) == [k for k in reference if k not in ("timebases", "rf_frontends")]


def test_host_template_reproduces_the_host_sim_structure():
    reference = load_json(BOARDS / "host_sim.json")
    scaffold = packsdk.scaffold_pack("host_sim", "host", reference["name"])
    for link in reference["links"]:
        for transport in link["transports"]:
            transport["qualification"] = "illustrative"    # a scaffold never claims more
    for key in ("domains", "memory_regions", "links", "fpga"):
        assert scaffold[key] == reference[key], key


def test_format_pack_matches_the_house_style_byte_for_byte():
    for name in ("host_sim", "zcu102", "zcu111", "linux_fpga_generic"):
        path = BOARDS / f"{name}.json"
        assert packsdk.format_pack(load_json(path)) == path.read_text(), name


# --- the compiler accepts scaffolded boards with no core change ------------------------
def test_compiler_accepts_a_scaffolded_board_for_a_retargeted_deployment(tmp_path, cli):
    packs = tmp_path / "packs"
    assert cli("new", "brandnew", "--family", "zynqmp", "--name", "Brand new board",
               "--part", "xczu7ev-ffvc1156-2-e", "--out", str(packs))[0] == 0
    model = retargeted_model(tmp_path, "zcu102", "brandnew")
    ir, diags = compiler.compile_file(model, "zcu102", [packs])
    assert ir is not None, [d.format() for d in diags.items]
    assert ir["board"]["id"] == "brandnew" and ir["board"]["fpga"]["part"] == "xczu7ev-ffvc1156-2-e"
    assert {p["id"] for p in ir["processes"]} == {"apu_main", "rpu_main", "pl_top"}


def test_reference_deployment_retargets_to_zcu111_by_board_id_only(tmp_path):
    """Second board of the family: only the deployment's board id changes; everything else resolves the same."""
    base, base_diags = compiler.compile_file(REF_MODEL, "zcu102")
    assert base is not None, [d.format() for d in base_diags.items]
    model = retargeted_model(tmp_path, "zcu102", "zcu111")
    ir, diags = compiler.compile_file(model, "zcu102")
    assert ir is not None, [d.format() for d in diags.items]
    assert not diags.has_errors
    assert ir["board"]["id"] == "zcu111" and ir["board"]["soc_family"] == "zynqmp"
    assert ir["board"]["fpga"]["part"] == "xczu28dr-ffvg1517-2-e"
    for key in ("messages", "interfaces", "components", "instances", "connections", "processes",
                "start_order", "memory_ledger"):
        assert ir[key] == base[key], key
    # The domains differ only in the FPGA device name.
    assert [{**d, "arch": None} for d in ir["domains"]] == [{**d, "arch": None} for d in base["domains"]]
    assert ir["pack_digest"] != base["pack_digest"]


def test_generic_board_rejects_the_rtos_placement_with_a_clear_diagnostic(tmp_path):
    model = retargeted_model(tmp_path, "zcu102", "linux_fpga_generic")
    ir, diags = compiler.compile_file(model, "zcu102")
    assert ir is None
    errors = [d for d in diags.items if d.severity == "error"]
    assert [d.rule_id for d in errors] == ["E-DEP-03"]
    assert "board 'linux_fpga_generic' has no domain 'rpu'" in errors[0].message
    assert errors[0].path.endswith("/placements/1")    # the MAC placement, and only it


def test_generic_board_accepts_a_linux_plus_fpga_deployment(tmp_path):
    """The differently structured board works for a deployment that fits it (MAC on Linux, PHY in the FPGA)."""
    model = json.loads(REF_MODEL.read_text())
    model["deployments"].append({
        "id": "generic", "board": "linux_fpga_generic",
        "placements": [
            {"instance": "app", "domain": "apu", "implementation": "linux_c"},
            {"instance": "mac", "domain": "apu", "implementation": "linux_c"},
            {"instance": "phy", "domain": "pl", "implementation": "fpga_sv"}],
        "bindings": [
            {"connection": "c_app_mac", "transport": "local_queue"},
            {"connection": "c_mac_phy", "transport": "axi_stream"},
            {"connection": "c_phy_mac", "transport": "axi_stream"},
            {"connection": "c_mac_app", "transport": "local_queue"}]})
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, "generic")
    assert ir is not None, [d.format() for d in diags.items]
    assert [d["id"] for d in ir["domains"]] == ["apu", "pl"]
    assert {c["transport"]["id"] for c in ir["connections"]} == {"local_queue", "axi_stream"}
    # The generic board offers no shared-memory link to an RTOS: binding one is refused.
    model["deployments"][-1]["bindings"][0]["transport"] = "rpmsg"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, "generic")
    assert ir is None and "E-LINK-01" in {d.rule_id for d in diags.items}


# --- the packs shipped in the repository ------------------------------------------------
@pytest.mark.parametrize("path", sorted(BOARDS.glob("*.json")), ids=lambda p: p.stem)
def test_every_repository_pack_validates(path):
    pack, diags = packsdk.validate_pack_file(path)
    assert pack is not None and not diags.has_errors, [d.format() for d in diags.items]
    if pack["qualification"] == "illustrative" and pack["soc_family"] != "host":
        assert all(r.get("base") is None for r in pack.get("memory_regions", [])), \
            "an illustrative pack with a base address needs an import record"


def test_repository_packs_and_their_levels(cli):
    code, out, _ = cli("list", "--json")
    rows = {r["id"]: r for r in json.loads(out)["packs"]}
    assert code == 0 and {"host_sim", "zcu102", "zcu111", "linux_fpga_generic"} <= set(rows)
    assert all(r["valid"] for r in rows.values())
    assert rows["host_sim"]["qualification"] == "experimental"
    assert {rows[b]["qualification"] for b in ("zcu102", "zcu111", "linux_fpga_generic")} == {"illustrative"}
    assert rows["zcu111"]["soc_family"] == "zynqmp" and rows["linux_fpga_generic"]["soc_family"] == "linux_fpga"
    assert rows["linux_fpga_generic"]["domains"] == ["apu:linux/linux", "pl:fpga/none"]


def test_generic_pack_part_is_a_marked_placeholder():
    _, diags = packsdk.validate_pack_file(BOARDS / "linux_fpga_generic.json")
    assert rule_ids(diags) == {"P-032"}


def test_show_text_and_json(cli):
    code, out, _ = cli("show", "zcu111")
    assert code == 0
    for needle in ("SoC family     zynqmp", "qualification  illustrative", "rpmsg", "max 496 bytes",
                   "base=null (not imported)", "xczu28dr-ffvg1517-2-e", "provenance", "cortex-r5f"):
        assert needle in out, needle
    code, out, _ = cli("show", "zcu111", "--json")
    info = json.loads(out)
    assert code == 0 and info["id"] == "zcu111" and info["hardware_sidecar"] is None
    assert [d["id"] for d in info["domains"]] == ["apu", "rpu", "pl"]
    assert info["memory_regions"][0]["base"] is None and info["fpga"]["part"] == "xczu28dr-ffvg1517-2-e"
    rpmsg = next(t for link in info["links"] for t in link["transports"] if t["id"] == "rpmsg")
    assert rpmsg["classes"] == ["control", "event"] and rpmsg["qualification"] == "illustrative"
    assert cli("show", "no_such_board")[0] == 2


def test_list_reports_an_invalid_pack_without_failing(tmp_path, cli, zynq_pack):
    (tmp_path / "broken.json").write_text("{}")
    code, out, _ = cli("list", packs=tmp_path)
    assert code == 0 and "broken" in out and "INVALID" in out


def test_real_cli_registers_the_pack_command():
    """Through the real `wf` entry point; skipped when another package's command breaks the CLI."""
    try:
        from wf import cli as wf_cli
        parser = wf_cli.build_parser()
        args = parser.parse_args(["pack", "validate", "zcu102"])
    except SystemExit:
        pytest.skip("the wf CLI does not expose `pack` right now (another command module failed to import)")
    except Exception as exc:   # noqa: BLE001
        pytest.skip(f"the wf CLI cannot be built right now: {exc}")
    assert args.func(args) == 0
