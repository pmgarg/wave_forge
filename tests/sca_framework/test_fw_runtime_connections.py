"""Review 05, S-08 (FIX-SCA): sca_demo makes a connection at run time through CF::PortAccessor.

SCA 4.1 SCA7: connectUsesPorts makes the connection the caller names, with the provides port
reference from getProvidesPorts. framework/demo/sca_demo_ports.inc takes a uses port of the model
whose connection is in the process, disconnects the model connection, connects the uses port to
another provides port of the same interface, shows the refusals with the errorCode values of
SCA 4.1 section 3.1.3.2.1.2.3.6, ends the connection from the provides end and makes the model
connection again before the start, so the run of the waveform is unchanged (heap guard included).

The same demo build also checks framework/demo/sca_demo_tests.inc (S-09): runTest of the tests the
model declares, with their inputs in testValues, and an unknown testValues id refused.
"""
from __future__ import annotations

import re

import pytest

from fw_support import REF_MODEL, SHOWCASE_MODEL, build_demo, load_ir, plan_files, run_demo, steps
from wf.generators.sca.code import runtime_connection_pair

INC = "framework/demo/sca_demo_ports.inc"


def test_the_pair_comes_from_the_model():
    pair = runtime_connection_pair(load_ir(REF_MODEL, "host_linux"))
    assert pair == {"connection": "c_app_mac", "uses": ("app", "tx"), "model_target": ("mac", "from_app"),
                    "target": ("app", "rx"), "other": ("mac", "from_phy")}
    assert runtime_connection_pair(load_ir(REF_MODEL, "host_linux"), "no_such_process") is None
    # one component per process: no other provides port of the interface in the process
    assert runtime_connection_pair(load_ir(REF_MODEL, "host_split")) is None
    if SHOWCASE_MODEL.is_file():
        pair = runtime_connection_pair(load_ir(SHOWCASE_MODEL, "host_linux"))
        # the request/reply parts are not candidates: no port of another plain interface
        assert pair == {"connection": "c_tx", "uses": ("modem", "to_radio"), "model_target": ("radio", "tx"),
                        "target": ("modem", "from_radio"), "other": None}


def test_the_demo_include_names_the_pair():
    files = plan_files(REF_MODEL, "host_linux")
    inc = files[INC]
    assert 'const char *const k_connection = "c_app_mac";' in inc
    assert 'const char *const k_uses[2] = {"app", "tx"};' in inc
    assert 'const char *const k_target[2] = {"app", "rx"};' in inc
    assert 'const char *const k_other[2] = {"mac", "from_phy"};' in inc
    assert 'const char *const k_id = "wf_rt_app_tx";' in inc
    assert not re.search(r"@[A-Z_]+@", inc)
    demo = files["framework/demo/sca_demo.cpp"]
    assert '#include "sca_demo_ports.inc"' in demo
    assert demo.index("adapter_switch(*owner, *connection);") < demo.index("    adapter_runtime_connection();   //")
    assert "sca_demo_ports.inc" in files["framework/README.md"]
    # no demo, no include, in a deployment of several processes
    assert INC not in plan_files(REF_MODEL, "host_split")


def _steps(built) -> tuple[list[tuple[int, str, bool]], dict]:
    code, lines, result = run_demo(built["exe"])
    assert code == 0 and result["status"] == "ok", "\n".join(lines[-60:])
    return steps(lines), result


@pytest.fixture(scope="module")
def showcase(tmp_path_factory):
    if not SHOWCASE_MODEL.is_file():
        pytest.skip("examples/sca_showcase does not exist")
    plan_files(SHOWCASE_MODEL, "host_linux")   # skips when the adapter layer cannot plan this model
    return build_demo(tmp_path_factory.mktemp("fw_rt_ports"), SHOWCASE_MODEL, "host_linux", strict=True)


