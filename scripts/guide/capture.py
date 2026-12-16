#!/usr/bin/env python3
"""Run every command of the illustrated user guide and record its real output.

    python3 scripts/guide/capture.py WORK_DIR

Creates WORK_DIR/ws, a workspace laid out like the checkout (a copy of examples/, links to runtime/,
third_party/, scripts/, library/, schemas/), and runs each command there exactly as the guide prints
it. Writes WORK_DIR/captures/<id>.txt (the output, with the workspace path shortened to ~/wave_forge)
and WORK_DIR/captures/index.json ({id: {"cmd", "exit", "seconds"}}). Exits 1 when a command did not
end with the exit code the guide expects.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHOWN_ROOT = "~/wave_forge"
ANSI = re.compile(r"\x1b\[[0-9;]*m")

# (id, command as printed in the guide, expected exit code, timeout s)
STEPS: list[tuple[str, str, int, int]] = [
    ("version", "wf --version", 0, 60),
    ("fetch_freertos", "third_party/fetch_freertos.sh", 0, 600),
    ("validate", "wf validate examples/ref_waveform/model.json", 0, 120),
    ("deployments", "wf deployments examples/ref_waveform/model.json", 0, 60),
    ("gen_linux", "wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux", 0, 300),
    ("build_linux", "wf build out/host_linux --strict", 0, 900),
    ("run_linux", "wf run out/host_linux", 0, 300),
    ("test_linux", "wf test out/host_linux --strict", 0, 900),
    ("test_linux_json", "wf test out/host_linux --strict --json", 0, 900),
    ("demo", "scripts/demo.sh", 0, 900),
    ("tree", "ls -C out/host_linux out/host_linux/gen out/host_linux/gen/components/MacScheduler", 0, 30),
    ("user_files", "ls -C examples/ref_waveform/user/MacScheduler", 0, 30),
    ("hooks", "grep -n 'MacScheduler_on_\\|MacScheduler_to_phy\\|MacScheduler_get_\\|MacScheduler_state_of' "
              "out/host_linux/gen/components/MacScheduler/MacScheduler.h", 0, 30),
    ("logic_h", "grep -n 'static inline' examples/ref_waveform/user/MacScheduler/MacScheduler_logic.h", 0, 30),
    ("rtos_hooks", "grep -n 'MacScheduler_on_timer_slot' -A 4 examples/ref_waveform/user/MacScheduler/MacScheduler_rtos_c.c", 0, 30),
    ("fetch_sca", "third_party/fetch_sca41_reference.sh", 0, 600),
    ("sca_files", "ls -C out/host_linux/gen/sca out/host_linux/gen/sca/idl", 0, 30),
    ("gen_showcase", "wf generate examples/sca_showcase/model.json --deployment host_linux --out out/showcase", 0, 300),
    ("build_showcase", "wf build out/showcase --strict", 0, 900),
    ("test_showcase", "wf test out/showcase --strict", 0, 900),
    ("sca_demo", "out/showcase/build/sca/framework/sca_demo", 0, 300),
    ("sca_demo_quiet", "out/showcase/build/sca/framework/sca_demo --quiet", 0, 300),
    ("corba_cmake", "cmake -S out/showcase/gen/sca_corba -B out/showcase/build-corba -G Ninja \\\n"
                    "      -DWF_RUNTIME_DIR=$PWD/runtime -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON", 0, 600),
    ("corba_build", "cmake --build out/showcase/build-corba --target scashowcase_corba_server sca_corba_client", 0, 1200),
    # corba_client and corba_server are run together by run_corba() below.
    ("gen_split", "wf generate examples/ref_waveform/model.json --deployment host_split --out out/host_split", 0, 300),
    ("test_split", "wf test out/host_split --strict", 0, 1200),
    ("gen_full", "wf generate examples/ref_waveform/model.json --deployment host_full --out out/host_full", 0, 300),
    ("test_full", "wf test out/host_full --strict", 0, 1800),
    ("pack_list", "wf pack list", 0, 60),
    ("pack_show", "wf pack show zcu102", 0, 60),
    ("gen_zcu102", "wf generate examples/ref_waveform/model.json --deployment zcu102 --out out/zcu102", 0, 300),
    ("build_zcu102", "wf build out/zcu102", -1, 1200),
    ("agent_check", "wf agent check examples/ref_waveform/model.json --deployment zcu102", -1, 300),
    ("agent_rules", "wf agent rules", 0, 60),
    ("mcp", "printf '%s\\n' '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2024-11-05\","
            "\"capabilities\":{},\"clientInfo\":{\"name\":\"guide\",\"version\":\"1\"}}}' \\\n"
            "  | wf mcp examples/ref_waveform/model.json", 0, 60),
    ("plan", "wf plan examples/ref_waveform/model.json --deployment host_linux", 0, 60),
    ("packs", "wf packs", 0, 60),
    ("run_set", "wf run out/host_linux --duration-ms 1000 --set app.total_pdus=500", 0, 300),
    ("cycle", "wf run out/host_linux --cycle-component mac", -1, 300),
    ("ctrl_c", "timeout --preserve-status -s INT 1.5 wf run out/host_linux --duration-ms 30000 --set app.total_pdus=50000000", 130, 120),
    ("studio", "mkdir -p my_waveform && cd my_waveform && timeout --preserve-status -s INT 4 wf studio model.json --no-browser --port 0", -1, 60),
    # Troubleshooting: real failures, each set up by setup_trouble() below.
    ("t_schema", "wf validate broken/model.json", 2, 60),
    ("t_unknown_deploy", "wf generate examples/ref_waveform/model.json --deployment host_linx --out out/x", 2, 60),
    ("t_edit_change", "echo '/* quick fix */' >> out/host_linux/gen/common/Pdu.h", 0, 30),
    ("t_edit", "wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux", 4, 120),
    ("t_edit_force", "wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux --force", 0, 120),
    ("t_hook_gen", "wf generate my_change/model.json --deployment host_linux --out out/my_change", 0, 300),
    ("t_hook_build", "wf build out/my_change", 6, 900),
    ("t_hook_fix", "cat >> my_change/user/MacScheduler/MacScheduler_linux_c.c <<'EOF'\n\n"
                   "void MacScheduler_on_timer_stats(MacScheduler *self, uint64_t now_us)\n"
                   "{\n    (void)self;\n    (void)now_us;\n}\nEOF", 0, 30),
    ("t_hook_rebuild", "wf build out/my_change", 0, 900),
    ("t_compile_break", "echo 'this is not C;' >> my_change/user/MacScheduler/MacScheduler_linux_c.c", 0, 30),
    ("t_compile", "wf build out/my_change", 6, 900),
]


def setup_workspace(ws: Path) -> None:
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    shutil.copytree(REPO / "examples", ws / "examples", ignore=shutil.ignore_patterns("out", "build", "__pycache__"))
    for name in ["runtime", "third_party", "scripts", "library", "schemas"]:
        (ws / name).symlink_to(REPO / name)


def setup_trouble(ws: Path, step: str) -> None:
    if step == "t_schema":
        broken = ws / "broken"
        broken.mkdir(exist_ok=True)
        model = json.loads((ws / "examples/ref_waveform/model.json").read_text())
        mac = next(c for c in model["components"] if c["id"] == "MacScheduler")
        mac["ports"][0]["direction"] = "inbound"          # schema: provides | uses
        mac["properties"][0]["type"] = "uint32"           # schema: u32, ...
        (broken / "model.json").write_text(json.dumps(model, indent=2) + "\n")
    elif step == "t_hook_gen":
        shutil.copytree(ws / "examples/ref_waveform", ws / "my_change", dirs_exist_ok=True)
        path = ws / "my_change/model.json"
        model = json.loads(path.read_text())
        mac = next(c for c in model["components"] if c["id"] == "MacScheduler")
        impl = next(i for i in mac["implementations"] if i["id"] == "linux_c")
        impl["timers"].append({"id": "stats", "period_us": 100000, "overrun": "coalesce", "context": "sched"})
        path.write_text(json.dumps(model, indent=2) + "\n")


def clean(text: str, ws: Path) -> str:
    text = ANSI.sub("", text)
    for root in (str(ws), str(ws.resolve()), str(REPO)):
        text = text.replace(root, SHOWN_ROOT)
    text = re.sub(r"/tmp/tmp[\w.-]+", "/tmp/tmpXXXX", text)
    return text.rstrip() + "\n"


def run(ws: Path, cmd: str, timeout: int) -> tuple[int, str, float]:
    env = dict(os.environ, WF_HOME=str(REPO), PWD=str(ws), TERM="dumb", NO_COLOR="1", COLUMNS="100")
    start = time.monotonic()
    try:
        # One pipe for stdout and stderr keeps the order a user sees in a terminal.
        proc = subprocess.run(["bash", "-c", cmd], cwd=ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=timeout, check=False)
        code, out = proc.returncode, proc.stdout
    except subprocess.TimeoutExpired as exc:
        code, out = 124, f"{exc.stdout or ''}\n(timed out after {timeout} s)"
    return code, out, time.monotonic() - start


def run_corba(ws: Path, caps: Path, index: dict) -> bool:
    """Start the CORBA server in the background, run the client against it, keep both outputs."""
    ior = Path("/tmp/ScaShowcase.ior")
    if ior.exists():
        ior.unlink()
    env = dict(os.environ, WF_HOME=str(REPO))
    server_cmd = "out/showcase/build-corba/scashowcase_corba_server --ior-file /tmp/ScaShowcase.ior &     # waits"
    client_cmd = "out/showcase/build-corba/sca_corba_client --ior-file /tmp/ScaShowcase.ior --expect modem.frames_ok=400"
    server = subprocess.Popen(["out/showcase/build-corba/scashowcase_corba_server", "--ior-file", str(ior)], cwd=ws,
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(200):
        if ior.exists() and ior.stat().st_size > 0:
            break
        time.sleep(0.1)
    start = time.monotonic()
    client = subprocess.run(client_cmd.split(), cwd=ws, env=env, capture_output=True, text=True, timeout=300, check=False)
    try:
        server_out, _ = server.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        server.terminate()
        server_out, _ = server.communicate(timeout=30)
    took = time.monotonic() - start
    (caps / "corba_client.txt").write_text(clean(client.stdout + client.stderr, ws))
    (caps / "corba_server.txt").write_text(clean(server_out, ws))
    index["corba_client"] = {"cmd": client_cmd, "exit": client.returncode, "seconds": round(took, 1)}
    index["corba_server"] = {"cmd": server_cmd, "exit": server.returncode, "seconds": round(took, 1)}
    print(f"  corba_client      exit {client.returncode}  server exit {server.returncode}", flush=True)
    return client.returncode == 0 and server.returncode == 0


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    work = Path(sys.argv[1]).resolve()
    ws, caps = work / "ws", work / "captures"
    setup_workspace(ws)
    caps.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    bad: list[str] = []
    for step, cmd, expected, timeout in STEPS:
        setup_trouble(ws, step)
        code, out, took = run(ws, cmd, timeout)
        (caps / f"{step}.txt").write_text(clean(out, ws))
        index[step] = {"cmd": cmd, "exit": code, "expected": expected, "seconds": round(took, 1)}
        flag = "" if expected in (-1, code) else f"   <-- expected {expected}"
        print(f"  {step:<17} exit {code:<3} {took:6.1f} s{flag}", flush=True)
        if flag:
            bad.append(step)
        if step == "corba_build" and code == 0 and not run_corba(ws, caps, index):
            bad.append("corba_client")
    (caps / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    if bad:
        print(f"capture: unexpected exit codes: {', '.join(bad)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
