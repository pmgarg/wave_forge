"""`wf generate` as a user meets it: output directories, backend subsets, the manifest,
and what happens to existing user code when the model changes (review 01: F-04, F-13,
F-17 to F-21, F-30, F-31, F-38; claims audit m5, m6)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time

import pytest

from tooling_support import (REF_MODEL, REF_USER, RELAY_MODEL, RELAY_USER, edit_model, generate, tacnet_copy,
                             tree_bytes, tree_state, wf)


# --------------------------------------------------------------------------- --backends (F-18, F-13)

@pytest.mark.parametrize("value, word", [("bogus", "unknown backend"), ("native,native", "more than once"),
                                         ("native,,docs", "empty backend name"), ("", "empty backend name"),
                                         (",", "empty backend name")])
def test_bad_backend_lists_are_argument_errors(tmp_path, value, word):
    proc = generate(REF_MODEL, "host_linux", tmp_path / "out", tmp_path / "user", backends=None, *["--backends", value])
    assert proc.returncode == 2, proc.stderr
    assert word in proc.stderr and "Traceback" not in proc.stderr
    assert not (tmp_path / "out").exists(), "nothing may be written for a bad argument"


def test_backend_subset_leaves_the_other_backends_alone(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    assert generate(REF_MODEL, "host_linux", out, user, backends="native,docs").returncode == 0
    before = tree_bytes(out / "gen")
    native_files = [p for p in before if not p.startswith("docs/")]
    assert native_files and any(p.startswith("docs/") for p in before)

    proc = generate(REF_MODEL, "host_linux", out, user, backends="docs")
    assert proc.returncode == 0, proc.stderr
    assert tree_bytes(out / "gen") == before, "refreshing one backend must not delete or change the others"
    assert "left as they are" in proc.stdout and "orphan" not in proc.stdout
    manifest = json.loads((out / "wf-manifest.json").read_text())
    assert {f["backend"] for f in manifest["files"]} == {"native", "docs"}
    assert wf("build", out, "--no-hook-check").returncode in (0, 3, 6), "the native tree is still a valid input of wf build"

    pruned = generate(REF_MODEL, "host_linux", out, user, "--prune", backends="docs")
    assert pruned.returncode == 0, pruned.stderr
    assert all(p.startswith("docs/") for p in tree_bytes(out / "gen")), "--prune removes what the subset does not produce"
    assert generate(REF_MODEL, "host_linux", out, user, "--prune", backends=None).returncode == 2


def test_only_backends_that_wrote_files_are_named(tmp_path):
    """A model with `standard: native` gets no SCA output, so the summary must not claim the sca backend (m6)."""
    model = tmp_path / "model.json"
    data = json.loads(RELAY_MODEL.read_text())
    data["standard"] = {"name": "native"}
    model.write_text(json.dumps(data))
    proc = generate(model, "one", tmp_path / "out", tmp_path / "user", backends=None)
    assert proc.returncode == 0, proc.stderr
    first = proc.stdout.splitlines()[0]
    assert "'native'" in first and "'sca'" not in first, first


# --------------------------------------------------------------------------- output directory (F-17, F-20, F-21)

def test_output_that_is_a_file_is_an_argument_error(tmp_path):
    afile = tmp_path / "afile"
    afile.write_text("x\n")
    for args in ((afile, tmp_path / "user"), (tmp_path / "out", afile)):
        proc = generate(REF_MODEL, "host_linux", *args)
        assert proc.returncode == 2, proc.stderr
        assert "not a directory" in proc.stderr and "Traceback" not in proc.stderr
    assert afile.read_text() == "x\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")
def test_unwritable_output_directory_is_an_argument_error(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        proc = generate(REF_MODEL, "host_linux", locked / "out", tmp_path / "user")
    finally:
        locked.chmod(0o755)
    assert proc.returncode == 2 and "permission" in proc.stderr and "Traceback" not in proc.stderr


def test_a_symlinked_gen_is_never_followed(tmp_path):
    out, elsewhere = tmp_path / "out", tmp_path / "elsewhere"
    out.mkdir()
    elsewhere.mkdir()
    (out / "gen").symlink_to(elsewhere, target_is_directory=True)
    proc = generate(REF_MODEL, "host_linux", out, tmp_path / "user", "--force")
    assert proc.returncode == 2, proc.stderr
    assert "symbolic link" in proc.stderr and "Traceback" not in proc.stderr
    assert list(elsewhere.iterdir()) == [], "generated files were written through the link"


def test_a_symlinked_directory_inside_the_trees_is_never_followed(tmp_path):
    out, user, elsewhere = tmp_path / "out", tmp_path / "user", tmp_path / "elsewhere"
    assert generate(REF_MODEL, "host_linux", out, user).returncode == 0
    elsewhere.mkdir()
    # a component directory of the user tree, and one of the generated tree, replaced by links
    shutil.rmtree(user / "AppSource")
    (user / "AppSource").symlink_to(elsewhere, target_is_directory=True)
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert proc.returncode == 2 and "symbolic link" in proc.stderr, proc.stderr
    (user / "AppSource").unlink()
    shutil.rmtree(out / "gen" / "common")
    (out / "gen" / "common").symlink_to(elsewhere, target_is_directory=True)
    proc = generate(REF_MODEL, "host_linux", out, user, "--force")
    assert proc.returncode == 2 and "symbolic link" in proc.stderr, proc.stderr
    assert list(elsewhere.iterdir()) == []


def test_damaged_manifest_has_its_own_message(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    assert generate(REF_MODEL, "host_linux", out, user).returncode == 0
    good = (out / "wf-manifest.json").read_text()
    for damage in ("{ broken", "[]", '{"files": [{"path": 3}]}'):
        (out / "wf-manifest.json").write_text(damage)
        proc = generate(REF_MODEL, "host_linux", out, user)
        assert proc.returncode == 2, proc.stderr
        assert "manifest" in proc.stderr and "damaged" in proc.stderr
        assert "backend refused" not in proc.stderr and "Traceback" not in proc.stderr
        for command in ("build", "run", "test"):
            other = wf(command, out)
            assert other.returncode == 2 and "manifest" in other.stderr and "Traceback" not in other.stderr
    forced = generate(REF_MODEL, "host_linux", out, user, "--force")
    assert forced.returncode == 0, forced.stderr
    assert (out / "wf-manifest.json").read_text() == good


def test_gen_without_manifest_is_not_overwritten(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    (out / "gen" / "common").mkdir(parents=True)
    mine = out / "gen" / "common" / "wf_model.h"
    mine.write_text("/* my own file */\n")
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert proc.returncode == 2 and "--force" in proc.stderr and "Traceback" not in proc.stderr
    assert mine.read_text() == "/* my own file */\n"
    assert generate(REF_MODEL, "host_linux", out, user, "--force").returncode == 0
    assert "my own file" not in mine.read_text()
    # an output directory that only holds build products or runs is fine
    other = tmp_path / "out2"
    (other / "build").mkdir(parents=True)
    assert generate(REF_MODEL, "host_linux", other, user).returncode == 0


def test_every_hand_edited_file_is_listed(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    assert generate(REF_MODEL, "host_linux", out, user).returncode == 0
    edited = ["gen/common/wf_model.h", "gen/components/AppSource/AppSource_gen.c", "gen/processes/apu_main/wf_main.c"]
    for rel in edited:
        with open(out / rel, "a") as stream:
            stream.write("/* hand edit */\n")
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert proc.returncode == 4, proc.stderr
    assert all(rel in proc.stderr for rel in edited), proc.stderr
    assert "3 generated file(s)" in proc.stderr
    assert all((out / rel).read_text().endswith("/* hand edit */\n") for rel in edited)
    assert generate(REF_MODEL, "host_linux", out, user, "--force").returncode == 0


def test_stray_files_under_gen_are_mentioned_and_left(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    assert generate(REF_MODEL, "host_linux", out, user).returncode == 0
    (out / "gen" / "notes.txt").write_text("mine\n")
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert proc.returncode == 0 and "gen/notes.txt" in proc.stdout
    assert (out / "gen" / "notes.txt").read_text() == "mine\n"


def test_deleted_generated_file_is_restored_with_a_note(tmp_path):
    """F-21: a generated file deleted since the last generation comes back, and wf says which."""
    out, user = tmp_path / "out", tmp_path / "user"
    assert generate(REF_MODEL, "host_linux", out, user).returncode == 0
    quiet = generate(REF_MODEL, "host_linux", out, user)
    assert quiet.returncode == 0 and "restored" not in quiet.stdout
    (out / "gen" / "common" / "wf_model.h").unlink()
    proc = generate(REF_MODEL, "host_linux", out, user)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "note: restored 1 generated file(s)" in proc.stdout and "gen/common/wf_model.h" in proc.stdout, proc.stdout
    assert (out / "gen" / "common" / "wf_model.h").is_file()


# --------------------------------------------------------------------------- incremental, exact, movable (F-30, F-31, m5)

def test_unchanged_generation_touches_no_file_and_manifest_stays_exact(tmp_path):
    out, user = tmp_path / "out", tmp_path / "user"
    first = generate(REF_MODEL, "host_linux", out, user)
    assert first.returncode == 0
    before = tree_state(out)
    time.sleep(0.05)
    again = generate(REF_MODEL, "host_linux", out, user)
    assert again.returncode == 0 and "(0 changed" in again.stdout, again.stdout
    assert tree_state(out) == before, "an unchanged model must leave every generated file and time stamp alone"

    # a deleted generated file is restored, and only that one is written
    victim = out / "gen" / "common" / "wf_model.h"
    victim.unlink()
    restored = generate(REF_MODEL, "host_linux", out, user)
    assert "(1 changed" in restored.stdout
    after = tree_state(out)
    assert {p for p in after if after[p] != before.get(p)} == {"gen/common/wf_model.h"}

    manifest = json.loads((out / "wf-manifest.json").read_text())
    for entry in manifest["files"]:
        if entry["ownership"] == "generated":
            assert hashlib.sha256((out / entry["path"]).read_bytes()).hexdigest() == entry["sha256"], entry["path"]
    listed = {f["path"] for f in manifest["files"] if f["ownership"] == "generated"}
    assert {f"gen/{p}" for p in tree_bytes(out / "gen")} == listed


def test_a_tree_with_its_user_directory_beside_it_can_be_moved(tmp_path):
    project = tmp_path / "a" / "proj"
    shutil.copytree(REF_USER, project / "user")
    shutil.copy(REF_MODEL, project / "model.json")
    # relative paths, given from another directory than the one later commands run in (m5)
    proc = wf("generate", "proj/model.json", "--deployment", "host_linux", "--out", "proj/out",
              "--user-dir", "proj/user", "--backends", "native", cwd=tmp_path / "a")
    assert proc.returncode == 0, proc.stderr
    manifest = json.loads((project / "out" / "wf-manifest.json").read_text())
    assert manifest["user_dir_rel"] == "../user"

    from wf import buildsys
    assert buildsys.load_output(project / "out").user_dir == (project / "user").resolve()
    moved = tmp_path / "b" / "elsewhere"
    moved.parent.mkdir()
    shutil.move(str(project), str(moved))
    cwd = os.getcwd()
    try:
        os.chdir(moved)                 # `cd n; wf build out`
        loaded = buildsys.load_output("out")
    finally:
        os.chdir(cwd)
    assert loaded.user_dir == (moved / "user").resolve(), "the user directory must be found relative to the tree"
    hooks = buildsys.check_hooks(loaded)
    assert not any(rep["missing_hooks"] for rep in hooks)


# --------------------------------------------------------------------------- model evolution (F-04, F-19)

def _rename_port(model: dict) -> None:
    mac = next(c for c in model["components"] if c["id"] == "Mac")
    next(p for p in mac["ports"] if p["id"] == "ctl")["id"] = "control"
    for impl in mac["implementations"]:
        for handler in impl["handlers"]:
            if handler["port"] == "ctl":
                handler["port"] = "control"
    for conn in model["assembly"]["connections"]:
        if conn["to"] in ("mac_a.ctl", "mac_b.ctl"):
            conn["to"] = conn["to"].replace(".ctl", ".control")


def _add_timer(model: dict) -> None:
    mac = next(c for c in model["components"] if c["id"] == "Mac")
    for impl in mac["implementations"]:
        impl["timers"].append({"id": "housekeeping", "period_us": 5000, "overrun": "skip",
                               "context": impl["contexts"][0]["id"]})


def _delete_component(model: dict) -> None:
    gone = "EvtMonitor"
    instances = {i["id"] for i in model["assembly"]["instances"] if i["component"] == gone}
    model["components"] = [c for c in model["components"] if c["id"] != gone]
    model["assembly"]["instances"] = [i for i in model["assembly"]["instances"] if i["id"] not in instances]
    dead = {c["id"] for c in model["assembly"]["connections"]
            if c["from"].split(".")[0] in instances or c["to"].split(".")[0] in instances}
    model["assembly"]["connections"] = [c for c in model["assembly"]["connections"] if c["id"] not in dead]
    for dep in model["deployments"]:
        dep["placements"] = [p for p in dep["placements"] if p["instance"] not in instances]
        dep["bindings"] = [b for b in dep["bindings"] if b["connection"] not in dead]
    mac = next(c for c in model["components"] if c["id"] == "Mac")      # its event port has no peer any more
    mac["ports"] = [p for p in mac["ports"] if p["id"] != "evt"]


@pytest.fixture()
def tacnet(tmp_path):
    model, user = tacnet_copy(tmp_path)
    out = tmp_path / "out"
    proc = generate(model, "one_proc", out, user)
    assert proc.returncode == 0, proc.stderr
    assert "user code:" not in proc.stdout, "the reviewer's waveform matches its model:\n" + proc.stdout
    return model, user, out


def test_renamed_port_is_reported_per_user_file(tacnet):
    model, user, out = tacnet
    before = tree_bytes(user)
    edit_model(model, _rename_port)
    proc = generate(model, "one_proc", out, user)
    assert proc.returncode == 0, proc.stderr
    text = proc.stdout
    source = str(user / "Mac" / "Mac_linux_c.c")
    assert f"{source}: 1 hook(s) the model now requires are missing: Mac_on_control" in text
    assert f"{source}: 1 hook(s) are defined but no longer called" in text and "Mac_on_ctl" in text
    assert "Mac_harness_inject_ctl" in text, "the user test still calls the old harness function"
    hint = out / "gen" / "components" / "Mac" / "Mac_linux_c_new_hooks.c.txt"
    assert str(hint) in text and hint.is_file()
    assert "void Mac_on_control(Mac *self, const " in hint.read_text()
    assert tree_bytes(user) == before, "wf generate must never modify a user file"
    manifest = json.loads((out / "wf-manifest.json").read_text())
    assert "gen/components/Mac/Mac_linux_c_new_hooks.c.txt" in {f["path"] for f in manifest["files"]}

    # wf build stops before the compiler with the same list, not with a linker error
    build = wf("build", out, "--strict")
    assert build.returncode == 6, build.stderr
    assert "Mac_on_control" in build.stderr and str(hint) in build.stderr
    assert "undefined reference" not in build.stderr and not (out / "build" / "CMakeCache.txt").exists()
    test = wf("test", out, "--strict")
    assert test.returncode == 6 and "RESULT: FAIL" in test.stdout and "Mac_on_control" in test.stdout

    # once the user has moved the hook, everything is quiet again and the hint file is gone
    path = user / "Mac" / "Mac_linux_c.c"
    logic = user / "Mac" / "Mac_logic.h"
    for file in (path, logic):
        file.write_text(file.read_text().replace("Mac_on_ctl", "Mac_on_control"))
    again = generate(model, "one_proc", out, user)
    assert "missing" not in again.stdout and "no longer called" not in again.stdout, again.stdout
    assert not hint.exists()


def test_added_timer_is_reported_with_its_template(tacnet):
    model, user, out = tacnet
    edit_model(model, _add_timer)
    proc = generate(model, "one_proc", out, user)
    assert proc.returncode == 0, proc.stderr
    assert "missing: Mac_on_timer_housekeeping" in proc.stdout
    hint = out / "gen" / "components" / "Mac" / "Mac_linux_c_new_hooks.c.txt"
    body = hint.read_text()
    assert "void Mac_on_timer_housekeeping(Mac *self, uint64_t now_us)" in body and "Timer `housekeeping`" in body
    assert wf("build", out).returncode == 6


def test_deleted_component_and_new_templates_are_named(tacnet, tmp_path):
    model, user, out = tacnet
    edit_model(model, _delete_component)
    proc = generate(model, "one_proc", out, user)
    assert proc.returncode == 0, proc.stderr
    for name in ("EvtMonitor_linux_c.c", "EvtMonitor_state.h", "test_EvtMonitor.c"):
        assert f"orphan user file: {user / 'EvtMonitor' / name}" in proc.stdout
    assert (user / "EvtMonitor" / "EvtMonitor_linux_c.c").is_file(), "user files are never deleted"
    assert not (out / "gen" / "components" / "EvtMonitor").exists(), "no empty directory stays behind"
    assert "Mac_evt_loan" in proc.stdout, "calls into the removed port are pointed out"

    # a fresh output directory has no history, the orphan directory is still pointed out
    fresh = generate(model, "one_proc", tmp_path / "fresh", user)
    assert f"orphan user directory: {user / 'EvtMonitor'}" in fresh.stdout

    # a new implementation: its template is announced by name
    created = generate(model, "linux_rtos", tmp_path / "rtos", tmp_path / "empty_user")
    assert created.returncode == 0, created.stderr
    assert f"new user template: {tmp_path / 'empty_user' / 'Mac' / 'Mac_rtos_c.c'}" in created.stdout


def test_hook_detection_reads_c_not_text():
    from wf.artifacts import c_function_definitions
    text = '''
    /* void Comp_on_a(Comp *self) { } */
    // void Comp_on_b(Comp *self) {
    static const char *s = "void Comp_on_c(Comp *self) {";
    void Comp_on_d(Comp *self);                 /* a declaration */
    static void helper(int x) { if (x) { Comp_on_d(0); } }
    wf_status
    Comp_on_e (Comp *self,
               const Msg *msg)
    {
        return WF_OK;
    }
    extern "C" { void Comp_on_f(Comp *self) { (void)self; } }
    '''
    assert set(c_function_definitions(text)) == {"helper", "Comp_on_e", "Comp_on_f"}
    assert set(c_function_definitions(text, external_only=True)) == {"Comp_on_e", "Comp_on_f"}
