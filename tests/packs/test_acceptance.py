"""`wf pack test`: the acceptance suite, with `wf build` / `wf run` present, absent and failing.

Build and run belong to another package, so they are replaced by fakes here; the generator
backends are replaced too, which keeps these tests independent of other packages' state.
One opt-in test (WF_PACK_E2E=1) runs the real tool chain.
"""
from __future__ import annotations

import json
import os
import shutil

import pytest

from wf import generators, packsdk
from wf.artifacts import Artifact
from wf.model import load_json

from packsupport import FIXTURES, REF_MODEL, REPO, write_pack


class FakeCli:
    """Stands in for `python -m wf build|run ...`."""

    def __init__(self, build=(0, "built", ""), run=(0, '{"status": "ok", "processes": []}', "")):
        self.results = {"build": build, "run": run}
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout_s, env=None):
        self.calls.append(list(argv))
        command = next(a for a in argv if a in self.results)
        return self.results[command]

    def commands(self) -> list[str]:
        return [next(a for a in argv if a in self.results) for argv in self.calls]


@pytest.fixture
def fake_backend(monkeypatch):
    def plan(ir, backends):
        return [Artifact("gen/marker.txt", f"{ir['deployment']} on {ir['board']['id']}\n", backend="fake"),
                Artifact("user/Thing/Thing_impl.c", "/* user template */\n", ownership="user", backend="fake")]
    monkeypatch.setattr(generators, "available_backends", lambda: ["fake"])
    monkeypatch.setattr(generators, "plan", plan)


@pytest.fixture
def tools(monkeypatch):
    """tools(available, cli) installs fakes for the detection and the child process."""
    def install(available: set[str], cli: FakeCli | None = None) -> FakeCli:
        cli = cli or FakeCli()
        monkeypatch.setattr(packsdk, "wf_command_available", lambda name: name in available)
        monkeypatch.setattr(packsdk, "run_wf_cli", cli)
        return cli
    return install


@pytest.fixture
def model_dir(tmp_path):
    """A private copy of the reference model with a user directory beside it."""
    directory = tmp_path / "model"
    (directory / "user" / "Thing").mkdir(parents=True)
    shutil.copy(REF_MODEL, directory / "model.json")
    (directory / "user" / "Thing" / "Thing_impl.c").write_text("/* hand-written user code */\n")
    return directory


def steps_of(result, deployment):
    dep = next(d for d in result["deployments"] if d["id"] == deployment)
    return {s["step"]: s["status"] for s in dep["steps"]}


