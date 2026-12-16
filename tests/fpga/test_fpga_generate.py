"""FPGA backend: what is generated (no simulator needed)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys

import pytest

from wf.artifacts import Artifact
from wf.generators import fpga
from wf.generators.fpga import model as fpga_model

from fpga_support import (REF_CORE, REPO, compile_model, generate, host_pack, ir_from, ref_ir, ref_model, run,
                          synthetic_model, with_reference_core)


def digest(artifacts: list[Artifact]) -> str:
    h = hashlib.sha256()
    for art in artifacts:
        h.update(f"{art.path}\0{art.ownership}\0{art.origin}\0{art.backend}\0".encode())
        h.update(art.content.encode())
    return h.hexdigest()


def by_path(artifacts: list[Artifact]) -> dict[str, Artifact]:
    return {a.path: a for a in artifacts}


# ---------------------------------------------------------------------------- shape of the output
def test_nothing_is_emitted_without_fpga_instances():
    for deployment in ("host_linux", "host_split"):
        assert fpga.plan(ref_ir(deployment)) == []


def test_generate_writes_no_fpga_directory_for_host_linux(tmp_path):
    summary = generate(ref_ir("host_linux"), tmp_path / "out", tmp_path / "user")
    assert summary["written"] == []
    assert not (tmp_path / "out" / "gen" / "fpga").exists()
    assert not (tmp_path / "user").exists()


EXPECTED_COMMON = {
    "gen/fpga/README.md", "gen/fpga/files.f",
    "gen/fpga/PhyLoopback_regs.json", "gen/fpga/PhyLoopback_regs.md",
    "gen/fpga/include/PhyLoopback_regs.h", "gen/fpga/include/wf_reg_io.h",
    "gen/fpga/rtl/PhyLoopback_regs_pkg.sv", "gen/fpga/rtl/PhyLoopback_regs.sv", "gen/fpga/rtl/PhyLoopback_wrapper.sv",
    "gen/fpga/rtl/RefWaveform_pl_top.sv",
    "gen/fpga/rtl/lib/wf_axis_register_slice.sv", "gen/fpga/rtl/lib/wf_sync_fifo.sv",
    # every module of the hand-written library is copied (WINNF-TIME added wf_time_counter.sv)
    *(f"gen/fpga/rtl/lib/{p.name}" for p in (REPO / "hdl").glob("*.sv")),
    "gen/fpga/sim/Makefile", "gen/fpga/sim/tb_PhyLoopback.cpp", "gen/fpga/sim/wf_fpga_sim.hpp",
    "user/PhyLoopback/PhyLoopback_core.sv",
}
VERILATED_ONLY = {"gen/fpga/sim/CMakeLists.txt", "gen/fpga/sim/wf_pl_sim_main.cpp"}
DEVICE_ONLY = {"gen/fpga/vivado/create_project.tcl"}     # review 05 F-07: only for a pack with a device part


def test_artifact_set_host_full_and_zcu102():
    full = by_path(fpga.plan(ref_ir("host_full")))
    hw = by_path(fpga.plan(ref_ir("zcu102")))
    assert set(full) == EXPECTED_COMMON | VERILATED_ONLY      # no Vivado script for part "verilator"
    assert set(hw) == EXPECTED_COMMON | DEVICE_ONLY          # no Verilated process on a hardware deployment
    for arts in (full, hw):
        for path, art in arts.items():
            assert art.backend == "fpga"
            assert (art.ownership == "user") == path.startswith("user/")
            assert art.content.endswith("\n") and "\r" not in art.content
            if not path.endswith("Makefile"):
                assert "\t" not in art.content, path
            assert not any(line != line.rstrip() for line in art.content.splitlines()), f"trailing blanks in {path}"
    # The library copies are byte-identical to hdl/.
    for name in ("wf_sync_fifo.sv", "wf_axis_register_slice.sv"):
        assert full[f"gen/fpga/rtl/lib/{name}"].content == (REPO / "hdl" / name).read_text()


def test_plan_is_deterministic_and_pure():
    ir = ref_ir("host_full")
    snapshot = json.dumps(ir, sort_keys=True)
    first, second = fpga.plan(ir), fpga.plan(json.loads(snapshot))
    assert json.dumps(ir, sort_keys=True) == snapshot, "plan() modified the IR"
    assert [a.path for a in first] == sorted(a.path for a in first)
    assert digest(first) == digest(second)
    # Same bytes from a fresh interpreter with another hash seed and working directory.
    code = ("import hashlib, json, sys\n"
            "from wf import compiler\n"
            "from wf.generators import fpga\n"
            "ir, _ = compiler.compile_file(sys.argv[1], 'host_full')\n"
            "h = hashlib.sha256()\n"
            "for a in fpga.plan(ir):\n"
            "    h.update(f'{a.path}\\0{a.ownership}\\0{a.origin}\\0{a.backend}\\0'.encode()); h.update(a.content.encode())\n"
            "print(h.hexdigest())\n")
    for seed in ("0", "12345"):
        proc = subprocess.run([sys.executable, "-c", code, str(REPO / "examples" / "ref_waveform" / "model.json")],
                              capture_output=True, text=True, cwd="/",
                              # PYTHONPATH: import wf from this checkout, not an installed copy of another tree.
                              env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO / "host"),
                                   "PYTHONDONTWRITEBYTECODE": "1"})
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == digest(first)


def test_no_host_paths_or_timestamps_in_output(host_full):
    text = "\n".join(a.content for a in fpga.plan(host_full["ir"]))
    assert str(REPO) not in text
    assert str(host_full["out"]) not in text and "/tmp/" not in text and "/home/" not in text
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", text), "looks like a date in generated output"


def test_generation_twice_is_stable_on_disk(tmp_path):
    ir = ref_ir("host_full")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(ir, out, user)
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    summary = generate(ir, out, user)
    after = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after
    assert summary["kept_user_files"] == ["user/PhyLoopback/PhyLoopback_core.sv"]


# ---------------------------------------------------------------------------- ownership
def test_user_core_is_created_once_and_never_overwritten(tmp_path):
    ir = ref_ir("host_full")
    out, user = tmp_path / "out", tmp_path / "user"
    first = generate(ir, out, user)
    core = user / "PhyLoopback" / "PhyLoopback_core.sv"
    assert "user/PhyLoopback/PhyLoopback_core.sv" in first["written"]
    skeleton = core.read_text()
    assert "USER-OWNED FILE" in skeleton and "module PhyLoopback_core" in skeleton
    assert "// wf:tb stream-model=none" in skeleton
    assert "GENERATED by WaveForge" not in skeleton

    core.write_text(skeleton + "\n// my change\n")
    second = generate(ir, out, user)
    assert second["kept_user_files"] == ["user/PhyLoopback/PhyLoopback_core.sv"]
    assert "user/PhyLoopback/PhyLoopback_core.sv" not in second["written"]
    assert core.read_text().endswith("// my change\n")
    # Another deployment and --force do not touch it either.
    from wf import compiler
    compiler.generate(ref_ir("zcu102"), tmp_path / "out_hw", ["fpga"], force=True, user_dir=user)
    compiler.generate(ir, out, ["fpga"], force=True, user_dir=user)
    assert core.read_text().endswith("// my change\n")


def test_generating_with_a_user_dir_leaves_the_examples_alone(tmp_path):
    before = hashlib.sha256(REF_CORE.read_bytes()).hexdigest()
    listing = sorted(p.name for p in REF_CORE.parent.iterdir())
    generate(ref_ir("host_full"), tmp_path / "out", with_reference_core(tmp_path / "user"))
    assert hashlib.sha256(REF_CORE.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in REF_CORE.parent.iterdir()) == listing
    # The copy in the temporary user directory was kept, not replaced by the skeleton.
    assert (tmp_path / "user" / "PhyLoopback" / "PhyLoopback_core.sv").read_bytes() == REF_CORE.read_bytes()


def test_wf_generate_cli_with_user_dir(tmp_path):
    proc = run(["wf", "generate", REPO / "examples" / "ref_waveform" / "model.json", "--deployment", "zcu102",
                "--out", tmp_path / "out", "--user-dir", tmp_path / "user", "--backends", "fpga", "--json"])
    assert proc.returncode == 0, proc.stderr
    assert "user/PhyLoopback/PhyLoopback_core.sv" in json.loads(proc.stdout)["written"]
    manifest = json.loads((tmp_path / "out" / "wf-manifest.json").read_text())
    owners = {f["path"]: f["ownership"] for f in manifest["files"]}
    assert owners["user/PhyLoopback/PhyLoopback_core.sv"] == "user"
    assert owners["gen/fpga/rtl/PhyLoopback_wrapper.sv"] == "generated"


# ---------------------------------------------------------------------------- register map
def test_register_map_of_the_reference_component(host_full):
    regmap = json.loads((host_full["fpga"] / "PhyLoopback_regs.json").read_text())
    table = [(r["name"], r["offset"], r["access"]) for r in regmap["registers"]]
    assert table == [("ID", 0x00, "ro"), ("VERSION", 0x04, "ro"), ("CONTROL", 0x08, "rw"), ("STATUS", 0x0C, "ro"),
                     ("PROP_GAIN", 0x10, "rw"), ("PROP_LOOP_COUNT", 0x14, "ro")]
    assert regmap["bus"] == {"protocol": "axi4-lite", "data_bits": 32, "addr_bits": 12, "window_bytes": 4096,
                             "span_bytes": 0x18, "unmapped_response": "SLVERR",
                             "read_only_write_response": "OKAY",       # review 05 F-11: the default
                             "low_address_bits": "ignored (word-aligned decode, WSTRB selects the bytes)",
                             "wide_registers": "64-bit: write LO then HI (HI commits both atomically); read LO "
                                               "then HI (LO captures HI)"}
    assert regmap["id_value"] == int(hashlib.sha256(b"waveforge.fpga.component:PhyLoopback").hexdigest()[:8], 16)
    assert regmap["version_value"] == (1 << 24) | (0 << 16) | (2 << 8) | 0      # layout 1, tool 0.2.0
    control = next(r for r in regmap["registers"] if r["name"] == "CONTROL")
    assert [(f["name"], f["lsb"], f["width"]) for f in control["fields"]] == [("ENABLE", 0, 1), ("SOFT_RESET", 1, 1)]
    gain = next(r for r in regmap["registers"] if r["name"] == "PROP_GAIN")
    assert gain["reset"] == 1 and gain["property"] == "gain"
    assert next(r for r in regmap["registers"] if r["name"] == "PROP_LOOP_COUNT")["reset"] is None
    ports = {p["id"]: p for p in regmap["streams"]["ports"]}
    assert ports["tx"]["role"] == "slave" and ports["rx"]["role"] == "master"
    burst = next(m for m in host_full["ir"]["messages"] if m["id"] == "Burst")
    assert ports["tx"]["max_packet_bytes"] == burst["max_wire_bytes"] == 266
    assert ports["tx"]["type_hash32"] == burst["type_hash32"]
    assert regmap["streams"]["data_bits"] == 32 and regmap["streams"]["keep_bits"] == 4


def test_register_map_layout_for_every_property_type(tmp_path):
    ir = ir_from(synthetic_model(), "sim", tmp_path)
    design = fpga_model.build(ir)
    framer = next(c for c in design["components"] if c["id"] == "Framer")
    layout = {r["name"]: (r["offset"], r["bits"], r["access"], r["reset"]) for r in framer["regs"]}
    assert layout["PROP_LEVEL"] == (0x10, 8, "rw", 7)
    assert layout["PROP_OFFSET"] == (0x14, 16, "rw", 0xFFFB)                   # -5, two's complement in 16 bits
    assert layout["PROP_INVERT"] == (0x18, 1, "rw", 1)
    assert layout["PROP_SCALE"] == (0x1C, 32, "rw", 0x3FC00000)                # 1.5f
    assert layout["PROP_EPOCH_LO"] == (0x20, 32, "rw", 0x9ABCDEF0)
    assert layout["PROP_EPOCH_HI"] == (0x24, 32, "rw", 0x12345678)
    assert layout["PROP_RATIO_LO"] == (0x28, 32, "rw", 0x00000000)             # -2.25 = 0xC002000000000000
    assert layout["PROP_RATIO_HI"] == (0x2C, 32, "rw", 0xC0020000)
    assert layout["PROP_BIAS_LO"] == (0x30, 32, "rw", 0xFFFFFFFF)
    assert layout["PROP_BIAS_HI"] == (0x34, 32, "rw", 0xFFFFFFFF)
    assert layout["PROP_WIDTH"] == (0x38, 16, "rw", 1024)
    assert layout["PROP_SAMPLES_LO"] == (0x3C, 32, "ro", None)
    assert layout["PROP_SAMPLES_HI"] == (0x40, 32, "ro", None)
    assert layout["PROP_PEAK"] == (0x44, 32, "ro", None)
    assert layout["PROP_LOCKED"] == (0x48, 1, "ro", None)
    assert layout["PROP_ERRORS"] == (0x4C, 16, "ro", None)
    assert framer["span"] == 0x50
    offsets = [r["offset"] for r in framer["regs"]]
    assert offsets == list(range(0, 0x50, 4)), "registers must be contiguous words without overlap"
    # Instance values (model overrides) are what the FPGA process writes at start-up.
    fr = next(i for i in design["instances"] if i["id"] == "fr")
    values = {v["id"]: v["raw"] for v in fr["values"]}
    assert values["level"] == 200 and values["scale"] == 0x3E800000 and values["offset"] == 0xFFFB
    # Component identifiers differ.
    assert len({c["id_value"] for c in design["components"]}) == len(design["components"])


def test_top_level_netlist_of_the_synthetic_model(tmp_path):
    ir = ir_from(synthetic_model(), "sim", tmp_path)
    design = fpga_model.build(ir)
    assert [c["id"] for c in design["ext_in"]] == ["c_in"]
    assert [c["id"] for c in design["ext_out"]] == ["c_out"]
    assert [c["id"] for c in design["internal"]] == ["c_mid", "c_mid2"]
    assert [i["suggested_offset"] for i in design["instances"]] == [0x0000, 0x1000, 0x2000]
    top = by_path(fpga.plan(ir))["gen/fpga/rtl/Synth_pl_top.sv"].content
    for needle in ("Framer_wrapper u_fr", "Mixer_wrapper u_mx1", "Mixer_wrapper u_mx2",
                   "fr_s_axi_awaddr", "mx1_s_axi_awaddr", "mx2_s_axi_awaddr",
                   "s_c_in_tdata", "m_c_out_tdata", "w_c_mid_tdata", "w_c_mid2_tvalid",
                   "nc_fr_aux_in_tready", "nc_fr_aux_out_tvalid"):
        assert needle in top, needle
    assert ".m_out_tdata  (w_c_mid_tdata)" in top and ".s_a_tdata  (w_c_mid_tdata)" in top
    assert ".m_aux_out_tready (1'b1)" in top and ".s_aux_in_tvalid (1'b0)" in top


# ---------------------------------------------------------------------------- honesty statements
def test_vivado_script_is_marked_untested_and_sets_the_part(zcu102, host_full):
    tcl = (zcu102["fpga"] / "vivado" / "create_project.tcl").read_text()
    head = "\n".join(tcl.splitlines()[:12])
    assert "UNTESTED" in head and "has never been run" in head
    assert 'set part "xczu9eg-ffvb1156-2-e"' in tcl
    assert zcu102["ir"]["board"]["fpga"]["part"] == "xczu9eg-ffvb1156-2-e"
    assert "create_project" in tcl and "-part $part" in tcl and 'set top  "RefWaveform_pl_top"' in tcl
    for src in ("wf_sync_fifo.sv", "wf_axis_register_slice.sv", "PhyLoopback_regs_pkg.sv", "PhyLoopback_regs.sv",
                "PhyLoopback_wrapper.sv", "RefWaveform_pl_top.sv", "PhyLoopback_core.sv"):
        assert src in tcl, src
    assert "Timing closure" in tcl and "belong to the user" in tcl
    # No constraints are generated or claimed.
    assert "create_clock" not in tcl and not list(zcu102["fpga"].rglob("*.xdc"))
    assert "SOURCE PROJECT for packaging" in tcl and "not an implementable design" in tcl
    # F-07: `create_project -part verilator` cannot work, so a simulation deployment gets no script.
    assert not (host_full["fpga"] / "vivado").exists()
    readme = " ".join((host_full["fpga"] / "README.md").read_text().split())
    assert "No Vivado project script is generated" in readme and "create_project.tcl" not in readme


@pytest.mark.parametrize("data_bits", [0, 4, 12])
def test_stream_width_that_is_not_whole_bytes_is_rejected_by_the_generator(tmp_path, data_bits):
    """F-05: a TDATA width the library RTL refuses never reaches an HDL tool (not all of them stop on it).

    The board-pack schema refuses it first; the generator checks again for an IR built another way."""
    ir, diags = compile_model(ref_model(), "host_full", tmp_path, pack=host_pack(data_bits=data_bits))
    assert ir is None and any("axi_stream_data_bits" in d.format() for d in diags.items)
    ir = ref_ir("host_full")
    ir["board"]["fpga"]["axi_stream_data_bits"] = data_bits
    with pytest.raises(fpga.FpgaBackendError, match="whole number of bytes"):
        fpga.plan(ir)


def test_docs_state_the_limits(zcu102):
    readme = (zcu102["fpga"] / "README.md").read_text()
    flat = " ".join(readme.split())
    assert "Timing closure and clock-domain-crossing (CDC) sign-off belong to the user." in flat
    assert "`vivado/create_project.tcl` is **untested**" in flat
    assert "simulated with Verilator only" in flat
    assert "One clock domain per FPGA instance." in flat
    assert "| `phy` | `PhyLoopback` | `clk` | `rst_n` | `phy_s_axi_*` |" in readme
    assert "one separate AXI4-Lite slave port per instance" in flat
    assert "illustrative" in flat                                    # the zcu102 pack is illustrative
    assert "No clock, I/O or timing constraints are generated." in flat
    for word in ("compliant", "conformant", "certified", "timing closure achieved", "meets timing"):
        assert word not in readme.lower()
    regs_md = (zcu102["fpga"] / "PhyLoopback_regs.md").read_text()
    assert "Timing closure and clock-domain-crossing sign-off belong to the user." in " ".join(regs_md.split())
    assert "| `0x010` | `PROP_GAIN` | rw | 32 | `0x00000001` |" in regs_md


def test_stream_framing_contract_is_in_comments_and_docs(host_full):
    wrapper = (host_full["fpga"] / "rtl" / "PhyLoopback_wrapper.sv").read_text()
    top = (host_full["fpga"] / "rtl" / "RefWaveform_pl_top.sv").read_text()
    readme = (host_full["fpga"] / "README.md").read_text()
    regs_md = (host_full["fpga"] / "PhyLoopback_regs.md").read_text()
    skeleton = by_path(fpga.plan(host_full["ir"]))["user/PhyLoopback/PhyLoopback_core.sv"].content
    for text in (wrapper, top, readme, regs_md, skeleton):
        flat = " ".join(text.replace("//", " ").split())
        assert "STREAM FRAMING CONTRACT" in flat
        assert "One message = one packet." in flat
        assert "The 24-byte inter-process frame header is NOT part of the packet." in flat
        assert "packed little-endian into TDATA" in flat
        assert "TLAST is set on the final beat" in flat


# ---------------------------------------------------------------------------- limits are reported, not hidden
def only_error(model: dict, deployment: str, tmp_path, pack: dict | None = None):
    """Compile a model the semantic rules must reject; return its single error diagnostic.

    These limits of the FPGA backend are checked by the compiler (with a model path), so the
    model never reaches fpga.plan(); the backend keeps its own check as a second line."""
    ir, diags = compile_model(model, deployment, tmp_path, pack)
    errors = [d for d in diags.items if d.severity == "error"]
    assert ir is None and len(errors) == 1, [d.format() for d in diags.items]
    return errors[0]


def test_fan_in_on_an_fpga_port_is_rejected(tmp_path):
    model = ref_model()
    model["components"].append({
        "id": "Second", "kind": "application",
        "ports": [{"id": "tx", "direction": "uses", "interface": "BurstPush"}], "properties": [],
        "implementations": [{"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
                             "contexts": [{"id": "c", "priority": 1, "stack_bytes": 65536}], "timers": [], "handlers": []}]})
    model["assembly"]["instances"].append({"id": "second", "component": "Second"})
    model["assembly"]["connections"].append(
        {"id": "c_second_phy", "from": "second.tx", "to": "phy.tx", "class": "data", "queue_depth": 4, "overflow": "return_full"})
    dep = next(d for d in model["deployments"] if d["id"] == "host_full")
    dep["placements"].append({"instance": "second", "domain": "apu", "implementation": "linux_c"})
    dep["bindings"].append({"connection": "c_second_phy", "transport": "axi_stream"})
    err = only_error(model, "host_full", tmp_path)
    assert err.rule_id == "E-FPGA-04" and err.path.startswith("/deployments/")
    assert "'phy.tx'" in err.message and "2 connections" in err.message and "stream merger" in err.message


def test_register_map_that_does_not_fit_is_rejected(tmp_path):
    err = only_error(ref_model(), "host_full", tmp_path, pack=host_pack(addr_bits=4))   # 16 bytes: standard registers only
    assert err.rule_id == "E-FPGA-03" and err.path.startswith("/deployments/")
    assert "register map needs 24 bytes" in err.message and "16 bytes" in err.message


def test_property_ids_that_collide_in_upper_case_are_rejected(tmp_path):
    model = ref_model()
    phy = next(c for c in model["components"] if c["id"] == "PhyLoopback")
    phy["properties"].append({"id": "GAIN", "type": "u8", "default": 0, "access": "readwrite"})
    err = only_error(model, "host_full", tmp_path)
    assert err.rule_id == "E-NAME-01" and err.path.startswith("/components/")
    assert "'GAIN'" in err.message and "'gain'" in err.message and "differ only in upper and lower case" in err.message


# ---------------------------------------------------------------------------- C header
C_PROBE = r"""
#include <stdio.h>
#include <string.h>
#include "PhyLoopback_regs.h"

