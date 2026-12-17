#!/usr/bin/env python3
"""Run every command the showcase video shows, for real, and store what each one printed.

    capture.py REPO WORK PORT

WORK gets symlinks to the repository's examples/, runtime/ and third_party/ so the commands read
like the user guide (`wf generate examples/sca_showcase/model.json ... --out out/showcase`). The
result is WORK/captures.json: per command the text shown at the prompt, the exact output (stdout and
stderr, ANSI codes removed), the exit code and the time it took. The recorder replays these
transcripts; nothing in the video's terminal views is written by hand.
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

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def main() -> int:
    repo, work, port = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), int(sys.argv[3])
    work.mkdir(parents=True, exist_ok=True)
    for name in ("examples", "runtime", "third_party"):
        link = work / name
        if not link.exists():
            link.symlink_to(repo / name)
    for stale in ("my_radio", "out", "agent_demo", "showcase.ior", "server.log", "proposal.json", "rpu.log"):
        p = work / stale
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()

    env = dict(os.environ, NO_COLOR="1", TERM="dumb", COLUMNS="160", PYTHONUNBUFFERED="1")
    entries: dict[str, dict] = {}

    def record(key, cmd, output, rc, seconds, prompt):
        entries[key] = {"cmd": cmd, "output": ANSI.sub("", output).rstrip("\n"), "rc": rc,
                        "seconds": round(seconds, 2), "prompt": prompt}
        print(f"[capture] {key:14s} rc={rc} {seconds:6.1f}s  {cmd.splitlines()[0][:90]}", flush=True)

    def run(key, cmd, cwd=work, prompt="~/demo", timeout=900):
        t = time.monotonic()
        proc = subprocess.run(["bash", "-c", cmd], cwd=cwd, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, timeout=timeout)
        record(key, cmd, proc.stdout, proc.returncode, time.monotonic() - t, prompt)
        return entries[key]

    # ---- scene 3: an empty folder and the Studio on a model file that does not exist yet
    run("mkdir", "mkdir my_radio && cd my_radio")
    run("ls", "ls -A", cwd=work / "my_radio", prompt="~/demo/my_radio")
    studio_cmd = f"wf studio model.json --no-browser --port {port}"
    t = time.monotonic()
    proc = subprocess.Popen(["bash", "-c", "exec " + studio_cmd], cwd=work / "my_radio", env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = []
    os.set_blocking(proc.stdout.fileno(), False)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        chunk = proc.stdout.read()
        if chunk:
            lines.append(chunk.decode("utf-8", "replace"))
        if "Ctrl+C" in "".join(lines):
            break
        time.sleep(0.1)
    proc.terminate()
    proc.wait(timeout=10)
    record("studio", studio_cmd, "".join(lines), 0, time.monotonic() - t, "~/demo/my_radio")
    if any((work / "my_radio").iterdir()):
        raise SystemExit("capture: my_radio is not empty after the Studio start-up capture")

    # ---- scenes 5 and 7: the command-line flow on the SCA showcase
    model = "examples/sca_showcase/model.json"
    run("validate", f"wf validate {model}")
    run("deployments", f"wf deployments {model}")
    run("generate", f"wf generate {model} --deployment host_linux --out out/showcase")
    run("build", "wf build out/showcase --strict")
    run("test", "wf test out/showcase --strict")

    # ---- scene 8: the SCA layer
    run("scademo", "out/showcase/build/sca/framework/sca_demo --quiet")
    run("corba_cfg", "cmake -S out/showcase/gen/sca_corba -B out/showcase/build-corba -G Ninja \\\n"
                     "      -DWF_RUNTIME_DIR=$PWD/runtime -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON")
    run("corba_build", "cmake --build out/showcase/build-corba --target scashowcase_corba_server sca_corba_client")
    server_cmd = "out/showcase/build-corba/scashowcase_corba_server --ior-file showcase.ior > server.log 2>&1 &"
    t = time.monotonic()
    server = subprocess.Popen(["bash", "-c", "exec " + server_cmd.rstrip(" &")], cwd=work, env=env)
    for _ in range(200):                      # the client needs the IOR file the server writes
        if (work / "showcase.ior").exists() and (work / "showcase.ior").stat().st_size > 0:
            break
        time.sleep(0.05)
    record("corba_server", server_cmd, "", 0, time.monotonic() - t, "~/demo")
    run("corba_client", "out/showcase/build-corba/sca_corba_client --ior-file showcase.ior --expect modem.frames_ok=400")
    try:
        server.wait(timeout=30)
    except subprocess.TimeoutExpired:
        server.terminate()
    run("corba_log", "cut -c1-150 server.log")

    # ---- scene 9: the modem on the RTOS, and the reference waveform with its PHY in RTL
    run("split_gen", f"wf generate {model} --deployment host_split --out out/split")
    run("split_test", "wf test out/split --strict")
    # DEMO-AUDIT: the same split under one core framework: the RTOS process waits for the framework on
    # its control link, sca_split_demo drives both domains (host simulation of RPMsg).
    rpu_cmd = "WF_RUN_ID=demo out/split/build/wf_rpu_main --control > rpu.log 2>&1 &"
    t = time.monotonic()
    rpu = subprocess.Popen(["bash", "-c", rpu_cmd.rstrip(" &")], cwd=work,
                           env=dict(env, WF_RUN_ID="demo"))
    time.sleep(0.3)
    record("split_rpu", rpu_cmd, "", 0, time.monotonic() - t, "~/demo")
    run("split_sca", "WF_RUN_ID=demo out/split/build/sca/framework/sca_split_demo", timeout=120)
    try:
        rpu.wait(timeout=30)
    except subprocess.TimeoutExpired:
        rpu.terminate()
    run("full_gen", "wf generate examples/ref_waveform/model.json --deployment host_full --out out/full")
    run("full_test", "wf test out/full --strict")

    # ---- scene 10: the agent layer, deterministic tools only (no language model is called)
    run("agent_cp", "cp -r examples/sca_showcase agent_demo")
    run("agent_check", "wf agent check agent_demo/model.json --no-cppcheck")
    split = ('{"component": "Modem", "implementation": "linux_c", "port": "from_radio", '
             '"context": "rx_ctx", "create_context": {"priority": 55, "stack_bytes": 65536}}')
    run("agent_call", f"wf agent call agent_demo/model.json set_handler_context \\\n    '{split}' > proposal.json")
    pid = json.loads((work / "proposal.json").read_text())["id"]
    run("agent_list", "wf agent proposals agent_demo/model.json")
    run("agent_show", f"wf agent show agent_demo/model.json {pid} | grep -E 'proposal|note: (added|handler)|WARNING A-CODE-11' | cut -c1-150")
    run("agent_apply", f"wf agent apply agent_demo/model.json {pid} --approve")

    # ---- scene 11: what is verified
    run("collect", "python3 -m pytest tests --collect-only -q -p no:cacheprovider | tail -n 1", cwd=repo, prompt="~/wave_forge")
    run("descriptors", "python3 -m pytest tests/sca/test_sca_descriptors.py -q -p no:cacheprovider", cwd=repo, prompt="~/wave_forge")
    run("xmllint", "xmllint --noout --path third_party/sca41/dtd \\\n"
                   "  --dtdvalid third_party/sca41/dtd/softwareassembly.4.1.dtd out/showcase/gen/sca/ScaShowcase.sad.xml \\\n"
                   "  && echo 'ScaShowcase.sad.xml: valid against softwareassembly.4.1.dtd'")

    # ---- files the code views show, read by the recorder at record time
    gen = work / "out" / "showcase" / "gen"
    process = sorted(p.name for p in (gen / "processes").iterdir() if p.is_dir())[0]
    files = {
        "modem_h": str(gen / "components" / "Modem" / "Modem.h"),
        "modem_linux": str(repo / "examples" / "sca_showcase" / "user" / "Modem" / "Modem_linux_c.c"),
        "modem_logic": str(repo / "examples" / "sca_showcase" / "user" / "Modem" / "Modem_logic.h"),
        "assembly_c": str(gen / "processes" / process / "assembly.c"),
        "sad": str(gen / "sca" / "ScaShowcase.sad.xml"),
        "prf": str(gen / "sca" / "Modem.prf.xml"),
        # the generated SCA interfaces, adapter, life cycle and states (scene 8, beats a2b to a2e)
        "comp_idl": str(gen / "sca" / "idl" / "ScaShowcase.components.idl"),
        "mgmt_idl": str(gen / "sca" / "idl" / "ModemMgmt.idl"),
        "modem_sca_hpp": str(gen / "sca" / "components" / "Modem" / "Modem_sca.hpp"),
        "resource_hpp": str(gen / "sca" / "include" / "wf_sca" / "Resource.hpp"),
        "resource_cpp": str(gen / "sca" / "src" / "Resource.cpp"),
        "device_hpp": str(gen / "sca" / "include" / "wf_sca" / "Device.hpp"),
    }
    for key, f in files.items():          # every code view must exist in this generation
        if not Path(f).is_file():
            print(f"[capture] ERROR: {key}: {f} was not generated", file=sys.stderr)
            return 1
    # The generated tree, two levels deep, with file counts (scene 5).
    tree = []
    for top in sorted(p for p in gen.iterdir()):
        if top.is_dir():
            count = sum(1 for f in top.rglob("*") if f.is_file())
            subs = sorted(p.name for p in top.iterdir() if p.is_dir())
            tree.append({"name": top.name + "/", "files": count, "subs": subs})
        else:
            tree.append({"name": top.name, "files": None, "subs": []})
    full_gen = work / "out" / "full" / "gen"
    if (full_gen / "fpga").is_dir():
        tree.append({"name": "fpga/", "files": sum(1 for f in (full_gen / "fpga").rglob("*") if f.is_file()),
                     "subs": sorted(p.name for p in (full_gen / "fpga").iterdir() if p.is_dir()),
                     "note": "from the reference waveform, host_full"})
    total = sum(1 for f in gen.rglob("*") if f.is_file())

    out = {"work": str(work), "repo": str(repo), "port": port, "process": process, "proposal": pid,
           "entries": entries, "files": files, "tree": tree, "gen_files": total,
           "captured_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())}
    (work / "captures.json").write_text(json.dumps(out, indent=1))
    failed = [k for k, e in entries.items() if e["rc"] != 0 and k not in ("agent_apply",)]
    if failed:
        print(f"[capture] WARNING: non-zero exit: {failed}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
