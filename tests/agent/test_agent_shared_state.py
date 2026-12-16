"""REQ-09c: shared state between callbacks that a proposal puts on different contexts (rule A-CODE-11).

Found by the live assistant test: the proposal that moved the MAC's `from_app` handler to its own context
was a valid model change, and the changed waveform then corrupted 1 PDU in 2000, because the handler and
the `slot` timer both use the transmit FIFO of the MAC state and now ran in two threads. The rule finds such
state by static analysis of the user files; a context-split proposal that creates it carries a warning and
is refused on apply without an explicit acknowledgement.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from agent_support import approve, impl_of, load

from wf import cli
from wf.agent import checks, sharedstate
from wf.agent.tools import ToolError, ToolKernel
from wf.paths import repo_root

REF_USER = repo_root() / "examples" / "ref_waveform" / "user"
MAC = {"component": "MacScheduler", "implementation": "linux_c"}
SPLIT = {**MAC, "port": "from_app", "context": "from_app_ctx", "create_context": {"priority": 50, "stack_bytes": 65536}}
CALLBACKS = {"C_on_in": "a", "C_on_timer_tick": "b"}


@pytest.fixture()
def with_user(project: Path) -> Path:
    """The temporary project with a copy of the reference user code next to the model."""
    shutil.copytree(REF_USER, project.parent / "user")
    return project


def keys(found) -> list[str]:
    return [s.key for s in found]


# -- the analysis on small sources -----------------------------------------------------------------
def test_shared_state_file_scope_variable_written_in_one_callback_and_read_in_another() -> None:
    src = """
static unsigned g_count;
static const unsigned g_limit = 4;
void C_on_in(C *self, const M *msg) { (void)self; (void)msg; g_count++; }
void C_on_timer_tick(C *self, uint64_t now) { if (g_count > g_limit) { (void)now; } }
"""
    found = sharedstate.analyse({"user/C/C_linux_c.c": src}, "C", CALLBACKS)
    assert keys(found) == ["file:g_count"], "a const file-scope value is not shared state"
    assert found[0].contexts == {"a": ["C_on_in"], "b": ["C_on_timer_tick"]}
    assert found[0].writes == {"a": ["C_on_in"]}


def test_shared_state_field_of_the_component_state_through_a_helper_and_address_taken() -> None:
    src = """
static void push(fifo *f) { f->count++; }
static void bump(C *self) { C_state *s = C_state_of(self); push(&s->tx); }
void C_on_in(C *self, const M *msg) { (void)msg; bump(self); }
void C_on_timer_tick(C *self, uint64_t now) { C_state *s = C_state_of(self); if (s->tx.count) { s->slot = now; } }
"""
    found = sharedstate.analyse({"user/C/C_linux_c.c": src}, "C", CALLBACKS)
    assert keys(found) == ["state:tx"], "slot is used by one context only"
    assert "user/C/C_linux_c.c:3 (bump, write)" in found[0].lines


def test_shared_state_static_local_in_a_helper_called_from_two_contexts() -> None:
    src = """