static uint32_t regs[PHYLOOPBACK_REGS_SPAN_BYTES / 4u];
static unsigned reads, writes;
static uint32_t rd(void *ctx, uint32_t off) { reads++; return ((uint32_t *)ctx)[off / 4u]; }
static void wr(void *ctx, uint32_t off, uint32_t v) { writes++; ((uint32_t *)ctx)[off / 4u] = v; }

int main(void)
{
    const wf_reg_io io = {rd, wr, regs};
    wf_reg_io mm;
    int bad = 0;

    printf("ID %u\nVERSION %u\nCONTROL %u\nSTATUS %u\nPROP_GAIN %u\nPROP_LOOP_COUNT %u\n",
           PHYLOOPBACK_REG_ID_OFFSET, PHYLOOPBACK_REG_VERSION_OFFSET, PHYLOOPBACK_REG_CONTROL_OFFSET,
           PHYLOOPBACK_REG_STATUS_OFFSET, PHYLOOPBACK_REG_PROP_GAIN_OFFSET, PHYLOOPBACK_REG_PROP_LOOP_COUNT_OFFSET);
    printf("id_value %u\nversion_value %u\nspan %u\naddr_bits %u\ncount %u\ngain_reset %u\ncontrol_reset %u\n",
           PHYLOOPBACK_REGS_ID_VALUE, PHYLOOPBACK_REGS_VERSION_VALUE, PHYLOOPBACK_REGS_SPAN_BYTES,
           PHYLOOPBACK_REGS_ADDR_BITS, PHYLOOPBACK_REGS_COUNT, PHYLOOPBACK_REG_PROP_GAIN_RESET,
           PHYLOOPBACK_REG_CONTROL_RESET);
    printf("enable_mask %u\nsoft_reset_mask %u\ngain_mask %u\ncontrol_mask %u\n", PHYLOOPBACK_CONTROL_ENABLE_MASK,
           PHYLOOPBACK_CONTROL_SOFT_RESET_MASK, PHYLOOPBACK_REG_PROP_GAIN_MASK, PHYLOOPBACK_REG_CONTROL_MASK);

    regs[0] = PHYLOOPBACK_REGS_ID_VALUE;
    bad += !PhyLoopback_regs_id_ok(&io);
    regs[0] = 0;
    bad += PhyLoopback_regs_id_ok(&io);
    PhyLoopback_regs_set_gain(&io, 0xDEADBEEFu);
    bad += regs[PHYLOOPBACK_REG_PROP_GAIN_OFFSET / 4u] != 0xDEADBEEFu;
    bad += PhyLoopback_regs_get_gain(&io) != 0xDEADBEEFu;
    regs[PHYLOOPBACK_REG_PROP_LOOP_COUNT_OFFSET / 4u] = 1234u;
    bad += PhyLoopback_regs_get_loop_count(&io) != 1234u;
    PhyLoopback_regs_write_control(&io, 0u);
    PhyLoopback_regs_soft_reset(&io, true);
    PhyLoopback_regs_enable(&io, true);
    bad += PhyLoopback_regs_read_control(&io) != 3u;
    PhyLoopback_regs_soft_reset(&io, false);
    bad += regs[PHYLOOPBACK_REG_CONTROL_OFFSET / 4u] != 1u;
    regs[PHYLOOPBACK_REG_STATUS_OFFSET / 4u] = 77u;
    bad += PhyLoopback_regs_read_status(&io) != 77u;
    bad += PhyLoopback_regs_read_version(&io) != regs[1];
    /* The memory-mapped implementation reads and writes the same words. */
    mm = wf_reg_io_mmio(regs);
    bad += PhyLoopback_regs_get_gain(&mm) != 0xDEADBEEFu;
    PhyLoopback_regs_set_gain(&mm, 5u);
    bad += regs[PHYLOOPBACK_REG_PROP_GAIN_OFFSET / 4u] != 5u;
    printf("bad %d\n", bad);
    return bad != 0;
}
"""


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_c_header_compiles_and_matches_the_json_map(host_full, tmp_path):
    inc = host_full["fpga"] / "include"
    (tmp_path / "probe.c").write_text(C_PROBE)
    exe = tmp_path / "probe"
    cc = run(["gcc", "-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror", f"-I{inc}",
              tmp_path / "probe.c", "-o", exe])
    assert cc.returncode == 0, cc.stderr
    proc = run([exe])
    assert proc.returncode == 0, proc.stdout
    got = {k: int(v) for k, v in (line.split() for line in proc.stdout.splitlines())}
    regmap = json.loads((host_full["fpga"] / "PhyLoopback_regs.json").read_text())
    for reg in regmap["registers"]:
        assert got[reg["name"]] == reg["offset"], reg["name"]
    assert got["id_value"] == regmap["id_value"] and got["version_value"] == regmap["version_value"]
    assert got["span"] == regmap["bus"]["span_bytes"] and got["addr_bits"] == regmap["bus"]["addr_bits"]
    assert got["count"] == len(regmap["registers"])
    assert got["gain_reset"] == 1 and got["control_reset"] == 0
    assert got["enable_mask"] == 1 and got["soft_reset_mask"] == 2
    assert got["gain_mask"] == 0xFFFFFFFF and got["control_mask"] == 3
    assert got["bad"] == 0
    # The header is also valid C++ and C11.
    if shutil.which("g++"):
        (tmp_path / "probe.cpp").write_text('#include "PhyLoopback_regs.h"\nint main() { return 0; }\n')
        cxx = run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{inc}", "-fsyntax-only", tmp_path / "probe.cpp"])
        assert cxx.returncode == 0, cxx.stderr


C_LOCK_PROBE = r"""
#include <stdio.h>
static int depth, locks, bad;
#define WF_REG_LOCK(io) ((void)(io), locks++, depth++)
#define WF_REG_UNLOCK(io) ((void)(io), bad += (depth != 1), depth--)
#include "PhyLoopback_regs.h"

