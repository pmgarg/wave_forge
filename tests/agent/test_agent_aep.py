"""Rule A-CODE-10: calls outside the SCA 4.1 Appendix B AEP function lists.

The lists are data (function names of the Appendix B tables, MAN per profile column); the tests
check the mechanics (which profile applies, what is allowed, how a finding looks) and a few
classifications of the tables that the rest of the tests rely on.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from agent_support import REF, by_rule

from wf import cli
from wf.agent import aep, checks

LABEL = ("SCA 4.1 Appendix B profile function lists (AEP, LwAEP, ULwAEP): MAN functions are allowed, "
         "NRQ and unlisted functions are not")
MAC = "MacScheduler"


def write(user: Path, component: str, name: str, text: str) -> None:
    folder = user / component
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")


def aep_findings(ref: dict, user: Path, out_dir: Path | None = None, deployments: list[str] | None = None,
                 selection: dict | None = None) -> tuple[list, dict]:
    findings, stats = checks.check_code(ref, user, out_dir, deployments, cppcheck="off", aep_selection=selection)
    return by_rule(findings, "A-CODE-10"), stats["aep"]


def calls(findings) -> dict[str, object]:
    return {f.evidence["call"]: f for f in findings}


# -- data file ------------------------------------------------------------------------------------
def test_data_file_is_labelled_and_consistent() -> None:
    raw = json.loads(aep.DATA_PATH.read_text(encoding="utf-8"))
    assert raw["label"] == LABEL == aep.LABEL
    assert "Appendix B" in raw["source"] and not any("indicative" in note for note in raw["notes"])
    data = aep.load_profiles()
    assert set(data["profiles"]) == {"sca_aep", "lw_aep", "ulw_aep"}
    assert aep.default_profile(data, "linux") == "sca_aep" and aep.default_profile(data, "rtos") == "lw_aep"
    assert aep.default_profile(data, "fpga") is None
    full, light = data["profiles"]["sca_aep"]["allowed"], data["profiles"]["lw_aep"]["allowed"]
    assert light < full, "the lightweight list is a strict subset of the full list"
    assert {"memcpy", "pthread_mutex_lock", "clock_gettime", "sem_post", "mq_send"} <= light
    assert {"fopen", "printf", "socket", "snprintf"} <= full and not {"fopen", "printf", "socket", "snprintf"} & light
    assert {"sqrt", "memset", "strcmp", "read", "write"} <= light            # LwAEP keeps the C library and raw I/O
    assert not {"fork", "system", "dlopen", "popen", "execv", "getenv", "sprintf", "sqrtf"} & full
    # The Ultra-Lightweight AEP: threads, mutexes, semaphores, message queues and timers, no C library.
    ultra = data["profiles"]["ulw_aep"]["allowed"]
    assert {"pthread_create", "pthread_mutex_lock", "sem_wait", "mq_send", "clock_gettime", "timer_settime"} <= ultra
    assert not {"memcpy", "read", "pthread_cond_wait", "printf"} & ultra
    assert aep.default_profile(data, "baremetal") is None and "ulw_aep" not in {aep.default_profile(data, k) for k in ("linux", "rtos")}
    # NRQ entries are outside every profile: a few calls the WaveForge OSAL makes.
    for nrq in ("pthread_condattr_setclock", "shm_open", "mmap", "ftruncate", "getpid", "pthread_setaffinity_np"):
        assert nrq not in full, nrq
    for group, names in raw["groups"].items():
        assert names == sorted(set(names)), f"{group} is sorted and free of duplicates"
    # Dynamic memory belongs to A-CODE-01 and is never reported by this rule.
    assert {"malloc", "calloc", "realloc", "free"} <= data["reported_elsewhere"]


def test_a_tampered_or_unlabelled_data_file_is_refused(tmp_path: Path) -> None:
    raw = json.loads(aep.DATA_PATH.read_text(encoding="utf-8"))
    for change in ({"label": "verified against Appendix B"}, {"profiles": {"x": {"groups": ["NO_SUCH_GROUP"]}}},
                   {"groups": []}):
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({**raw, **change}), encoding="utf-8")
        aep._load.cache_clear()
        with pytest.raises(aep.AepDataError):
            aep.load_profiles(bad)
    with pytest.raises(aep.AepDataError):
        aep.load_profiles(tmp_path / "absent.json")


def test_rule_is_listed_with_the_label() -> None:
    row = checks.explain_rule("A-CODE-10")
    assert row["severity"] == "warning" and row["scope"] == "code" and LABEL in row["rationale"]
    assert "Appendix B" in row["fix"] and "--aep" in row["fix"]


# -- which profile applies ---------------------------------------------------------------------------
def test_profile_follows_the_target_kind_of_the_implementation(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    body = """
        #include <stdio.h>
        #include <math.h>
        void MacScheduler_on_timer_slot(MacScheduler *self) {
            printf("slot\\n");
            (void)snprintf(self->s, sizeof self->s, "%d", 1);
            pthread_mutex_lock(&self->m);
            clock_gettime(CLOCK_MONOTONIC, &self->t);
            memcpy(self->a, self->b, 4);
        }
    """
    write(user, MAC, "MacScheduler_linux_c.c", body)
    write(user, MAC, "MacScheduler_rtos_c.c", body)
    found, stats = aep_findings(ref, user)
    assert stats["status"] == "ran" and stats["files"] == 2 and stats["label"] == LABEL
    assert stats["profiles"] == {"lw_aep": "SCA 4.1 Lightweight AEP", "sca_aep": "SCA 4.1 AEP"}
    # Linux implementation: the full profile has stdio and snprintf. RTOS: the lightweight one has neither.
    assert {f.evidence["file"] for f in found} == {"user/MacScheduler/MacScheduler_rtos_c.c"}
    hit = calls(found)
    assert set(hit) == {"printf", "snprintf"}
    assert hit["printf"].evidence["posix_groups"] == ["POSIX_DEVICE_IO"]
    assert hit["snprintf"].evidence["posix_groups"] == ["POSIX_C_LANG_SUPPORT"]
    for f in found:
        assert f.severity == "warning" and "[Appendix B]" in f.message and "SCA 4.1 Lightweight AEP" in f.message
        assert f.evidence["basis"] == LABEL and f.evidence["outside"] == ["lw_aep"]
        assert f.evidence["kind"] == "outside_profile" and f.evidence["generated"] is False
        file_name, line = f.subject.rsplit(":", 1)
        assert file_name == "user/MacScheduler/MacScheduler_rtos_c.c" and int(line) == f.evidence["line"] > 1
        assert any("rtos" in why for why in f.evidence["applies_because"]["lw_aep"])


def test_profile_can_be_selected_per_domain_or_target_kind(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "MacScheduler_rtos_c.c", "void MacScheduler_on_timer_slot(MacScheduler *s) { printf(\"x\"); fork(); }\n")
    write(user, MAC, "MacScheduler_linux_c.c", "void MacScheduler_on_timer_slot(MacScheduler *s) { printf(\"x\"); }\n")
    assert set(calls(aep_findings(ref, user)[0])) == {"printf", "fork"}
    # By target kind: check RTOS code against the full profile. fork is in neither.
    assert set(calls(aep_findings(ref, user, selection={"rtos": "sca_aep"})[0])) == {"fork"}
    # By board domain: in host_split the RTOS implementation runs in domain 'rpu'.
    found, stats = aep_findings(ref, user, deployments=["host_split"], selection={"rpu": "sca_aep"})
    assert set(calls(found)) == {"fork"} and stats["selection"] == {"rpu": "sca_aep"}
    assert "domain 'rpu' of 'host_split'" in found[0].evidence["applies_because"]["sca_aep"][0]
    # The stricter profile for a Linux domain, on request.
    strict = aep_findings(ref, user, deployments=["host_linux"], selection={"apu": "lw_aep"})[0]
    assert {f.evidence["file"] for f in strict if f.evidence["call"] == "printf"} >= {"user/MacScheduler/MacScheduler_linux_c.c"}
    # Off for one kind, and off altogether.
    assert aep_findings(ref, user, selection={"rtos": "off"})[0] == []
    found, stats = aep_findings(ref, user, selection={"*": "off"})
    assert found == [] and stats["files"] == 0
    stats = aep_findings(ref, user, selection={"rpu": "no_such_profile"})[1]
    assert stats["status"] == "unavailable" and "no_such_profile" in stats["reason"]
    assert aep.parse_selection(["rpu=sca_aep", "rtos=off"]) == {"rpu": "sca_aep", "rtos": "off"}
    assert aep.parse_selection(["off"]) == {"*": "off"}
    for bad in ("rpu=", "=lw_aep", "rpu=posix", "nonsense"):
        with pytest.raises(ValueError):
            aep.parse_selection([bad])


def test_shared_files_follow_every_placed_implementation(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "MacScheduler_logic.h", "static inline void mac_note(int n) { printf(\"%d\", n); fork(); }\n")
    found = calls(aep_findings(ref, user)[0])
    # MacScheduler has a Linux and an RTOS implementation: the shared header must fit both.
    assert found["printf"].evidence["outside"] == ["lw_aep"]
    assert found["printf"].evidence["profiles_checked"] == ["lw_aep", "sca_aep"]
    assert found["fork"].evidence["outside"] == ["lw_aep", "sca_aep"]
    assert "SCA 4.1 Lightweight AEP and SCA 4.1 AEP" in found["fork"].message
    # In a deployment that places only the Linux implementation, the header is checked against the full profile.
    only_linux = calls(aep_findings(ref, user, deployments=["host_linux"])[0])
    assert set(only_linux) == {"fork"} and only_linux["fork"].evidence["outside"] == ["sca_aep"]


# -- what is allowed and what is reported -------------------------------------------------------------
def test_runtime_api_own_functions_macros_and_indirect_calls_are_allowed(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "MacScheduler_logic.h", "#define MAC_CLAMP(x, hi) ((x) > (hi) ? (hi) : (x))\nint mac_helper_in_header(int a);\n")
    write(user, MAC, "MacScheduler_rtos_c.c", """
        #include "MacScheduler.h"
        #include "MacScheduler_logic.h"
        typedef int (*step_fn)(int);
        static int local_step(int a) { return MAC_CLAMP(a, 4); }
        static int run(step_fn fn, int v) { return fn(v); }
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            Burst *out = NULL;
            step_fn chosen = local_step;
            if (MacScheduler_to_phy_loan(self, &out) != WF_OK) { wf_log(WF_LOG_WARN, "full"); return; }
            (void)Pdu_encode(msg, out->data, sizeof out->data);
            self->ops->notify(self);
            self->table.cb(3);
            atomic_fetch_add(&self->count, 1);
            self->n = run(chosen, chosen(2)) + mac_helper_in_header(1) + (int)offsetof(Burst, data);
            assert(self->n >= 0);
            WF_UNUSED(msg);
            (void)MacScheduler_to_phy_commit(self, out);
        }
    """)
    found, stats = aep_findings(ref, user)
    assert found == [], [f.message for f in found]
    assert stats["calls"] >= 10


def test_unknown_and_out_of_profile_calls_are_warnings_with_file_and_line(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, "AppSource", "AppSource_linux_c.c", """
        void AppSource_on_timer_tick(AppSource *self) {
            FILE *f = fopen("/tmp/x", "w");
            fprintf(f, "ok");
            liquid_fft_run(self->fft);
            xTaskCreate(worker, "w", 512, self, 1, 0);
            system("reboot");
            liquid_fft_run(self->fft);
        }
    """)
    found = aep_findings(ref, user)[0]
    hit = calls(found)
    assert set(hit) == {"liquid_fft_run", "xTaskCreate", "system"}       # fopen and fprintf are in the full profile
    assert all(f.severity == "warning" for f in found)
    unknown = hit["liquid_fft_run"]
    assert unknown.evidence["kind"] == "unknown" and unknown.evidence["posix_groups"] == []
    assert unknown.subject == "user/AppSource/AppSource_linux_c.c:5" and unknown.evidence["lines"] == [5, 8]
    assert "is not a function of 'AppSource' or of the wf_ runtime [Appendix B]" in unknown.message
    assert hit["system"].evidence["kind"] == "outside_profile" and hit["system"].evidence["posix_groups"] == ["POSIX_SHELL_FUNC"]
    assert unknown.evidence["function"] == "AppSource_on_timer_tick"
    # A whole report never turns this rule into an error.
    assert not [f for f in checks.check_code(ref, user, cppcheck="off")[0] if f.rule_id == "A-CODE-10" and f.severity != "warning"]


def test_dynamic_memory_is_left_to_the_heap_rule(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "MacScheduler_rtos_c.c",
          "void MacScheduler_on_timer_slot(MacScheduler *s) { s->p = malloc(8); free(s->p); s->q = strdup(\"x\"); }\n")
    findings, _ = checks.check_code(ref, user, cppcheck="off")
    assert by_rule(findings, "A-CODE-10") == []
    assert {f.evidence["call"] for f in by_rule(findings, "A-CODE-01")} == {"malloc", "free", "strdup"}


def test_shared_user_code_is_known_to_every_component_and_checked_itself(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, "common", "pattern.h", """
        static inline void demo_fill(unsigned char *p, int n) { memset(p, 0x5a, (size_t)n); }
        static inline void demo_dump(const unsigned char *p) { printf("%u", p[0]); popen("x", "r"); }
    """)
    write(user, MAC, "MacScheduler_rtos_c.c", """
        #include "../common/pattern.h"
        void MacScheduler_on_timer_slot(MacScheduler *self) { demo_fill(self->buf, 4); demo_dump(self->buf); }
    """)
    found, stats = aep_findings(ref, user)
    assert stats["shared_files"] == 1
    # Calling the shared helpers is fine; what the helpers call must fit every profile in use.
    assert {f.evidence["file"] for f in found} == {"user/common/pattern.h"}
    hit = calls(found)
    assert set(hit) == {"printf", "popen"}
    assert hit["printf"].evidence["outside"] == ["lw_aep"] and hit["popen"].evidence["outside"] == ["lw_aep", "sca_aep"]
    assert hit["popen"].evidence["component"] == ""


def test_tests_and_cpp_names_are_not_reported(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "test_MacScheduler.c", "int main(void) { printf(\"t\"); exit(system(\"true\")); }\n")
    write(user, MAC, "MacScheduler_linux_cpp.cpp", """
        void MacScheduler_on_timer_slot(MacScheduler *self) {
            Filter f(3);
            auto v = Vec3(1, 2, 3);
            std::printf("x");
            ns::helper(self);
            fork();
        }
    """)
    found, stats = aep_findings(ref, user)
    assert stats["skipped_tests"] == 1
    # In C++ only functions the data knows are reported: a call-shaped name may be a constructor.
    assert set(calls(found)) == {"fork"}


def test_generated_component_sources_are_scanned_when_a_tree_is_given(ref: dict, tmp_path: Path) -> None:
    user = tmp_path / "user"
    write(user, MAC, "MacScheduler_linux_c.c", "void MacScheduler_on_timer_slot(MacScheduler *s) { mac_codec_pack(s); }\n")
    out = tmp_path / "out" / "host_linux"
    gen = out / "gen" / "components" / MAC
    gen.mkdir(parents=True)
    (gen / "MacScheduler_gen.c").write_text(
        "void MacScheduler_handle_timer_slot(wf_component *c) { nanosleep(0, 0); system(\"x\"); MacScheduler_on_timer_slot(0); }\n",
        encoding="utf-8")
    (gen / "MacScheduler.h").write_text("void MacScheduler_on_timer_slot(MacScheduler *self);\n", encoding="utf-8")
    common = out / "gen" / "common"
    common.mkdir(parents=True)
    (common / "Codec.h").write_text("int mac_codec_pack(void *p);\n", encoding="utf-8")
    (common / "wf_support.c").write_text("void wfgen_x(void) { popen(\"x\", \"r\"); }\n", encoding="utf-8")

    without, _ = aep_findings(ref, user, deployments=["host_linux"])
    assert set(calls(without)) == {"mac_codec_pack"}                 # no tree: the generated header is unknown
    found, stats = aep_findings(ref, user, out, deployments=["host_linux"])
    assert stats["generated_files"] == 2
    hit = calls(found)
    assert set(hit) == {"system"}, "nanosleep is in the profile, the codec is declared by a generated header"
    assert hit["system"].subject == "gen/components/MacScheduler/MacScheduler_gen.c:1"
    assert hit["system"].evidence["generated"] is True
    # The other code rules still leave generated code alone.
    assert all(f.evidence.get("file", "").startswith("user/") or f.rule_id in ("A-CODE-08", "A-CODE-10")
               for f in checks.check_code(ref, user, out, ["host_linux"], cppcheck="off")[0])


# -- the reference waveform ---------------------------------------------------------------------------
def test_reference_waveform_has_no_aep_findings(tmp_path: Path) -> None:
    user_src = REF.parent / "user"
    if not user_src.is_dir():
        pytest.skip("examples/ref_waveform/user is not present in this checkout")
    root = tmp_path / "ref"
    root.mkdir()
    shutil.copyfile(REF, root / "model.json")
    shutil.copytree(user_src, root / "user")
    report = checks.run_checks(root / "model.json", cppcheck="off")
    assert report["summary"]["errors"] == 0
    assert "A-CODE-10" not in report["summary"]["by_rule"], by_rule(report["findings"], "A-CODE-10")
    scan = report["code_scan"]["aep"]
    assert scan["status"] == "ran" and scan["files"] >= 3 and scan["calls"] > 0 and scan["label"] == LABEL
    text = checks.format_report(report)
    assert "AEP check (A-CODE-10)" in text and LABEL in text


def test_reference_waveform_generated_tree_has_no_aep_findings(tmp_path: Path, library: Path) -> None:
    from wf.agent.tools import ToolKernel
    user_src = REF.parent / "user"
    if not user_src.is_dir():
        pytest.skip("examples/ref_waveform/user is not present in this checkout")
    root = tmp_path / "ref"
    root.mkdir()
    shutil.copyfile(REF, root / "model.json")
    shutil.copytree(user_src, root / "user")
    from wf import generators
    if "native" not in generators.available_backends():
        pytest.skip("the native generator backend is not installed in this checkout")
    kernel = ToolKernel(root / "model.json", allow_apply=True, approval_source="cli", library_dirs=[library], cppcheck="off")
    for deployment in ("host_linux", "host_split"):
        generated = kernel.call("generate", {"deployment": deployment, "backends": ["native"]})
        assert generated["ok"] is True
        report = checks.run_checks(root / "model.json", deployment, root / "out" / deployment, cppcheck="off")
        scan = report["code_scan"]["aep"]
        assert scan["generated_files"] >= 3, scan
        assert by_rule(report["findings"], "A-CODE-10") == [], deployment
        assert report["summary"]["errors"] == 0 and report["summary"]["warnings"] == 0, report["summary"]


# -- command line -------------------------------------------------------------------------------------
def test_aep_from_the_command_line(project: Path, capsys) -> None:
    user = project.parent / "user"
    write(user, MAC, "MacScheduler_rtos_c.c", "void MacScheduler_on_timer_slot(MacScheduler *s) { printf(\"x\"); }\n")
    base = ["agent", "check", str(project), "--scope", "code", "--no-cppcheck", "--deployment", "host_split"]
    cli.main([*base, "--json"])
    report = json.loads(capsys.readouterr().out)
    assert [f["evidence"]["call"] for f in by_rule(report["findings"], "A-CODE-10")] == ["printf"]
    cli.main(base)
    out = capsys.readouterr().out
    assert "WARNING A-CODE-10" in out and "[Appendix B]" in out and LABEL in out
    for selection in (["--aep", "rtos=sca_aep"], ["--aep", "rpu=sca_aep"], ["--aep", "off"]):
        cli.main([*base, "--json", *selection])
        assert by_rule(json.loads(capsys.readouterr().out)["findings"], "A-CODE-10") == [], selection
    assert cli.main([*base, "--aep", "rpu=posix"]) == 2
    assert "bad AEP selection" in capsys.readouterr().err

    assert cli.main(["agent", "aep"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(LABEL) and "lw_aep: SCA 4.1 Lightweight AEP" in out and "sca_aep: SCA 4.1 AEP" in out
    assert "ulw_aep: SCA 4.1 Ultra-Lightweight AEP" in out
    assert cli.main(["agent", "aep", "--profile", "lw_aep"]) == 0
    out = capsys.readouterr().out
    assert "pthread_mutex_lock" in out and "not included:" in out and "POSIX_FILE_SYSTEM" in out.split("not included:")[1]
    assert cli.main(["agent", "aep", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["label"] == LABEL and doc["profiles"]["lw_aep"]["default_for"] == ["rtos"]
    assert cli.main(["agent", "aep", "--profile", "nope"]) == 2
    capsys.readouterr()