static unsigned next(void) { static unsigned n = 0; return n++; }
void C_on_in(C *self, const M *msg) { (void)self; (void)msg; (void)next(); }
void C_on_timer_tick(C *self, uint64_t now) { (void)self; (void)now; (void)next(); }
"""
    assert keys(sharedstate.analyse({"x.c": src}, "C", CALLBACKS)) == ["file:next.n"]


@pytest.mark.parametrize("src", [
    # read on both sides
    "static unsigned g; void C_on_in(C *s, const M *m) { if (g) {} } void C_on_timer_tick(C *s, uint64_t t) { if (g) {} }",
    # atomics
    "static _Atomic unsigned g; void C_on_in(C *s, const M *m) { g++; } void C_on_timer_tick(C *s, uint64_t t) { if (g) {} }",
    "static atomic_uint g; void C_on_in(C *s, const M *m) { g++; } void C_on_timer_tick(C *s, uint64_t t) { if (g) {} }",
    "void C_on_in(C *self, const M *m) { C_state *s = C_state_of(self); atomic_fetch_add(&s->n, 1u); }\n"
    "void C_on_timer_tick(C *self, uint64_t t) { C_state *s = C_state_of(self); (void)atomic_load(&s->n); }",
    # a lock on the call path of every access
    "static unsigned g; static pthread_mutex_t mu;\n"
    "void C_on_in(C *s, const M *m) { pthread_mutex_lock(&mu); g++; pthread_mutex_unlock(&mu); }\n"
    "void C_on_timer_tick(C *s, uint64_t t) { pthread_mutex_lock(&mu); if (g) {} pthread_mutex_unlock(&mu); }",
    # a local with the same name as a file-scope variable
    "static unsigned g; void C_on_in(C *s, const M *m) { unsigned g = 0; g++; } "
    "void C_on_timer_tick(C *s, uint64_t t) { if (g) {} }",
])
def test_shared_state_not_reported_when_read_only_atomic_locked_or_shadowed(src: str) -> None:
    assert sharedstate.analyse({"x.c": src}, "C", CALLBACKS) == []


def test_shared_state_needs_two_contexts() -> None:
    src = "static unsigned g; void C_on_in(C *s, const M *m) { g++; } void C_on_timer_tick(C *s, uint64_t t) { g = 0; }"
    assert keys(sharedstate.analyse({"x.c": src}, "C", CALLBACKS)) == ["file:g"]
    assert sharedstate.analyse({"x.c": src}, "C", {"C_on_in": "a", "C_on_timer_tick": "a"}) == []


# -- the reference waveform ------------------------------------------------------------------------
def test_shared_state_reference_waveform_is_clean_and_the_mac_split_is_not(ref: dict) -> None:
    """The reference user code shares nothing unsafely today: AppSource's two contexts share only atomics.
    Moving the MAC's from_app handler off the timer's context makes the transmit FIFO shared."""
    findings, _ = checks.check_code(ref, REF_USER, cppcheck="off")
    assert [f for f in findings if f.rule_id == "A-CODE-11"] == []
    impl = impl_of(ref, "MacScheduler", "linux_c")
    impl["contexts"].append({"id": "from_app_ctx", "priority": 50, "stack_bytes": 65536})
    next(h for h in impl["handlers"] if h["port"] == "from_app")["context"] = "from_app_ctx"
    findings = [f for f in checks.check_code(ref, REF_USER, cppcheck="off")[0] if f.rule_id == "A-CODE-11"]
    assert [f.evidence["state"] for f in findings] == ["state:tx"]
    f = findings[0]
    assert f.severity == "warning" and "from_app_ctx" in f.message and "sched" in f.message
    assert f.evidence["contexts"] == {"from_app_ctx": ["MacScheduler_on_from_app"], "sched": ["MacScheduler_on_timer_slot"]}
    assert any("MacScheduler_logic.h" in w for w in f.evidence["where"]), "the logic header is followed"
    assert checks.explain_rule("A-CODE-11")["title"] == "State shared by callbacks on different contexts"


# -- proposals -------------------------------------------------------------------------------------
def test_shared_state_context_split_proposal_carries_a_warning(with_user: Path, make_kernel) -> None:
    kernel = make_kernel()
    p = kernel.call("set_handler_context", SPLIT)
    assert p["ok"] is True and p["new_errors"] == [], "a valid model change"
    assert p["needs_acknowledgement"] == "shared_state"
    assert [d["state"] for d in p["shared_state"]] == ["state:tx"]
    assert p["shared_state"][0]["rule_id"] == "A-CODE-11"
    assert any(n.startswith("WARNING") and "--accept-shared-state" in n for n in p["operations"][0]["notes"])
    # Moving it back in a further step of the same proposal clears the warning.
    back = kernel.call("set_handler_context", {**MAC, "port": "from_app", "context": "sched", "proposal_id": p["id"]})
    assert "shared_state" not in back and "needs_acknowledgement" not in back


def test_shared_state_merge_onto_one_context_has_no_warning(with_user: Path, make_kernel) -> None:
    p = make_kernel().call("set_handler_context", {"component": "AppSource", "implementation": "linux_c",
                                                   "port": "rx", "context": "gen"})
    assert p["ok"] is True and "shared_state" not in p


def test_shared_state_proposal_is_refused_on_apply_without_acknowledgement(with_user: Path, make_kernel) -> None:
    pid = make_kernel().call("set_handler_context", SPLIT)["id"]
    before = with_user.read_bytes()
    approving = make_kernel(allow_apply=True)
    approve(approving, pid)
    with pytest.raises(ToolError) as err:
        approving.call("apply_proposal", {"id": pid, "approved_by": "Reviewer"})
    assert err.value.code == "needs_acknowledgement" and "state field 'tx'" in err.value.message
    assert with_user.read_bytes() == before, "nothing is written"
    result = approving.call("apply_proposal", {"id": pid, "approved_by": "Reviewer", "accept_shared_state": True})
    assert result["status"] == "applied"
    assert impl_of(load(with_user), "MacScheduler", "linux_c")["handlers"][0]["context"] == "from_app_ctx"


def test_shared_state_cleared_by_protecting_the_state_in_user_code(with_user: Path, make_kernel) -> None:
    """The check runs again at apply time: once the user code takes a lock, no acknowledgement is needed."""
    pid = make_kernel().call("set_handler_context", SPLIT)["id"]
    logic = with_user.parent / "user" / "MacScheduler" / "MacScheduler_logic.h"
    text = logic.read_text()
    for fn in ("static inline void mac_from_app(MacScheduler *self, const Pdu *pdu)\n{\n",
               "static inline void mac_slot(MacScheduler *self, uint64_t now_us)\n{\n",
               "static inline void mac_from_phy(MacScheduler *self, const Burst *burst)\n{\n"):
        assert fn in text, fn
        text = text.replace(fn, fn + "    pthread_mutex_lock(&mac_lock);\n", 1)
    logic.write_text(text.replace("#include <string.h>\n", "#include <pthread.h>\n#include <string.h>\n"
                                  "static pthread_mutex_t mac_lock = PTHREAD_MUTEX_INITIALIZER;\n", 1))
    approving = make_kernel(allow_apply=True)
    approve(approving, pid)
    result = approving.call("apply_proposal", {"id": pid, "approved_by": "Reviewer"})
    assert result["status"] == "applied" and result["shared_state_accepted"] == []


def test_shared_state_acknowledgement_on_the_command_line(with_user: Path, make_kernel, capsys) -> None:
    pid = make_kernel().call("set_handler_context", SPLIT)["id"]
    assert cli.main(["agent", "show", str(with_user), pid]) == 0
    shown = capsys.readouterr().out
    assert "WARNING A-CODE-11" in shown and "--accept-shared-state" in shown
    assert cli.main(["agent", "apply", str(with_user), pid, "--approve", "--by", "Reviewer"]) != 0
    err = capsys.readouterr().err
    assert "state field 'tx'" in err and "--accept-shared-state" in err, err
    assert impl_of(load(with_user), "MacScheduler", "linux_c")["handlers"][0]["context"] == "sched"
    assert cli.main(["agent", "apply", str(with_user), pid, "--approve", "--by", "Reviewer",
                     "--accept-shared-state", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "applied"
    assert impl_of(load(with_user), "MacScheduler", "linux_c")["handlers"][0]["context"] == "from_app_ctx"


def test_shared_state_tool_schema_offers_the_acknowledgement() -> None:
    from wf.agent.tools import _REGISTRY
    assert "accept_shared_state" in _REGISTRY["apply_proposal"].input_schema["properties"]
    assert "shared_state" in _REGISTRY["set_timer_context"].output_schema["properties"]