def test_sca_demo_connects_a_uses_port_at_run_time(showcase):
    found, result = _steps(showcase)
    titles = [title for _n, title, _ok in found]
    assert all(ok for _n, _t, ok in found)
    assert result["heap_violations"] == 0 and result["failed"] == 0
    start = next(i for i, t in enumerate(titles) if t.startswith("PortAccessor at run time: "))
    mine = titles[start:start + 9]
    expected = [
        r"PortAccessor at run time: modem\.to_radio \(model connection c_tx\) and modem\.from_radio are in this process",
        r"Modem_Resource\(modem\)\.getProvidesPorts\(from_radio\) -> OK: the provides port reference",
        r"Modem_Resource\(modem\)\.connectUsesPorts\(wf_rt_modem_to_radio -> modem\.from_radio\) while c_tx holds "
        r"to_radio -> INVALID_PORT, errorCode 4 \(maximum connections\)",
        r"Modem_Resource\(modem\)\.disconnectPorts\(c_tx on to_radio\) -> OK",
        r"Modem_Resource\(modem\)\.connectUsesPorts\(wf_rt_modem_to_radio -> modem\.from_radio\) -> OK: both ends "
        r"report it, c_tx now posts to modem\.from_radio, a send is accepted \(ok\); 1 of 2 run-time slot\(s\) used",
        r"Modem_Resource\(modem\)\.connectUsesPorts\(c_tx\) while wf_rt_modem_to_radio holds to_radio -> "
        r"INVALID_PORT, errorCode 4 \(one connection per uses port\)",
        r"Modem_Resource\(modem\)\.disconnectPorts\(wf_rt_modem_to_radio on from_radio\) -> OK: ended from the "
        r"provides end, c_tx points at its model destination again",
        r"Modem_Resource\(modem\)\.disconnectPorts\(wf_rt_modem_to_radio\) again -> INVALID_PORT, errorCode 2 "
        r"\(invalid connectionId\)",
        r"Modem_Resource\(modem\)\.connectUsesPorts\(c_tx on to_radio\) -> OK: the model connection is back \(ok\)",
    ]
    assert len(mine) == len(expected), mine
    for title, pattern in zip(mine, expected):
        assert re.fullmatch(pattern, title), (title, pattern)
    # before the application start, after the components' own PortAccessor steps
    assert start < next(i for i, t in enumerate(titles) if "start" in t.lower() and "Application" in t)


# ---- S-09: the tests the model declares ------------------------------------------------------------
TESTS_INC = "framework/demo/sca_demo_tests.inc"


def test_the_tests_include_lists_the_declared_tests():
    ref = plan_files(REF_MODEL, "host_linux")[TESTS_INC]
    assert "    {nullptr, 0u, nullptr, {nullptr}, 0u}   // terminator\n};" in ref
    assert ref.count("u}},") == 0   # the reference waveform declares no test
    assert "the model declares no test besides 0 and 1" in ref
    assert TESTS_INC not in plan_files(REF_MODEL, "host_split")
    if SHOWCASE_MODEL.is_file():
        inc = plan_files(SHOWCASE_MODEL, "host_linux")[TESTS_INC]
        assert '    {"ctl", 2u, "tune_in_band", {"tune_khz", nullptr}, 1u},' in inc
        demo = plan_files(SHOWCASE_MODEL, "host_linux")["framework/demo/sca_demo.cpp"]
        assert '#include "sca_demo_tests.inc"' in demo
        assert demo.index("    adapter_runtime_connection();   //") < demo.index("    adapter_model_tests();   ")


def test_sca_demo_runs_the_declared_tests(showcase):
    found, _result = _steps(showcase)
    titles = [title for _n, title, _ok in found]
    start = titles.index("TestableInterface: ctl is in this process (test 2 'tune_in_band')")
    assert titles[start + 1] == "Controller_Resource(ctl).runTest(2 'tune_in_band', 1 input(s), 0 result(s)) -> OK: passed"
    assert titles[start + 2] == ("Controller_Resource(ctl).runTest(2, testValues wf_no_such_property) -> "
                                 "UNKNOWN_PROPERTIES: the entry is flagged, the test does not run")
