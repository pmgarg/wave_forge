"""FPGA backend: interface shells, register maps and simulation for instances placed on an FPGA.

    plan(ir) -> list[Artifact]

Pure and deterministic: the output depends only on the IR and on the files shipped with the
tool (the Jinja2 templates next to this module and the RTL library in <repo>/hdl). Nothing is
emitted when the IR places no instance on an FPGA.

Output tree (relative to the output directory):

    gen/fpga/README.md                         what was generated, clocking, address plan, limits
    gen/fpga/files.f                           source list for the generated and library RTL
    gen/fpga/rtl/<Component>_regs_pkg.sv       register-map constants
    gen/fpga/rtl/<Component>_regs.sv           AXI4-Lite register block
    gen/fpga/rtl/<Component>_wrapper.sv        interface shell around <Component>_core
    gen/fpga/rtl/<Model>_pl_top.sv             top level of the FPGA domain
    gen/fpga/rtl/lib/*.sv                      copies of the hand-written library (hdl/)
    gen/fpga/include/wf_reg_io.h               register I/O interface for software
    gen/fpga/include/<Component>_regs.h        offsets, masks, reset values, accessors
    gen/fpga/include/wf_pl_time_regs.h         PL time counter registers and accessors (when a core uses the PL time)
    gen/fpga/<Component>_regs.json|.md         register map, machine and human readable
    gen/fpga/vivado/create_project.tcl         vendor project script (untested; only for a board pack with a device part)
    gen/fpga/sim/Makefile, wf_fpga_sim.hpp, tb_<Component>.cpp     Verilator testbenches
    gen/fpga/sim/CMakeLists.txt, wf_pl_sim_main.cpp                Verilated FPGA process
                                               (only for a "verilated_process" deployment)
    user/<Component>/<Component>_core.sv       user-owned core, created once
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from wf.artifacts import Artifact
from wf.generators.fpga import model as fpga_model
from wf.generators.fpga.model import FpgaBackendError
from wf.paths import repo_root

__all__ = ["plan", "FpgaBackendError", "library_sources"]

_TEMPLATES = Path(__file__).resolve().parent / "templates"
BASE = "gen/fpga"


def _rng(bits: int, width: int = 0) -> str:
    """SystemVerilog packed range for a vector of `bits` bits, left-justified to `width`."""
    return f"[{bits - 1}:0]".ljust(width)


def _c_str(text: str) -> str:
    """Double-quoted C/C++ string literal."""
    return json.dumps(text, ensure_ascii=True)


def _qualify_package(text: str, pkg_text: str, pkg: str) -> str:
    """Replace `import <pkg>::*;` in a module header by package-qualified names.

    `module m import p::*; (...)` is legal SystemVerilog, but Yosys (0.33) rejects it, and an
    import inside the module body as well, so open-source synthesis and formal tools could not
    read the generated RTL (review 05, F-06). Code only: comments keep the short names."""
    header = f"\n    import {pkg}::*;\n("
    if header not in text:
        return text
    names = sorted(set(re.findall(r"localparam\s+[^=;]*?\b(\w+)\s*=", pkg_text)), key=len, reverse=True)
    pattern = re.compile(r"(?<![\w:$.])(" + "|".join(map(re.escape, names)) + r")\b")
    out = []
    for line in text.replace(header, " (").splitlines(keepends=True):
        code, sep, comment = line.partition("//")
        out.append(pattern.sub(lambda m: f"{pkg}::{m.group(1)}", code) + sep + comment)
    return "".join(out)


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(_TEMPLATES)), undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True, autoescape=False)
    env.filters["rng"] = _rng
    env.filters["c_str"] = _c_str
    return env


def library_sources() -> list[tuple[str, str]]:
    """(file name, text) of every module of the hand-written RTL library, sorted by name."""
    hdl = repo_root() / "hdl"
    files = sorted(p for p in hdl.glob("*.sv") if p.is_file())
    if not files:
        raise FpgaBackendError(f"the RTL library was not found in {hdl} (set WF_HOME to the WaveForge checkout)")
    return [(p.name, p.read_text(encoding="utf-8")) for p in files]


def _top_port_groups(design: dict) -> tuple[list[dict], list[dict]]:
    """Port declarations of the PL top, grouped with a comment each, plus the open ports."""
    aw, dw, kw = design["addr_bits"], design["data_bits"], design["keep_bits"]
    groups = []
    for inst in design["instances"]:
        p = inst["axil"]
        groups.append({
            "comment": f"AXI4-Lite slave: registers of instance '{inst['id']}' ({inst['component']['id']})",
            "lines": [
                f"input  wire logic [{aw - 1}:0]  {p}_awaddr",
                f"input  wire logic [2:0]   {p}_awprot",
                f"input  wire logic         {p}_awvalid",
                f"output      logic         {p}_awready",
                f"input  wire logic [31:0]  {p}_wdata",
                f"input  wire logic [3:0]   {p}_wstrb",
                f"input  wire logic         {p}_wvalid",
                f"output      logic         {p}_wready",
                f"output      logic [1:0]   {p}_bresp",
                f"output      logic         {p}_bvalid",
                f"input  wire logic         {p}_bready",
                f"input  wire logic [{aw - 1}:0]  {p}_araddr",
                f"input  wire logic [2:0]   {p}_arprot",
                f"input  wire logic         {p}_arvalid",
                f"output      logic         {p}_arready",
                f"output      logic [31:0]  {p}_rdata",
                f"output      logic [1:0]   {p}_rresp",
                f"output      logic         {p}_rvalid",
                f"input  wire logic         {p}_rready",
            ]})
    for inst in design["instances"]:
        if inst["irq"]:
            groups.append({
                "comment": f"AXI4-Lite command mailbox interrupt of instance '{inst['id']}' (level)",
                "lines": [f"output      logic         {inst['irq']}"]})
    if design["time"]:
        p = "time_s_axi"
        groups.append({
            "comment": "AXI4-Lite slave: PL time counter (hdl/wf_time_counter.sv), PPS input, alarm output",
            "lines": [
                f"input  wire logic [{aw - 1}:0]  {p}_awaddr",
                f"input  wire logic [2:0]   {p}_awprot",
                f"input  wire logic         {p}_awvalid",
                f"output      logic         {p}_awready",
                f"input  wire logic [31:0]  {p}_wdata",
                f"input  wire logic [3:0]   {p}_wstrb",
                f"input  wire logic         {p}_wvalid",
                f"output      logic         {p}_wready",
                f"output      logic [1:0]   {p}_bresp",
                f"output      logic         {p}_bvalid",
                f"input  wire logic         {p}_bready",
                f"input  wire logic [{aw - 1}:0]  {p}_araddr",
                f"input  wire logic [2:0]   {p}_arprot",
                f"input  wire logic         {p}_arvalid",
                f"output      logic         {p}_arready",
                f"output      logic [31:0]  {p}_rdata",
                f"output      logic [1:0]   {p}_rresp",
                f"output      logic         {p}_rvalid",
                f"input  wire logic         {p}_rready",
                "input  wire logic         time_pps",
                "output      logic         time_alarm",
            ] + (["input  wire logic [31:0]  time_adv_ns"]
                 if design["verilated"] else [])})
    for conn in design["ext_in"]:
        s = conn["sig"]
        groups.append({
            "comment": f"AXI4-Stream slave: connection {conn['id']} ({conn['from']} -> {conn['to']}, message {conn['message']})",
            "lines": [
                f"input  wire logic [{dw - 1}:0]  {s}_tdata",
                f"input  wire logic [{kw - 1}:0]   {s}_tkeep",
                f"input  wire logic         {s}_tlast",
                f"input  wire logic         {s}_tvalid",
                f"output      logic         {s}_tready",
            ]})
    for conn in design["ext_out"]:
        s = conn["sig"]
        groups.append({
            "comment": f"AXI4-Stream master: connection {conn['id']} ({conn['from']} -> {conn['to']}, message {conn['message']})",
            "lines": [
                f"output      logic [{dw - 1}:0]  {s}_tdata",
                f"output      logic [{kw - 1}:0]   {s}_tkeep",
            ] + ([f"output      logic [63:0]  {s}_tuser"] if conn["stamp"] else []) + [
                f"output      logic         {s}_tlast",
                f"output      logic         {s}_tvalid",
                f"input  wire logic         {s}_tready",
            ]})
    for n, group in enumerate(groups):
        group["last"] = n == len(groups) - 1
    open_ports = [{"role": b["port"]["role"], "net": b["open_net"]}
                  for inst in design["instances"] for b in inst["bindings"] if b["conn"] is None]
    return groups, open_ports


def _regmap_json(design: dict, comp: dict) -> str:
    """Machine-readable register map of one component."""
    doc = {
        "regmap_version": "0.1.0",
        "component": comp["id"],
        "model_id": design["model_id"],
        "deployment": design["deployment"],
        "board": design["board"]["id"],
        "tool_version": design["tool_version"],
        "bus": {"protocol": "axi4-lite", "data_bits": 32, "addr_bits": comp["addr_bits"],
                "window_bytes": 1 << comp["addr_bits"], "span_bytes": comp["span"],
                "unmapped_response": "SLVERR", "read_only_write_response": comp["ro_write_response"].upper(),
                "low_address_bits": "ignored (word-aligned decode, WSTRB selects the bytes)",
                "wide_registers": "64-bit: write LO then HI (HI commits both atomically); read LO then HI "
                                  "(LO captures HI)"},
        "id_value": comp["id_value"],
        "version_value": comp["version_value"],
        "registers": [
            {"name": r["name"], "offset": r["offset"], "access": r["access"], "source": r["source"],
             "bits": r["bits"], "mask": r["mask"], "reset": r["reset"], "property": r["property"],
             "part": r["part"], "description": r["description"],
             "fields": [dict(f) for f in r["fields"]]}
            for r in comp["regs"]],
        "properties": [
            {"id": p["id"], "index": p["index"], "type": p["type"], "access": p["access"], "bits": p["bits"],
             "offset": p["offset"], "registers": list(p["reg_names"]), "default": p["default"],
             "default_raw": p["default_raw"], "core_port": p["sig"]}
            for p in comp["props"]],
        "streams": {
            "data_bits": comp["data_bits"], "keep_bits": comp["keep_bits"],
            "framing": "one message = one packet; packet bytes = WaveForge wire encoding without the "
                       "24-byte frame header; little-endian byte packing; TKEEP marks valid bytes; TLAST on the final beat",
            "ports": [
                {"id": p["id"], "direction": p["direction"], "role": "slave" if p["role"] == "s" else "master",
                 "signal_prefix": p["sig"], "interface": p["interface"], "message": p["message"],
                 "max_packet_bytes": p["max_bytes"], "type_hash32": p["type_hash32"]}
                for p in comp["ports"]]},
        "clock_domains": [{"name": "clk", "reset": "rst_n", "reset_kind": "synchronous, active low"}],
        "status": "simulated with Verilator only; not synthesised, not timed, not run on hardware",
    }
    return json.dumps(doc, indent=2) + "\n"


def plan(ir: dict) -> list[Artifact]:
    design = fpga_model.build(ir)
    if design is None:
        return []
    env = _env()
    arts: list[Artifact] = []

    def emit(path: str, template: str, origin: str, ownership: str = "generated", **ctx) -> None:
        text = env.get_template(template).render(d=design, **ctx)
        arts.append(Artifact(path=path, content=text, ownership=ownership, backend="fpga", origin=origin))

    def raw(path: str, template: str) -> None:
        text = (_TEMPLATES / template).read_text(encoding="utf-8")
        arts.append(Artifact(path=f"{BASE}/{path}", content=text, backend="fpga", origin="tool"))

    lib = library_sources()
    for name, text in lib:
        arts.append(Artifact(path=f"{BASE}/rtl/lib/{name}", content=text, backend="fpga", origin="library:hdl"))

    for comp in design["components"]:
        cid = comp["id"]
        origin = f"component:{cid}"
        emit(f"{BASE}/rtl/{cid}_regs_pkg.sv", "regs_pkg.sv.j2", origin, c=comp)
        pkg_text, pkg = arts[-1].content, f"{cid}_regs_pkg"
        for name in ("regs", "wrapper"):
            emit(f"{BASE}/rtl/{cid}_{name}.sv", f"{name}.sv.j2", origin, c=comp)
            arts[-1] = Artifact(path=arts[-1].path, content=_qualify_package(arts[-1].content, pkg_text, pkg),
                                ownership=arts[-1].ownership, backend=arts[-1].backend, origin=arts[-1].origin)
        emit(f"user/{cid}/{cid}_core.sv", "core.sv.j2", origin, ownership="user", c=comp)

        emit(f"{BASE}/include/{cid}_regs.h", "regs.h.j2", origin, c=comp)
        emit(f"{BASE}/{cid}_regs.md", "regs.md.j2", origin, c=comp)
        emit(f"{BASE}/sim/tb_{cid}.cpp", "tb.cpp.j2", origin, c=comp)
        arts.append(Artifact(path=f"{BASE}/{cid}_regs.json", content=_regmap_json(design, comp), backend="fpga",
                             origin=origin))

    process_origin = f"process:{design['process']['id']}"
    lib_names = [name for name, _ in lib]
    groups, open_ports = _top_port_groups(design)
    emit(f"{BASE}/rtl/{design['top']}.sv", "pl_top.sv.j2", process_origin, port_groups=groups, open_ports=open_ports)
    emit(f"{BASE}/files.f", "files.f.j2", process_origin, lib_names=lib_names)
    emit(f"{BASE}/README.md", "README.md.j2", process_origin, lib_names=lib_names)
    if design["has_device_part"]:
        # Only for a deployment on a real device: `create_project -part verilator` cannot work.
        emit(f"{BASE}/vivado/create_project.tcl", "create_project.tcl.j2", process_origin, lib_names=lib_names)
    emit(f"{BASE}/sim/Makefile", "sim_Makefile.j2", process_origin, lib_names=lib_names)
    raw("include/wf_reg_io.h", "wf_reg_io.h.tmpl")
    if design["time"]:
        raw("include/wf_pl_time_regs.h", "wf_pl_time_regs.h.tmpl")   # FPGA-XCVR: PL time counter accessors
    raw("sim/wf_fpga_sim.hpp", "wf_fpga_sim.hpp.tmpl")
    if design["verilated"]:
        emit(f"{BASE}/sim/CMakeLists.txt", "sim_CMakeLists.txt.j2", process_origin, lib_names=lib_names)
        emit(f"{BASE}/sim/wf_pl_sim_main.cpp", "pl_sim_main.cpp.j2", process_origin)
    return sorted(arts, key=lambda a: a.path)
