#!/usr/bin/env python3
"""Mutation check of the generated component tests (review 02, item 5).

Works on a scratch COPY of a generated tree; the repository is not touched.

    python3 mutate.py <pristine gen dir> <user dir> <runtime dir> <scratch dir>

For every mutant: copy the pristine generated tree, apply one textual change to generated
code (never to the tests), build the three generated test executables twice
  - "gen":      generated checks only (user dir without test_*.c)
  - "gen+user": generated checks plus the user's test_<Component>.c
and report which of the two notices the mutant.
"""
import os
import shutil
import subprocess
import sys

MUTANTS = [
    # (name, file relative to gen/, old text, new text, what it breaks)
    ("M01 query returns another property",
     "components/AppSource/AppSource_gen.c",
     "const uint32_t current = AppSource_get_pdus_ok(self);",
     "const uint32_t current = AppSource_get_total_pdus(self);",
     "PropertySet::query(pdus_ok) returns total_pdus"),
    ("M02 descriptor type flipped",
     "components/AppSource/AppSource_gen.c",
     '{"payload_len", WF_T_U16, false,',
     '{"payload_len", WF_T_I16, false,',
     "property descriptor says i16 for a u16 property (drives --set parsing and the result JSON)"),
    ("M03 no restore after a rejected configure",
     "components/AppSource/AppSource_gen.c",
     "            atomic_store_explicit(&self->prop_payload_len, prev, memory_order_relaxed);\n",
     "            (void)prev;\n",
     "a value the user hook rejected stays in the property"),
    ("M04 codec field order swapped on both sides",
     "common/Pdu_codec.c",
     None, None,
     "wire layout changed (dst before seq) in encode AND decode: incompatible with every other implementation"),
    ("M05 decode bound on payload_len removed",
     "common/Pdu_codec.c",
     "if (m->payload_len > 256u || left < m->payload_len) {",
     "if (left < m->payload_len) {",
     "a frame with payload_len 257..65535 overflows Pdu.payload[256] in the receiver"),
    ("M06 provides-port handler drops the message",
     "components/AppSource/AppSource_gen.c",
     "    AppSource_on_rx((AppSource *)instance, (const Pdu *)msg);",
     "    (void)instance; (void)msg;",
     "rx messages never reach the user code"),
    ("M07 commit cancels instead of sending",
     "components/AppSource/AppSource_gen.c",
     "wf_conn_commit(self->port_tx, msg) : WF_UNAVAILABLE;",
     "wf_conn_cancel(self->port_tx, msg) : WF_UNAVAILABLE;",
     "tx_commit returns ok but nothing is sent"),
    ("M08 timer handler passes 0 for now_us",
     "components/AppSource/AppSource_gen.c",
     "    AppSource_on_timer_tick((AppSource *)instance, now_us);",
     "    (void)now_us; AppSource_on_timer_tick((AppSource *)instance, 0u);",
     "the user tick hook never sees the time"),
    ("M09 stop operation calls the start hook",
     "components/AppSource/AppSource_gen.c",
     "    return AppSource_on_stop((AppSource *)instance);",
     "    return AppSource_on_start((AppSource *)instance);",
     "Resource::stop runs on_start"),
    ("M10 configure skips the user hook",
     "components/AppSource/AppSource_gen.c",
     "        prev = atomic_exchange_explicit(&self->prop_payload_len, next, memory_order_relaxed);\n        st = AppSource_on_configure(self, prop_index);",
     "        prev = atomic_exchange_explicit(&self->prop_payload_len, next, memory_order_relaxed);\n        st = WF_OK;",
     "payload_len is never validated by on_configure"),
    ("M11 encode writes dst big-endian",
     "common/Pdu_codec.c",
     "    wf_wr_u16le(p, m->dst);",
     "    p[0] = (uint8_t)(m->dst >> 8); p[1] = (uint8_t)m->dst;",
     "encode and decode disagree on the byte order of one field"),
    ("M12 encode length check removed",
     "common/Pdu_codec.c",
     "    if (m->payload_len > 256u) {\n        return WF_INVALID;\n    }\n    need += m->payload_len;",
     "    need += m->payload_len;",
     "encode reads past Pdu.payload for payload_len > 256"),
]


