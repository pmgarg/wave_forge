"""Mutation check of the generated component tests (review 02, finding G2).

Each mutant is one textual change to GENERATED code of the reference waveform (never to a
test). The generated checks alone (user directory without test_<Component>.c) must notice
every mutant in GENERATED_CATCHES; the mutants in NEEDS_USER_TESTS change how a user hook
is called, which only a test that knows the user's logic can see, and are checked with the
user's tests linked in.

The first twelve mutants are the reviewer's (docs/review/assets/02/mutate.py) with the
patterns moved to today's generated text; M03 became "published before the hook is asked",
which is what a missing restore turned into when configure stopped storing the candidate.
M13 to M16 were added with the property descriptor and index checks.

Also runs by hand, to print the table for both builds:

    python3 tests/native/test_mutants.py <scratch directory>
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from native_support import REF_MODEL, REF_USER, RUNTIME, generate, need_runtime

GEN_C = "components/AppSource/AppSource_gen.c"
GEN_H = "components/AppSource/AppSource.h"
CODEC = "common/Pdu_codec.c"
TESTS = ["test_AppSource", "test_MacScheduler", "test_PhyLoopback"]

ENC_SEQ_DST = "    wf_wr_u32le(p, m->seq);\n    p += 4;\n    wf_wr_u16le(p, m->dst);\n    p += 2;\n"
ENC_DST_SEQ = "    wf_wr_u16le(p, m->dst);\n    p += 2;\n    wf_wr_u32le(p, m->seq);\n    p += 4;\n"
DEC_SEQ_DST = ("    if (left < 4u) {\n        return WF_INVALID;\n    }\n    m->seq = wf_rd_u32le(p);\n    p += 4;\n    left -= 4u;\n"
               "    if (left < 2u) {\n        return WF_INVALID;\n    }\n    m->dst = wf_rd_u16le(p);\n    p += 2;\n    left -= 2u;\n")
DEC_DST_SEQ = ("    if (left < 2u) {\n        return WF_INVALID;\n    }\n    m->dst = wf_rd_u16le(p);\n    p += 2;\n    left -= 2u;\n"
               "    if (left < 4u) {\n        return WF_INVALID;\n    }\n    m->seq = wf_rd_u32le(p);\n    p += 4;\n    left -= 4u;\n")
PUBLISH = ("        st = ask_user(self, prop_index, &next);\n        if (st == WF_OK) {\n"
           "            atomic_store_explicit(&self->d->prop_payload_len, next, memory_order_relaxed);   /* accepted: publish */\n"
           "        }\n")
PUBLISH_FIRST = ("        atomic_store_explicit(&self->d->prop_payload_len, next, memory_order_relaxed);\n"
                 "        st = ask_user(self, prop_index, &next);\n")

# (name, what it breaks, [(file relative to gen/, old text, new text), ...])
MUTANTS = [
    ("M01", "PropertySet::query(pdus_ok) returns total_pdus",
     [(GEN_C, "const uint32_t current = AppSource_get_pdus_ok(self);", "const uint32_t current = AppSource_get_total_pdus(self);")]),
    ("M02", "property descriptor says i16 for a u16 property",
     [(GEN_C, '{.id = "payload_len", .type = WF_T_U16,', '{.id = "payload_len", .type = WF_T_I16,')]),
    ("M03", "configure publishes the value before the user hook has accepted it",
     [(GEN_C, PUBLISH, PUBLISH_FIRST)]),
    ("M04", "wire layout changed (dst before seq) in encode and decode",
     [(CODEC, ENC_SEQ_DST, ENC_DST_SEQ), (CODEC, DEC_SEQ_DST, DEC_DST_SEQ)]),
    ("M05", "decode bound on payload_len removed",
     [(CODEC, "if (m->payload_len > 256u || left < m->payload_len) {", "if (left < m->payload_len) {")]),
    ("M06", "provides-port handler drops the message",
     [(GEN_C, "    AppSource_on_rx((AppSource *)instance, (const Pdu *)msg);", "    (void)instance; (void)msg;")]),
    ("M07", "commit cancels instead of sending",
     [(GEN_C, "wf_conn_commit(self->port_tx, msg) : WF_UNAVAILABLE;", "wf_conn_cancel(self->port_tx, msg) : WF_UNAVAILABLE;")]),
    ("M08", "timer handler passes 0 for now_us",
     [(GEN_C, "    AppSource_on_timer_tick((AppSource *)instance, now_us);",
       "    (void)now_us; AppSource_on_timer_tick((AppSource *)instance, 0u);")]),
    ("M09", "stop operation calls the start hook",
     [(GEN_C, "    return AppSource_on_stop((AppSource *)instance);", "    return AppSource_on_start((AppSource *)instance);")]),
    ("M10", "configure skips the user hook",
     [(GEN_C, "    return AppSource_on_configure(&view, prop_index);", "    (void)view; return WF_OK;")]),
    ("M11", "encode writes dst big-endian",
     [(CODEC, "    wf_wr_u16le(p, m->dst);", "    p[0] = (uint8_t)(m->dst >> 8); p[1] = (uint8_t)m->dst;")]),
    ("M12", "encode length check removed",
     [(CODEC, "    if (m->payload_len > 256u) {\n        return WF_INVALID;\n    }\n    need += m->payload_len;", "    need += m->payload_len;")]),
    ("M13", "property descriptor size is 4 bytes for a u16 property",
     [(GEN_C, '.type = WF_T_U16, .readonly = false,\n        .bytes = (uint32_t)sizeof(uint16_t),',
       '.type = WF_T_U16, .readonly = false,\n        .bytes = (uint32_t)sizeof(uint32_t),')]),
    ("M14", "property index macros of total_pdus and payload_len swapped",
     [(GEN_H, "#define APPSOURCE_PROP_TOTAL_PDUS 0u", "#define APPSOURCE_PROP_TOTAL_PDUS 1u"),
      (GEN_H, "#define APPSOURCE_PROP_PAYLOAD_LEN 1u", "#define APPSOURCE_PROP_PAYLOAD_LEN 0u")]),
    ("M15", "read-only property described as writable",
     [(GEN_C, '{.id = "pdus_ok", .type = WF_T_U32, .readonly = true,', '{.id = "pdus_ok", .type = WF_T_U32, .readonly = false,')]),
    ("M16", "decode accepts any byte as a bool or reads a field at the wrong offset",
     [(CODEC, "    m->seq = wf_rd_u32le(p);\n    p += 4;", "    m->seq = wf_rd_u32le(p);\n    p += 2;")]),
]
NEEDS_USER_TESTS = {"M06", "M08", "M09", "M10"}
GENERATED_CATCHES = {m[0] for m in MUTANTS} - NEEDS_USER_TESTS


def sh(cmd) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)


def build_and_test(build: Path) -> list[str]:
    """Names of the test executables that fail; ["build: ..."] when the mutant does not compile, which
    counts as caught (a generated _Static_assert noticed it)."""
    proc = sh(["ninja", "-C", build, *TESTS])
    if proc.returncode != 0:
        return ["build: " + proc.stdout[-400:]]
    failed = []
    for name in TESTS:
        try:
            code = subprocess.run([str(build / name)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                                  check=False).returncode
        except subprocess.TimeoutExpired:
            code = -1
        if code != 0:
            failed.append(name)
    return failed


def mutation_run(pristine: Path, user: Path, scratch: Path) -> dict[str, list[str]]:
    """Build the generated tests of `pristine` against `user`, then once per mutant. Maps mutant name to
    the failing test executables ([] = not caught); the key "baseline" is the unchanged tree."""
    gen, build = scratch / "gen", scratch / "build"

    def reset() -> None:
        if gen.exists():
            shutil.rmtree(gen)
        shutil.copytree(pristine, gen, copy_function=shutil.copy)   # fresh mtimes: ninja rebuilds what a mutant touched

    reset()
    proc = sh(["cmake", "-S", gen, "-B", build, "-G", "Ninja", f"-DWF_RUNTIME_DIR={RUNTIME}", f"-DWF_USER_DIR={user}"])
    assert proc.returncode == 0, proc.stdout[-1500:]
    result = {"baseline": build_and_test(build)}
    for name, _what, edits in MUTANTS:
        reset()
        for rel, old, new in edits:
            text = (gen / rel).read_text()
            assert text.count(old) == 1, f"{name}: the text to change occurs {text.count(old)} times in {rel}: {old!r}"
            (gen / rel).write_text(text.replace(old, new))
        result[name] = build_and_test(build)
    return result


def prepare(tmp: Path) -> tuple[Path, Path, Path]:
    """(generated gen/ directory, user directory with tests, user directory without tests)."""
    out, user, user_nt = tmp / "out", tmp / "user", tmp / "user_notests"
    shutil.copytree(REF_USER, user)
    shutil.copytree(REF_USER, user_nt, ignore=shutil.ignore_patterns("test_*.c"))
    generate(REF_MODEL, "host_linux", out, user)
    return out / "gen", user, user_nt


def test_generated_checks_catch_the_mutants_of_generated_code(tmp_path):
    need_runtime()
    gen, _user, user_nt = prepare(tmp_path)
    result = mutation_run(gen, user_nt, tmp_path / "m")
    assert result.pop("baseline") == [], "the unchanged generated tree must pass its generated tests"
    caught = {name for name, failed in result.items() if failed}
    assert GENERATED_CATCHES <= caught, f"not caught by the generated checks: {sorted(GENERATED_CATCHES - caught)}"


def test_user_tests_catch_the_hook_call_mutants(tmp_path):
    need_runtime()
    gen, user, _user_nt = prepare(tmp_path)
    result = mutation_run(gen, user, tmp_path / "m")
    assert result.pop("baseline") == []
    missed = sorted(name for name, failed in result.items() if not failed)
    assert missed == [], f"not caught even with the user's tests: {missed}"


def main(scratch: Path) -> int:
    gen, user, user_nt = prepare(scratch)
    rows = {"generated checks only": mutation_run(gen, user_nt, scratch / "m_gen"),
            "with the user's tests": mutation_run(gen, user, scratch / "m_user")}
    for label, result in rows.items():
        print(f"{label}: baseline {'clean' if not result['baseline'] else result['baseline']}")
        for name, what, _edits in MUTANTS:
            failed = result[name]
            print(f"  {name}  {'caught by ' + ', '.join(failed) if failed else 'NOT CAUGHT':40s} {what}")
        first12 = [m[0] for m in MUTANTS[:12]]
        print(f"  reviewer's twelve: {sum(1 for n in first12 if result[n])}/12; all: "
              f"{sum(1 for m in MUTANTS if result[m[0]])}/{len(MUTANTS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))
