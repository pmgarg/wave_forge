"""Review findings fixed in the runtime (docs/review/wp/FIX-RT.md).

- R20: a peer process killed with SIGKILL is reported as peer_lost in WF_RESULT, and `wf run`
  explains the gap of a link whose peer was lost. On a unix_socket link the hang-up is seen at
  once (no timeout), at either end, and a restarted peer is counted back (peer_back).
- R11: WF_RESULT carries heap_calls_seen_by_guard next to the older heap_allocs, and the
  optional LD_PRELOAD recorder (runtime/tools/wf_alloc_recorder.c) counts allocator calls of a
  whole example process after the wf_heap_freeze() marker.
- R14: generated components offer the tagged loan calls.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from native_support import (RELAY_MODEL, RELAY_USER, REF_MODEL, REF_USER, REPO, RUNTIME, generate, need_freertos,
                            need_runtime, need_tools, wf)

sys.path.insert(0, str(REPO / "host"))
from wf import buildsys  # noqa: E402


def build(tmp: Path, deployment: str) -> Path:
    out, user = tmp / deployment / "out", tmp / "user"
    if not user.exists():
        shutil.copytree(REF_USER, user)
    generate(REF_MODEL, deployment, out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}"
    return out


def result_line(text: str) -> dict:
    for line in text.splitlines():
        if line.startswith("WF_RESULT "):
            return json.loads(line[len("WF_RESULT "):])
    raise AssertionError(f"no WF_RESULT line in:\n{text[-3000:]}")


def remove_shm(run_id: str) -> None:
    shm = Path("/dev/shm")
    if shm.is_dir():
        for entry in shm.iterdir():
            if run_id in entry.name:
                try:
                    entry.unlink()
                except OSError:
                    pass


@pytest.fixture(scope="module")
def ref_split(tmp_path_factory):
    need_freertos()
    return build(tmp_path_factory.mktemp("fixrt_split"), "host_split")


@pytest.fixture(scope="module")
def ref_linux(tmp_path_factory):
    need_runtime()
    return build(tmp_path_factory.mktemp("fixrt_linux"), "host_linux")


def test_r20_killed_peer_process_is_reported_lost(ref_split):
    exe = ref_split / "build"
    run_id = f"fixrt{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, WF_PEER_TIMEOUT_MS="300")
    rpu = subprocess.Popen([exe / "wf_rpu_main", "--duration-ms", "20000"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        apu = subprocess.Popen([exe / "wf_apu_main", "--duration-ms", "3000", "--set", "app.total_pdus=100000000"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.2)   # both up, links started and beating
        rpu.send_signal(signal.SIGKILL)
        rpu.wait(timeout=30)
        out, _ = apu.communicate(timeout=60)
    finally:
        if rpu.poll() is None:
            rpu.kill()
            rpu.wait()
        remove_shm(run_id)
    res = result_line(out)
    links = res["links"]
    assert links, "the process reports its links"
    for lid, link in links.items():
        assert link["peer"] == "rpu_main"
        assert link["transport"] == "shm_ring"
        assert link["timeout_ms"] == 300
        assert link["peer_state"] == "peer_lost", (lid, link)
        assert link["peer_lost"] == 1, (lid, link)
        assert link["last_seen_ms"] > 300
    assert "peer lost" in out
    assert res["heap_violations"] == 0


def test_r20_hung_peer_is_lost_then_back(ref_split):
    """SIGSTOP holds the peer (hung, still attached); SIGCONT lets it beat again."""
    exe = ref_split / "build"
    run_id = f"fixrtstop{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, WF_PEER_TIMEOUT_MS="300")
    rpu = subprocess.Popen([exe / "wf_rpu_main", "--duration-ms", "20000"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        apu = subprocess.Popen([exe / "wf_apu_main", "--duration-ms", "4000", "--set", "app.total_pdus=100000000"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.2)
        rpu.send_signal(signal.SIGSTOP)
        time.sleep(1.0)
        rpu.send_signal(signal.SIGCONT)
        out, _ = apu.communicate(timeout=60)
    finally:
        rpu.kill()
        rpu.wait()
        remove_shm(run_id)
    for lid, link in result_line(out)["links"].items():
        assert link["peer_lost"] == 1, (lid, link)
        assert link["peer_back"] == 1, (lid, link)
        assert link["peer_state"] in ("alive", "closed"), (lid, link)


def test_r20_healthy_run_reports_alive_peers(ref_split):
    proc = wf("run", ref_split, "--json", timeout=300, env=dict(os.environ, WF_PEER_TIMEOUT_MS="750"))
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    summary = report["summary"]
    assert summary["peer_lost"] == 0
    assert summary["links"], "both processes report their links"
    assert {link["process"] for link in summary["links"].values()} == {"apu_main", "rpu_main"}
    for key, link in summary["links"].items():
        assert link["peer_state"] in ("alive", "closed"), (key, link)
        assert link["beats_seen"] > 0
        assert link["timeout_ms"] == 750   # WF_PEER_TIMEOUT_MS reaches the processes through wf run
    assert "peer lost" not in proc.stdout
    # the text report names a lost peer (here forced into the report of the healthy run)
    key = next(iter(summary["links"]))
    summary["links"][key].update(peer_lost=1, peer_state="peer_lost")
    text = io.StringIO()
    buildsys.print_run(report, stream=text)
    assert "peer lost: 1 link(s)" in text.getvalue()
    assert "not security" in text.getvalue()


def test_r20_bad_timeout_setting_keeps_the_default(ref_split):
    proc = wf("run", ref_split, "--json", timeout=300, env=dict(os.environ, WF_PEER_TIMEOUT_MS="soon"))
    summary = json.loads(proc.stdout)["summary"]
    assert summary["links"]
    assert all(link["timeout_ms"] == 2000 for link in summary["links"].values())


def test_r20_wf_run_reconciles_a_lost_peer():
    """A gap on a link whose peer was lost is put down to the loss, not left unaccounted."""
    ir = {"connections": [{"id": "c1", "scope": "process", "transport": {"id": "shm_ring"},
                           "overflow": "return_full"}]}
    tx = {"status": "ok", "heap_guard": True, "heap_violations": 0,
          "connections": {"c1": {"role": "tx", "sent": 10, "delivered": 10}},
          "links": {"c1": {"peer": "b", "transport": "shm_ring", "peer_state": "peer_lost", "peer_lost": 1,
                           "timeout_ms": 300}}}
    rx = {"status": "ok", "heap_guard": True, "heap_violations": 0,
          "connections": {"c1": {"role": "rx", "received": 6, "delivered": 6}},
          "links": {"c1": {"peer": "a", "transport": "shm_ring", "peer_state": "alive", "peer_lost": 0}}}
    summary = buildsys._merge_summary(ir, {"a": {"result": tx}, "b": {"result": rx}})
    assert summary["peer_lost"] == 1
    assert set(summary["links"]) == {"a:c1", "b:c1"}
    buildsys.judge_link_balances(summary, clean_stop=True)
    assert summary["connections"]["c1"]["reconciliation"]["status"] == "peer_lost"
    assert summary["lost_with_peer"] == 4
    assert summary["unaccounted_reliable"] == 0


def recorder(tmp: Path) -> Path:
    need_tools("gcc")
    lib = tmp / "libwf_alloc_recorder.so"
    proc = subprocess.run(["gcc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(lib),
                           str(RUNTIME / "tools" / "wf_alloc_recorder.c")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return lib


def recorded(path: Path) -> tuple[dict, list[dict]]:
    total, threads = None, []
    for line in path.read_text().splitlines():
        kind, *fields = line.split()
        values = dict(f.split("=", 1) for f in fields)
        if kind == "WF_ALLOC_RECORDER":
            total = values
        elif kind == "WF_ALLOC_THREAD":
            threads.append(values)
    assert total is not None, path.read_text()
    return total, threads


def test_r11_recorder_counts_calls_after_the_marker(tmp_path):
    """The recorder itself: calls after the marker are counted per thread and per function."""
    lib = recorder(tmp_path)
    src = tmp_path / "probe.c"
    src.write_text(
        "#include <stdlib.h>\n"
        "extern void wf_alloc_recorder_mark(const char *m) __attribute__((weak));\n"
        "int main(void) {\n"
        "    void *a = malloc(16); free(a);\n"
        "    if (wf_alloc_recorder_mark) wf_alloc_recorder_mark(\"probe\");\n"
        "    void *b = malloc(8); b = realloc(b, 64); void *c = calloc(2, 8); free(b); free(c);\n"
        "    return 0;\n}\n")
    exe = tmp_path / "probe"
    proc = subprocess.run(["gcc", "-O0", "-o", str(exe), str(src)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    log = tmp_path / "alloc.txt"
    env = dict(os.environ, LD_PRELOAD=str(lib), WF_ALLOC_RECORDER_OUT=str(log))
    assert subprocess.run([str(exe)], env=env).returncode == 0
    total, threads = recorded(log)
    assert total["marker"] == "probe" and total["marked"] == "1"
    assert int(total["after"]) >= 5
    main = [t for t in threads if int(t["malloc"]) >= 1]
    assert main and int(main[0]["realloc"]) >= 1 and int(main[0]["calloc"]) >= 1 and int(main[0]["free"]) >= 2


def test_r11_recorder_on_an_example_process(ref_linux, tmp_path):
    lib = recorder(tmp_path)
    log = tmp_path / "alloc.txt"
    run_id = f"fixrtrec{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, LD_PRELOAD=str(lib), WF_ALLOC_RECORDER_OUT=str(log))
    proc = subprocess.run([str(ref_linux / "build" / "wf_apu_main"), "--duration-ms", "500"], env=env,
                          capture_output=True, text=True, timeout=120)
    remove_shm(run_id)
    res = result_line(proc.stdout + proc.stderr)
    assert res["heap_guard"] is True
    assert res["heap_violations"] == 0
    assert res["heap_calls_seen_by_guard"] == res["heap_allocs"]   # new name, old name: one counter
    total, threads = recorded(log)
    # The runtime called the marker from wf_heap_freeze() through its weak reference.
    assert total["marker"] == "wf_heap_freeze" and total["marked"] == "1", total
    # Nothing in the whole process, shared libraries included, allocated after the freeze.
    assert int(total["after"]) == 0, (total, threads)


def test_r14_generated_components_offer_tagged_loans(ref_linux):
    header = (ref_linux / "gen" / "components" / "AppSource" / "AppSource.h")
    if not header.is_file():
        header = next((ref_linux / "gen").rglob("AppSource.h"))
    text = header.read_text()
    assert "AppSource_tx_loan_tagged(AppSource *self, wf_loan *loan)" in text
    assert "AppSource_tx_commit_loan(AppSource *self, wf_loan loan)" in text
    assert "AppSource_tx_cancel_loan(AppSource *self, wf_loan loan)" in text


def run_process(out: Path, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    run_id = f"fixrtlog{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, **(env_extra or {}))
    try:
        return subprocess.run([str(out / "build" / "wf_apu_main"), *args], env=env, capture_output=True, text=True,
                              timeout=120)
    finally:
        remove_shm(run_id)


def test_n5_log_level_option_and_environment(ref_linux):
    short = ("--duration-ms", "5000", "--set", "app.total_pdus=10")   # the app completes and stops early
    ok = run_process(ref_linux, *short, "--log-level", "0")
    assert result_line(ok.stdout)["status"] == "ok", ok.stdout[-2000:]
    ok = run_process(ref_linux, *short, env_extra={"WF_LOG_LEVEL": "25"})
    assert result_line(ok.stdout)["status"] == "ok", ok.stdout[-2000:]
    bad = run_process(ref_linux, "--log-level", "26")
    assert bad.returncode == 1 and "--log-level needs a level from 0 to 25" in bad.stdout + bad.stderr
    bad = run_process(ref_linux, "--log-level", "loud")
    assert bad.returncode == 1 and "--log-level needs a level" in bad.stdout + bad.stderr
    bad = run_process(ref_linux, *short, env_extra={"WF_LOG_LEVEL": "x"})
    assert bad.returncode == 1 and "WF_LOG_LEVEL needs a level from 0 to 25" in bad.stdout + bad.stderr
    usage = run_process(ref_linux, "--help")
    assert "--log-level N" in usage.stdout + usage.stderr


def test_r20_lingering_and_stopping_process_is_not_reported_lost(ref_split):
    """A process that finished its work keeps beating while it lingers (`wf run --linger-ms`) and
    while it shuts down, and closes its links in order: its peer reports no loss."""
    exe = ref_split / "build"
    run_id = f"fixrtlinger{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, WF_PEER_TIMEOUT_MS="300")
    rpu = subprocess.Popen([exe / "wf_rpu_main", "--duration-ms", "30000"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        apu = subprocess.run([exe / "wf_apu_main", "--duration-ms", "20000", "--set", "app.total_pdus=10",
                              "--linger-ms", "1500"], env=env, capture_output=True, text=True, timeout=60)
        assert "WF_STOP_REQUESTED" in apu.stdout, apu.stdout[-2000:]
        time.sleep(0.5)                  # the peer goes on watching after the orderly close
        rpu.send_signal(signal.SIGTERM)
        out, _ = rpu.communicate(timeout=60)
    finally:
        if rpu.poll() is None:
            rpu.kill()
            rpu.wait()
        remove_shm(run_id)
    for lid, link in result_line(apu.stdout)["links"].items():
        assert link["peer_lost"] == 0, (lid, link)
    for lid, link in result_line(out)["links"].items():
        assert link["peer_lost"] == 0, (lid, link)
        assert link["peer_state"] == "closed", (lid, link)


# --------------------------------------------------------------------------- R20 on unix_socket links

@pytest.fixture(scope="module")
def relay_split(tmp_path_factory):
    """apu_main (src, r1) and apu_aux (r2): c_r1_r2 is a shm_ring, c_r2_src a unix_socket from
    apu_aux (the sender, which listens) to apu_main (the receiver)."""
    need_runtime()
    tmp = tmp_path_factory.mktemp("fixrt_relay")
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(RELAY_USER, user)
    generate(RELAY_MODEL, "split", out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}"
    return out / "build"


LONG_TIMEOUT_MS = 60000   # far longer than the runs below: a loss reported in them is a hang-up
BUSY = ("--set", "src.count=1000000")   # the source keeps sending for the whole run


def start(exe: Path, name: str, env: dict, *args: str) -> subprocess.Popen:
    return subprocess.Popen([exe / name, *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def stop(proc: subprocess.Popen) -> str:
    """SIGTERM (an orderly stop of a service process) and its output."""
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=60)
    return out


def test_r20_unix_socket_killed_sender_is_lost_at_once_and_back_on_restart(relay_split):
    """SIGKILL of apu_aux: apu_main sees the hang-up of the unix_socket link at once (the shm_ring
    link, with the same 60 s timeout, cannot tell yet). A new apu_aux connects again: peer_back."""
    run_id = f"fixrtuds{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, WF_PEER_TIMEOUT_MS=str(LONG_TIMEOUT_MS))
    aux = start(relay_split, "wf_apu_aux", env)
    aux2 = main = None
    try:
        main = start(relay_split, "wf_apu_main", env, "--duration-ms", "5000", *BUSY)
        time.sleep(1.2)   # both up, links started and beating
        aux.send_signal(signal.SIGKILL)
        aux.wait(timeout=30)
        time.sleep(0.8)
        aux2 = start(relay_split, "wf_apu_aux", env)
        out, _ = main.communicate(timeout=60)
        out2 = stop(aux2)
    finally:
        for proc in (aux, aux2, main):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
        remove_shm(run_id)
    res = result_line(out)
    uds, shm = res["links"]["c_r2_src"], res["links"]["c_r1_r2"]
    assert uds["transport"] == "unix_socket" and uds["peer"] == "apu_aux"
    assert uds["timeout_ms"] == LONG_TIMEOUT_MS
    assert uds["peer_lost"] == 1, uds
    assert uds["peer_back"] == 1, uds
    assert uds["peer_state"] in ("alive", "closed"), uds
    assert shm["transport"] == "shm_ring" and shm["peer_lost"] == 0, shm   # its timeout has not passed
    assert "link c_r2_src: peer lost: the connection ended without an orderly close" in out
    assert res["heap_violations"] == 0
    # the restarted apu_aux found its peer on the unix_socket link
    uds2 = result_line(out2)["links"]["c_r2_src"]
    assert uds2["beats_seen"] > 0 and uds2["peer_lost"] == 0, uds2


def test_r20_unix_socket_killed_receiver_is_lost_at_once(relay_split):
    """SIGKILL of apu_main: apu_aux, the sending end, sees the hang-up at once."""
    run_id = f"fixrtudsrx{os.getpid()}"
    env = dict(os.environ, WF_RUN_ID=run_id, WF_PEER_TIMEOUT_MS=str(LONG_TIMEOUT_MS))
    aux = start(relay_split, "wf_apu_aux", env)
    main = None
    try:
        main = start(relay_split, "wf_apu_main", env, "--duration-ms", "20000", *BUSY)
        time.sleep(1.2)
        main.send_signal(signal.SIGKILL)
        main.wait(timeout=30)
        time.sleep(0.5)
        out = stop(aux)
    finally:
        for proc in (aux, main):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
        remove_shm(run_id)
    res = result_line(out)
    assert res["status"] == "ok"
    uds, shm = res["links"]["c_r2_src"], res["links"]["c_r1_r2"]
    assert uds["transport"] == "unix_socket" and uds["peer"] == "apu_main"
    assert uds["peer_state"] == "peer_lost" and uds["peer_lost"] == 1, uds
    assert uds["last_seen_ms"] < LONG_TIMEOUT_MS
    assert shm["peer_lost"] == 0, shm
    assert res["heap_violations"] == 0


def test_r20_unix_socket_healthy_run_has_no_loss(relay_split):
    """`wf run`: both processes report the unix_socket link with beats and no loss, and the
    orderly stop is not a loss either."""
    proc = wf("run", relay_split.parent, "--json", timeout=300, env=dict(os.environ, WF_PEER_TIMEOUT_MS="750"))
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    summary = report["summary"]
    assert summary["peer_lost"] == 0
    uds = {key: link for key, link in summary["links"].items() if link["transport"] == "unix_socket"}
    assert set(uds) == {"apu_main:c_r2_src", "apu_aux:c_r2_src"}
    for key, link in uds.items():
        assert link["peer_state"] in ("alive", "closed"), (key, link)
        assert link["beats_seen"] > 0, (key, link)
        assert link["timeout_ms"] == 750
    assert all(link["peer_state"] != "unsupported" for link in summary["links"].values())
