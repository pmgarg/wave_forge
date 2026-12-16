"""Board-pack SDK: the logic behind `wf pack ...`.

A board pack is data. Adding a board must not change the compiler, the generators or
the runtime core, so everything here works on pack files only:

  * describe / list packs
  * validate a pack (schema plus the semantic rules P-xxx below)
  * scaffold a pack from a SoC family template (packs/soc/<family>.json)
  * import hardware facts from a vendor export (.hwh, .xsa, .dts)
  * run the pack acceptance suite and say which qualification the evidence supports

Honesty rules enforced here: a pack never gains a memory base that was not read from a
file the user supplied, the importers never raise a qualification, and the acceptance
suite never reports more than `experimental`.

The importers were written from the documented structure of the vendor formats. They
have NOT been tested against a real Vivado export or a real board device tree.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from xml.parsers import expat

from jsonschema import Draft202012Validator

from wf.diagnostics import Diagnostics
from wf.model import find_pack, list_packs, load_json, validate_pack_schema
from wf.paths import packs_dir

QUALIFICATION_RANK = {"none": 0, "illustrative": 1, "experimental": 2, "qualified": 3}
IN_PROCESS_TRANSPORTS = ("direct", "local_queue")
AXI_TRANSPORTS = ("axi_lite", "axi_stream")
SOFTWARE_KINDS = ("linux", "rtos", "baremetal")   # BAREMETAL: baremetal added
OS_FOR_KIND = {"linux": ("linux",), "rtos": ("freertos", "zephyr"), "fpga": ("none",),
               "baremetal": ("none",)}         # BAREMETAL: no operating system
HOST_FAMILY = "host"
PART_PLACEHOLDER = "UNSPECIFIED"
# Default RPMsg buffers are 512 bytes with a 16-byte header: 496 bytes of payload.
RPMSG_DEFAULT_MAX_PAYLOAD = 496
ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
PART_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
PROVENANCE_MAX = 1000

IMPORTER_CAVEAT = ("importer written from the documented file structure and exercised on synthetic "
                   "fixtures only; it has NOT been tested against a real Vivado export or a real "
                   "board device tree: review every imported value before relying on it")

# Rule catalogue: id -> (severity, one-line statement). `wf pack validate` reports these ids.
RULES = {
    "P-001": ("error", "the pack matches schemas/board-pack.schema.json"),
    "P-002": ("error", "the pack id equals the file name without .json (the compiler loads packs by id)"),
    "P-003": ("error", "the pack file is readable JSON without duplicate keys"),
    "P-010": ("error", "domain ids are unique"),
    "P-011": ("error", "link endpoints reference existing domains"),
    "P-012": ("error", "there is at most one link per domain pair"),
    "P-013": ("error", "every software domain has a self link offering an in-process transport"),
    "P-014": ("error", "in-process transports (direct, local_queue) appear only on self links"),
    "P-015": ("error", "AXI transports need exactly one FPGA endpoint (axi_stream also FPGA to FPGA)"),
    "P-016": ("error", "rpmsg links one linux domain and one rtos domain"),
    "P-017": ("error", "the fpga section exists exactly when an FPGA domain exists"),
    "P-018": ("error", "memory regions reference existing domains"),
    "P-019": ("error", "memory regions with known bases do not overlap"),
    "P-020": ("error", "a transport's qualification is not higher than the pack's"),
    "P-021": ("error", "outside host simulation, a pack above illustrative has a base for every "
                       "region behind an inter-domain shm_ring link"),
    "P-022": ("error", "software domains with execution 'target' name a C compiler"),
    "P-023": ("warning", "rpmsg is a control channel and should not be offered for data"),
    "P-024": ("warning", "rpmsg max_payload_bytes above 496 needs non-default RPMsg buffers"),
    "P-025": ("error", "a link offers each transport at most once"),
    "P-026": ("error", "memory region ids are unique"),
    "P-027": ("error", "a domain's os fits its kind (linux: linux; rtos: freertos or zephyr; fpga: none)"),
    "P-028": ("error", "outside host simulation, an inter-domain shm_ring link has a memory region "
                       "shared by both domains"),
    "P-029": ("warning", "a memory region lists each sharing domain once and is shared by a software domain"),
    "P-030": ("warning", "the pack's soc_family has a template under packs/soc"),
    "P-031": ("warning", "the pack's domains fit the SoC family template (kind and cluster)"),
    "P-032": ("warning", "fpga.part is a real part string, not the placeholder"),
    "P-033": ("info", "qualification 'qualified' needs hardware evidence that this tool cannot check"),
    "P-034": ("error", "outside host simulation, a memory base is backed by an import record in the "
                       "hardware sidecar (no hand-typed addresses)"),
    # WINNF-TIME (time service): optional `timebases` section
    "P-040": ("error", "timebase ids are unique and readable_from names domains of the pack"),
    "P-041": ("error", "a pl_counter timebase needs an FPGA domain; a host_monotonic one only exists in host simulation"),
    # WINNF-XCVR (transceiver): optional `rf_frontends` section
    "P-042": ("error", "rf front-end ids are unique, name domains of the pack and give consistent ranges"),
    "P-043": ("error", "rf front-end values claim no more than the pack: 'measured' needs a qualified pack and "
                       "'host_model' a host-simulation pack"),
}


class PackError(Exception):
    """A problem the user can fix: bad argument, missing file, refused operation."""


class ImportFailure(PackError):
    """A vendor export could not be read safely."""


# ----------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rank(qualification: str) -> int:
    return QUALIFICATION_RANK[qualification]


def parse_base(base) -> int | None:
    if base is None:
        return None
    return int(base, 16)


def format_base(value: int) -> str:
    return f"0x{value:X}"


def boards_dir() -> Path:
    return packs_dir() / "boards"


def soc_dir() -> Path:
    return packs_dir() / "soc"


def is_host_pack(pack: dict) -> bool:
    return pack.get("soc_family") == HOST_FAMILY


def _safe_text(value, limit: int = 128) -> str:
    """Untrusted text from a vendor file, made safe to print and store."""
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value))
    return text[:limit]


def resolve_pack_ref(ref: str, pack_dirs: list[Path] | None = None) -> Path:
    """A pack given as a file path or as an id looked up in the pack directories."""
    candidate = Path(ref)
    if candidate.suffix == ".json" or os.sep in ref or (os.altsep and os.altsep in ref):
        if candidate.is_file():
            return candidate
        raise PackError(f"pack file '{ref}' not found")
    path = find_pack(ref, pack_dirs)
    if path is None:
        raise PackError(f"board pack '{ref}' not found (known: {', '.join(list_packs(pack_dirs)) or 'none'})")
    return path


def read_pack_file(path: Path) -> dict:
    try:
        pack = load_json(path)
    except (OSError, ValueError) as exc:
        raise PackError(f"cannot read pack {path}: {exc}") from exc
    if not isinstance(pack, dict):
        raise PackError(f"{path}: pack root must be an object")
    return pack


# ----------------------------------------------------------------------------------
# Writing packs in the house style (one domain, region and transport per line)
# ----------------------------------------------------------------------------------

def _inline(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))


def _format_domain(dom: dict) -> str:
    keys = list(dom)
    if keys and keys[-1] == "toolchain" and len(keys) > 1:
        head = ", ".join(f"{_inline(k)}: {_inline(dom[k])}" for k in keys[:-1])
        return f"    {{{head},\n     \"toolchain\": {_inline(dom['toolchain'])}}}"
    return f"    {_inline(dom)}"


def _format_link(link: dict) -> str:
    keys = list(link)
    if keys and keys[-1] == "transports" and isinstance(link["transports"], list) and link["transports"]:
        head = "".join(f"{_inline(k)}: {_inline(link[k])}, " for k in keys[:-1])
        body = ",\n".join(f"      {_inline(t)}" for t in link["transports"])
        return f"    {{{head}\"transports\": [\n{body}\n    ]}}"
    return f"    {_inline(link)}"


def format_pack(pack: dict) -> str:
    """Serialise a pack exactly in the layout of the first-party packs, so diffs stay small."""
    parts = []
    for key, value in pack.items():
        if key == "domains" and isinstance(value, list) and value:
            body = ",\n".join(_format_domain(d) for d in value)
            parts.append(f"  \"domains\": [\n{body}\n  ]")
        elif key in ("memory_regions", "timebases", "rf_frontends") and isinstance(value, list) and value:   # timebases: WINNF-TIME, rf_frontends: WINNF-XCVR
            body = ",\n".join(f"    {_inline(r)}" for r in value)
            parts.append(f"  {_inline(key)}: [\n{body}\n  ]")
        elif key == "links" and isinstance(value, list) and value:
            body = ",\n".join(_format_link(link) for link in value)
            parts.append(f"  \"links\": [\n{body}\n  ]")
        else:
            parts.append(f"  {_inline(key)}: {_inline(value)}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".wf-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------------------

def _pair(link: dict) -> tuple[str, str]:
    return tuple(sorted((link["a"], link["b"])))


def regions_for_pair(pack: dict, dom_a: str, dom_b: str) -> list[dict]:
    return [r for r in pack.get("memory_regions", []) if dom_a in r["shared_by"] and dom_b in r["shared_by"]]


def validate_pack(pack: dict, file_stem: str | None = None, soc_dirs: list[Path] | None = None) -> Diagnostics:
    """Schema plus semantic validation of one pack. Rule ids are stable (see RULES)."""
    diags = Diagnostics()
    if not isinstance(pack, dict):
        diags.error("P-003", "/", "pack root must be an object")
        return diags
    schema_diags = Diagnostics()
    validate_pack_schema(pack, schema_diags)
    for d in schema_diags.items:
        diags.error("P-001", d.path, d.message)
    if diags.has_errors:
        return diags   # the semantic rules assume a schema-valid document

    if file_stem is not None and pack["id"] != file_stem:
        diags.error("P-002", "/id", f"pack id '{pack['id']}' does not match file name '{file_stem}.json'",
                    "rename the file or the id; the compiler finds packs by <id>.json")

    pack_q = pack["qualification"]
    host = is_host_pack(pack)

    # --- domains ----------------------------------------------------------------
    domains: dict[str, dict] = {}
    for i, dom in enumerate(pack["domains"]):
        dpath = f"/domains/{i}"
        if dom["id"] in domains:
            diags.error("P-010", dpath, f"duplicate domain id '{dom['id']}'")
            continue
        domains[dom["id"]] = dom
        if dom["os"] not in OS_FOR_KIND[dom["kind"]]:
            diags.error("P-027", dpath, f"domain '{dom['id']}' is {dom['kind']} but its os is '{dom['os']}'",
                        f"expected one of: {', '.join(OS_FOR_KIND[dom['kind']])}")
        if dom["kind"] in SOFTWARE_KINDS and dom.get("execution", "target") == "target" \
                and not dom.get("toolchain", {}).get("cc"):
            diags.error("P-022", dpath, f"software domain '{dom['id']}' runs on the target but names no "
                                         "C compiler", "set toolchain.cc, for example aarch64-linux-gnu-gcc")
    fpga_domains = [d for d in domains.values() if d["kind"] == "fpga"]

    # --- fpga section -----------------------------------------------------------
    if fpga_domains and "fpga" not in pack:
        diags.error("P-017", "/", "the pack has an FPGA domain but no 'fpga' section",
                    "add fpga: {part, clock_hz, axi_lite_addr_bits, axi_stream_data_bits}")
    if "fpga" in pack and not fpga_domains:
        diags.error("P-017", "/fpga", "the pack has an 'fpga' section but no domain of kind fpga")
    if "fpga" in pack and pack["fpga"].get("part") == PART_PLACEHOLDER:
        diags.warning("P-032", "/fpga/part", "fpga.part is the placeholder 'UNSPECIFIED'",
                      "set the part with `wf pack import --hwh/--xsa` or edit the pack")

    # --- memory regions ---------------------------------------------------------
    region_ids: set[str] = set()
    spans = []
    for i, region in enumerate(pack.get("memory_regions", [])):
        rpath = f"/memory_regions/{i}"
        if region["id"] in region_ids:
            diags.error("P-026", rpath, f"duplicate memory region id '{region['id']}'")
        region_ids.add(region["id"])
        for dom_id in region["shared_by"]:
            if dom_id not in domains:
                diags.error("P-018", f"{rpath}/shared_by", f"memory region '{region['id']}' is shared by "
                                                           f"unknown domain '{dom_id}'")
        if len(set(region["shared_by"])) != len(region["shared_by"]):
            diags.warning("P-029", f"{rpath}/shared_by", f"memory region '{region['id']}' lists a domain twice")
        if not any(domains.get(d, {}).get("kind") in SOFTWARE_KINDS for d in region["shared_by"]):
            diags.warning("P-029", f"{rpath}/shared_by", f"memory region '{region['id']}' is not shared by any "
                                                         "software domain")
        base = parse_base(region.get("base"))
        if base is not None:
            spans.append((base, base + region["size_bytes"], region["id"], rpath))
    spans.sort()
    for (lo_a, hi_a, id_a, _), (lo_b, hi_b, id_b, path_b) in zip(spans, spans[1:]):
        if lo_b < hi_a:
            diags.error("P-019", path_b, f"memory regions '{id_a}' [{format_base(lo_a)}, {format_base(hi_a)}) and "
                                         f"'{id_b}' [{format_base(lo_b)}, {format_base(hi_b)}) overlap")

    # --- links ------------------------------------------------------------------
    seen_pairs: dict[tuple[str, str], int] = {}
    self_in_process: set[str] = set()
    for i, link in enumerate(pack["links"]):
        lpath = f"/links/{i}"
        missing = [end for end in (link["a"], link["b"]) if end not in domains]
        for end in dict.fromkeys(missing):
            diags.error("P-011", lpath, f"link endpoint '{end}' is not a domain of this pack",
                        f"domains: {', '.join(domains)}")
        pair = _pair(link)
        if pair in seen_pairs:
            diags.error("P-012", lpath, f"domain pair '{pair[0]}' - '{pair[1]}' already has a link "
                                        f"(/links/{seen_pairs[pair]})", "merge the transports into one link")
        else:
            seen_pairs[pair] = i
        transport_ids = [t["id"] for t in link["transports"]]
        for tid in sorted({t for t in transport_ids if transport_ids.count(t) > 1}):
            diags.error("P-025", f"{lpath}/transports", f"transport '{tid}' is offered more than once on this link")
        if missing:
            continue
        dom_a, dom_b = domains[link["a"]], domains[link["b"]]
        self_link = link["a"] == link["b"]
        kinds = sorted((dom_a["kind"], dom_b["kind"]))
        fpga_ends = kinds.count("fpga")
        for ti, transport in enumerate(link["transports"]):
            tpath = f"{lpath}/transports/{ti}"
            tid = transport["id"]
            if tid in IN_PROCESS_TRANSPORTS:
                if not self_link:
                    diags.error("P-014", tpath, f"in-process transport '{tid}' is offered between different "
                                                f"domains '{link['a']}' and '{link['b']}'")
                elif dom_a["kind"] in SOFTWARE_KINDS:
                    self_in_process.add(link["a"])
            if tid == "axi_lite" and fpga_ends != 1:
                diags.error("P-015", tpath, f"axi_lite needs exactly one FPGA endpoint; link "
                                            f"'{link['a']}' - '{link['b']}' has {fpga_ends}")
            if tid == "axi_stream" and fpga_ends == 0:
                diags.error("P-015", tpath, f"axi_stream needs an FPGA endpoint; link "
                                            f"'{link['a']}' - '{link['b']}' has none")
            if tid == "rpmsg":
                if kinds != ["linux", "rtos"]:
                    diags.error("P-016", tpath, f"rpmsg links a linux domain and an rtos domain; link "
                                                f"'{link['a']}' - '{link['b']}' is {kinds[0]} to {kinds[1]}")
                if "data" in transport["classes"]:
                    diags.warning("P-023", tpath, "rpmsg is offered for the data class; its latency varies "
                                                  "too much for data links", "offer shm_ring for data")
                if transport.get("max_payload_bytes", 0) > RPMSG_DEFAULT_MAX_PAYLOAD:
                    diags.warning("P-024", tpath,
                                  f"rpmsg max_payload_bytes {transport['max_payload_bytes']} exceeds "
                                  f"{RPMSG_DEFAULT_MAX_PAYLOAD}, the payload of a default 512-byte RPMsg buffer")
            if rank(transport["qualification"]) > rank(pack_q):
                diags.error("P-020", tpath, f"transport '{tid}' claims '{transport['qualification']}' but the "
                                            f"pack is only '{pack_q}'")
            if tid == "shm_ring" and not self_link and not host:
                shared = regions_for_pair(pack, link["a"], link["b"])
                if not shared:
                    diags.error("P-028", tpath, f"shm_ring between '{link['a']}' and '{link['b']}' has no memory "
                                                "region shared by both domains",
                                "add a memory_regions entry with both domains in shared_by")
                elif pack_q != "illustrative":
                    for region in shared:
                        if region.get("base") is None:
                            diags.error("P-021", tpath,
                                        f"pack is '{pack_q}' but memory region '{region['id']}' behind the "
                                        f"shm_ring link '{link['a']}' - '{link['b']}' has no base address",
                                        "import the base with `wf pack import --dts ... --region "
                                        f"{region['id']}=<node>`; never type an address by hand")
    for dom in domains.values():
        if dom["kind"] in SOFTWARE_KINDS and dom["id"] not in self_in_process:
            diags.error("P-013", "/links", f"software domain '{dom['id']}' has no self link offering an "
                                           "in-process transport (direct or local_queue)",
                        f"add a link a='{dom['id']}' b='{dom['id']}' with local_queue")

    # --- timebases (WINNF-TIME) ---------------------------------------------------
    _check_timebases(pack, domains, host, diags)
    _check_rf_frontends(pack, domains, host, diags)   # WINNF-XCVR

    # --- SoC family -------------------------------------------------------------
    template = None
    try:
        template = load_family(pack["soc_family"], soc_dirs)
    except PackError as exc:
        if find_family(pack["soc_family"], soc_dirs) is None:
            diags.warning("P-030", "/soc_family", f"no SoC family template '{pack['soc_family']}' under packs/soc; "
                                                  "family conformance was not checked")
        else:
            diags.warning("P-030", "/soc_family", f"SoC family template '{pack['soc_family']}' is unusable: {exc}")
    if template is not None:
        allowed = {(d["kind"], d.get("cluster")) for d in template["domains"]}
        allowed |= {("baremetal", c) for k, c in allowed if k == "rtos"}   # BAREMETAL: an RTOS core may run bare metal
        for i, dom in enumerate(pack["domains"]):
            if (dom["kind"], dom.get("cluster")) not in allowed:
                diags.warning("P-031", f"/domains/{i}",
                              f"domain '{dom['id']}' ({dom['kind']}, cluster {dom.get('cluster')!r}) is not part "
                              f"of SoC family '{pack['soc_family']}'",
                              "family clusters: " + ", ".join(f"{k}/{c}" for k, c in sorted(allowed, key=str)))
    if pack_q == "qualified":
        diags.info("P-033", "/qualification", "'qualified' needs hardware-in-the-loop evidence; this tool "
                                              "cannot produce or check it")
    return diags


def _check_timebases(pack: dict, domains: dict, host: bool, diags: Diagnostics) -> None:
    """P-040/P-041 (WINNF-TIME): the optional `timebases` section."""
    seen: set[str] = set()
    for i, tb in enumerate(pack.get("timebases", [])):
        tpath = f"/timebases/{i}"
        if tb["id"] in seen:
            diags.error("P-040", tpath, f"duplicate timebase id '{tb['id']}'")
        seen.add(tb["id"])
        for dom_id in tb["readable_from"]:
            if dom_id not in domains:
                diags.error("P-040", f"{tpath}/readable_from", f"timebase '{tb['id']}' is readable from unknown "
                                                               f"domain '{dom_id}'", f"domains: {', '.join(domains)}")
        if tb["source"] == "pl_counter" and not any(d["kind"] == "fpga" for d in domains.values()):
            diags.error("P-041", f"{tpath}/source", f"timebase '{tb['id']}' is a pl_counter but the pack has no "
                                                    "FPGA domain")
        if tb["source"] == "host_monotonic" and not host:
            diags.error("P-041", f"{tpath}/source", f"timebase '{tb['id']}' is host_monotonic but the pack is not "
                                                    "a host-simulation pack", "use pl_counter or soc_system_counter")


def _check_rf_frontends(pack: dict, domains: dict, host: bool, diags: Diagnostics) -> None:
    """P-042/P-043 (WINNF-XCVR): the optional `rf_frontends` section."""
    seen: set[str] = set()
    for i, fe in enumerate(pack.get("rf_frontends", [])):
        fpath = f"/rf_frontends/{i}"
        if fe["id"] in seen:
            diags.error("P-042", fpath, f"duplicate rf front-end id '{fe['id']}'")
        seen.add(fe["id"])
        for key in ("control_domain", "stream_domain"):
            if key in fe and fe[key] not in domains:
                diags.error("P-042", f"{fpath}/{key}", f"rf front end '{fe['id']}' names unknown domain '{fe[key]}'",
                            f"domains: {', '.join(domains)}")
        for low, high in (("min_carrier_hz", "max_carrier_hz"), ("min_gain_mdb", "max_gain_mdb")):
            if fe.get(low) is not None and fe.get(high) is not None and fe[low] > fe[high]:
                diags.error("P-042", f"{fpath}/{low}", f"rf front end '{fe['id']}': {low} is above {high}")
        if fe["values"] == "measured" and pack.get("qualification") != "qualified":
            diags.error("P-043", f"{fpath}/values", f"rf front end '{fe['id']}' claims measured values in a "
                                                    f"'{pack.get('qualification')}' pack",
                        "use 'nominal' (data sheet class) or 'imported' until hardware evidence exists")
        if (fe["values"] == "host_model" or fe["control_path"] == "host_loopback_model") and not host:
            diags.error("P-043", f"{fpath}/values", f"rf front end '{fe['id']}' is a host model but the pack is not "
                                                    "a host-simulation pack")


def _check_import_records(pack: dict, pack_path: Path, diags: Diagnostics) -> None:
    """P-034: every non-null memory base must match a reserved-memory node recorded by `wf pack import`."""
    based = [(i, r) for i, r in enumerate(pack.get("memory_regions", [])) if r.get("base") is not None]
    if not based or is_host_pack(pack):
        return
    try:
        sidecar = load_sidecar(pack_path) or {}
    except PackError as exc:
        sidecar = {}
        diags.error("P-034", "/memory_regions", str(exc))
    tree = sidecar.get("device_tree") if isinstance(sidecar.get("device_tree"), dict) else {}
    bindings = tree.get("bindings") if isinstance(tree.get("bindings"), dict) else {}
    nodes = [n for n in tree.get("reserved_memory", []) if isinstance(n, dict)] \
        if isinstance(tree.get("reserved_memory"), list) else []
    for i, region in based:
        backed = False
        try:
            node = next((n for n in nodes if n.get("node") == bindings.get(region["id"])), None)
            ranges = node["ranges"] if node else []
            backed = (len(ranges) == 1 and int(ranges[0]["base"], 16) == int(region["base"], 16)
                      and ranges[0]["size_bytes"] == region["size_bytes"])
        except (KeyError, TypeError, ValueError):
            backed = False
        if not backed:
            diags.error("P-034", f"/memory_regions/{i}/base",
                        f"memory region '{region['id']}' has base {region['base']} but no import record in "
                        f"{sidecar_path(pack_path)} backs it",
                        "set the base to null, or import it: wf pack import "
                        f"{pack['id']} --dts FILE --region {region['id']}=<node> --write")


def validate_pack_file(path: Path, soc_dirs: list[Path] | None = None) -> tuple[dict | None, Diagnostics]:
    """Validate a pack file, including the rules about the file itself and its hardware sidecar."""
    try:
        pack = read_pack_file(path)
    except PackError as exc:
        diags = Diagnostics()
        diags.error("P-003", str(path), str(exc))
        return None, diags
    diags = validate_pack(pack, file_stem=Path(path).stem, soc_dirs=soc_dirs)
    if not any(d.rule_id == "P-001" for d in diags.items):
        _check_import_records(pack, Path(path), diags)
    return pack, diags


# ----------------------------------------------------------------------------------
# Describing packs
# ----------------------------------------------------------------------------------

def sidecar_path(pack_path: Path) -> Path:
    """Imported facts the pack schema has no field for live in <pack dir>/hw/<id>.hw.json.

    The file is kept out of the pack directory itself because the compiler lists every
    *.json there as a board pack.
    """
    pack_path = Path(pack_path)
    return pack_path.parent / "hw" / f"{pack_path.stem}.hw.json"


def load_sidecar(pack_path: Path) -> dict | None:
    path = sidecar_path(pack_path)
    if not path.is_file():
        return None
    try:
        data = load_json(path)
    except (OSError, ValueError) as exc:
        raise PackError(f"cannot read hardware sidecar {path}: {exc}") from exc
    return data if isinstance(data, dict) else None


def describe_pack(pack: dict, pack_path: Path | None = None) -> dict:
    """A JSON-serialisable description used by `wf pack show`."""
    links = []
    for link in pack["links"]:
        links.append({"a": link["a"], "b": link["b"], "transports": [
            {"id": t["id"], "classes": list(t["classes"]), "qualification": t["qualification"],
             "max_payload_bytes": t.get("max_payload_bytes"), "implementation": t.get("implementation"),
             "scope": t.get("scope")} for t in link["transports"]]})
    info = {
        "id": pack["id"], "name": pack["name"], "description": pack.get("description", ""),
        "soc_family": pack["soc_family"], "qualification": pack["qualification"],
        "provenance": pack.get("provenance", ""),
        "domains": [{"id": d["id"], "kind": d["kind"], "os": d["os"], "cluster": d.get("cluster"),
                     "arch": d.get("arch"), "cores": d.get("cores"), "execution": d.get("execution", "target"),
                     "toolchain": d.get("toolchain", {})} for d in pack["domains"]],
        "links": links,
        "memory_regions": [{"id": r["id"], "size_bytes": r["size_bytes"], "base": r.get("base"),
                            "cache_policy": r.get("cache_policy"), "shared_by": list(r["shared_by"])}
                           for r in pack.get("memory_regions", [])],
        "fpga": pack.get("fpga"),
        "file": str(pack_path) if pack_path else None,
        "hardware_sidecar": None,
    }
    if pack_path is not None:
        sidecar = load_sidecar(pack_path)
        if sidecar is not None:
            info["hardware_sidecar"] = {"file": str(sidecar_path(pack_path)), **sidecar}
    return info


def list_pack_summaries(pack_dirs: list[Path] | None = None, soc_dirs: list[Path] | None = None) -> list[dict]:
    rows = []
    for pack_id in list_packs(pack_dirs):
        path = find_pack(pack_id, pack_dirs)
        pack, diags = validate_pack_file(path, soc_dirs)
        errors = sum(1 for d in diags.items if d.severity == "error")
        warnings = sum(1 for d in diags.items if d.severity == "warning")
        usable = pack is not None and not any(d.rule_id in ("P-001", "P-003") for d in diags.items)
        rows.append({
            "id": pack_id, "file": str(path), "valid": errors == 0, "errors": errors, "warnings": warnings,
            "name": pack.get("name", "") if usable else "",
            "soc_family": pack.get("soc_family", "") if usable else "",
            "qualification": pack.get("qualification", "") if usable else "",
            "domains": [f"{d['id']}:{d['kind']}/{d['os']}" for d in pack["domains"]] if usable else [],
        })
    return rows


# ----------------------------------------------------------------------------------
# SoC family templates
# ----------------------------------------------------------------------------------

def _soc_search_dirs(soc_dirs: list[Path] | None) -> list[Path]:
    return [*(Path(p) for p in (soc_dirs or [])), soc_dir()]


def family_schema() -> dict:
    return load_json(soc_dir() / "schema" / "soc-family.schema.json")


def find_family(family: str, soc_dirs: list[Path] | None = None) -> Path | None:
    if not ID_PATTERN.match(family or ""):
        return None
    for base in _soc_search_dirs(soc_dirs):
        candidate = base / f"{family}.json"
        if candidate.is_file():
            return candidate
    return None


def list_families(soc_dirs: list[Path] | None = None) -> list[str]:
    found = set()
    for base in _soc_search_dirs(soc_dirs):
        if base.is_dir():
            found.update(p.stem for p in base.glob("*.json"))
    return sorted(found)


def load_family(family: str, soc_dirs: list[Path] | None = None) -> dict:
    path = find_family(family, soc_dirs)
    if path is None:
        raise PackError(f"SoC family template '{family}' not found "
                        f"(known: {', '.join(list_families(soc_dirs)) or 'none'})")
    try:
        template = load_json(path)
    except (OSError, ValueError) as exc:
        raise PackError(f"cannot read SoC family template {path}: {exc}") from exc
    try:
        schema = family_schema()
    except (OSError, ValueError) as exc:
        raise PackError(f"cannot read the SoC family template schema: {exc}") from exc
    if not isinstance(template, dict):
        raise PackError(f"SoC family template {path}: root must be an object")
    errors = sorted(Draft202012Validator(schema).iter_errors(template),
                    key=lambda e: (list(map(str, e.absolute_path)), e.message))
    if errors:
        first = errors[0]
        where = "/" + "/".join(str(p) for p in first.absolute_path)
        raise PackError(f"SoC family template {path} is invalid at {where}: {first.message[:200]}")
    if template["family"] != family:
        raise PackError(f"SoC family template {path} declares family '{template['family']}'")
    return template


def family_digest(family: str, soc_dirs: list[Path] | None = None) -> str:
    return sha256_bytes(find_family(family, soc_dirs).read_bytes())


def device_of_part(part: str) -> str:
    """'xczu9eg-ffvb1156-2-e' -> 'xczu9eg'."""
    return part.split("-")[0].lower()


def scaffold_pack(board_id: str, family: str, name: str, part: str | None = None,
                  description: str | None = None, toolchains: dict[str, str] | None = None,
                  soc_dirs: list[Path] | None = None) -> dict:
    """Build an illustrative pack from a SoC family template. No address is ever filled in."""
    if not ID_PATTERN.match(board_id or ""):
        raise PackError(f"board id '{board_id}' must match {ID_PATTERN.pattern}")
    if not name or len(name) > 200:
        raise PackError("--name is required and at most 200 characters")
    if part is not None and not PART_PATTERN.match(part):
        raise PackError(f"part '{part}' is not a plausible part string")
    template = load_family(family, soc_dirs)
    has_fpga = any(d["kind"] == "fpga" for d in template["domains"])
    fpga_defaults = dict(template.get("fpga", {}))
    default_part = fpga_defaults.pop("default_part", None)
    if part is not None and not has_fpga:
        raise PackError(f"SoC family '{family}' has no FPGA domain; --part does not apply")
    effective_part = part or default_part or PART_PLACEHOLDER

    toolchains = dict(toolchains or {})
    domains = []
    for tdom in template["domains"]:
        dom = copy.deepcopy(tdom)
        if dom["kind"] == "fpga" and "arch" not in dom:
            dom["arch"] = device_of_part(effective_part) if effective_part != PART_PLACEHOLDER else "unspecified"
        ordered = {k: dom[k] for k in ("id", "kind", "os", "cluster", "arch", "cores", "execution") if k in dom}
        toolchain = dict(dom.get("toolchain", {}))
        if dom["id"] in toolchains:
            if dom["kind"] == "fpga":
                raise PackError(f"domain '{dom['id']}' is an FPGA domain and has no C toolchain")
            cc, _, cxx = toolchains.pop(dom["id"]).partition(",")
            toolchain["cc"] = cc
            if cxx:
                toolchain["cxx"] = cxx
            else:
                toolchain.pop("cxx", None)
        if "toolchain" in dom or toolchain:
            ordered["toolchain"] = {k: toolchain[k] for k in ("cc", "cxx", "cflags", "runner") if k in toolchain}
        domains.append(ordered)
    if toolchains:
        raise PackError(f"--toolchain names unknown domain(s): {', '.join(sorted(toolchains))}")

    regions = [{"id": r["id"], "size_bytes": r["size_bytes"], "base": None,
                **({"cache_policy": r["cache_policy"]} if "cache_policy" in r else {}),
                "shared_by": list(r["shared_by"])} for r in template.get("memory_regions", [])]
    links = []
    for tlink in template["links"]:
        transports = []
        for t in tlink["transports"]:
            entry = {"id": t["id"], "classes": list(t["classes"]), "qualification": "illustrative"}
            for key in ("max_payload_bytes", "implementation", "scope"):
                if key in t:
                    entry[key] = t[key]
            transports.append(entry)
        links.append({"a": tlink["a"], "b": tlink["b"], "transports": transports})

    if part:
        part_note = "FPGA part string given on the command line, not imported."
    elif has_fpga and effective_part == PART_PLACEHOLDER:
        part_note = "FPGA part is a placeholder."
    else:
        part_note = ""
    provenance = (f"Scaffolded by `wf pack new` from SoC family template '{family}' "
                  f"(sha256 {family_digest(family, soc_dirs)[:16]}). No XSA, hardware handoff or device tree "
                  f"imported; memory bases are null. {part_note}").strip()
    pack = {
        "pack_version": "0.1.0",
        "id": board_id,
        "name": name,
        "description": description or (
            f"Illustrative pack scaffolded from the '{family}' SoC family template: domain structure and "
            "link classes only. Memory bases are null because no hardware export has been imported; "
            "nothing here has run on a board."),
        "soc_family": family,
        "qualification": "illustrative",
        "provenance": provenance,
        "domains": domains,
    }
    if regions:
        pack["memory_regions"] = regions
    pack["links"] = links
    if has_fpga:
        pack["fpga"] = {"part": effective_part, **fpga_defaults}
    diags = validate_pack(pack, file_stem=board_id, soc_dirs=soc_dirs)
    if diags.has_errors:
        first = next(d for d in diags.items if d.severity == "error")
        raise PackError(f"SoC family template '{family}' does not produce a valid pack: {first.format()}")
    return pack


def create_pack(board_id: str, family: str, name: str, part: str | None = None, out_dir: Path | None = None,
                description: str | None = None, toolchains: dict[str, str] | None = None,
                soc_dirs: list[Path] | None = None) -> tuple[Path, dict]:
    """Scaffold a pack and write it to <out_dir>/<id>.json. Never overwrites."""
    pack = scaffold_pack(board_id, family, name, part, description, toolchains, soc_dirs)
    target = Path(out_dir) if out_dir else boards_dir()
    path = target / f"{board_id}.json"
    target.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(format_pack(pack))
    except FileExistsError as exc:
        raise PackError(f"{path} already exists; `wf pack new` never overwrites a pack") from exc
    return path, pack


# ----------------------------------------------------------------------------------
# Importer: hardware handoff (.hwh) and XSA archive
# ----------------------------------------------------------------------------------

MAX_HWH_BYTES = 64 * 1024 * 1024
MAX_XSA_MEMBERS = 20000
MAX_XML_DEPTH = 64
MAX_ADDRESS_MAP_ENTRIES = 4096
MAX_DTS_BYTES = 8 * 1024 * 1024


def _parse_int(text: str, what: str) -> int:
    try:
        value = int(str(text).strip(), 0)
    except ValueError as exc:
        raise ImportFailure(f"{what}: '{_safe_text(text, 40)}' is not a number") from exc
    if value < 0 or value >= 1 << 64:
        raise ImportFailure(f"{what}: {value} is outside the 64-bit address range")
    return value


def _strict_expat_parser():
    """An expat parser that refuses any DTD: no entity declarations, no external entities."""
    parser = expat.ParserCreate()

    def refuse(*_args):
        raise ImportFailure("XML with a DOCTYPE or entity declaration is refused "
                            "(a hardware handoff file has none)")

    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.UnparsedEntityDeclHandler = refuse
    parser.ExternalEntityRefHandler = refuse
    parser.NotationDeclHandler = refuse
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    return parser


def parse_hwh(data: bytes) -> dict:
    """Read device facts and the processor address map from a hardware handoff XML.

    Expected structure (as documented for Vivado hardware handoff files):
      <EDKSYSTEM VIVADOVERSION=...>
        <SYSTEMINFO ARCH= BOARD= DEVICE= NAME= PACKAGE= SPEEDGRADE=/>
        <MODULES>
          <MODULE INSTANCE= MODCLASS="PROCESSOR" MODTYPE= ...>
            <MEMORYMAP>
              <MEMRANGE INSTANCE= BASEVALUE= HIGHVALUE= MASTERBUSINTERFACE= SLAVEBUSINTERFACE= MEMTYPE= .../>
    """
    if len(data) > MAX_HWH_BYTES:
        raise ImportFailure(f"hardware handoff is larger than {MAX_HWH_BYTES} bytes")
    parser = _strict_expat_parser()
    state = {"root": None, "sysinfo": {}, "ranges": [], "fallback": [], "processors": []}
    stack: list[tuple[str, dict]] = []

    def start(name, attrs):
        if len(stack) >= MAX_XML_DEPTH:
            raise ImportFailure(f"XML nesting deeper than {MAX_XML_DEPTH}")
        if not stack:
            state["root"] = (name, dict(attrs))
        stack.append((name, attrs))
        if name == "SYSTEMINFO" and not state["sysinfo"]:
            state["sysinfo"] = dict(attrs)
        elif name == "MODULE" and attrs.get("MODCLASS", "").upper() == "PROCESSOR":
            state["processors"].append(_safe_text(attrs.get("INSTANCE", "")))
        elif name == "MEMRANGE":
            module = next((a for n, a in reversed(stack) if n == "MODULE"), None)
            in_map = any(n == "MEMORYMAP" for n, _ in stack)
            if module is None or not in_map:
                return
            if len(state["ranges"]) + len(state["fallback"]) >= MAX_ADDRESS_MAP_ENTRIES:
                raise ImportFailure(f"more than {MAX_ADDRESS_MAP_ENTRIES} MEMRANGE elements")
            instance = attrs.get("INSTANCE", "")
            if "BASEVALUE" not in attrs or "HIGHVALUE" not in attrs or not instance:
                raise ImportFailure("MEMRANGE without INSTANCE, BASEVALUE or HIGHVALUE")
            base = _parse_int(attrs["BASEVALUE"], f"MEMRANGE {_safe_text(instance, 40)} BASEVALUE")
            high = _parse_int(attrs["HIGHVALUE"], f"MEMRANGE {_safe_text(instance, 40)} HIGHVALUE")
            if high < base:
                raise ImportFailure(f"MEMRANGE {_safe_text(instance, 40)}: HIGHVALUE is below BASEVALUE")
            entry = {
                "instance": _safe_text(instance),
                "base": format_base(base),
                "high": format_base(high),
                "size_bytes": high - base + 1,
                "master_bus_interface": _safe_text(attrs.get("MASTERBUSINTERFACE", "")),
                "slave_bus_interface": _safe_text(attrs.get("SLAVEBUSINTERFACE", "")),
                "mem_type": _safe_text(attrs.get("MEMTYPE", "")),
                "address_block": _safe_text(attrs.get("ADDRESSBLOCK", "")),
                "processor": _safe_text(module.get("INSTANCE", "")),
            }
            is_processor = module.get("MODCLASS", "").upper() == "PROCESSOR"
            state["ranges" if is_processor else "fallback"].append(entry)

    def end(_name):
        stack.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ImportFailure(f"hardware handoff is not well-formed XML: {exc}") from exc
    if state["root"] is None or state["root"][0] != "EDKSYSTEM":
        found = state["root"][0] if state["root"] else "nothing"
        raise ImportFailure(f"not a hardware handoff file: root element is {_safe_text(found, 40)}, "
                            "expected EDKSYSTEM")

    notes = []
    ranges = state["ranges"]
    if not ranges and state["fallback"]:
        ranges = state["fallback"]
        notes.append("no MODULE with MODCLASS=PROCESSOR carries a memory map; ranges of other modules are listed")
    ranges = sorted(ranges, key=lambda r: (r["processor"], int(r["base"], 16), r["instance"],
                                           r["master_bus_interface"]))
    info = state["sysinfo"]
    device = _safe_text(info.get("DEVICE", ""), 32).lower()
    package = _safe_text(info.get("PACKAGE", ""), 32).lower()
    speed = _safe_text(info.get("SPEEDGRADE", ""), 8).lower()
    part = None
    if device and package and speed:
        candidate = f"{device}-{package}{speed if speed.startswith('-') else '-' + speed}"
        if PART_PATTERN.match(candidate):
            part = candidate
        else:
            notes.append("DEVICE, PACKAGE and SPEEDGRADE do not form a plausible part string; part not set")
    else:
        notes.append("SYSTEMINFO lacks DEVICE, PACKAGE or SPEEDGRADE; part not derived")
    return {
        "design": _safe_text(info.get("NAME", "")),
        "arch": _safe_text(info.get("ARCH", "")),
        "board": _safe_text(info.get("BOARD", "")),
        "device": device, "package": package, "speed_grade": speed, "part": part,
        "tool_version": _safe_text(state["root"][1].get("VIVADOVERSION", "")),
        "processors": sorted(set(state["processors"])),
        "address_map": ranges,
        "notes": notes,
    }


def _unsafe_member(name: str) -> bool:
    posix = PurePosixPath(name.replace("\\", "/"))
    return (name.startswith(("/", "\\")) or posix.is_absolute() or ".." in posix.parts
            or re.match(r"^[A-Za-z]:", name) is not None or "\x00" in name)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    if info.file_size > limit:
        raise ImportFailure(f"archive member '{_safe_text(info.filename)}' declares {info.file_size} bytes, "
                            f"above the limit of {limit}")
    with archive.open(info) as handle:
        data = handle.read(limit + 1)   # bounded even when the header lies about the size
    if len(data) > limit:
        raise ImportFailure(f"archive member '{_safe_text(info.filename)}' expands beyond the limit of {limit} bytes")
    return data


def extract_hwh_from_xsa(xsa_path: Path, member: str | None = None) -> tuple[str, bytes]:
    """Pick the hardware handoff out of an XSA (a zip archive) without writing anything to disk.

    Members are read into memory only. Names that could escape an extraction directory
    (absolute paths, '..', drive letters) are refused all the same, so a hostile archive
    is rejected rather than half-used.
    """
    try:
        archive = zipfile.ZipFile(xsa_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ImportFailure(f"cannot open {xsa_path} as an XSA (zip) archive: {exc}") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_XSA_MEMBERS:
            raise ImportFailure(f"archive has more than {MAX_XSA_MEMBERS} members")
        hwh = [i for i in infos if not i.is_dir() and i.filename.lower().endswith(".hwh")]
        for info in hwh:
            if _unsafe_member(info.filename):
                raise ImportFailure(f"archive member '{_safe_text(info.filename)}' has an unsafe path "
                                    "(absolute or containing '..'); archive refused")
        if not hwh:
            raise ImportFailure("the archive contains no .hwh hardware handoff file")
        chosen = None
        if member is not None:
            chosen = next((i for i in hwh if i.filename == member), None)
            if chosen is None:
                raise ImportFailure(f"no .hwh member named '{member}' "
                                    f"(found: {', '.join(_safe_text(i.filename) for i in hwh)})")
        elif len(hwh) == 1:
            chosen = hwh[0]
        else:
            default = _default_bd_from_sysdef(archive, infos)
            chosen = next((i for i in hwh if PurePosixPath(i.filename).name == default), None) if default else None
            if chosen is None:
                raise ImportFailure("the archive has several .hwh files; name one with --hwh-member: "
                                    + ", ".join(_safe_text(i.filename) for i in hwh))
        try:
            return chosen.filename, _read_member(archive, chosen, MAX_HWH_BYTES)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as exc:
            raise ImportFailure(f"cannot read archive member '{_safe_text(chosen.filename)}': {exc}") from exc


def _default_bd_from_sysdef(archive: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> str | None:
    """sysdef.xml names the top block design: <File Type="HW_HANDOFF" Name=... BD_TYPE="DEFAULT_BD"/>."""
    sysdef = next((i for i in infos if i.filename == "sysdef.xml"), None)
    if sysdef is None:
        return None
    try:
        data = _read_member(archive, sysdef, 1024 * 1024)
    except (ImportFailure, zipfile.BadZipFile, RuntimeError, OSError):
        return None
    found: list[str] = []
    parser = _strict_expat_parser()

    def start(name, attrs):
        if name == "File" and attrs.get("Type") == "HW_HANDOFF" and attrs.get("BD_TYPE") == "DEFAULT_BD":
            found.append(attrs.get("Name", ""))

    parser.StartElementHandler = start
    try:
        parser.Parse(data, True)
    except (expat.ExpatError, ImportFailure):
        return None
    return found[0] if len(found) == 1 else None


# ----------------------------------------------------------------------------------
# Importer: device tree source (reserved-memory and memory nodes only)
# ----------------------------------------------------------------------------------

class DtsError(ImportFailure):
    pass


class DtsNode:
    __slots__ = ("name", "labels", "props", "children")

    def __init__(self, name: str):
        self.name = name
        self.labels: list[str] = []
        self.props: dict[str, list] = {}
        self.children: dict[str, "DtsNode"] = {}

    def merge(self, other: "DtsNode") -> None:
        for label in other.labels:
            if label not in self.labels:
                self.labels.append(label)
        self.props.update(other.props)
        for name, child in other.children.items():
            if name in self.children:
                self.children[name].merge(child)
            else:
                self.children[name] = child


_DTS_LABEL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*:")
_DTS_NAME = re.compile(r"[A-Za-z0-9,._+?#@\-]+")
_DTS_DIRECTIVE = re.compile(r"/[a-z0-9\-]+/")
_DTS_NUMBER = re.compile(r"(0[xX][0-9A-Fa-f]+|[0-9]+)[uUlL]*")
_DTS_PREPROCESSOR = re.compile(
    r"^[ \t]*#[ \t]*(include|define|undef|ifdef|ifndef|if|elif|else|endif|pragma|error|warning)\b[^\n]*$",
    re.MULTILINE)
_DTS_LINEMARKER = re.compile(r"^[ \t]*#[ \t]+[0-9]+[ \t]+\"[^\n]*$", re.MULTILINE)
MAX_DTS_DEPTH = 64
MAX_DTS_NODES = 200000


def _dts_strip_comments(text: str) -> str:
    """Remove /* */ and // comments, keeping strings and line numbers intact."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise DtsError(f"line {text.count(chr(10), 0, i) + 1}: unterminated /* comment")
            out.append(" " + "\n" * text.count("\n", i, j))
            i = j + 2
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