static uint32_t regs[PHYLOOPBACK_REGS_SPAN_BYTES / 4u];
static uint32_t rd(void *ctx, uint32_t off) { bad += (depth != 1); return ((uint32_t *)ctx)[off / 4u]; }
static void wr(void *ctx, uint32_t off, uint32_t v) { bad += (depth != 1); ((uint32_t *)ctx)[off / 4u] = v; }

int main(void)
{
    const wf_reg_io io = {rd, wr, regs};
    PhyLoopback_regs_enable(&io, true);
    PhyLoopback_regs_soft_reset(&io, true);
    printf("locks %d bad %d control %u\n", locks, bad, (unsigned)regs[PHYLOOPBACK_REG_CONTROL_OFFSET / 4u]);
    return 0;
}
"""


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_c_header_read_modify_write_calls_the_lock_hook(host_full, tmp_path):
    """Review 05 F-08: the accessors with more than one bus access run inside WF_REG_LOCK/UNLOCK;
    byte order and thread rules are stated in the headers."""
    inc = host_full["fpga"] / "include"
    (tmp_path / "lock.c").write_text(C_LOCK_PROBE)
    cc = run(["gcc", "-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", f"-I{inc}", tmp_path / "lock.c",
              "-o", tmp_path / "lock"])
    assert cc.returncode == 0, cc.stderr
    proc = run([tmp_path / "lock"])
    assert proc.stdout.split() == ["locks", "2", "bad", "0", "control", "3"], proc.stdout
    io_h = " ".join((inc / "wf_reg_io.h").read_text().split())
    assert "little-endian CPU" in io_h and "the interface has no lock" in io_h
    assert "Use from one thread, or serialise" in " ".join((inc / "PhyLoopback_regs.h").read_text().split())


C_TYPES_PROBE = r"""
#include <stdio.h>
#include "Framer_regs.h"

