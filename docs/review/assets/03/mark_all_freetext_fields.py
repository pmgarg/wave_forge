"""Put a distinct marker with hostile characters into every free-text field of a model and a pack copy."""
import json, sys, copy, pathlib
src_model, src_pack_dir, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
HOSTILE = "*/ \"'`$(id)${X}$<Y> <b>&amp;]]>--> \\ ; | \n#include"
n = [0]
log = {}
def mk(where, maxlen=None, hostile=HOSTILE):
    n[0] += 1
    tag = f"MRK{n[0]:03d}"
    log[tag] = where
    s = tag + hostile
    return s[:maxlen] if maxlen else s
m = json.loads(src_model.read_text())
m["description"] = mk("model.description")
m["standard"]["version"] = mk("standard.version", 16, "*/\"<`$(\n")
for x in m["messages"]:
    x["description"] = mk(f"message[{x['id']}].description")
for x in m["interfaces"]:
    x["description"] = mk(f"interface[{x['id']}].description")
for c in m["components"]:
    c["description"] = mk(f"component[{c['id']}].description")
    for p in c["properties"]:
        p["description"] = mk(f"component[{c['id']}].property[{p['id']}].description")
for d in m["deployments"]:
    d["description"] = mk(f"deployment[{d['id']}].description")
    for b in d["bindings"]:
        b["config"] = {mk("binding.config key"): mk("binding.config value"), **({"poll_us": b.get("config", {}).get("poll_us")} if b.get("config", {}).get("poll_us") else {})}
dst.mkdir(parents=True, exist_ok=True)
(dst / "model.json").write_text(json.dumps(m, indent=1))
(dst / "packs").mkdir(exist_ok=True)
for pf in src_pack_dir.glob("*.json"):
    p = json.loads(pf.read_text())
    p["name"] = mk(f"pack[{p['id']}].name")
    p["description"] = mk(f"pack[{p['id']}].description")
    p["provenance"] = mk(f"pack[{p['id']}].provenance")
    for d in p["domains"]:
        d["cluster"] = mk(f"pack[{p['id']}].domain[{d['id']}].cluster", 64)
        if d.get("execution", "target") == "target":
            d["arch"] = mk(f"pack[{p['id']}].domain[{d['id']}].arch", 64)
    for l in p["links"]:
        for t in l["transports"]:
            if "implementation" in t and t["implementation"] not in ("verilated_bridge", "posix_shm"):
                t["implementation"] = mk(f"pack[{p['id']}].link.transport[{t['id']}].implementation", 64)
    if "fpga" in p and p["fpga"].get("part") not in (None, "verilator"):
        p["fpga"]["part"] = mk(f"pack[{p['id']}].fpga.part", 64)
    (dst / "packs" / pf.name).write_text(json.dumps(p, indent=1))
(dst / "markers.json").write_text(json.dumps(log, indent=1))
print(len(log), "markers")
