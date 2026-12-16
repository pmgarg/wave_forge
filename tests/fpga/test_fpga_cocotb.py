"""FPGA backend: optional second simulator. The reference shell under cocotb on Icarus Verilog
(4-state), including a check that no handshake output is ever X or Z after reset."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from fpga_support import REF_CORE

try:
    import cocotb  # noqa: F401
    from cocotb_tools.check_results import get_results
    from cocotb_tools.runner import get_runner
    HAVE_COCOTB = True
except ImportError:      # cocotb is optional for this package
    HAVE_COCOTB = False

pytestmark = [
    pytest.mark.skipif(not HAVE_COCOTB, reason="cocotb is not installed (optional)"),
    pytest.mark.skipif(shutil.which("iverilog") is None, reason="Icarus Verilog is not installed (optional)"),
]


def test_reference_shell_under_cocotb_on_icarus(host_full, tmp_path, monkeypatch):
    # The runner hands sys.path to the simulator's embedded interpreter as PYTHONPATH.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent / "cocotb_tb"))
    rtl = host_full["fpga"] / "rtl"
    regmap = json.loads((host_full["fpga"] / "PhyLoopback_regs.json").read_text())
    sources = [rtl / "lib" / "wf_sync_fifo.sv", rtl / "lib" / "wf_axis_register_slice.sv", rtl / "PhyLoopback_regs_pkg.sv",
               rtl / "PhyLoopback_regs.sv", rtl / "PhyLoopback_wrapper.sv", REF_CORE]
    runner = get_runner("icarus")
    runner.build(sources=sources, hdl_toplevel="PhyLoopback_wrapper", build_dir=tmp_path / "build", build_args=["-g2012"],
                 timescale=("1ns", "1ps"), always=True)
    results = runner.test(
        test_module="cocotb_phy_wrapper", hdl_toplevel="PhyLoopback_wrapper", build_dir=tmp_path / "build",
        test_dir=tmp_path / "run", results_xml=str(tmp_path / "results.xml"),
        extra_env={
            "WF_TB_ID_VALUE": str(regmap["id_value"]),
            "WF_TB_VERSION_VALUE": str(regmap["version_value"]),
            "WF_TB_MAX_BYTES": str(regmap["streams"]["ports"][0]["max_packet_bytes"]),
            "WF_TB_BYTES_PER_BEAT": str(regmap["streams"]["keep_bits"]),
        })
    tests, failed = get_results(Path(results))
    assert tests == 1 and failed == 0, f"cocotb: {failed} of {tests} failed (see {results})"