def tree_snapshot(directory):
    return {str(p.relative_to(directory)): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


# --- build and run not available ------------------------------------------------------
def test_suite_without_build_reports_not_available_and_exits_zero(fake_backend, tools, model_dir, tmp_path):
    cli = tools(set())
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json", out_dir=tmp_path / "out")
    assert result["exit_code"] == 0 and cli.calls == []
    assert [d["id"] for d in result["deployments"]] == ["host_linux", "host_split", "host_full"]
    for dep in ("host_linux", "host_split", "host_full"):
        assert steps_of(result, dep) == {"validate": "pass", "plan": "pass", "generate": "pass",
                                         "build": "not-available", "run": "not-available"}
    build = result["deployments"][0]["steps"][3]
    assert "`wf build` is not installed" in build["reason"]
    assert result["steps_not_available"] == ["build", "run"]
    # host_sim declares experimental; without build and run that is neither confirmed nor refuted.
    assert result["declared_qualification"] == "experimental"
    assert result["supported_qualification"] == "illustrative"
    assert result["verdict"] == "unverified" and result["over_claim"] is False
    text = "\n".join(result["messages"])
    assert "NOT VERIFIED" in text
    assert "RESULT: PASS for the steps that exist (validate, plan, generate); NOT CHECKED because not " \
           "available: build, run" in text


def test_suite_text_output_says_plainly_what_was_not_checked(fake_backend, tools, model_dir, cli):
    tools(set())
    code, out, _ = cli("test", "host_sim", "--model", str(model_dir / "model.json"))
    assert code == 0
    assert "build     not-available" in out and "run       not-available" in out
    assert "evidence supports: illustrative" in out
    assert "NOT CHECKED because not available: build, run" in out
    assert "declared: experimental" in out


def test_suite_without_any_backend_reports_generate_not_available(monkeypatch, tools, model_dir):
    monkeypatch.setattr(generators, "available_backends", lambda: [])
    tools({"build", "run"})
    result = packsdk.run_acceptance("zcu102", model_dir / "model.json")
    assert steps_of(result, "zcu102") == {"validate": "pass", "plan": "pass", "generate": "not-available",
                                          "build": "not-available", "run": "not-available"}
    assert result["exit_code"] == 0 and result["verdict"] == "consistent"


# --- build and run available ----------------------------------------------------------
def test_suite_with_build_and_run_supports_experimental_on_the_host_board(fake_backend, tools, model_dir, tmp_path):
    cli = tools({"build", "run"})
    out = tmp_path / "out"
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json", out_dir=out)
    assert result["exit_code"] == 0
    for dep in ("host_linux", "host_split", "host_full"):
        assert set(steps_of(result, dep).values()) == {"pass"}
    assert result["supported_qualification"] == "experimental"
    assert result["verdict"] == "consistent" and result["over_claim"] is False
    assert result["steps_not_available"] == []
    assert cli.commands() == ["build", "run"] * 3
    assert cli.calls[0] == ["build", str(out / "host_linux" / "out")]
    assert cli.calls[1] == ["run", str(out / "host_linux" / "out"), "--json"]
    # Coverage names the transports a passing run exercised, and says which were never used.
    evidence = {(c["a"], c["b"], c["transport"]): c["evidence"] for c in result["coverage"]}
    assert evidence[("apu", "apu", "local_queue")] == "run"
    assert evidence[("apu", "rpu", "shm_ring")] == "run"
    assert evidence[("rpu", "pl", "axi_stream")] == "run"
    assert evidence[("apu", "apu", "unix_socket")] == "none"
    assert any("no passing run in this suite exercised them" in m and "apu-apu:unix_socket" in m
               for m in result["messages"])
    # Generated trees are kept under --out, one per deployment.
    assert (out / "host_split" / "out" / "gen" / "marker.txt").read_text() == "host_split on host_sim\n"
    assert (out / "host_split" / "out" / "wf-manifest.json").is_file()


def test_suite_never_touches_the_model_directory(fake_backend, tools, model_dir, tmp_path):
    tools({"build", "run"})
    before = tree_snapshot(model_dir)
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json", out_dir=tmp_path / "out")
    assert result["exit_code"] == 0
    assert tree_snapshot(model_dir) == before
    # The user code was copied, and the copy (not the original) is what generation used.
    copy = tmp_path / "out" / "host_linux" / "user" / "Thing" / "Thing_impl.c"
    assert copy.read_text() == "/* hand-written user code */\n"
    manifest = load_json(tmp_path / "out" / "host_linux" / "out" / "wf-manifest.json")
    assert manifest["user_dir"] == str(tmp_path / "out" / "host_linux" / "user")


def test_suite_without_out_dir_cleans_up_its_temporary_tree(fake_backend, tools, model_dir, tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(packsdk.tempfile, "tempdir", str(scratch))
    tools({"build", "run"})
    assert packsdk.run_acceptance("host_sim", model_dir / "model.json")["exit_code"] == 0
    assert list(scratch.iterdir()) == []


def test_target_board_stops_at_the_cross_compile(fake_backend, tools, model_dir):
    cli = tools({"build", "run"})
    result = packsdk.run_acceptance("zcu102", model_dir / "model.json")
    assert steps_of(result, "zcu102") == {"validate": "pass", "plan": "pass", "generate": "pass",
                                          "build": "pass", "run": "not-available"}
    assert cli.commands() == ["build"]                       # a target board is never "run" here
    run = result["deployments"][0]["steps"][4]
    assert "no emulation or hardware run tier" in run["reason"]
    assert result["deployments"][0]["host_executed"] is False
    assert result["supported_qualification"] == "illustrative"       # a cross-compile is not a running link
    assert result["verdict"] == "consistent" and result["exit_code"] == 0
    evidence = {(c["a"], c["b"], c["transport"]): c["evidence"] for c in result["coverage"]}
    assert evidence[("apu", "rpu", "shm_ring")] == "build"


def test_build_failure_fails_the_suite(fake_backend, tools, model_dir):
    cli = tools({"build", "run"}, FakeCli(build=(1, "", "cc: error: something broke")))
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json")
    assert result["exit_code"] == 5
    assert steps_of(result, "host_linux") == {"validate": "pass", "plan": "pass", "generate": "pass",
                                              "build": "fail", "run": "not-available"}
    step = result["deployments"][0]["steps"][3]
    assert "exited with code 1" in step["reason"] and "something broke" in step["detail"]["output"]
    assert "run" not in cli.commands()
    assert any(m.startswith("RESULT: FAIL") for m in result["messages"])
    # host_sim declares experimental and the run that should back it failed: that is an over-claim.
    assert result["over_claim"] is True and result["verdict"] == "over-claim"


@pytest.mark.parametrize("run_result,reason", [
    ((1, "", "pdus_ok != total_pdus"), "exited with code 1"),
    ((0, '{"status": "failed"}', ""), "does not say pass"),
    ((0, 'log line\n{"passed": false}', ""), "does not say pass"),
    ((-1, "", "timed out after 5 s"), "exited with code -1"),
], ids=["exit-code", "status-failed", "passed-false", "timeout"])
def test_run_failure_fails_the_suite(fake_backend, tools, model_dir, run_result, reason):
    tools({"build", "run"}, FakeCli(run=run_result))
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json")
    step = result["deployments"][0]["steps"][4]
    assert step["status"] == "fail" and reason in step["reason"]
    assert result["exit_code"] == 5 and result["supported_qualification"] == "illustrative"


def test_missing_capability_exit_code_is_not_a_failure(fake_backend, tools, model_dir):
    tools({"build", "run"}, FakeCli(build=(3, "", "verilator not found")))
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json")
    step = result["deployments"][0]["steps"][3]
    assert step["status"] == "not-available" and "missing capability" in step["reason"]
    assert result["exit_code"] == 0 and result["verdict"] == "unverified"


def test_run_only_missing(fake_backend, tools, model_dir):
    tools({"build"})
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json")
    assert steps_of(result, "host_linux")["build"] == "pass"
    assert steps_of(result, "host_linux")["run"] == "not-available"
    assert result["steps_not_available"] == ["run"] and result["exit_code"] == 0
    assert result["supported_qualification"] == "illustrative"


def test_generator_crash_is_a_failed_step_not_a_traceback(monkeypatch, tools, model_dir):
    def plan(ir, backends):
        raise RuntimeError("backend exploded")
    monkeypatch.setattr(generators, "available_backends", lambda: ["fake"])
    monkeypatch.setattr(generators, "plan", plan)
    tools({"build", "run"})
    result = packsdk.run_acceptance("zcu102", model_dir / "model.json")
    step = result["deployments"][0]["steps"][2]
    assert step["status"] == "fail" and "backend exploded" in step["reason"]
    assert result["exit_code"] == 5


# --- over-claim detection -------------------------------------------------------------
def experimental_target_pack(directory, zynq_pack, level="experimental"):
    """A target pack that claims a level: base imported from the synthetic device tree, then raised by hand."""
    path = write_pack(directory, zynq_pack)
    packsdk.import_into_pack(path, dts=FIXTURES / "synthetic_2cell.dts", regions={"ipc_shm": "wf_ipc_shm"},
                             write=True)
    pack = load_json(path)
    pack["qualification"] = level
    path.write_text(packsdk.format_pack(pack))
    assert not packsdk.validate_pack_file(path)[1].has_errors
    return path


def test_target_board_claiming_experimental_is_an_over_claim(fake_backend, tools, model_dir, tmp_path, zynq_pack, cli):
    """Even with a passing cross-compile there is no emulation tier, so the claim cannot be backed."""
    experimental_target_pack(tmp_path / "packs", zynq_pack)
    tools({"build", "run"})
    result = packsdk.run_acceptance("tboard", model_dir / "model.json", pack_dirs=[tmp_path / "packs"],
                                    retarget=["zcu102"])
    assert steps_of(result, "zcu102")["build"] == "pass"
    assert result["declared_qualification"] == "experimental"
    assert result["supported_qualification"] == "illustrative"
    assert result["over_claim"] is True and result["verdict"] == "over-claim" and result["exit_code"] == 2
    assert any(m.startswith("OVER-CLAIM") and "no emulation tier" in m for m in result["messages"])
    code, out, _ = cli("test", "tboard", "--model", str(model_dir / "model.json"), "--retarget", "zcu102",
                       packs=tmp_path / "packs")
    assert code == 2 and "OVER-CLAIM: the pack declares 'experimental'" in out


def test_qualified_is_always_an_over_claim_here(fake_backend, tools, model_dir, tmp_path, host_pack):
    host_pack["qualification"] = "qualified"
    write_pack(tmp_path / "packs", host_pack)
    tools({"build", "run"})
    result = packsdk.run_acceptance("thost", model_dir / "model.json", pack_dirs=[tmp_path / "packs"],
                                    retarget=["host_linux"])
    assert set(steps_of(result, "host_linux").values()) == {"pass"}
    assert result["supported_qualification"] == "experimental"            # never more than this
    assert result["over_claim"] is True and result["exit_code"] == 2
    assert any("hardware evidence" in m for m in result["messages"])


def test_declaring_less_than_the_evidence_is_fine(fake_backend, tools, model_dir, tmp_path, host_pack):
    """A freshly scaffolded host board is illustrative; a passing run supports more, which is no error."""
    write_pack(tmp_path / "packs", host_pack)
    tools({"build", "run"})
    result = packsdk.run_acceptance("thost", model_dir / "model.json", pack_dirs=[tmp_path / "packs"],
                                    retarget=["host_linux", "host_full"])
    assert [d["id"] for d in result["deployments"]] == ["host_linux", "host_full"]
    assert result["retargeted"] == [{"deployment": "host_linux", "from_board": "host_sim"},
                                    {"deployment": "host_full", "from_board": "host_sim"}]
    assert result["declared_qualification"] == "illustrative"
    assert result["supported_qualification"] == "experimental"
    assert result["verdict"] == "consistent" and result["exit_code"] == 0


def test_missing_steps_are_not_called_an_over_claim(fake_backend, tools, model_dir):
    tools(set())
    result = packsdk.run_acceptance("host_sim", model_dir / "model.json")
    assert result["verdict"] == "unverified" and result["over_claim"] is False and result["exit_code"] == 0


# --- retargeting, invalid inputs ------------------------------------------------------
def test_second_board_passes_the_suite_by_retargeting_only_the_board_id(fake_backend, tools, model_dir, tmp_path):
    cli = tools({"build", "run"})
    out = tmp_path / "out"
    result = packsdk.run_acceptance("zcu111", model_dir / "model.json", out_dir=out, retarget=["zcu102"])
    assert result["exit_code"] == 0 and result["verdict"] == "consistent"
    assert result["retargeted"] == [{"deployment": "zcu102", "from_board": "zcu102"}]
    assert steps_of(result, "zcu102")["build"] == "pass"
    assert cli.calls == [["build", str(out / "zcu102" / "out")]]
    assert (out / "zcu102" / "out" / "gen" / "marker.txt").read_text() == "zcu102 on zcu111\n"
    original = json.loads((model_dir / "model.json").read_text())
    retargeted = json.loads((out / "model.retargeted.json").read_text())
    diff = [(a, b) for a, b in zip(original["deployments"], retargeted["deployments"]) if a != b]
    assert len(diff) == 1 and {k for k in diff[0][0] if diff[0][0][k] != diff[0][1][k]} == {"board"}
    assert {k: v for k, v in original.items() if k != "deployments"} == \
           {k: v for k, v in retargeted.items() if k != "deployments"}


def test_generic_board_fails_the_rtos_deployment_in_the_suite(fake_backend, tools, model_dir, cli):
    tools({"build", "run"})
    code, out, _ = cli("test", "linux_fpga_generic", "--model", str(model_dir / "model.json"),
                       "--retarget", "zcu102")
    assert code == 2
    assert "validate  fail" in out and "E-DEP-03" in out
    assert "board 'linux_fpga_generic' has no domain 'rpu'" in out
    assert "evidence supports: illustrative" in out and "OVER-CLAIM" not in out


def test_no_deployment_for_the_board_exits_3(fake_backend, tools, model_dir, cli):
    tools({"build", "run"})
    code, out, _ = cli("test", "zcu111", "--model", str(model_dir / "model.json"), "--json")
    result = json.loads(out)
    assert code == 3 and result["deployments"] == []
    assert any("no deployment" in m and "--retarget" in m for m in result["messages"])
    assert result["supported_qualification"] == "illustrative"


def test_invalid_pack_is_not_tested(fake_backend, tools, model_dir, tmp_path, zynq_pack):
    zynq_pack["links"][2]["transports"].append({"id": "local_queue", "classes": ["data"],
                                                "qualification": "illustrative"})
    write_pack(tmp_path / "packs", zynq_pack)
    cli = tools({"build", "run"})
    result = packsdk.run_acceptance("tboard", model_dir / "model.json", pack_dirs=[tmp_path / "packs"],
                                    retarget=["zcu102"])
    assert result["exit_code"] == 2 and result["verdict"] == "invalid-pack"
    assert result["supported_qualification"] == "none" and result["deployments"] == [] and cli.calls == []
    assert result["pack_validation"]["diagnostics"][0]["rule_id"] == "P-014"


def test_bad_arguments(fake_backend, tools, model_dir, tmp_path, cli):
    tools(set())
    assert cli("test", "no_such_board")[0] == 2
    code, _, err = cli("test", "host_sim", "--model", str(model_dir / "model.json"), "--retarget", "nope")
    assert code == 2 and "no deployment 'nope'" in err
    code, out, _ = cli("test", "host_sim", "--model", str(tmp_path / "missing.json"), "--json")
    assert code == 2 and json.loads(out)["verdict"] == "invalid-model"


def test_extra_pack_directories_are_passed_to_build_and_run(fake_backend, tools, model_dir, tmp_path, host_pack):
    write_pack(tmp_path / "packs", host_pack)
    cli = tools({"build", "run"})
    result = packsdk.run_acceptance("thost", model_dir / "model.json", pack_dirs=[tmp_path / "packs"],
                                    retarget=["host_linux"], out_dir=tmp_path / "out")
    assert result["exit_code"] == 0
    assert cli.calls[0][:3] == ["--packs", str(tmp_path / "packs"), "build"]
    assert cli.calls[1][:3] == ["--packs", str(tmp_path / "packs"), "run"]


def test_command_detection_uses_the_real_parser():
    try:
        from wf import cli as wf_cli
        wf_cli.build_parser()
    except Exception as exc:   # noqa: BLE001
        pytest.skip(f"the wf CLI cannot be built right now (another package's command module): {exc}")
    assert packsdk.wf_command_available("validate") is True          # a core command
    assert packsdk.wf_command_available("definitely_not_a_command") is False


# --- the real tool chain, opt-in ------------------------------------------------------
@pytest.mark.skipif(os.environ.get("WF_PACK_E2E") != "1",
                    reason="set WF_PACK_E2E=1 to run the acceptance suite with the real generators, "
                           "`wf build` and `wf run` (slow; depends on the other packages)")
def test_real_suite_on_host_sim_and_zcu102(tmp_path):
    for board in ("host_sim", "zcu102"):
        result = packsdk.run_acceptance(board, REPO / "examples" / "ref_waveform" / "model.json",
                                        out_dir=tmp_path / board)
        assert result["pack_validation"]["status"] == "pass"
        for dep in result["deployments"]:
            status = {s["step"]: s["status"] for s in dep["steps"]}
            assert status["validate"] == "pass" and status["plan"] == "pass", (board, dep["id"], status)
        failed = [(d["id"], s["step"], s["reason"]) for d in result["deployments"] for s in d["steps"]
                  if s["status"] == "fail"]
        assert (result["exit_code"] == 0) == (not failed and not result["over_claim"]), failed