class _DtsParser:
    def __init__(self, text: str):
        self.warnings: list[str] = []
        text = _dts_strip_comments(text)
        text = _DTS_LINEMARKER.sub("", text)
        if _DTS_PREPROCESSOR.search(text):
            self.warnings.append("C preprocessor directives were ignored; included files and macros are not "
                                 "resolved (import the preprocessed or decompiled device tree instead)")
            text = _DTS_PREPROCESSOR.sub("", text)
        self.text = text
        self.pos = 0
        self.nodes = 0
        self.root = DtsNode("/")
        self.pending: list[tuple[str, DtsNode, int]] = []   # &label { ... } blocks
        self.deleted_refs: list[str] = []

    # -- low level ---------------------------------------------------------------
    def line(self, pos: int | None = None) -> int:
        return self.text.count("\n", 0, self.pos if pos is None else pos) + 1

    def fail(self, message: str) -> "DtsError":
        return DtsError(f"device tree line {self.line()}: {message}")

    def ws(self) -> None:
        n = len(self.text)
        while self.pos < n and self.text[self.pos].isspace():
            self.pos += 1

    def peek(self) -> str:
        self.ws()
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def expect(self, ch: str) -> None:
        if self.peek() != ch:
            got = self.text[self.pos:self.pos + 12].split("\n")[0] or "end of file"
            raise self.fail(f"expected '{ch}' but found '{_safe_text(got, 12)}'")
        self.pos += 1

    def match(self, pattern: re.Pattern) -> re.Match | None:
        self.ws()
        m = pattern.match(self.text, self.pos)
        if m:
            self.pos = m.end()
        return m

    def reference(self) -> str:
        """&label or &{/path}; the leading & is already consumed."""
        if self.text.startswith("{", self.pos):
            end = self.text.find("}", self.pos)
            if end < 0:
                raise self.fail("unterminated &{...} reference")
            path = self.text[self.pos + 1:end].strip()
            self.pos = end + 1
            return path
        m = re.compile(r"[A-Za-z_][A-Za-z0-9_]*").match(self.text, self.pos)
        if not m:
            raise self.fail("malformed & reference")
        self.pos = m.end()
        return m.group(0)

    # -- grammar -----------------------------------------------------------------
    def parse(self) -> DtsNode:
        while self.peek():
            ch = self.peek()
            if ch == "/":
                directive = _DTS_DIRECTIVE.match(self.text, self.pos)
                if directive:
                    self.pos = directive.end()
                    word = directive.group(0)
                    if word in ("/dts-v1/", "/plugin/"):
                        self.expect(";")
                    elif word == "/memreserve/":
                        self.cell_value(64)
                        self.cell_value(64)
                        self.expect(";")
                    elif word == "/include/":
                        self.string()
                        self.warnings.append("an /include/ directive was ignored; the included file is not read")
                    elif word == "/delete-node/":
                        self.ws()
                        if self.text.startswith("&", self.pos):
                            self.pos += 1
                            self.deleted_refs.append(self.reference())
                        self.expect(";")
                    else:
                        raise self.fail(f"unsupported directive {word}")
                    continue
                self.pos += 1
                self.root.merge(self.node_body("/", 1))
                self.expect(";")
            elif ch == "&":
                self.pos += 1
                ref = self.reference()
                line = self.line()
                self.pending.append((ref, self.node_body(ref, 1), line))
                self.expect(";")
            elif _DTS_LABEL.match(self.text, self.pos):
                self.match(_DTS_LABEL)   # a label in front of a top-level block; not needed here
            else:
                raise self.fail("expected '/ {', '&label {' or a directive at the top level")
        for ref, node, line in self.pending:
            target = self.find_ref(ref)
            if target is None:
                self.warnings.append(f"line {line}: reference &{_safe_text(ref, 60)} does not name a node in "
                                     "this file; the block was ignored")
            else:
                target.merge(node)
        for ref in self.deleted_refs:
            self.delete_ref(ref)
        return self.root

    def find_ref(self, ref: str) -> DtsNode | None:
        if ref.startswith("/"):
            node = self.root
            for part in [p for p in ref.split("/") if p]:
                node = node.children.get(part)
                if node is None:
                    return None
            return node
        todo = [self.root]
        while todo:
            node = todo.pop()
            if ref in node.labels:
                return node
            todo.extend(node.children.values())
        return None

    def delete_ref(self, ref: str) -> None:
        todo = [self.root]
        while todo:
            node = todo.pop()
            for name, child in list(node.children.items()):
                if ref in child.labels:
                    del node.children[name]
                else:
                    todo.append(child)

    def node_body(self, name: str, depth: int) -> DtsNode:
        if depth > MAX_DTS_DEPTH:
            raise self.fail(f"nodes nested deeper than {MAX_DTS_DEPTH}")
        self.nodes += 1
        if self.nodes > MAX_DTS_NODES:
            raise self.fail(f"more than {MAX_DTS_NODES} nodes")
        node = DtsNode(name)
        self.expect("{")
        while True:
            ch = self.peek()
            if not ch:
                raise self.fail(f"node '{_safe_text(name, 60)}' is not closed")
            if ch == "}":
                self.pos += 1
                return node
            labels = []
            while True:
                self.ws()
                m = _DTS_LABEL.match(self.text, self.pos)
                if not m:
                    break
                self.pos = m.end()
                labels.append(m.group(1))
            if self.peek() == "/":
                directive = _DTS_DIRECTIVE.match(self.text, self.pos)
                if not directive:
                    raise self.fail("unexpected '/'")
                self.pos = directive.end()
                word = directive.group(0)
                if word == "/delete-node/":
                    target = self.match(_DTS_NAME)
                    if target:
                        node.children.pop(target.group(0), None)
                    self.expect(";")
                elif word == "/delete-property/":
                    target = self.match(_DTS_NAME)
                    if target:
                        node.props.pop(target.group(0), None)
                    self.expect(";")
                elif word == "/omit-if-no-ref/":
                    pass
                else:
                    raise self.fail(f"unsupported directive {word} inside a node")
                continue
            m = self.match(_DTS_NAME)
            if not m:
                got = self.text[self.pos:self.pos + 12].split("\n")[0]
                raise self.fail(f"expected a property or node name but found '{_safe_text(got, 12)}'")
            ident = m.group(0)
            nxt = self.peek()
            if nxt == "{":
                child = self.node_body(ident, depth + 1)
                child.labels = labels + [x for x in child.labels if x not in labels]
                self.expect(";")
                if ident in node.children:
                    node.children[ident].merge(child)
                else:
                    node.children[ident] = child
            elif nxt == ";":
                self.pos += 1
                node.props[ident] = []
            elif nxt == "=":
                self.pos += 1
                node.props[ident] = self.values()
                self.expect(";")
            else:
                raise self.fail(f"expected '{{', '=' or ';' after '{_safe_text(ident, 60)}'")

    def values(self) -> list:
        values = []
        while True:
            bits = 32
            ch = self.peek()
            if ch == "/":
                directive = _DTS_DIRECTIVE.match(self.text, self.pos)
                if not directive or directive.group(0) != "/bits/":
                    raise self.fail("unexpected '/' in a property value")
                self.pos = directive.end()
                m = self.match(_DTS_NUMBER)
                if not m or int(m.group(1), 0) not in (8, 16, 32, 64):
                    raise self.fail("/bits/ needs 8, 16, 32 or 64")
                bits = int(m.group(1), 0)
                ch = self.peek()
            if ch == "<":
                self.pos += 1
                cells = []
                while self.peek() != ">":
                    if not self.peek():
                        raise self.fail("unterminated <...> cell list")
                    cells.append(self.cell_value(bits))
                self.pos += 1
                values.append(("cells", bits, cells))
            elif ch == '"':
                values.append(("string", self.string()))
            elif ch == "[":
                end = self.text.find("]", self.pos)
                if end < 0:
                    raise self.fail("unterminated [...] byte string")
                digits = "".join(self.text[self.pos + 1:end].split())
                if len(digits) % 2 or not re.fullmatch(r"[0-9A-Fa-f]*", digits):
                    raise self.fail("malformed [...] byte string")
                self.pos = end + 1
                values.append(("bytes", bytes.fromhex(digits)))
            elif ch == "&":
                self.pos += 1
                values.append(("ref", self.reference()))
            else:
                raise self.fail("expected '<', '\"', '[' or '&' in a property value")
            if self.peek() == ",":
                self.pos += 1
                continue
            return values

    def string(self) -> str:
        self.expect('"')
        out = []
        n = len(self.text)
        while self.pos < n and self.text[self.pos] != '"':
            ch = self.text[self.pos]
            if ch == "\\" and self.pos + 1 < n:
                self.pos += 1
                ch = {"n": "\n", "t": "\t", "0": "\0"}.get(self.text[self.pos], self.text[self.pos])
            out.append(ch)
            self.pos += 1
        if self.pos >= n:
            raise self.fail("unterminated string")
        self.pos += 1
        return "".join(out)

    def cell_value(self, bits: int = 32):
        ch = self.peek()
        if ch == "&":
            self.pos += 1
            return ("ref", self.reference())
        if ch == "(":
            value = self.unary(0)
        else:
            m = self.match(_DTS_NUMBER)
            if not m:
                word = re.compile(r"[A-Za-z_][A-Za-z0-9_]*").match(self.text, self.pos)
                if word:
                    raise self.fail(f"'{_safe_text(word.group(0), 60)}' looks like an unexpanded macro; import "
                                    "the preprocessed or decompiled device tree")
                raise self.fail("malformed cell value")
            value = int(m.group(1), 0)
        if value < 0:
            value &= (1 << bits) - 1
        if value >= 1 << bits:
            raise self.fail(f"cell value {value:#x} does not fit in {bits} bits")
        return value

    # Integer expressions in parentheses: ( 1 << 20 ), (0x1000 * 4) ...
    _BINARY = [("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]

    def expression(self, level: int = 0, depth: int = 0) -> int:
        if depth > 32:
            raise self.fail("expression nested too deeply")
        if level == len(self._BINARY):
            return self.unary(depth)
        value = self.expression(level + 1, depth)
        while True:
            self.ws()
            op = next((o for o in self._BINARY[level] if self.text.startswith(o, self.pos)), None)
            if op is None or (op in ("|", "&") and self.text.startswith(op * 2, self.pos)):
                return value
            self.pos += len(op)
            rhs = self.expression(level + 1, depth)
            if op in ("/", "%") and rhs == 0:
                raise self.fail("division by zero in an expression")
            if op in ("<<", ">>") and not 0 <= rhs <= 64:
                raise self.fail("shift amount out of range")
            value = {"|": lambda a, b: a | b, "^": lambda a, b: a ^ b, "&": lambda a, b: a & b,
                     "<<": lambda a, b: a << b, ">>": lambda a, b: a >> b,
                     "+": lambda a, b: a + b, "-": lambda a, b: a - b,
                     "*": lambda a, b: a * b, "/": lambda a, b: a // b, "%": lambda a, b: a % b}[op](value, rhs)
            if abs(value) >= 1 << 128:
                raise self.fail("expression value is too large")

    def unary(self, depth: int) -> int:
        if depth > 32:
            raise self.fail("expression nested too deeply")
        ch = self.peek()
        if ch == "(":
            self.pos += 1
            value = self.expression(0, depth + 1)
            self.expect(")")
            return value
        if ch == "-":
            self.pos += 1
            return -self.unary(depth + 1)
        if ch == "~":
            self.pos += 1
            return ~self.unary(depth + 1)
        if ch == "+":
            self.pos += 1
            return self.unary(depth + 1)
        m = self.match(_DTS_NUMBER)
        if not m:
            raise self.fail("malformed expression (macros are not expanded)")
        return int(m.group(1), 0)


def _dts_cells(node: DtsNode, prop: str) -> list[int] | None:
    """A property as a flat list of 32-bit cells, or None when absent."""
    if prop not in node.props:
        return None
    cells: list[int] = []
    for value in node.props[prop]:
        if value[0] != "cells":
            raise DtsError(f"property '{prop}' of node '{_safe_text(node.name, 60)}' is not a cell list")
        _, bits, items = value
        for item in items:
            if not isinstance(item, int):
                raise DtsError(f"property '{prop}' of node '{_safe_text(node.name, 60)}' contains a reference")
            if bits == 64:
                cells.extend([item >> 32, item & 0xFFFFFFFF])
            elif bits == 32:
                cells.append(item)
            else:
                raise DtsError(f"property '{prop}' of node '{_safe_text(node.name, 60)}' uses /bits/ {bits}")
    return cells


def _dts_cell_count(node: DtsNode, prop: str, default: int) -> int:
    cells = _dts_cells(node, prop)
    if cells is None:
        return default
    if len(cells) != 1:
        raise DtsError(f"'{prop}' of node '{_safe_text(node.name, 60)}' must be one cell")
    return cells[0]


def _dts_reg(node: DtsNode, address_cells: int, size_cells: int) -> list[dict]:
    cells = _dts_cells(node, "reg")
    if cells is None:
        return []
    if address_cells not in (1, 2) or size_cells not in (1, 2):
        raise DtsError(f"node '{_safe_text(node.name, 60)}': #address-cells={address_cells} with "
                       f"#size-cells={size_cells} is not supported (only 1 and 2 are)")
    step = address_cells + size_cells
    if not cells or len(cells) % step:
        raise DtsError(f"node '{_safe_text(node.name, 60)}': reg has {len(cells)} cell(s), not a multiple of "
                       f"{step} (#address-cells={address_cells}, #size-cells={size_cells})")
    ranges = []
    for i in range(0, len(cells), step):
        base = 0
        for cell in cells[i:i + address_cells]:
            base = (base << 32) | cell
        size = 0
        for cell in cells[i + address_cells:i + step]:
            size = (size << 32) | cell
        ranges.append({"base": format_base(base), "size_bytes": size})
    return ranges


def _dts_strings(node: DtsNode, prop: str) -> list[str]:
    return [_safe_text(v[1]) for v in node.props.get(prop, []) if v[0] == "string"]


def parse_dts(text: str) -> dict:
    """Read /memory nodes and /reserved-memory children from a device tree source.

    This is a reader for that subset only: it understands comments, labels, nested nodes,
    hex and decimal cells, parenthesised integer expressions, strings, byte strings,
    /bits/, &label { } extension blocks and /delete-node/. It does not run the C
    preprocessor and does not read included files.
    """
    if len(text.encode("utf-8", "replace")) > MAX_DTS_BYTES:
        raise DtsError(f"device tree source is larger than {MAX_DTS_BYTES} bytes")
    parser = _DtsParser(text)
    try:
        root = parser.parse()
    except RecursionError as exc:   # belt and braces: the depth limits should make this unreachable
        raise DtsError("device tree is nested too deeply to read") from exc
    warnings = list(dict.fromkeys(parser.warnings))
    if not root.children and not root.props:
        raise DtsError("the device tree has no root node content")
    root_ac = _dts_cell_count(root, "#address-cells", 2)
    root_sc = _dts_cell_count(root, "#size-cells", 1)
    if "#address-cells" not in root.props or "#size-cells" not in root.props:
        warnings.append("the root node does not set #address-cells/#size-cells; the device tree defaults "
                        "(2 and 1) were assumed")

    memory = []
    for name, node in root.children.items():
        if name == "memory" or name.startswith("memory@") or "memory" in _dts_strings(node, "device_type"):
            memory.append({"node": _safe_text(name), "labels": [_safe_text(x) for x in node.labels],
                           "ranges": _dts_reg(node, root_ac, root_sc)})

    reserved = []
    rnode = root.children.get("reserved-memory")
    if rnode is not None:
        ac = _dts_cell_count(rnode, "#address-cells", root_ac)
        sc = _dts_cell_count(rnode, "#size-cells", root_sc)
        if "#address-cells" not in rnode.props or "#size-cells" not in rnode.props:
            warnings.append("/reserved-memory does not set #address-cells/#size-cells; the root values were used")
        if rnode.props.get("ranges"):
            warnings.append("/reserved-memory has a non-empty 'ranges' translation that was not applied")
        for name, node in rnode.children.items():
            base_name, _, unit = name.partition("@")
            dynamic = _dts_cells(node, "size")
            dynamic_size = None
            if dynamic is not None:
                dynamic_size = 0
                for cell in dynamic:
                    dynamic_size = (dynamic_size << 32) | cell
            reserved.append({
                "node": _safe_text(name), "name": _safe_text(base_name), "unit_address": _safe_text(unit),
                "labels": [_safe_text(x) for x in node.labels],
                "ranges": _dts_reg(node, ac, sc),
                "dynamic_size_bytes": dynamic_size,
                "no_map": "no-map" in node.props,
                "reusable": "reusable" in node.props,
                "compatible": _dts_strings(node, "compatible"),
            })
    else:
        warnings.append("the device tree has no /reserved-memory node")
    return {"address_cells": root_ac, "size_cells": root_sc, "memory": memory,
            "reserved_memory": reserved, "warnings": warnings}


def find_reserved_node(dts: dict, key: str) -> dict:
    """Match a reserved-memory node by label first, then by full node name, then by bare name."""
    nodes = dts["reserved_memory"]
    for select in (lambda n: key in n["labels"], lambda n: n["node"] == key, lambda n: n["name"] == key):
        hits = [n for n in nodes if select(n)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise PackError(f"'{key}' matches several reserved-memory nodes: "
                            + ", ".join(n["node"] for n in hits) + "; use a label or the full node name")
    known = ", ".join(sorted({*(lab for n in nodes for lab in n["labels"]), *(n["node"] for n in nodes)}))
    raise PackError(f"no reserved-memory node with label or name '{key}' (found: {known or 'none'})")


# ----------------------------------------------------------------------------------
# Applying imported facts
# ----------------------------------------------------------------------------------

def diff_values(old, new, path: str = "") -> list[dict]:
    """Structural diff of two JSON values as a list of {op, path, old, new}."""
    if isinstance(old, dict) and isinstance(new, dict):
        changes = []
        for key in [*old, *(k for k in new if k not in old)]:
            sub = f"{path}/{key}"
            if key not in new:
                changes.append({"op": "remove", "path": sub, "old": old[key], "new": None})
            elif key not in old:
                changes.append({"op": "add", "path": sub, "old": None, "new": new[key]})
            else:
                changes.extend(diff_values(old[key], new[key], sub))
        return changes
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        changes = []
        for i, (a, b) in enumerate(zip(old, new)):
            changes.extend(diff_values(a, b, f"{path}/{i}"))
        return changes
    if old != new:
        return [{"op": "change", "path": path or "/", "old": old, "new": new}]
    return []


_IMPORT_NOTE = re.compile(r" \| import:(\w+) \S+ sha256:[0-9a-f]{64}")


def bump_provenance(provenance: str, kind: str, file_name: str, digest_hex: str) -> str:
    """Record the import source in the provenance text; one note per kind, latest wins."""
    base = _IMPORT_NOTE.sub(lambda m: "" if m.group(1) == kind else m.group(0), provenance or "").rstrip()
    name = re.sub(r"[\s|]", "_", _safe_text(Path(file_name).name, 100))
    text = f"{base} | import:{kind} {name} sha256:{digest_hex}"
    if len(text) > PROVENANCE_MAX:
        raise PackError(f"provenance would exceed {PROVENANCE_MAX} characters; shorten the existing "
                        "provenance text and import again")
    return text


def _new_sidecar(board_id: str) -> dict:
    return {
        "sidecar_version": "0.1.0",
        "board": board_id,
        "note": "Hardware facts imported by `wf pack import`. The board-pack schema now has optional `hardware`, "
                "`imports` and `memory_regions[].source` fields for them (contract request P-1); the importer "
                "still writes this sidecar. "
                "Information only: the compiler does not read this file. " + IMPORTER_CAVEAT + ".",
        "sources": [],
    }


def _record_source(sidecar: dict, source: dict) -> None:
    sidecar["sources"] = [s for s in sidecar.get("sources", []) if s.get("kind") != source["kind"]] + [source]


def import_into_pack(pack_path: Path, *, hwh: Path | None = None, xsa: Path | None = None,
                     dts: Path | None = None, regions: dict[str, str] | None = None,
                     hwh_member: str | None = None, write: bool = False,
                     soc_dirs: list[Path] | None = None) -> dict:
    """Fill hardware facts into an existing pack from one vendor export.

    Returns a report with the pack diff, the sidecar content and notes. Files are written
    only when write=True and the updated pack still validates. Qualification is never changed.
    """
    given = [x for x in (hwh, xsa, dts) if x is not None]
    if len(given) != 1:
        raise PackError("give exactly one of --hwh, --xsa or --dts")
    if regions and dts is None:
        raise PackError("--region applies to --dts imports only")
    if hwh_member and xsa is None:
        raise PackError("--hwh-member applies to --xsa imports only")
    pack_path = Path(pack_path)
    original = read_pack_file(pack_path)
    before = validate_pack(original, file_stem=pack_path.stem, soc_dirs=soc_dirs)
    if any(d.rule_id in ("P-001", "P-003") for d in before.items):
        raise PackError(f"{pack_path} is not a schema-valid pack; run `wf pack validate` first")
    pack = copy.deepcopy(original)
    sidecar = load_sidecar(pack_path) or _new_sidecar(pack["id"])
    sidecar_before = copy.deepcopy(sidecar) if sidecar_path(pack_path).is_file() else None
    notes: list[str] = []
    warnings: list[str] = []
    information: dict = {}

    if dts is not None:
        kind = "dts"
        source_path = Path(dts)
        try:
            raw = source_path.read_bytes()
        except OSError as exc:
            raise ImportFailure(f"cannot read {source_path}: {exc}") from exc
        if len(raw) > MAX_DTS_BYTES:
            raise ImportFailure(f"device tree source is larger than {MAX_DTS_BYTES} bytes")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ImportFailure(f"{source_path} is not UTF-8 text (a compiled .dtb must be decompiled "
                                "with `dtc -I dtb -O dts` first)") from exc
        tree = parse_dts(text)
        warnings.extend(tree["warnings"])
        source = {"kind": "dts", "file": _safe_text(source_path.name), "sha256": sha256_bytes(raw)}
        provenance_digest = source["sha256"]
        bindings = {}
        memory_spans = [(int(r["base"], 16), int(r["base"], 16) + r["size_bytes"])
                        for m in tree["memory"] for r in m["ranges"]]
        for region_id, key in (regions or {}).items():
            region = next((r for r in pack.get("memory_regions", []) if r["id"] == region_id), None)
            if region is None:
                known = ", ".join(r["id"] for r in pack.get("memory_regions", [])) or "none"
                raise PackError(f"pack '{pack['id']}' has no memory region '{region_id}' (regions: {known})")
            node = find_reserved_node(tree, key)
            if not node["ranges"]:
                raise PackError(f"reserved-memory node '{node['node']}' has no reg property (it is allocated "
                                "dynamically), so it has no base address to import")
            if len(node["ranges"]) != 1:
                raise PackError(f"reserved-memory node '{node['node']}' has {len(node['ranges'])} address "
                                "ranges; binding a region to several ranges is not supported")
            base, size = node["ranges"][0]["base"], node["ranges"][0]["size_bytes"]
            if not 4096 <= size <= 4294967296:
                raise PackError(f"reserved-memory node '{node['node']}' is {size} bytes; a pack memory region "
                                "is between 4096 bytes and 4 GiB")
            if len(base) > 18:
                raise PackError(f"reserved-memory node '{node['node']}' has a base beyond 64 bits")
            region["base"] = base
            region["size_bytes"] = size
            bindings[region_id] = node["node"]
            lo, hi = int(base, 16), int(base, 16) + size
            if memory_spans and not any(m_lo <= lo and hi <= m_hi for m_lo, m_hi in memory_spans):
                warnings.append(f"reserved-memory node '{node['node']}' is not inside any /memory range")
            if not node["no_map"] and region.get("cache_policy") == "noncached":
                warnings.append(f"region '{region_id}' is noncached but node '{node['node']}' has no 'no-map' "
                                "property; check how Linux maps it")
        sidecar["device_tree"] = {
            "address_cells": tree["address_cells"], "size_cells": tree["size_cells"],
            "memory": tree["memory"], "reserved_memory": tree["reserved_memory"], "bindings": bindings}
        information = {"device_tree": sidecar["device_tree"]}
        if not regions:
            candidates = [n["labels"][0] if n["labels"] else n["node"] for n in tree["reserved_memory"]
                          if len(n["ranges"]) == 1]
            unbound = [r["id"] for r in pack.get("memory_regions", [])]
            if candidates and unbound:
                notes.append("no --region binding given: no memory region was changed. To bind one, pass for "
                             f"example --region {unbound[0]}={candidates[0]} (pack regions: "
                             f"{', '.join(unbound)}; reserved-memory nodes: {', '.join(candidates)})")
            else:
                notes.append("no --region binding given: no memory region was changed")
    else:
        if xsa is not None:
            kind = "xsa"
            source_path = Path(xsa)
            try:
                container_raw = source_path.read_bytes()
            except OSError as exc:
                raise ImportFailure(f"cannot read {source_path}: {exc}") from exc
            member, raw = extract_hwh_from_xsa(source_path, hwh_member)
            source = {"kind": "hwh", "file": _safe_text(PurePosixPath(member).name), "sha256": sha256_bytes(raw),
                      "container": {"kind": "xsa", "file": _safe_text(source_path.name),
                                    "sha256": sha256_bytes(container_raw)}}
            provenance_digest = sha256_bytes(container_raw)
            notes.append(f"hardware handoff '{_safe_text(member)}' read from the XSA archive")
        else:
            kind = "hwh"
            source_path = Path(hwh)
            try:
                raw = source_path.read_bytes()
            except OSError as exc:
                raise ImportFailure(f"cannot read {source_path}: {exc}") from exc
            source = {"kind": "hwh", "file": _safe_text(source_path.name), "sha256": sha256_bytes(raw)}
            provenance_digest = sha256_bytes(raw)
        facts = parse_hwh(raw)
        notes.extend(facts.pop("notes"))
        fpga_domains = [d for d in pack["domains"] if d["kind"] == "fpga"]
        if not fpga_domains:
            raise PackError(f"pack '{pack['id']}' has no FPGA domain; a hardware handoff does not apply to it")
        if pack["soc_family"] == "zynqmp" and facts["arch"] and not facts["arch"].lower().startswith("zynquplus"):
            warnings.append(f"the export says ARCH '{facts['arch']}' but the pack's SoC family is zynqmp; "
                            "check that this is the right export for this board")
        if facts["part"]:
            current = pack.get("fpga", {}).get("part")
            old_device = device_of_part(current) if current and current != PART_PLACEHOLDER else None
            if current and current.lower().startswith(facts["part"]):
                notes.append(f"fpga.part '{current}' is consistent with the export ('{facts['part']}'); kept")
            else:
                if old_device and old_device != facts["device"]:
                    warnings.append(f"the pack said device '{old_device}' but the export says "
                                    f"'{facts['device']}'; check that this is the right export for this board")
                pack.setdefault("fpga", {})["part"] = facts["part"]
                notes.append("the part string is DEVICE-PACKAGE-SPEEDGRADE from SYSTEMINFO; a temperature "
                             "grade suffix is not in the handoff and was not added")
            for dom in fpga_domains:
                if dom.get("arch") in (None, "unspecified", old_device, PART_PLACEHOLDER.lower()):
                    dom["arch"] = facts["device"]
        sidecar["hardware"] = facts
        information = {"hardware": facts}
        if not facts["address_map"]:
            warnings.append("the hardware handoff has no MEMRANGE entries; the address map is empty")

    _record_source(sidecar, source)

    # Provenance is bumped whenever facts were imported, into the pack or into its sidecar.
    if diff_values(original, pack) or diff_values(sidecar_before or {}, sidecar):
        pack["provenance"] = bump_provenance(pack.get("provenance", ""), kind, source_path.name,
                                             provenance_digest)
    pack_changes = diff_values(original, pack)
    if pack["qualification"] != original["qualification"]:   # defensive: importers never touch it
        raise PackError("internal error: an import must not change the qualification")
    after = validate_pack(pack, file_stem=pack_path.stem, soc_dirs=soc_dirs)
    new_errors = [d for d in after.items if d.severity == "error" and d not in before.items]
    sidecar_changes = diff_values(sidecar_before or {}, sidecar)
    report = {
        "board": pack["id"],
        "pack_file": str(pack_path),
        "sidecar_file": str(sidecar_path(pack_path)),
        "source": source,
        "pack_changes": pack_changes,
        "sidecar_changed": bool(sidecar_changes),
        "sidecar": sidecar,
        "qualification": pack["qualification"],
        "notes": notes,
        "warnings": warnings,
        "validation_errors": [d.to_dict() for d in new_errors],
        "caveat": IMPORTER_CAVEAT,
        "written": False,
        **information,
    }
    if new_errors:
        return report
    if write:
        if pack_changes:
            _atomic_write(pack_path, format_pack(pack))
        if sidecar_changes:
            _atomic_write(sidecar_path(pack_path), json.dumps(sidecar, indent=2) + "\n")
        report["written"] = bool(pack_changes or sidecar_changes)
    return report


# ----------------------------------------------------------------------------------
# Acceptance suite
# ----------------------------------------------------------------------------------

PASS, FAIL, NOT_AVAILABLE = "pass", "fail", "not-available"
STEP_ORDER = ("validate", "plan", "generate", "build", "run")


def wf_command_available(name: str) -> bool:
    """True when the installed `wf` has the sub-command (build and run belong to another package)."""
    try:
        from wf import cli
        parser = cli.build_parser()
        for action in parser._actions:   # noqa: SLF001 - argparse has no public way to list sub-commands
            choices = getattr(action, "choices", None)
            if isinstance(choices, dict) and name in choices:
                return True
        return False
    except Exception:   # noqa: BLE001 - a half-installed command must not break the suite
        try:
            proc = subprocess.run([sys.executable, "-m", "wf", name, "--help"], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return False
        return proc.returncode == 0


def run_wf_cli(argv: list[str], timeout_s: float, env: dict | None = None) -> tuple[int, str, str]:
    """Run `wf ARGV` in a child process. Returns (exit code, stdout, stderr); -1 on timeout."""
    try:
        proc = subprocess.run([sys.executable, "-m", "wf", *argv], capture_output=True, text=True,
                              errors="replace", timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        return -1, out, f"timed out after {timeout_s:.0f} s"
    except OSError as exc:
        return -2, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def _tail(text: str, limit: int = 1500) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


def _step(name: str, status: str, reason: str = "", **detail) -> dict:
    entry = {"step": name, "status": status, "reason": reason}
    if detail:
        entry["detail"] = detail
    return entry


def _run_report_verdict(stdout: str) -> tuple[bool | None, object]:
    """Find the JSON report of `wf run --json` and read a pass/fail signal from it, if it has one."""
    report = None
    text = stdout.strip()
    for candidate in (text, text[text.find("{"):] if "{" in text else ""):
        if not candidate:
            continue
        try:
            report = json.loads(candidate)
            break
        except ValueError:
            continue
    if not isinstance(report, dict):
        return None, None
    verdict = None
    for key in ("passed", "pass", "ok", "success"):
        if isinstance(report.get(key), bool):
            verdict = report[key]
            break
    if verdict is None and isinstance(report.get("status"), str):
        verdict = report["status"].lower() in ("ok", "pass", "passed", "success")
    return verdict, report


def _deployment_steps(model_path: Path, dep: dict, user_src: Path, work: Path, pack_dirs: list[Path],
                      timeout_s: float, have_build: bool, have_run: bool) -> tuple[list[dict], dict]:
    from wf import compiler, generators   # imported here: the suite is the only part that needs them

    steps: list[dict] = []
    facts = {"exercised": [], "host_executed": None}   # None until the plan tells us

    def skip_rest(after: str, why: str) -> tuple[list[dict], dict]:
        for name in STEP_ORDER[STEP_ORDER.index(after) + 1:]:
            steps.append(_step(name, NOT_AVAILABLE, f"not run: {why}"))
        return steps, facts

    _, diags = compiler.validate_model_file(model_path, dep["id"], pack_dirs)
    if diags.has_errors:
        errors = [d.format() for d in diags.items if d.severity == "error"]
        steps.append(_step("validate", FAIL, errors[0], diagnostics=errors[:20]))
        return skip_rest("validate", "validate failed")
    steps.append(_step("validate", PASS, "", warnings=sum(1 for d in diags.items if d.severity == "warning")))

    ir, diags = compiler.compile_file(model_path, dep["id"], pack_dirs)
    if ir is None:
        errors = [d.format() for d in diags.items if d.severity == "error"]
        steps.append(_step("plan", FAIL, errors[0] if errors else "no IR produced", diagnostics=errors[:20]))
        return skip_rest("plan", "plan failed")
    steps.append(_step("plan", PASS, "", ir_digest=ir["ir_digest"], processes=[p["id"] for p in ir["processes"]]))
    facts["exercised"] = sorted({(tuple(sorted((c["from"]["domain"], c["to"]["domain"]))), c["transport"]["id"])
                                 for c in ir["connections"]})
    facts["host_executed"] = all(p["execution"] != "target" for p in ir["processes"])

    backends = generators.available_backends()
    if not backends:
        steps.append(_step("generate", NOT_AVAILABLE, "no generator backend is installed in this checkout"))
        return skip_rest("generate", "nothing was generated")
    out_dir = work / "out"
    user_dir = work / "user"
    if user_src.is_dir():
        shutil.copytree(user_src, user_dir, symlinks=True, dirs_exist_ok=True)
    else:
        user_dir.mkdir(parents=True, exist_ok=True)
    try:
        summary = compiler.generate(ir, out_dir, backends, force=True, user_dir=user_dir)
    except Exception as exc:   # noqa: BLE001 - a backend failure is a suite result, not a crash
        steps.append(_step("generate", FAIL, f"{type(exc).__name__}: {str(exc)[:300]}", backends=backends))
        return skip_rest("generate", "generate failed")
    steps.append(_step("generate", PASS, "", backends=backends, files=len(summary["written"]),
                       out=str(out_dir), user_dir=str(user_dir)))

    packs_args = [arg for d in pack_dirs for arg in ("--packs", str(d))]
    if not have_build:
        steps.append(_step("build", NOT_AVAILABLE, "`wf build` is not installed in this checkout"))
        return skip_rest("build", "nothing was built")
    code, out, err = run_wf_cli([*packs_args, "build", str(out_dir)], timeout_s)
    if code == 3:
        steps.append(_step("build", NOT_AVAILABLE, "`wf build` reports a missing capability (exit code 3)",
                           output=_tail(err or out)))
        return skip_rest("build", "nothing was built")
    if code != 0:
        steps.append(_step("build", FAIL, f"`wf build` exited with code {code}", output=_tail(err or out)))
        return skip_rest("build", "build failed")
    what = "native build" if facts["host_executed"] else "cross-compile / compile check"
    steps.append(_step("build", PASS, what, output=_tail(out, 400)))

    if not facts["host_executed"]:
        steps.append(_step("run", NOT_AVAILABLE, "target-execution domains: v0.2 has no emulation or hardware "
                                                 "run tier, so the build is the last step"))
        return steps, facts
    if not have_run:
        steps.append(_step("run", NOT_AVAILABLE, "`wf run` is not installed in this checkout"))
        return steps, facts
    code, out, err = run_wf_cli([*packs_args, "run", str(out_dir), "--json"], timeout_s)
    verdict, report = _run_report_verdict(out)
    if code == 3:
        steps.append(_step("run", NOT_AVAILABLE, "`wf run` reports a missing capability (exit code 3)",
                           output=_tail(err or out)))
    elif code != 0:
        steps.append(_step("run", FAIL, f"`wf run` exited with code {code}", output=_tail(err or out)))
    elif verdict is False:
        steps.append(_step("run", FAIL, "`wf run` exited 0 but its report does not say pass", report=report))
    else:
        steps.append(_step("run", PASS, "report passed" if verdict else "exit code 0", report=report))
    return steps, facts


def run_acceptance(board_ref: str, model_path: Path, out_dir: Path | None = None,
                   pack_dirs: list[Path] | None = None, retarget: list[str] | None = None,
                   timeout_s: float = 900.0, soc_dirs: list[Path] | None = None) -> dict:
    """The pack acceptance suite. Returns a JSON-serialisable result with an `exit_code`.

    Exit codes: 0 every step that exists passed and nothing is over-claimed; 2 the pack or a
    deployment does not validate, or the pack claims more than the evidence can support;
    3 no deployment targets the board; 5 generate, build or run failed (reported together
    with the over-claim, if the pack declares more than the failed run supports).
    """
    from wf.model import load_model

    pack_dirs = [Path(p) for p in (pack_dirs or [])]
    pack_path = resolve_pack_ref(board_ref, pack_dirs)
    if pack_path.parent.resolve() != boards_dir().resolve() and pack_path.parent not in pack_dirs:
        pack_dirs = [pack_path.parent, *pack_dirs]
    pack, pack_diags = validate_pack_file(pack_path, soc_dirs)
    board_id = pack["id"] if pack and isinstance(pack.get("id"), str) else pack_path.stem
    declared = pack.get("qualification") if pack else None
    result = {
        "board": board_id, "pack_file": str(pack_path), "model": str(model_path),
        "declared_qualification": declared,
        "pack_validation": {"status": FAIL if pack_diags.has_errors else PASS,
                            "diagnostics": pack_diags.to_list()},
        "deployments": [], "retargeted": [], "coverage": [],
        "steps_not_available": [], "supported_qualification": "none",
        "verdict": "", "over_claim": False, "messages": [], "exit_code": 0,
    }
    if pack_diags.has_errors:
        result["messages"].append("the pack does not validate; no deployment was tested")
        result["verdict"] = "invalid-pack"
        result["exit_code"] = 2
        return result

    model_path = Path(model_path)
    model_diags = Diagnostics()
    model = load_model(model_path, model_diags)
    if model is None:
        result["messages"].append("cannot load the model: " + "; ".join(d.format() for d in model_diags.items[:3]))
        result["verdict"] = "invalid-model"
        result["exit_code"] = 2
        return result

    cleanup = out_dir is None
    work_root = Path(tempfile.mkdtemp(prefix="wf-pack-test-")) if cleanup else Path(out_dir)
    work_root.mkdir(parents=True, exist_ok=True)
    try:
        user_src = model_path.resolve().parent / "user"
        effective_model = model_path
        if retarget:
            model = copy.deepcopy(model)
            for dep_id in retarget:
                dep = next((d for d in model["deployments"] if d["id"] == dep_id), None)
                if dep is None:
                    raise PackError(f"--retarget: the model has no deployment '{dep_id}' (deployments: "
                                    + ", ".join(d["id"] for d in model["deployments"]) + ")")
                if dep["board"] != board_id:
                    result["retargeted"].append({"deployment": dep_id, "from_board": dep["board"]})
                    dep["board"] = board_id
            effective_model = work_root / "model.retargeted.json"
            effective_model.write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
        targets = [d for d in model["deployments"] if d["board"] == board_id]
        have_build = wf_command_available("build")
        have_run = wf_command_available("run")
        exercised_pass: dict[tuple, str] = {}
        for dep in targets:
            steps, facts = _deployment_steps(effective_model, dep, user_src, work_root / dep["id"], pack_dirs,
                                             timeout_s, have_build, have_run)
            result["deployments"].append({"id": dep["id"], "host_executed": facts["host_executed"],
                                          "steps": steps})
            status = {s["step"]: s["status"] for s in steps}
            if status.get("run") == PASS:
                level = "run"
            elif status.get("build") == PASS:
                level = "build"
            elif status.get("plan") == PASS:
                level = "plan"
            else:
                continue
            order = ("plan", "build", "run")
            for key in facts["exercised"]:
                if order.index(level) >= order.index(exercised_pass.get(key, "plan")):
                    exercised_pass[key] = level
    finally:
        if cleanup:
            shutil.rmtree(work_root, ignore_errors=True)

    # --- coverage of the transports the pack offers ---------------------------------
    for link in pack["links"]:
        for transport in link["transports"]:
            key = (_pair(link), transport["id"])
            result["coverage"].append({"a": link["a"], "b": link["b"], "transport": transport["id"],
                                       "declared": transport["qualification"],
                                       "evidence": exercised_pass.get(key, "none")})

    # --- what the evidence supports ---------------------------------------------------
    all_steps = [s for d in result["deployments"] for s in d["steps"]]
    failed = [(d["id"], s["step"]) for d in result["deployments"] for s in d["steps"] if s["status"] == FAIL]
    structural_fail = [f for f in failed if f[1] in ("validate", "plan")]
    missing = sorted({s["step"] for s in all_steps if s["status"] == NOT_AVAILABLE}, key=STEP_ORDER.index)
    result["steps_not_available"] = missing
    target_board = any(d.get("execution", "target") == "target" for d in pack["domains"])
    complete = bool(result["deployments"]) and all(
        d["host_executed"] and all(s["status"] == PASS for s in d["steps"]) for d in result["deployments"])
    # The pack validated, so its structure stands ('illustrative') whatever a deployment does:
    # a deployment that does not fit the board is a failure of that deployment, reported below.
    supported = "experimental" if complete else "illustrative"
    result["supported_qualification"] = supported

    messages = result["messages"]
    if not result["deployments"]:
        messages.append(f"no deployment in {model_path} targets board '{board_id}': only the pack structure "
                        "was checked (use --model, or --retarget DEPLOYMENT to re-target one)")
    if rank(declared) <= rank(supported):
        result["verdict"] = "consistent"
        messages.append(f"declared qualification '{declared}' is supported by this run "
                        f"(evidence supports '{supported}')")
    else:
        if declared == "qualified":
            reason = "'qualified' needs hardware evidence, which this suite cannot produce"
        elif failed:
            reason = "step(s) failed: " + ", ".join(f"{dep}/{step}" for dep, step in failed)
        elif target_board and declared == "experimental":
            reason = ("the board has target-execution domains and v0.2 has no emulation tier for them, so no "
                      "experimental evidence can exist yet")
        else:
            reason = ""
        if reason:
            result["verdict"] = "over-claim"
            result["over_claim"] = True
            messages.append(f"OVER-CLAIM: the pack declares '{declared}' but the evidence supports "
                            f"'{supported}': {reason}")
        else:
            result["verdict"] = "unverified"
            why = ("step(s) not available: " + ", ".join(missing)) if missing else "no deployment was tested"
            messages.append(f"NOT VERIFIED: the pack declares '{declared}'; this run supports only "
                            f"'{supported}' because {why}. This is not evidence against the pack, and not "
                            "evidence for it either")
    unexercised = [f"{row['a']}-{row['b']}:{row['transport']}" for row in result["coverage"]
                   if row["declared"] != "illustrative" and row["evidence"] != "run"]
    if unexercised and any(s["step"] == "run" and s["status"] == PASS for s in all_steps):
        messages.append(f"{len(unexercised)} transport(s) declare more than 'illustrative' but no passing run "
                        "in this suite exercised them: " + ", ".join(unexercised))

    ran = [s for s in STEP_ORDER if any(x["step"] == s and x["status"] != NOT_AVAILABLE for x in all_steps)]
    if failed:
        messages.append("RESULT: FAIL (" + ", ".join(f"{dep}/{step}" for dep, step in failed) + ")")
    elif result["deployments"]:
        text = "RESULT: PASS for the steps that exist (" + ", ".join(ran) + ")"
        if missing:
            text += "; NOT CHECKED because not available: " + ", ".join(missing)
        messages.append(text)
    else:
        messages.append("RESULT: nothing was tested beyond the pack structure")

    if structural_fail:
        result["exit_code"] = 2
    elif failed:
        result["exit_code"] = 5
    elif result["over_claim"]:
        result["exit_code"] = 2
    elif not result["deployments"]:
        result["exit_code"] = 3
    return result