static uint32_t regs[FRAMER_REGS_SPAN_BYTES / 4u];
static uint32_t rd(void *ctx, uint32_t off) { return ((uint32_t *)ctx)[off / 4u]; }
static void wr(void *ctx, uint32_t off, uint32_t v) { ((uint32_t *)ctx)[off / 4u] = v; }

int main(void)
{
    const wf_reg_io io = {rd, wr, regs};
    int bad = 0;

    Framer_regs_set_level(&io, 200u);        bad += Framer_regs_get_level(&io) != 200u;
    Framer_regs_set_offset(&io, -5);         bad += Framer_regs_get_offset(&io) != -5;
    bad += regs[FRAMER_REG_PROP_OFFSET_OFFSET / 4u] != 0xFFFBu;                 /* low 16 bits only */
    Framer_regs_set_invert(&io, true);       bad += Framer_regs_get_invert(&io) != true;
    Framer_regs_set_scale(&io, 1.5f);        bad += Framer_regs_get_scale(&io) != 1.5f;
    bad += regs[FRAMER_REG_PROP_SCALE_OFFSET / 4u] != 0x3FC00000u;
    Framer_regs_set_epoch(&io, 0x123456789ABCDEF0ull);
    bad += Framer_regs_get_epoch(&io) != 0x123456789ABCDEF0ull;
    bad += regs[FRAMER_REG_PROP_EPOCH_LO_OFFSET / 4u] != 0x9ABCDEF0u || regs[FRAMER_REG_PROP_EPOCH_HI_OFFSET / 4u] != 0x12345678u;
    Framer_regs_set_ratio(&io, -2.25);       bad += Framer_regs_get_ratio(&io) != -2.25;
    Framer_regs_set_bias(&io, -3);           bad += Framer_regs_get_bias(&io) != -3;
    Framer_regs_set_width(&io, 65535u);      bad += Framer_regs_get_width(&io) != 65535u;
    regs[FRAMER_REG_PROP_SAMPLES_LO_OFFSET / 4u] = 7u;
    regs[FRAMER_REG_PROP_SAMPLES_HI_OFFSET / 4u] = 1u;
    bad += Framer_regs_get_samples(&io) != 0x100000007ull;
    regs[FRAMER_REG_PROP_PEAK_OFFSET / 4u] = 0xFFFFFFF9u;
    bad += Framer_regs_get_peak(&io) != -7;
    regs[FRAMER_REG_PROP_LOCKED_OFFSET / 4u] = 1u;
    bad += !Framer_regs_get_locked(&io);
    regs[FRAMER_REG_PROP_ERRORS_OFFSET / 4u] = 0xBEEFu;
    bad += Framer_regs_get_errors(&io) != 0xBEEFu;
    printf("bad %d\n", bad);
    return bad != 0;
}
"""


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_c_accessors_for_every_property_type(tmp_path):
    ir = ir_from(synthetic_model(), "sim", tmp_path / "model")
    generate(ir, tmp_path / "out", tmp_path / "user")
    inc = tmp_path / "out" / "gen" / "fpga" / "include"
    (tmp_path / "probe.c").write_text(C_TYPES_PROBE)
    cc = run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror", f"-I{inc}", tmp_path / "probe.c", "-o",
              tmp_path / "probe"])
    assert cc.returncode == 0, cc.stderr
    proc = run([tmp_path / "probe"])
    assert proc.returncode == 0 and proc.stdout.strip() == "bad 0", proc.stdout
    # Read-only properties have no setter.
    header = (inc / "Framer_regs.h").read_text()
    assert "Framer_regs_set_samples" not in header and "Framer_regs_get_samples" in header
    assert "Mixer_regs_get_" not in (inc / "Mixer_regs.h").read_text()


# ---------------------------------------------------------------------------- open-source tools (review 05, F-06)
def _rtl_sources(fpga_dir, user_dir) -> list:
    rtl = fpga_dir / "rtl"
    return [rtl / "lib" / "wf_sync_fifo.sv", rtl / "lib" / "wf_axis_register_slice.sv", rtl / "PhyLoopback_regs_pkg.sv",
            rtl / "PhyLoopback_regs.sv", rtl / "PhyLoopback_wrapper.sv", rtl / "RefWaveform_pl_top.sv",
            user_dir / "PhyLoopback" / "PhyLoopback_core.sv"]


def test_generated_rtl_has_no_package_import_in_a_module_header(host_full):
    """`module m import p::*; (...)` is rejected by Yosys; the generated RTL uses qualified names."""
    for path in (host_full["fpga"] / "rtl").glob("*.sv"):
        assert not re.search(r"^\s*import\s+\w+::\*;", path.read_text(), re.M), path.name
    wrapper = (host_full["fpga"] / "rtl" / "PhyLoopback_wrapper.sv").read_text()
    assert "PhyLoopback_regs_pkg::STREAM_DATA_W" in wrapper and "PhyLoopback_regs_pkg::ADDR_W" in wrapper


@pytest.mark.skipif(shutil.which("yosys") is None, reason="yosys is not installed")
def test_yosys_reads_and_elaborates_the_generated_rtl(host_full):
    files = " ".join(str(f) for f in _rtl_sources(host_full["fpga"], host_full["user"]))
    proc = run(["yosys", "-q", "-p", f"read_verilog -sv {files}; hierarchy -check -top RefWaveform_pl_top; proc; check -assert"])
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]


@pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog is not installed")
def test_icarus_compiles_the_generated_rtl(host_full, tmp_path):
    proc = run(["iverilog", "-g2012", "-Wall", "-o", tmp_path / "a.out", "-s", "RefWaveform_pl_top",
                *_rtl_sources(host_full["fpga"], host_full["user"])])
    assert proc.returncode == 0 and proc.stderr.strip() == "", proc.stderr


@pytest.mark.parametrize("tool", ["iverilog", "yosys"])
@pytest.mark.parametrize("module,param,bad", [("wf_sync_fifo", "DEPTH", [3, 12, 1, 0]),
                                              ("wf_axis_register_slice", "DATA_W", [12, 4, 0])])
def test_library_parameter_guards_stop_every_tool(tmp_path, tool, module, param, bad):
    """Review 05 F-05: an illegal DEPTH or DATA_W stops Icarus and Yosys too, not only Verilator."""
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed")
    src = REPO / "hdl" / f"{module}.sv"
    good = {"DEPTH": 16, "DATA_W": 32}[param]
    for value in [good] + bad:
        if tool == "iverilog":
            proc = run(["iverilog", "-g2012", "-o", tmp_path / "a.out", "-s", module, f"-P{module}.{param}={value}", src])
        else:
            proc = run(["yosys", "-q", "-p", f"read_verilog -sv {src}; chparam -set {param} {value} {module}; "
                                             f"hierarchy -check -top {module}"])
        assert (proc.returncode == 0) == (value == good), f"{tool} {param}={value}: {proc.stdout[-500:]}{proc.stderr[-500:]}"


def test_wf_run_summary_surfaces_frames_abandoned_by_the_fpga_bridge():
    """Review 05 F-03: the per-connection "abandoned" counts of the Verilated bridge (which then ends
    with status failed) are carried into the merged run summary, per link and in total."""
    from wf import buildsys
    bridge = {"status": "failed", "failed_step": "stop", "heap_guard": False, "connections": {
        "c_mac_phy": {"role": "rx", "received": 40, "delivered": 38, "undelivered": 2, "ring_left": 30, "abandoned": 32},
        "c_phy_mac": {"role": "tx", "sent": 32, "delivered": 32, "unsent": 1, "partial": 0, "abandoned": 1}}}
    summary = buildsys._merge_summary(ref_ir("host_full"), {"pl_sim": {"result": bridge}})
    assert summary["abandoned_at_stop"] == 33
    assert summary["connections"]["c_mac_phy"]["abandoned"] == 32 and summary["connections"]["c_phy_mac"]["abandoned"] == 1
    assert summary["connections"]["c_mac_phy"]["sides"]["rx"]["ring_left"] == 30
