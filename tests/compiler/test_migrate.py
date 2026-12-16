"""wf migrate: schema 0.1.x models to the current schema (review 04, note n1)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wf import compiler, migrate
from wf.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "v01_loopback.model.json"


@pytest.fixture()
def old() -> dict:
    return json.loads(FIXTURE.read_text())


def test_fixture_is_rejected_by_the_current_schema_with_a_migrate_hint(capsys) -> None:
    assert main(["validate", str(FIXTURE)]) == 2
    err = capsys.readouterr().err
    assert "written for schema 0.1.0" in err
    assert "wf migrate" in err
    assert "1 error(s)" in err      # one clear error, not every structural difference


def test_migration_is_valid_pure_and_deterministic(old) -> None:
    before = copy.deepcopy(old)
    model, changes, diags = migrate.migrate_and_validate(old)
    assert old == before                         # input untouched
    assert not [d for d in diags.items if d.severity in ("error", "warning")], diags.to_list()
    again, changes2 = migrate.migrate_model(old)
    assert json.dumps(again, sort_keys=True) == json.dumps(model, sort_keys=True)
    assert changes == changes2
    assert model["schema_version"] == migrate.current_schema_version()


def test_migration_keeps_ids_and_maps_every_v01_concept(old) -> None:
    model, changes = migrate.migrate_model(old)
    assert model["id"] == "Loopback"
    assert model["standard"] == {"name": "sca", "version": "4.1", "profile": "lightweight"}
    assert [c["id"] for c in model["components"]] == ["Source", "Transform", "Loopback"]
    assert [i["id"] for i in model["assembly"]["instances"]] == ["Source", "Transform", "Loopback"]
    conns = {c["id"]: c for c in model["assembly"]["connections"]}
    assert conns["c_src"]["from"] == "Source.out" and conns["c_src"]["to"] == "Transform.in"
    assert conns["c_src"]["overflow"] == "drop_new"           # v0.1 'drop'
    assert model["interfaces"] == [{"id": "FramePush", "version": "1.0.0", "style": "push", "message": "Frame"}]
    src = model["components"][0]
    impl = src["implementations"][0]
    assert impl["target_kind"] == "linux" and impl["contexts"] == [{"id": "main", "priority": 20, "stack_bytes": 65536}]
    assert impl["timers"] == [{"id": "tick", "period_us": 1000, "overrun": "skip", "context": "main"}]
    assert src["ports"] == [{"id": "out", "direction": "uses", "interface": "FramePush"}]
    dep = model["deployments"][0]
    assert dep["board"] == "host_sim"
    assert {p["instance"]: p["domain"] for p in dep["placements"]} == {"Source": "apu", "Transform": "apu",
                                                                        "Loopback": "apu"}
    assert {b["connection"]: b["transport"] for b in dep["bindings"]} == {"c_src": "local_queue", "c_loop": "direct"}
    text = "\n".join(changes)
    for expected in ("static_bytes removed", "regions removed", "plugin 'local_queue'", "overflow 'drop' -> 'drop_new'",
                     "kind 'application' added", "context priority 20 inserted", "instance 'Loopback' added"):
        assert expected in text


def test_migrated_model_resolves_to_an_ir(tmp_path, old) -> None:
    model, _ = migrate.migrate_model(old)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, "main")
    assert ir is not None, diags.to_list()


def test_cli_writes_out_and_never_touches_the_input(tmp_path, capsys) -> None:
    src = tmp_path / "old.json"
    src.write_bytes(FIXTURE.read_bytes())
    out = tmp_path / "new.json"
    assert main(["migrate", str(src), "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert "schema 0.1.0 -> " in err and "change(s)" in err
    assert src.read_bytes() == FIXTURE.read_bytes()
    assert main(["validate", str(out)]) == 0
    # the result is already current: running again is a no-op
    assert main(["migrate", str(out)]) == 0
    assert "nothing to do" in capsys.readouterr().err


def test_cli_stdout_check_and_in_place(tmp_path, capsys) -> None:
    src = tmp_path / "old.json"
    src.write_bytes(FIXTURE.read_bytes())
    assert main(["migrate", str(src)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema_version"] == migrate.current_schema_version()
    assert main(["migrate", str(src), "--check"]) == 1
    assert src.read_bytes() == FIXTURE.read_bytes()
    assert main(["migrate", str(src), "--out", str(src)]) == 2     # --out may not name the input
    assert src.read_bytes() == FIXTURE.read_bytes()
    assert main(["migrate", str(src), "--in-place"]) == 0
    assert json.loads(src.read_text()) == printed
    assert main(["migrate", str(src), "--check"]) == 0


def test_cli_json_report(tmp_path, capsys) -> None:
    assert main(["migrate", str(FIXTURE), "--check", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["from"] == "0.1.0" and report["valid"] is True and report["written"] is None
    assert any("static_bytes removed" in line for line in report["changes"])


@pytest.mark.parametrize("edit, message", [
    (lambda m: m["targets"][0].update(kind="baremetal"), "bare-metal"),
    (lambda m: m["components"][0].update(colour="red"), "unknown v0.1 key"),
    (lambda m: m["connections"][0].update(plugin="carrier_pigeon"), "unknown plugin"),
    (lambda m: m["connections"][0].update(overflow="explode"), "unknown overflow"),
    (lambda m: m["targets"].append({"id": "b", "kind": "rtos", "pack": "zcu102"}), "several board packs"),
    (lambda m: m["components"][1]["ports"][0].update(message="Nope"), "not defined"),
])
def test_what_cannot_be_mapped_stops_the_migration(old, edit, message) -> None:
    edit(old)
    with pytest.raises(migrate.MigrationError, match=message):
        migrate.migrate_model(old)


def test_cli_reports_a_migration_error(tmp_path, old, capsys) -> None:
    old["targets"][0]["kind"] = "baremetal"
    src = tmp_path / "old.json"
    src.write_text(json.dumps(old))
    assert main(["migrate", str(src), "--out", str(tmp_path / "new.json")]) == 2
    assert "bare-metal" in capsys.readouterr().err
    assert not (tmp_path / "new.json").exists()


def test_rtos_and_fpga_targets(old) -> None:
    old["targets"] = [{"id": "host", "kind": "host-linux", "pack": "host_sim"},
                      {"id": "mcu", "kind": "rtos", "pack": "host_sim"}]
    old["components"][2]["target"] = "mcu"
    model, _, diags = migrate.migrate_and_validate(old)
    assert not diags.has_errors, diags.to_list()
    loop = model["components"][2]["implementations"][0]
    assert loop["id"] == "rtos_c" and loop["contexts"][0]["stack_bytes"] == 4096
    assert {b["connection"]: b["transport"] for b in model["deployments"][0]["bindings"]}["c_loop"] == "shm_ring"
    placements = {p["instance"]: p["domain"] for p in model["deployments"][0]["placements"]}
    assert placements["Loopback"] == "rpu"


def test_clocked_fpga_component_without_plugin_gets_the_pack_transport(old) -> None:
    old["targets"].append({"id": "fab", "kind": "fpga", "pack": "host_sim"})
    old["components"][2].update(target="fab", execution="clocked")
    model, changes, diags = migrate.migrate_and_validate(old)
    assert not diags.has_errors, diags.to_list()
    loop = model["components"][2]
    assert loop["implementations"] == [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv",
                                        "memory_profile": "STATIC_ONLY"}]
    bindings = {b["connection"]: b["transport"] for b in model["deployments"][0]["bindings"]}
    assert bindings["c_loop"] == "axi_stream"          # the host_sim apu-pl link for data
    assert any("transport 'axi_stream' chosen from board pack 'host_sim' (apu to pl)" in c for c in changes)
    assert {p["instance"]: p["domain"] for p in model["deployments"][0]["placements"]}["Loopback"] == "pl"


def test_clocked_needs_an_fpga_target_and_has_no_threads(old) -> None:
    old["components"][2]["execution"] = "clocked"
    with pytest.raises(migrate.MigrationError, match="does not fit a linux target"):
        migrate.migrate_model(old)
    old["components"][2]["execution"] = "passive"
    old["targets"].append({"id": "fab", "kind": "fpga", "pack": "host_sim"})
    old["components"][0].update(target="fab", execution="clocked")
    with pytest.raises(migrate.MigrationError, match="clocked FPGA component has no"):
        migrate.migrate_model(old)


def test_no_transport_in_the_pack_for_the_class_stops_the_migration(old) -> None:
    old["targets"].append({"id": "fab", "kind": "fpga", "pack": "host_sim"})
    old["components"][2].update(target="fab", execution="clocked")
    old["connections"][1]["class"] = "control"
    old["connections"][1]["overflow"] = "return_full"
    model, _ = migrate.migrate_model(old)            # apu-pl offers axi_lite for control
    assert model["deployments"][0]["bindings"][1]["transport"] == "axi_lite"
    old["targets"][1] = {"id": "fab", "kind": "rtos", "pack": "host_sim"}
    old["components"][2].update(execution="rtos_task")
    model, _ = migrate.migrate_model(old)            # apu-rpu: shm_ring
    assert model["deployments"][0]["bindings"][1]["transport"] == "shm_ring"


def test_top_level_id_without_profile_becomes_a_native_model(old) -> None:
    system = old.pop("system")
    old["id"] = system["id"]
    model, changes = migrate.migrate_model(old)
    assert model["id"] == "Loopback" and model["standard"] == {"name": "native"}
    assert "description" not in model
    assert any("{name: native}" in c for c in changes)
    old["system"] = {"id": "Other"}
    with pytest.raises(migrate.MigrationError, match="not both"):
        migrate.migrate_model(old)


@pytest.mark.parametrize("edit, message", [
    (lambda m: m["system"].update(profile="huge"), "unknown profile"),
    (lambda m: m["targets"][0].update(kind="dsp"), "unknown target kind"),
    (lambda m: m["targets"][0].pop("pack"), "names no board pack"),
    (lambda m: m["targets"][0].update(pack="no_such_board"), "no_such_board"),
    (lambda m: m["targets"][0].update(domain="rpu"), "is of kind rtos"),
    (lambda m: m["targets"][0].update(domain="nowhere"), "no domain 'nowhere'"),
    (lambda m: m.update(targets=[]), "at least one target"),
    (lambda m: m["components"][0].update(target="mars"), "not one of the model's targets"),
    (lambda m: m["components"][0].update(execution="sometimes"), "unknown execution"),
    (lambda m: m["components"][0]["ports"][0].update(kind="sideways"), "unknown port kind"),
    (lambda m: m["connections"][0].update(to="Nobody.in"), "is not <component>.<port>"),
    (lambda m: m["connections"][0].pop("queue_depth"), "queue_depth is missing"),
    (lambda m: m.update(system={"description": "no id"}), "has no id"),
    (lambda m: m.update(messages={}), "expected an array"),
])
def test_more_inputs_that_cannot_be_mapped(old, edit, message) -> None:
    edit(old)
    with pytest.raises(migrate.MigrationError, match=message):
        migrate.migrate_model(old)


def test_only_01_models_are_migrated(tmp_path, capsys) -> None:
    for version in ("0.3.0", "1.0", None):
        with pytest.raises(migrate.MigrationError, match="not a 0.1.x model"):
            migrate.migrate_model({"schema_version": version})
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"schema_version": "0.3.0"}))
    assert main(["migrate", str(path)]) == 2
    assert "not one this tool migrates from" in capsys.readouterr().err
    assert migrate.needs_migration({"schema_version": "0.1"}) and migrate.needs_migration({"schema_version": "0.1.7"})
    assert not migrate.needs_migration({"schema_version": "0.10.0"}) and not migrate.needs_migration([])


def test_cli_refuses_unreadable_input_and_conflicting_options(tmp_path, capsys) -> None:
    assert main(["migrate", str(tmp_path / "missing.json")]) == 2
    assert "file not found" in capsys.readouterr().err
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert main(["migrate", str(bad)]) == 2
    assert main(["migrate", str(FIXTURE), "--in-place", "--out", str(tmp_path / "x.json")]) == 2
    assert "not both" in capsys.readouterr().err


def test_a_result_that_does_not_validate_is_not_written(tmp_path, old, capsys) -> None:
    old["components"][0]["ports"][0]["id"] = "int"            # a C reserved word: valid JSON, invalid model
    old["connections"][0]["from"] = "Source.int"
    src = tmp_path / "old.json"
    src.write_text(json.dumps(old))
    out = tmp_path / "new.json"
    assert main(["migrate", str(src), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "does not validate" in err and "E-NAME-02" in err
    assert not out.exists()


def test_version_for_message_without_one_and_required_false(old) -> None:
    del old["messages"][0]["version"]
    old["components"][1]["ports"][1]["required"] = False
    model, changes = migrate.migrate_model(old)
    assert model["messages"][0]["version"] == "1.0.0"
    assert model["components"][1]["ports"][1] == {"id": "out", "direction": "uses", "interface": "FramePush",
                                                  "optional": True}
    assert any("version 1.0.0 added" in c for c in changes)
