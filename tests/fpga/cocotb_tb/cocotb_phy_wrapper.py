"""cocotb testbench of PhyLoopback_wrapper (reference core), run on Icarus Verilog.

A second, independent check next to the generated Verilator testbench. Icarus is a 4-state
simulator, so this run also shows what Verilator cannot: no output of the shell may be X or Z
once reset is released (unreset data registers must stay hidden behind their valid bits).
Started by tests/fpga/test_fpga_cocotb.py through the cocotb runner; not collected by pytest.
"""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

ID_VALUE = int(os.environ["WF_TB_ID_VALUE"], 0)
VERSION_VALUE = int(os.environ["WF_TB_VERSION_VALUE"], 0)
MAX_BYTES = int(os.environ["WF_TB_MAX_BYTES"], 0)
BYTES_PER_BEAT = int(os.environ["WF_TB_BYTES_PER_BEAT"], 0)
REG_CONTROL, REG_STATUS, REG_GAIN, REG_LOOP_COUNT, FIRST_UNMAPPED = 0x08, 0x0C, 0x10, 0x14, 0x18

CONTROL_OUTPUTS = ("s_axi_awready", "s_axi_wready", "s_axi_bvalid", "s_axi_arready", "s_axi_rvalid",
                   "s_tx_tready", "m_rx_tvalid")


async def tick(dut):
    await RisingEdge(dut.clk)


async def reset(dut):
    for name in ("s_axi_awvalid", "s_axi_wvalid", "s_axi_bready", "s_axi_arvalid", "s_axi_rready", "s_tx_tvalid",
                 "s_tx_tlast", "m_rx_tready", "s_axi_awaddr", "s_axi_araddr", "s_axi_wdata", "s_axi_wstrb",
                 "s_axi_awprot", "s_axi_arprot", "s_tx_tdata", "s_tx_tkeep"):
        getattr(dut, name).value = 0
    dut.rst_n.value = 0
    for _ in range(8):
        await tick(dut)
    dut.rst_n.value = 1
    await tick(dut)


async def axil_write(dut, addr, data, strb=0xF):
    dut.s_axi_awaddr.value = addr
    dut.s_axi_awvalid.value = 1
    dut.s_axi_wdata.value = data
    dut.s_axi_wstrb.value = strb
    dut.s_axi_wvalid.value = 1
    dut.s_axi_bready.value = 1
    aw_done = w_done = False
    for _ in range(100):
        await ReadOnly()
        aw_fire = not aw_done and dut.s_axi_awready.value == 1
        w_fire = not w_done and dut.s_axi_wready.value == 1
        b_fire = dut.s_axi_bvalid.value == 1
        resp = int(dut.s_axi_bresp.value) if b_fire else None
        await tick(dut)
        if aw_fire:
            aw_done = True
            dut.s_axi_awvalid.value = 0
        if w_fire:
            w_done = True
            dut.s_axi_wvalid.value = 0
        if b_fire:
            assert aw_done and w_done, "BVALID before the request was accepted"
            dut.s_axi_bready.value = 0
            return resp
    raise AssertionError("AXI4-Lite write timed out")


async def axil_read(dut, addr):
    dut.s_axi_araddr.value = addr
    dut.s_axi_arvalid.value = 1
    dut.s_axi_rready.value = 1
    ar_done = False
    for _ in range(100):
        await ReadOnly()
        ar_fire = not ar_done and dut.s_axi_arready.value == 1
        r_fire = dut.s_axi_rvalid.value == 1
        if r_fire:
            assert dut.s_axi_rdata.value.is_resolvable, "RDATA is X/Z while RVALID is high"
            result = (int(dut.s_axi_rdata.value), int(dut.s_axi_rresp.value))
        await tick(dut)
        if ar_fire:
            ar_done = True
            dut.s_axi_arvalid.value = 0
        if r_fire:
            dut.s_axi_rready.value = 0
            return result
    raise AssertionError("AXI4-Lite read timed out")


async def watch_for_x(dut, state):
    """Every cycle after reset: the handshake outputs must be 0 or 1, and a valid beat must be fully known."""
    while not state["stop"]:
        await ReadOnly()
        for name in CONTROL_OUTPUTS:
            if not getattr(dut, name).value.is_resolvable:
                state["x"].append(name)
        if dut.m_rx_tvalid.value.is_resolvable and dut.m_rx_tvalid.value == 1:
            if not (dut.m_rx_tkeep.value.is_resolvable and dut.m_rx_tlast.value.is_resolvable):
                state["x"].append("m_rx_tkeep/tlast")
        await tick(dut)


async def send_packets(dut, packets, rng):
    for pkt in packets:
        for pos in range(0, len(pkt), BYTES_PER_BEAT):
            chunk = pkt[pos:pos + BYTES_PER_BEAT]
            while rng.random() < 0.3:                  # TVALID gap
                dut.s_tx_tvalid.value = 0
                await tick(dut)
            dut.s_tx_tdata.value = int.from_bytes(chunk, "little")
            dut.s_tx_tkeep.value = (1 << len(chunk)) - 1
            dut.s_tx_tlast.value = 1 if pos + BYTES_PER_BEAT >= len(pkt) else 0
            dut.s_tx_tvalid.value = 1
            while True:
                await ReadOnly()
                fire = dut.s_tx_tready.value == 1
                await tick(dut)
                if fire:
                    break
        dut.s_tx_tvalid.value = 0
        dut.s_tx_tlast.value = 0


