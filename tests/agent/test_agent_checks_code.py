"""Code rules A-CODE-01..09 and the C scanner: one positive and one negative fixture per rule.

The fixtures are user-code snippets for the reference model's MacScheduler (NO_HEAP) and
AppSource (INIT_ONLY) components. Only user-owned code is ever scanned.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from agent_support import by_rule, impl_of, rule_ids

from wf.agent import checks, cscan

MAC = "MacScheduler"
MAC_FILE = "MacScheduler_linux_c.c"


def scan(ref: dict, body: str, component: str = MAC, file_name: str = MAC_FILE) -> list:
    ctx = checks.file_context(ref, component, file_name)
    findings, _ = checks.scan_source(body, f"user/{component}/{file_name}", ctx)
    return findings


# -- scanner ----------------------------------------------------------------------
def test_scanner_ignores_comments_strings_and_preprocessor() -> None:
    text = '''
    #define ALLOC(n) malloc(n)
    /* malloc(1); */ // free(p);
    static const char *s = "malloc(3)";
    int helper(int a) { return a + 1; }
    namespace n { struct B { void run(int x) { helper(x); } }; }
    int proto(int a);
    '''
    tokens = cscan.tokenize(text)
    fns = {f.name: f for f in cscan.functions(tokens)}
    assert set(fns) == {"helper", "run"}
    assert "helper" in fns["run"].calls
    assert "malloc" not in {name for name, _ in cscan.calls_in(tokens)}
    assert "proto" in cscan.prototypes(tokens) and "helper" not in cscan.prototypes(tokens)


def test_scanner_survives_unbalanced_and_binary_input() -> None:
    for text in ("void f( { ((( ", "}}}}", "\x00\xff int main(void) { return 0; ", "R\"x(unterminated", "'"):
        tokens = cscan.tokenize(text)
        cscan.functions(tokens)
        cscan.prototypes(tokens)


# -- A-CODE-01 ------------------------------------------------------------------
def test_code01_heap_allocation_in_strict_profile(ref) -> None:
    findings = scan(ref, """
        static void grow(MacScheduler *self) { self->buf = realloc(self->buf, 64); }
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) { (void)msg; grow(self); }
        void MacScheduler_on_initialize(MacScheduler *self) { self->buf = malloc(32); }
    """)
    hits = by_rule(findings, "A-CODE-01")
    assert {f.evidence["call"] for f in hits} == {"malloc", "realloc"}
    assert all(f.severity == "error" for f in hits)          # NO_HEAP: not even at initialize
    reached = next(f for f in hits if f.evidence["call"] == "realloc")
    assert reached.evidence["via"] == ["MacScheduler_on_from_app", "grow"]


def test_code01_negative_and_init_only_profile(ref) -> None:
    assert "A-CODE-01" not in rule_ids(scan(ref, """
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) { self->n += msg->seq; }
    """))
    # INIT_ONLY allows allocation in on_initialize and nowhere else.
    findings = scan(ref, """
        void AppSource_on_initialize(AppSource *self) { self->pool = malloc(4096); }
        void AppSource_on_rx(AppSource *self, const Pdu *msg) { (void)msg; self->tmp = malloc(8); }
    """, "AppSource", "AppSource_linux_c.c")
    hits = by_rule(findings, "A-CODE-01")
    assert [f.evidence["function"] for f in hits] == ["AppSource_on_rx"]


def test_code01_managed_profile_is_exempt(ref) -> None:
    impl_of(ref, "MacScheduler", "linux_c")["memory_profile"] = "MANAGED"
    assert "A-CODE-01" not in rule_ids(scan(ref, "void MacScheduler_on_start(MacScheduler *s) { s->p = malloc(1); }"))


# -- A-CODE-02 ------------------------------------------------------------------
def test_code02_std_container_without_bounded_resource(ref) -> None:
    findings = scan(ref, """
        #include <vector>
        struct State { std::vector<int> pending; std::string name; };
    """, file_name="MacScheduler_linux_c.cpp")
    assert {f.evidence["type"] for f in by_rule(findings, "A-CODE-02")} == {"std::vector", "std::string"}


def test_code02_negative_pmr_container_and_plain_c(ref) -> None:
    assert "A-CODE-02" not in rule_ids(scan(ref, """
        struct State { std::pmr::vector<int> pending; std::array<int, 8> fixed; };
    """, file_name="MacScheduler_linux_c.cpp"))
    assert "A-CODE-02" not in rule_ids(scan(ref, "struct vector { int n; };"))


# -- A-CODE-03 ------------------------------------------------------------------
def test_code03_alloca_and_variable_length_array(ref) -> None:
    findings = scan(ref, """
        static void copy(const unsigned char *src, unsigned len) {
            unsigned char tmp[len];
            char *p = alloca(len);
            (void)src; (void)tmp; (void)p;
        }
    """)
    assert {f.evidence["construct"] for f in by_rule(findings, "A-CODE-03")} == {"vla", "alloca"}


def test_code03_negative_constant_sized_arrays(ref) -> None:
    assert "A-CODE-03" not in rule_ids(scan(ref, """
        #define MAX_LEN 64
        static void copy(const unsigned char *src) {
            unsigned char a[64]; unsigned char b[MAX_LEN]; unsigned char c[sizeof(int) * 4];
            a[0] = src[0]; (void)b; (void)c;
        }
    """))


# -- A-CODE-04 ------------------------------------------------------------------
def test_code04_blocking_calls_in_hooks(ref) -> None:
    findings = scan(ref, """
        static void log_it(int n) { printf("n=%d\\n", n); }
        void MacScheduler_on_timer_slot(MacScheduler *self) { usleep(100); log_it(self->n); }
        void MacScheduler_on_start(MacScheduler *self) { printf("start\\n"); (void)self; }
    """)
    hits = by_rule(findings, "A-CODE-04")
    by_call = {(f.evidence["call"], f.evidence["hook"]): f for f in hits}
    assert by_call[("usleep", "MacScheduler_on_timer_slot")].severity == "error"
    assert by_call[("printf", "MacScheduler_on_timer_slot")].severity == "warning"
    assert by_call[("printf", "MacScheduler_on_timer_slot")].evidence["via"] == ["MacScheduler_on_timer_slot", "log_it"]
    assert by_call[("printf", "MacScheduler_on_start")].severity == "info"       # lifecycle, not real time


def test_code04_negative_helper_not_reached_from_a_hook(ref) -> None:
    assert "A-CODE-04" not in rule_ids(scan(ref, """
        static void selftest(void) { printf("ok\\n"); sleep(1); }
        void MacScheduler_on_timer_slot(MacScheduler *self) { self->n++; }
    """))


# -- A-CODE-05 ------------------------------------------------------------------
def test_code05_handler_keeps_message_pointer(ref) -> None:
    findings = scan(ref, """
        static const Pdu *g_last;
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            self->last = msg;
            g_last = (const Pdu *)msg;
            self->data = msg->payload;
        }
    """)
    assert sorted(f.evidence["target"] for f in by_rule(findings, "A-CODE-05")) == ["g_last", "self -> data", "self -> last"]


def test_code05_negative_copy_and_local_alias(ref) -> None:
    assert "A-CODE-05" not in rule_ids(scan(ref, """
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            const Pdu *p = msg;
            self->seq = msg->seq;
            memcpy(self->buf, p->payload, sizeof self->buf);
        }
    """))


def test_code05_message_pointer_kept_in_a_function_static_variable(ref) -> None:
    # Audit finding m10: a static declared inside the handler outlives the call like a global.
    findings = by_rule(scan(ref, """
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            static const Pdu *s_last;
            static const uint8_t *s_data, *s_other;
            static const Pdu *s_first = msg;
            static _Thread_local const Pdu *s_tls;
            static int s_count = 0;
            s_last = msg;
            s_data = msg->payload;
            s_other = (const uint8_t *)&msg->seq;
            s_tls = msg;
            s_count = msg->seq;
            (void)self;
        }
    """), "A-CODE-05")
    assert sorted((f.evidence["target"], f.evidence["line"]) for f in findings) == [
        ("s_data", 9), ("s_first", 5), ("s_last", 8), ("s_other", 10), ("s_tls", 11)]
    assert all(f.evidence["storage"] == "function_static" for f in findings)
    assert "function-static variable 's_last'" in next(f.message for f in findings if f.evidence["target"] == "s_last")


def test_code05_local_alias_is_followed_into_longer_lived_storage(ref) -> None:
    findings = by_rule(scan(ref, """
        static const uint8_t *g_bytes;
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            static const Pdu *s_keep;
            const Pdu *p = msg;
            const uint8_t *q = p->payload;
            const Pdu *other = self->scratch;
            s_keep = p;
            g_bytes = q;
            self->last = other;
            p = self->scratch;
            self->prev = p;
        }
    """), "A-CODE-05")
    assert sorted((f.evidence["target"], f.evidence["line"]) for f in findings) == [("g_bytes", 9), ("s_keep", 8)]


def test_code05_negative_statics_that_hold_copies(ref) -> None:
    assert "A-CODE-05" not in rule_ids(scan(ref, """
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) {
            static Pdu s_copy;
            static uint32_t s_seq;
            static uint8_t s_buf[64];
            const Pdu *p = msg;
            s_copy = *msg;
            s_seq = p->seq;
            memcpy(s_buf, msg->payload, sizeof s_buf);
            (void)self;
        }
    """))


# -- A-CODE-06 ------------------------------------------------------------------
def test_code06_unchecked_send_commit_loan(ref) -> None:
    findings = scan(ref, """
        void MacScheduler_on_timer_slot(MacScheduler *self) {
            Burst b;
            MacScheduler_to_phy_send(self, &b);
            if (self->n) MacScheduler_to_phy_commit(self, &b);
        }
    """)
    assert sorted(f.evidence["call"] for f in by_rule(findings, "A-CODE-06")) == [
        "MacScheduler_to_phy_commit", "MacScheduler_to_phy_send"]


def test_code06_negative_checked_or_explicitly_discarded(ref) -> None:
    assert "A-CODE-06" not in rule_ids(scan(ref, """
        void MacScheduler_on_timer_slot(MacScheduler *self) {
            Burst b;
            if (MacScheduler_to_phy_send(self, &b) != WF_OK) { self->drops++; }
            wf_status_t st = MacScheduler_to_app_send(self, 0);
            (void)MacScheduler_to_phy_commit(self, &b);
            return (void)st;
        }
    """))


def test_code06_result_used_through_a_conditional_expression(ref) -> None:
    # Review finding F-29: the value of the whole ?: expression is used, so neither arm is ignored.
    assert "A-CODE-06" not in rule_ids(scan(ref, """
        wf_status_t MacScheduler_forward(MacScheduler *self, const Burst *b, int to_app) {
            wf_status_t rc = to_app ? MacScheduler_to_app_commit(self, b)
                                    : MacScheduler_to_phy_commit(self, b);
            wf_status_t st;
            st = (self->n > 2) ? MacScheduler_to_app_send(self, 0) : MacScheduler_to_phy_send(self, b);
            if ((to_app ? MacScheduler_to_app_send(self, 0) : MacScheduler_to_phy_send(self, b)) != WF_OK) rc = st;
            return to_app ? MacScheduler_to_app_commit(self, b) : MacScheduler_to_phy_commit(self, b);
        }
    """))


def test_code06_conditional_expression_whose_value_is_dropped_is_still_reported(ref) -> None:
    findings = scan(ref, """
        void MacScheduler_on_timer_slot(MacScheduler *self) {
            Burst b;
            self->n ? MacScheduler_to_app_send(self, 0) : MacScheduler_to_phy_send(self, &b);
            switch (self->n) {
            case 1: MacScheduler_to_phy_commit(self, &b); break;
            default: break;
            }
        again: MacScheduler_to_app_commit(self, 0);
        }
    """)
    # A dropped conditional statement is reported once, at its last arm; labels are not conditionals.
    assert sorted((f.evidence["call"], f.evidence["line"]) for f in by_rule(findings, "A-CODE-06")) == [
        ("MacScheduler_to_app_commit", 9), ("MacScheduler_to_phy_commit", 6), ("MacScheduler_to_phy_send", 4)]


# -- A-CODE-07 ------------------------------------------------------------------
def test_code07_direct_and_mutual_recursion(ref) -> None:
    findings = scan(ref, """
        static int fact(int n) { return n <= 1 ? 1 : n * fact(n - 1); }
        static int even(int n);
        static int odd(int n) { return n == 0 ? 0 : even(n - 1); }
        static int even(int n) { return n == 0 ? 1 : odd(n - 1); }
    """)
    hits = by_rule(findings, "A-CODE-07")
    assert any(f.evidence.get("function") == "fact" for f in hits)
    assert len(hits) >= 2


def test_code07_negative_plain_call_chain(ref) -> None:
    assert "A-CODE-07" not in rule_ids(scan(ref, """
        static int leaf(int n) { return n + 1; }
        static int mid(int n) { return leaf(n) * 2; }
        void MacScheduler_on_timer_slot(MacScheduler *self) { self->n = mid(self->n); }
    """))


# -- A-CODE-08 ------------------------------------------------------------------
ALL_MAC_HOOKS = """
void MacScheduler_on_initialize(MacScheduler *self) { (void)self; }
void MacScheduler_on_start(MacScheduler *self) { (void)self; }
void MacScheduler_on_stop(MacScheduler *self) { (void)self; }
void MacScheduler_on_release(MacScheduler *self) { (void)self; }
void MacScheduler_on_configure(MacScheduler *self) { (void)self; }
void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg) { (void)self; (void)msg; }
void MacScheduler_on_from_phy(MacScheduler *self, const Burst *msg) { (void)self; (void)msg; }
void MacScheduler_on_timer_slot(MacScheduler *self) { (void)self; }
"""


def _user_file(root: Path, text: str) -> Path:
    path = root / "user" / MAC / MAC_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return root / "user"


def test_code08_missing_hook_from_model_and_from_generated_header(ref, tmp_path: Path) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS.replace("void MacScheduler_on_from_phy", "void renamed_handler"))
    findings, stats = checks.check_code(ref, user, None, ["host_linux"], cppcheck="off")
    missing = [f for f in by_rule(findings, "A-CODE-08") if f.severity == "error"]
    assert [f.evidence["hook"] for f in missing] == ["MacScheduler_on_from_phy"]
    assert missing[0].evidence["source"] == "model" and stats["files"] == 1
    # Components with no user file yet are a note, not an error.
    notes = [f for f in by_rule(findings, "A-CODE-08") if f.severity == "info"]
    assert {f.evidence["component"] for f in notes} == {"AppSource", "PhyLoopback"}

    # With a generated tree, the generated header is the authority on which hooks exist.
    header = tmp_path / "out" / "gen" / "components" / MAC / f"{MAC}.h"
    header.parent.mkdir(parents=True)
    header.write_text("""
        void MacScheduler_on_initialize(MacScheduler *self);
        void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg);
        void MacScheduler_on_from_phy(MacScheduler *self, const Burst *msg);
        void MacScheduler_on_extra(MacScheduler *self);
        wf_status_t MacScheduler_to_phy_send(MacScheduler *self, const Burst *msg);
    """, encoding="utf-8")
    findings, _ = checks.check_code(ref, user, tmp_path / "out", ["host_linux"], cppcheck="off")
    missing = [f for f in by_rule(findings, "A-CODE-08") if f.severity == "error"]
    assert sorted(f.evidence["hook"] for f in missing) == ["MacScheduler_on_extra", "MacScheduler_on_from_phy"]
    assert {f.evidence["source"] for f in missing} == {"generated header"}


def test_code08_negative_all_hooks_defined(ref, tmp_path: Path) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS)
    findings, _ = checks.check_code(ref, user, None, ["host_linux"], cppcheck="off")
    assert not [f for f in by_rule(findings, "A-CODE-08") if f.severity == "error"]


# -- A-CODE-09 ------------------------------------------------------------------
needs_cppcheck = pytest.mark.skipif(shutil.which("cppcheck") is None, reason="cppcheck is not installed")


@needs_cppcheck
def test_code09_cppcheck_finding_is_reported(ref, tmp_path: Path) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS + """
        static int table[4];
        int MacScheduler_lookup(void) { return table[10]; }
    """)
    findings, stats = checks.check_code(ref, user, None, ["host_linux"], cppcheck="auto")
    assert stats["cppcheck"] == "ran"
    hits = by_rule(findings, "A-CODE-09")
    assert hits and hits[0].evidence["cppcheck_id"] == "arrayIndexOutOfBounds"
    assert hits[0].subject.startswith(f"user/{MAC}/{MAC_FILE}:")


@needs_cppcheck
def test_code09_negative_clean_file(ref, tmp_path: Path) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS)
    findings, stats = checks.check_code(ref, user, None, ["host_linux"], cppcheck="auto")
    assert stats["cppcheck"] == "ran" and "A-CODE-09" not in rule_ids(findings)


def test_code09_cppcheck_absent_is_reported_not_fatal(ref, tmp_path: Path, monkeypatch) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS)
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    findings, stats = checks.check_code(ref, user, None, ["host_linux"], cppcheck="auto")
    assert stats["cppcheck"] == "absent" and "A-CODE-09" not in rule_ids(findings)


# -- scope: user-owned code only ----------------------------------------------------
def test_generated_code_and_symlinks_are_never_scanned(ref, tmp_path: Path) -> None:
    user = _user_file(tmp_path, ALL_MAC_HOOKS)
    outside = tmp_path / "outside.c"
    outside.write_text("void f(void) { malloc(1); }", encoding="utf-8")
    (user / MAC / "link.c").symlink_to(outside)
    gen = user / "out" / "gen"
    gen.mkdir(parents=True)
    (gen / "generated.c").write_text("void g(void) { malloc(1); }", encoding="utf-8")
    files, skipped = checks.list_user_sources(user, user / "out")
    assert [p.name for p in files] == [MAC_FILE]
    assert [s["reason"] for s in skipped] == ["symbolic link"]
    # A user directory that is itself generated output is refused outright.
    files, skipped = checks.list_user_sources(gen, user / "out")
    assert files == [] and "generated output" in skipped[0]["reason"]


def test_run_checks_scans_user_dir_of_the_project(project: Path, ref) -> None:
    _user_file(project.parent, ALL_MAC_HOOKS + "void MacScheduler_on_extra2(MacScheduler *s) { s->p = malloc(4); }\n")
    report = checks.run_checks(project, "host_linux", cppcheck="off")
    assert report["code_scan"]["user_dir_exists"] and report["code_scan"]["files"] == 1
    assert report["summary"]["by_rule"].get("A-CODE-01") == 1
    assert report["summary"]["errors"] >= 1
