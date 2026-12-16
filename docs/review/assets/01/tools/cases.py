#!/usr/bin/env python3
"""Reviewer harness: build small model variants and push them through wf.
usage: cases.py CASE... | cases.py --list | cases.py --all [--stage validate|generate|build|run]"""
import copy, json, os, re, subprocess, sys, time, shutil
S = "/tmp/claude-0/s/343991668916/scratchpad/review1"
ASSETS = f"{S}/assets"; WORK = f"{S}/cases"
WF = f"{S}/bin/wf"

def base():
    return {
     "schema_version": "0.2.0", "id": "Mini", "description": "minimal two-component model",
     "standard": {"name": "sca", "version": "4.1", "profile": "lightweight"},
     "messages": [{"id": "Msg", "version": "1.0.0", "fields": [{"id": "seq", "type": "u32"}, {"id": "data", "type": "bytes", "max_bytes": 16}]}],
     "interfaces": [{"id": "MsgPush", "version": "1.0.0", "style": "push", "message": "Msg"}],
     "components": [
       {"id": "Src", "kind": "application", "ports": [{"id": "out", "direction": "uses", "interface": "MsgPush"}],
        "properties": [{"id": "count", "type": "u32", "default": 10, "access": "readwrite"}],
        "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
           "contexts": [{"id": "main_ctx", "priority": 10, "stack_bytes": 65536}],
           "timers": [{"id": "tick", "period_us": 1000, "overrun": "skip", "context": "main_ctx"}], "handlers": []}]},
       {"id": "Dst", "kind": "application", "ports": [{"id": "inp", "direction": "provides", "interface": "MsgPush"}],
        "properties": [{"id": "seen", "type": "u32", "default": 0, "access": "readonly"}],
        "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
           "contexts": [{"id": "rx", "priority": 20, "stack_bytes": 65536}],
           "timers": [], "handlers": [{"port": "inp", "context": "rx"}]}]}],
     "assembly": {"instances": [{"id": "s", "component": "Src"}, {"id": "d", "component": "Dst"}],
                  "connections": [{"id": "c1", "from": "s.out", "to": "d.inp", "class": "data", "queue_depth": 8, "overflow": "return_full"}]},
     "deployments": [{"id": "host", "board": "host_sim",
        "placements": [{"instance": "s", "domain": "apu", "implementation": "linux_c"},
                       {"instance": "d", "domain": "apu", "implementation": "linux_c"}],
        "bindings": [{"connection": "c1", "transport": "local_queue"}]}]}

CASES = {}
def case(fn):
    CASES[fn.__name__] = fn
    return fn

def comp(m, cid): return next(c for c in m["components"] if c["id"] == cid)
def rename_port(m, cid, old, new):
    c = comp(m, cid)
    for p in c["ports"]:
        if p["id"] == old: p["id"] = new
    for i in c["implementations"]:
        for h in i.get("handlers", []):
            if h["port"] == old: h["port"] = new
    insts = [i["id"] for i in m["assembly"]["instances"] if i["component"] == cid]
    for k in m["assembly"]["connections"]:
        for side in ("from", "to"):
            a, b = k[side].split(".")
            if a in insts and b == old: k[side] = f"{a}.{new}"

sys.path.insert(0, f"{S}/tools")
try:
    import case_defs  # noqa: registers cases
except ImportError as e:
    print("no case_defs:", e)

def run(cmd, timeout=120, cwd=None):
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
        return p.returncode, p.stdout, time.time() - t
    except subprocess.TimeoutExpired as e:
        return "TIMEOUT", (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), time.time() - t

def summarize(tag, rc, out, dt, n=3, width=230):
    tb = "TRACEBACK " if "Traceback (most recent call last)" in out else ""
    rules = sorted(set(re.findall(r"\b[EWI]-[A-Z]+-\d+\b", out)))
    lines = [l for l in out.splitlines() if l.strip() and not l.startswith("INFO ") and not l.startswith("[")]
    if tb:
        lines = [l for l in lines if not l.startswith("  ")][-2:]
    print(f"  {tag:9} rc={rc} {dt:.1f}s {tb}rules={','.join(rules) or '-'}")
    for l in lines[:n]:
        print(f"      | {l[:width]}")

def do(name, stage):
    fn = CASES[name]
    m = base()
    r = fn(m)
    spec = {"stage": stage}
    raw = None
    if isinstance(r, dict) and "__raw__" in r: raw = r["__raw__"]; spec.update({k: v for k, v in r.items() if k != "__raw__"})
    elif isinstance(r, dict) and "__spec__" in r: spec.update(r["__spec__"])
    d = f"{WORK}/{name}"; shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    path = f"{d}/model.json"
    if raw is not None:
        open(path, "wb").write(raw if isinstance(raw, bytes) else raw.encode())
    else:
        json.dump(m, open(path, "w"), indent=1)
    if spec.get("save", True) and os.path.getsize(path) < 300000:
        os.makedirs(ASSETS, exist_ok=True); shutil.copy(path, f"{ASSETS}/{name}.json")
    dep = spec.get("deployment", "host")
    print(f"== {name}: {fn.__doc__ or ''}")
    rc, out, dt = run([WF, "validate", path], timeout=spec.get("timeout", 120)); summarize("validate", rc, out, dt)
    st = spec["stage"]
    if st in ("generate", "build", "run", "test"):
        rc, out, dt = run([WF, "generate", path, "--deployment", dep, "--out", f"{d}/out"], timeout=spec.get("timeout", 120)); summarize("generate", rc, out, dt)
        if rc != 0: return
    if st in ("build", "run", "test"):
        rc, out, dt = run([WF, "build", f"{d}/out", "--strict"], timeout=600)
        errs = "\n".join(l for l in out.splitlines() if re.search(r"error|Error|undefined|failed|built|checked|skipped", l))
        summarize("build", rc, errs, dt, n=spec.get("n", 4))
        if rc != 0: return
    if st == "run":
        rc, out, dt = run([WF, "run", f"{d}/out", "--duration-ms", str(spec.get("duration", 300)), "--timeout-s", "20"], timeout=60)
        keep = "\n".join(l for l in out.splitlines() if not l.startswith("  instance") and not l.startswith("  connection"))
        summarize("run", rc, keep, dt, n=6)
    if st == "test":
        rc, out, dt = run([WF, "test", f"{d}/out", "--strict", "--duration-ms", str(spec.get("duration", 300)), "--timeout-s", "20"], timeout=600)
        keep = "\n".join(l for l in out.splitlines() if re.search(r"RESULT|FAIL|failed|error", l))
        summarize("test", rc, keep, dt, n=8)
    for extra in spec.get("post", []):
        extra(d)

if __name__ == "__main__":
    args = sys.argv[1:]
    stage = None
    if "--stage" in args:
        i = args.index("--stage"); stage = args[i + 1]; del args[i:i + 2]
    if args == ["--list"]:
        print("\n".join(CASES)); sys.exit(0)
    names = list(CASES) if args == ["--all"] else args
    for n in names:
        fn = CASES[n]
        do(n, stage or getattr(fn, "stage", "validate"))
