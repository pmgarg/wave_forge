#!/usr/bin/env python3
"""Run a built reference deployment N times and count every run that loses a message, hangs,
leaks a /dev/shm object or reports a heap violation.

  run_loop.py <out dir built with `wf build --strict`> <runs> [--load N] [--set inst.prop=value]... [--timeout S]

host_linux (one process) is started directly; multi-process deployments go through `wf run --json`
(its report lists the /dev/shm objects it had to remove afterwards as leftover_shm_removed).
--load N starts N busy-loop processes for the duration of the loop.
"""
import json, os, subprocess, sys, time, argparse, signal, glob, collections

ap = argparse.ArgumentParser()
ap.add_argument("out"); ap.add_argument("runs", type=int)
ap.add_argument("--load", type=int, default=0); ap.add_argument("--set", action="append", default=[])
ap.add_argument("--timeout", type=float, default=120.0)
a = ap.parse_args()

ir = json.load(open(os.path.join(a.out, "gen", "wf-ir.json")))
procs = [p["id"] for p in ir["processes"]]
single = len(procs) == 1
total = None
for s in a.set:
    if s.startswith("app.total_pdus="):
        total = int(s.split("=", 1)[1])
burners = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(a.load)]
C = collections.Counter(); notes = []; times = []
try:
    for i in range(a.runs):
        run_id = f"rv{os.getpid()}x{i}"
        t0 = time.monotonic()
        results = {}
        leftover = []
        timed_out = False
        if single:
            exe = os.path.join(a.out, "build", f"wf_{procs[0]}")
            args = [exe, "--quiet"] + sum((["--set", s] for s in a.set), [])
            try:
                cp = subprocess.run(args, env=dict(os.environ, WF_RUN_ID=run_id), capture_output=True, timeout=a.timeout)
                lines = [l for l in cp.stdout.decode(errors="replace").splitlines() if l.startswith("WF_RESULT ")]
                code = cp.returncode
                if len(lines) == 1:
                    results[procs[0]] = json.loads(lines[0][10:])
                else:
                    C["no_or_bad_result_line"] += 1
                if code != 0:
                    C["nonzero_exit"] += 1; notes.append(f"run {i}: exit {code}: {cp.stdout.decode(errors='replace')[-300:]}")
            except subprocess.TimeoutExpired:
                timed_out = True
            leftover = glob.glob(f"/dev/shm/*{run_id}*")
        else:
            args = ["wf", "run", a.out, "--json", "--timeout-s", str(int(a.timeout))] + sum((["--set", s] for s in a.set), [])
            cp = subprocess.run(args, capture_output=True)
            try:
                rep = json.loads(cp.stdout)
            except ValueError:
                C["runner_output_unparsable"] += 1; notes.append(f"run {i}: {cp.stdout[-300:]!r} {cp.stderr[-300:]!r}"); continue
            timed_out = rep["timed_out"]; leftover = rep["leftover_shm_removed"]
            for pid, pr in rep["processes"].items():
                if pr["result"]: results[pid] = pr["result"]
                else: C["no_or_bad_result_line"] += 1; notes.append(f"run {i}: {pid}: {pr['problem']} {pr['stderr'][-3:]}")
                if pr["stopped_by"] == "kill": C["process_killed_after_sigterm"] += 1
                if not pr["ok"]: notes.append(f"run {i}: {pid} not ok: {pr['problem']}")
            if not rep["ok"]: C["runner_says_failed"] += 1
        times.append(time.monotonic() - t0)
        if timed_out: C["hang_or_timeout"] += 1; notes.append(f"run {i}: timed out")
        if leftover: C["shm_leak"] += 1; notes.append(f"run {i}: leftover shm {leftover}")
        viol = sum(int(r.get("heap_violations", 0)) for r in results.values())
        if viol: C["heap_violation_runs"] += 1; notes.append(f"run {i}: {viol} heap violations")
        if any(not r.get("heap_guard") for r in results.values()): C["heap_guard_off"] += 1
        if any(r.get("status") != "ok" for r in results.values()):
            C["status_failed"] += 1
            notes.append(f"run {i}: " + "; ".join(f"{p}: {r.get('failed_step')} {r.get('error')}" for p, r in results.items() if r.get("status") != "ok"))
        app = None
        for r in results.values():
            app = (r.get("instances") or {}).get("app") or app
        if app:
            want = app["properties"]["total_pdus"]
            if total is not None and want != total: C["override_not_applied"] += 1
            if app["properties"]["pdus_ok"] != want:
                C["message_loss_runs"] += 1; notes.append(f"run {i}: pdus_ok {app['properties']['pdus_ok']} of {want}")
        else:
            C["no_app_result"] += 1
        for r in results.values():
            for cid, c in (r.get("connections") or {}).items():
                for k in ("dropped", "errors", "malformed", "version_mismatch", "seq_gaps"):
                    if c.get(k): C[f"conn_{k}_runs"] += 1; notes.append(f"run {i}: {cid}.{k}={c[k]}")
                if c.get("deadline_miss"): C["deadline_miss_total(info)"] += c["deadline_miss"]
            for name, c in (r.get("contexts") or {}).items():
                if c.get("post_full"): C["ctx_post_full_runs"] += 1
                C["timer_overruns_total(info)"] += c.get("timer_overruns", 0)
finally:
    for b in burners: b.kill()
print(f"{ir['deployment']}: {a.runs} runs, load={a.load}, set={a.set}: "
      f"min/median/max {min(times):.2f}/{sorted(times)[len(times)//2]:.2f}/{max(times):.2f} s")
bad = {k: v for k, v in C.items() if "(info)" not in k}
print("  problems:", json.dumps(bad) if bad else "none")
print("  info:", json.dumps({k: v for k, v in C.items() if "(info)" in k}))
for n in notes[:40]: print("   ", n)
sys.exit(1 if bad else 0)
