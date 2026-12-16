"""STOP-BUG through CORBA: a stop that a component really refuses does not block the release.

The reference AppSource gives its verdict with AppSource_report_result and never refuses a stop
(test_sca_corba_orb.py::test_stop_and_release_while_the_traffic_runs). Here a copy of the user
code whose AppSource_on_stop refuses every stop (WF_IO) is built into the CORBA server:

- application.stop raises StopError naming the instance and the cause;
- application.releaseObject succeeds all the same and every component ends RELEASED, as the
  runtime allows a release after a failed stop (wf_app_release, wf_app_component_release);
- the per-component path does the same: app.stop fails, app.releaseObject succeeds
  (wf_sca::Resource::releaseObject);
- the server's WF_RESULT records the failed stop with the instance and the cause.

Needs omniORB and omniidl; without them every test is skipped with the reason.
"""
from __future__ import annotations

import shutil

import pytest

from corba_support import REF_MODEL, Server, build_targets, configure, generate, missing_build_tools, run_client, steps

REF_USER = REF_MODEL.parent / "user"
SERVER = "refwaveform_corba_server"
CLIENT = "sca_corba_client"
PDUS = 2000

REFUSING_STOP = """wf_status AppSource_on_stop(AppSource *self)
{
    (void)self;
    return WF_IO;   /* test copy: this component refuses every stop */
}
"""


def refuse_every_stop(user) -> None:
    src = user / "AppSource" / "AppSource_linux_c.c"
    text = src.read_text()
    start = text.index("wf_status AppSource_on_stop(AppSource *self)")
    end = text.index("\n}\n", start) + 3
    src.write_text(text[:start] + REFUSING_STOP + text[end:])


@pytest.fixture(scope="module")
def refusing_build(tmp_path_factory):
    reason = missing_build_tools()
    if reason:
        pytest.skip(reason)
    root = tmp_path_factory.mktemp("sca_corba_stop")
    out, build, user = root / "out", root / "build", root / "user"
    shutil.copytree(REF_USER, user)
    refuse_every_stop(user)
    done = generate(REF_MODEL, "host_linux", out, user=user)
    assert done.returncode == 0, done.stdout + done.stderr
    conf = configure(out, build, user, strict=True)
    assert conf.returncode == 0, conf.stdout[-4000:] + conf.stderr[-4000:]
    made = build_targets(build, [SERVER, CLIENT])
    assert made.returncode == 0, made.stdout[-8000:] + made.stderr[-4000:]
    return {"server": build / SERVER, "client": build / CLIENT}


def all_released(result: dict) -> None:
    assert {i["state"] for i in result["instances"].values()} == {"RELEASED"}, result["instances"]
    assert result["heap_violations"] == 0


def test_a_refused_stop_is_reported_and_the_release_still_works(refusing_build, tmp_path):
    server = Server(refusing_build["server"], tmp_path / "run")
    try:
        client = run_client(refusing_build["client"], server, ["--run-ms", "300"])
        code = server.wait_exit()
    finally:
        server.close()
    log = steps(client.stdout)
    verdict, detail = log["application.stop"]
    assert verdict == "FAILED", client.stdout
    assert "at step 'stop': runtime status io: app: on_stop refused the stop (io)" in detail, detail
    assert log["application.releaseObject"][0] == "ok", client.stdout + server.output()
    result = server.result()
    assert result["failed_step"] == "stop" and result["error"] == "io", result
    assert result["failed_detail"] == "app: on_stop refused the stop (io)", result
    assert result["instances"]["app"]["stops_refused"] >= 1
    all_released(result)
    assert code == 1
    assert "app: on_stop refused the stop (io); the instance stays started" in server.output()


def test_a_component_whose_stop_was_refused_is_released_through_its_resource(refusing_build, tmp_path):
    server = Server(refusing_build["server"], tmp_path / "run")
    try:
        client = run_client(refusing_build["client"], server,
                            ["--scenario", "per-component", "--expect", f"app.pdus_ok={PDUS}"])
        code = server.wait_exit()
    finally:
        server.close()
    log = steps(client.stdout)
    assert log["app.stop"][0] == "FAILED", client.stdout
    assert log["app.releaseObject"][0] == "ok", client.stdout + server.output()
    for other in ("phy", "mac"):
        assert log[f"{other}.stop"][0] == "ok" and log[f"{other}.releaseObject"][0] == "ok", client.stdout
    result = server.result()
    all_released(result)
    assert code == 1 and result["status"] == "failed"
    assert result["failed_step"] == "stop" and result["failed_detail"] == "app: on_stop refused the stop (io)", result