def swap_codec(text):
    enc_old = "    wf_wr_u32le(p, m->seq);\n    p += 4;\n    wf_wr_u16le(p, m->dst);\n    p += 2;\n"
    enc_new = "    wf_wr_u16le(p, m->dst);\n    p += 2;\n    wf_wr_u32le(p, m->seq);\n    p += 4;\n"
    dec_old = ("    if (left < 4u) {\n        return WF_INVALID;\n    }\n    m->seq = wf_rd_u32le(p);\n    p += 4;\n    left -= 4u;\n"
               "    if (left < 2u) {\n        return WF_INVALID;\n    }\n    m->dst = wf_rd_u16le(p);\n    p += 2;\n    left -= 2u;\n")
    dec_new = ("    if (left < 2u) {\n        return WF_INVALID;\n    }\n    m->dst = wf_rd_u16le(p);\n    p += 2;\n    left -= 2u;\n"
               "    if (left < 4u) {\n        return WF_INVALID;\n    }\n    m->seq = wf_rd_u32le(p);\n    p += 4;\n    left -= 4u;\n")
    assert enc_old in text and dec_old in text, "codec text not found"
    return text.replace(enc_old, enc_new).replace(dec_old, dec_new)


def sh(cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def build_and_test(build, tests):
    r = sh(["ninja", "-C", build] + tests)
    if r.returncode != 0:
        return "BUILD FAILED: " + r.stdout[-300:]
    failed = []
    for t in tests:
        try:
            r = sh(["timeout", "-s", "KILL", "60", os.path.join(build, t)])
            if r.returncode != 0:
                lines = [ln for ln in r.stdout.splitlines() if "FAIL" in ln or "fail" in ln]
                failed.append(f"{t}(rc={r.returncode}: {lines[0][:110] if lines else ''})")
        except Exception as e:  # noqa: BLE001
            failed.append(f"{t}({e})")
    return "caught by " + ", ".join(failed) if failed else "NOT CAUGHT"


def main():
    pristine, user, runtime, scratch = [os.path.abspath(a) for a in sys.argv[1:5]]
    gen = os.path.join(scratch, "gen")
    user_nt = os.path.join(scratch, "user_notests")
    if os.path.exists(user_nt):
        shutil.rmtree(user_nt)
    shutil.copytree(user, user_nt, ignore=shutil.ignore_patterns("test_*.c"))
    tests = ["test_AppSource", "test_MacScheduler", "test_PhyLoopback"]
    builds = {"gen": (os.path.join(scratch, "b_gen"), user_nt), "gen+user": (os.path.join(scratch, "b_user"), user)}

    def reset():
        if os.path.exists(gen):
            shutil.rmtree(gen)
        shutil.copytree(pristine, gen, copy_function=shutil.copy)   # fresh mtimes: ninja must rebuild what a mutant touched

    reset()
    for name, (b, u) in builds.items():
        r = sh(["cmake", "-S", gen, "-B", b, "-G", "Ninja", f"-DWF_RUNTIME_DIR={runtime}", f"-DWF_USER_DIR={u}"])
        assert r.returncode == 0, r.stdout[-600:]
        print(f"baseline {name:9s}: {build_and_test(b, tests)}", flush=True)

    for name, rel, old, new, what in MUTANTS:
        reset()
        path = os.path.join(gen, rel)
        text = open(path).read()
        if old is None:
            text = swap_codec(text)
        else:
            assert text.count(old) == 1, f"{name}: pattern occurs {text.count(old)} times"
            text = text.replace(old, new)
        open(path, "w").write(text)
        print(f"\n{name}  -- {what}")
        for bname, (b, _u) in builds.items():
            print(f"   {bname:9s}: {build_and_test(b, tests)}", flush=True)
    reset()


if __name__ == "__main__":
    main()
