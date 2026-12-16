"""Session fixtures for the FPGA backend tests; the helpers live in fpga_support.py."""
from __future__ import annotations

import pytest

from fpga_support import HAVE_VERILATOR, generate, ref_ir, run, with_reference_core


@pytest.fixture(scope="session")
def host_full(tmp_path_factory):
    """Deployment host_full generated once with the reference core: {ir, out, user, fpga, sim}."""
    base = tmp_path_factory.mktemp("host_full")
    ir = ref_ir("host_full")
    out, user = base / "out", with_reference_core(base / "user")
    summary = generate(ir, out, user)
    return {"ir": ir, "out": out, "user": user, "fpga": out / "gen" / "fpga", "sim": out / "gen" / "fpga" / "sim",
            "summary": summary}


@pytest.fixture(scope="session")
def zcu102(tmp_path_factory):
    """Deployment zcu102 generated once into an empty user directory (skeleton core)."""
    base = tmp_path_factory.mktemp("zcu102")
    ir = ref_ir("zcu102")
    out, user = base / "out", base / "user"
    summary = generate(ir, out, user)
    return {"ir": ir, "out": out, "user": user, "fpga": out / "gen" / "fpga", "sim": out / "gen" / "fpga" / "sim",
            "summary": summary}


@pytest.fixture(scope="session")
def host_full_tb(host_full):
    """The reference testbench built and run once through the generated Makefile."""
    if not HAVE_VERILATOR:
        pytest.skip("verilator is not installed")
    proc = run(["make", "-C", host_full["sim"], "test"])
    binary = host_full["sim"] / "obj_dir" / "PhyLoopback" / "VPhyLoopback_wrapper"
    return {"proc": proc, "binary": binary}