async def receive_packets(dut, count, rng, limit_cycles):
    got, current = [], bytearray()
    for _ in range(limit_cycles):
        dut.m_rx_tready.value = 1 if rng.random() < 0.6 else 0
        await ReadOnly()
        if dut.m_rx_tvalid.value == 1 and dut.m_rx_tready.value == 1:
            keep = int(dut.m_rx_tkeep.value)
            n = bin(keep).count("1")
            assert keep == (1 << n) - 1 and n > 0, f"TKEEP {keep:#x} is not contiguous"
            mask = (1 << (8 * n)) - 1
            data = dut.m_rx_tdata.value
            # Only the bytes marked by TKEEP must be known.
            known = int(str(data).replace("x", "0").replace("z", "0").replace("X", "0").replace("Z", "0"), 2)
            assert "x" not in str(data).lower()[len(str(data)) - 8 * n:], "a valid byte of TDATA is X"
            current += (known & mask).to_bytes(n, "little")
            if dut.m_rx_tlast.value == 1:
                got.append(bytes(current))
                current = bytearray()
            else:
                assert n == BYTES_PER_BEAT, "TKEEP not all ones before the last beat"
        await tick(dut)
        if len(got) == count:
            break
    dut.m_rx_tready.value = 0
    return got


@cocotb.test()
async def registers_and_loopback(dut):
    rng = random.Random(1234)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await reset(dut)
    state = {"stop": False, "x": []}
    watcher = cocotb.start_soon(watch_for_x(dut, state))

    # Registers.
    assert await axil_read(dut, 0x00) == (ID_VALUE, 0)
    assert await axil_read(dut, 0x04) == (VERSION_VALUE, 0)
    assert await axil_read(dut, REG_CONTROL) == (0, 0)
    assert await axil_read(dut, REG_GAIN) == (1, 0)
    assert await axil_read(dut, REG_LOOP_COUNT) == (0, 0)
    assert await axil_write(dut, REG_GAIN, 0xA5A55A5A) == 0
    assert await axil_read(dut, REG_GAIN) == (0xA5A55A5A, 0)
    assert await axil_write(dut, REG_GAIN, 0xFFFFFFFF, strb=0b0101) == 0
    assert await axil_read(dut, REG_GAIN) == (0xA5FF5AFF, 0)
    assert await axil_write(dut, 0x00, 0xFFFFFFFF) == 0                # read-only: ignored, OKAY
    assert await axil_read(dut, 0x00) == (ID_VALUE, 0)
    assert await axil_read(dut, FIRST_UNMAPPED) == (0, 2)              # SLVERR
    assert await axil_write(dut, FIRST_UNMAPPED, 1) == 2
    status, resp = await axil_read(dut, REG_STATUS)
    assert resp == 0 and status == 0xFF000000, hex(status)             # gain[7:0] mirrored, idle, disabled

    # Loopback: directed and random lengths, random gaps and backpressure.
    lengths = [1, BYTES_PER_BEAT - 1 or 1, BYTES_PER_BEAT, BYTES_PER_BEAT + 1, MAX_BYTES, MAX_BYTES - 1]
    lengths += [rng.randint(1, MAX_BYTES) for _ in range(34)]
    packets = [bytes(rng.getrandbits(8) for _ in range(n)) for n in lengths]
    assert await axil_write(dut, REG_CONTROL, 1) == 0
    sender = cocotb.start_soon(send_packets(dut, packets, rng))
    got = await receive_packets(dut, len(packets), rng, limit_cycles=40 * sum(len(p) for p in packets) + 2000)
    await sender
    assert len(got) == len(packets), f"{len(got)} of {len(packets)} packets came back"
    assert got == packets
    assert await axil_read(dut, REG_LOOP_COUNT) == (len(packets), 0)

    # Soft reset clears the counter and leaves the shell usable.
    assert await axil_write(dut, REG_CONTROL, 2) == 0
    for _ in range(4):
        await tick(dut)
    assert await axil_read(dut, REG_LOOP_COUNT) == (0, 0)
    assert await axil_write(dut, REG_CONTROL, 1) == 0
    sender = cocotb.start_soon(send_packets(dut, packets[:5], rng))
    got = await receive_packets(dut, 5, rng, limit_cycles=20000)
    await sender
    assert got == packets[:5]
    assert await axil_read(dut, REG_LOOP_COUNT) == (5, 0)

    dut._log.info("looped %d packets, %d bytes, then 5 more after soft reset", len(packets), sum(len(q) for q in packets))
    state["stop"] = True
    await watcher
    assert not state["x"], f"outputs were X/Z after reset: {sorted(set(state['x']))}"
