# Verilator testbenches for the WaveForge RTL library (hdl/).
#   make -C hdl/tb OBJ_DIR=/some/scratch/dir        build and run every testbench
# OBJ_DIR defaults to ./obj_dir; point it at a scratch directory to keep the tree clean.
VERILATOR ?= verilator
OBJ_DIR   ?= obj_dir
HDL       := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
TB        := $(HDL)/tb
VFLAGS    := --cc --exe --build -Wall -Wno-fatal --assert -j 0 -CFLAGS "-O1 -std=c++17"

.PHONY: all test clean
all: test

test: $(OBJ_DIR)/wf_sync_fifo/Vwf_sync_fifo $(OBJ_DIR)/wf_axis_register_slice/Vwf_axis_register_slice \
      $(OBJ_DIR)/wf_time_counter/Vwf_time_counter $(OBJ_DIR)/wf_axis_time_gate/Vwf_axis_time_gate \
      $(OBJ_DIR)/wf_sync_fifo_reg/Vwf_sync_fifo $(OBJ_DIR)/wf_sync_fifo_auto/Vwf_sync_fifo \
      $(OBJ_DIR)/wf_cmd_mailbox/Vwf_cmd_mailbox \
      $(OBJ_DIR)/wf_axis_stamp/Vwf_axis_stamp \
      $(OBJ_DIR)/wf_axil_time_counter_coupled/Vwf_axil_time_counter \
      $(OBJ_DIR)/wf_axil_time_counter_incr/Vwf_axil_time_counter \
      $(OBJ_DIR)/wf_divu/Vwf_divu $(OBJ_DIR)/wf_axis_msg_out/Vwf_axis_msg_out
	$(OBJ_DIR)/wf_sync_fifo/Vwf_sync_fifo
	$(OBJ_DIR)/wf_sync_fifo_reg/Vwf_sync_fifo
	$(OBJ_DIR)/wf_sync_fifo_auto/Vwf_sync_fifo
	$(OBJ_DIR)/wf_axis_register_slice/Vwf_axis_register_slice
	$(OBJ_DIR)/wf_time_counter/Vwf_time_counter
	$(OBJ_DIR)/wf_axis_time_gate/Vwf_axis_time_gate
	$(OBJ_DIR)/wf_cmd_mailbox/Vwf_cmd_mailbox
	$(OBJ_DIR)/wf_axis_stamp/Vwf_axis_stamp
	$(OBJ_DIR)/wf_axil_time_counter_coupled/Vwf_axil_time_counter
	$(OBJ_DIR)/wf_axil_time_counter_incr/Vwf_axil_time_counter
	$(OBJ_DIR)/wf_divu/Vwf_divu
	$(OBJ_DIR)/wf_axis_msg_out/Vwf_axis_msg_out

$(OBJ_DIR)/wf_sync_fifo/Vwf_sync_fifo: $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp
	@mkdir -p $(OBJ_DIR)/wf_sync_fifo
	$(VERILATOR) $(VFLAGS) -GWIDTH=24 -GDEPTH=8 --Mdir $(OBJ_DIR)/wf_sync_fifo \
	    --top-module wf_sync_fifo $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp

# Review 05 F-13: the registered-read FIFO, chosen by parameter (DEPTH 8) and automatically (DEPTH 128)
$(OBJ_DIR)/wf_sync_fifo_reg/Vwf_sync_fifo: $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp
	@mkdir -p $(OBJ_DIR)/wf_sync_fifo_reg
	$(VERILATOR) $(VFLAGS) -GWIDTH=24 -GDEPTH=8 -GREG_READ=1 --Mdir $(OBJ_DIR)/wf_sync_fifo_reg \
	    -CFLAGS "-DTB_DEPTH=8 -DTB_REG_READ=1 -DTB_NAME=tb_wf_sync_fifo_reg" \
	    --top-module wf_sync_fifo $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp

$(OBJ_DIR)/wf_sync_fifo_auto/Vwf_sync_fifo: $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp
	@mkdir -p $(OBJ_DIR)/wf_sync_fifo_auto
	$(VERILATOR) $(VFLAGS) -GWIDTH=24 -GDEPTH=128 --Mdir $(OBJ_DIR)/wf_sync_fifo_auto \
	    -CFLAGS "-DTB_DEPTH=128 -DTB_REG_READ=1 -DTB_NAME=tb_wf_sync_fifo_auto" \
	    --top-module wf_sync_fifo $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp

$(OBJ_DIR)/wf_axis_register_slice/Vwf_axis_register_slice: $(HDL)/wf_axis_register_slice.sv $(TB)/tb_wf_axis_register_slice.cpp
	@mkdir -p $(OBJ_DIR)/wf_axis_register_slice
	$(VERILATOR) $(VFLAGS) -GDATA_W=32 --Mdir $(OBJ_DIR)/wf_axis_register_slice \
	    --top-module wf_axis_register_slice $(HDL)/wf_axis_register_slice.sv $(TB)/tb_wf_axis_register_slice.cpp

# WINNF-TIME: time-stamp counter
$(OBJ_DIR)/wf_time_counter/Vwf_time_counter: $(HDL)/wf_time_counter.sv $(TB)/tb_wf_time_counter.cpp
	@mkdir -p $(OBJ_DIR)/wf_time_counter
	$(VERILATOR) $(VFLAGS) --Mdir $(OBJ_DIR)/wf_time_counter \
	    --top-module wf_time_counter $(HDL)/wf_time_counter.sv $(TB)/tb_wf_time_counter.cpp

# WINNF-XCVR: time gate for bursts at an absolute time
$(OBJ_DIR)/wf_axis_time_gate/Vwf_axis_time_gate: $(HDL)/wf_axis_time_gate.sv $(TB)/tb_wf_axis_time_gate.cpp
	@mkdir -p $(OBJ_DIR)/wf_axis_time_gate
	$(VERILATOR) $(VFLAGS) -GDATA_W=32 --Mdir $(OBJ_DIR)/wf_axis_time_gate \
	    --top-module wf_axis_time_gate $(HDL)/wf_axis_time_gate.sv $(TB)/tb_wf_axis_time_gate.cpp

# FPGA-XCVR: AXI4-Lite command mailbox (lint is fatal: -Wall without -Wno-fatal)
$(OBJ_DIR)/wf_cmd_mailbox/Vwf_cmd_mailbox: $(HDL)/wf_cmd_mailbox.sv $(TB)/tb_wf_cmd_mailbox.cpp
	@mkdir -p $(OBJ_DIR)/wf_cmd_mailbox
	$(VERILATOR) --lint-only -Wall -GIDX_W=10 -GBASE=16 -GWORDS=4 --top-module wf_cmd_mailbox $(HDL)/wf_cmd_mailbox.sv
	$(VERILATOR) --lint-only -Wall -GIDX_W=10 -GBASE=8 -GWORDS=1 --top-module wf_cmd_mailbox $(HDL)/wf_cmd_mailbox.sv
	$(VERILATOR) --lint-only -Wall -GIDX_W=10 -GBASE=8 -GWORDS=64 --top-module wf_cmd_mailbox $(HDL)/wf_cmd_mailbox.sv
	$(VERILATOR) $(VFLAGS) -GIDX_W=10 -GBASE=16 -GWORDS=4 --Mdir $(OBJ_DIR)/wf_cmd_mailbox \
	    --top-module wf_cmd_mailbox $(HDL)/wf_cmd_mailbox.sv $(TB)/tb_wf_cmd_mailbox.cpp

# FPGA-XCVR: TUSER time stamp of an AXI4-Stream master (lint is fatal)
$(OBJ_DIR)/wf_axis_stamp/Vwf_axis_stamp: $(HDL)/wf_axis_stamp.sv $(TB)/tb_wf_axis_stamp.cpp
	@mkdir -p $(OBJ_DIR)/wf_axis_stamp
	$(VERILATOR) --lint-only -Wall --top-module wf_axis_stamp $(HDL)/wf_axis_stamp.sv
	$(VERILATOR) $(VFLAGS) --Mdir $(OBJ_DIR)/wf_axis_stamp \
	    --top-module wf_axis_stamp $(HDL)/wf_axis_stamp.sv $(TB)/tb_wf_axis_stamp.cpp

# FPGA-XCVR: the PL time counter behind AXI4-Lite, host-coupled (adv_ns) and counting TIME_INCR.
# The testbench uses the software accessors the FPGA backend ships (wf_pl_time_regs.h, wf_reg_io.h),
# staged from its templates into $(OBJ_DIR)/include.
AXIL_TIME := $(HDL)/wf_axil_time_counter.sv $(HDL)/wf_time_counter.sv
FPGA_TPL  := $(HDL)/../host/wf/generators/fpga/templates
TB_INC    := $(abspath $(OBJ_DIR))/include
TB_HDRS   := $(TB_INC)/wf_reg_io.h $(TB_INC)/wf_pl_time_regs.h
$(TB_INC)/%.h: $(FPGA_TPL)/%.h.tmpl
	@mkdir -p $(TB_INC)
	cp $< $@

$(OBJ_DIR)/wf_axil_time_counter_coupled/Vwf_axil_time_counter: $(AXIL_TIME) $(TB)/tb_wf_axil_time_counter.cpp $(TB_HDRS)
	@mkdir -p $(OBJ_DIR)/wf_axil_time_counter_coupled
	$(VERILATOR) --lint-only -Wall -GHOST_COUPLED=1 --top-module wf_axil_time_counter $(AXIL_TIME)
	$(VERILATOR) $(VFLAGS) -GHOST_COUPLED=1 -GRESET_INCR=32\'h0A000000 --Mdir $(OBJ_DIR)/wf_axil_time_counter_coupled \
	    -CFLAGS "-I$(TB_INC) -DTB_COUPLED=1 -DTB_RESET_INCR=0x0A000000u -DTB_NAME=tb_wf_axil_time_counter_coupled" \
	    --top-module wf_axil_time_counter $(AXIL_TIME) $(TB)/tb_wf_axil_time_counter.cpp

$(OBJ_DIR)/wf_axil_time_counter_incr/Vwf_axil_time_counter: $(AXIL_TIME) $(TB)/tb_wf_axil_time_counter.cpp $(TB_HDRS)
	@mkdir -p $(OBJ_DIR)/wf_axil_time_counter_incr
	$(VERILATOR) --lint-only -Wall -GHOST_COUPLED=0 --top-module wf_axil_time_counter $(AXIL_TIME)
	$(VERILATOR) $(VFLAGS) -GHOST_COUPLED=0 -GRESET_INCR=32\'h0A000000 --Mdir $(OBJ_DIR)/wf_axil_time_counter_incr \
	    -CFLAGS "-I$(TB_INC) -DTB_COUPLED=0 -DTB_RESET_INCR=0x0A000000u -DTB_NAME=tb_wf_axil_time_counter_incr" \
	    --top-module wf_axil_time_counter $(AXIL_TIME) $(TB)/tb_wf_axil_time_counter.cpp

# FPGA-XCVR: sequential divider and message-to-stream queue of the FPGA Transceiver (lint is fatal)
$(OBJ_DIR)/wf_divu/Vwf_divu: $(HDL)/wf_divu.sv $(TB)/tb_wf_divu.cpp
	@mkdir -p $(OBJ_DIR)/wf_divu
	$(VERILATOR) --lint-only -Wall -GN=64 -GD=32 --top-module wf_divu $(HDL)/wf_divu.sv
	$(VERILATOR) --lint-only -Wall -GN=16 -GD=16 --top-module wf_divu $(HDL)/wf_divu.sv
	$(VERILATOR) $(VFLAGS) -GN=64 -GD=32 --Mdir $(OBJ_DIR)/wf_divu \
	    --top-module wf_divu $(HDL)/wf_divu.sv $(TB)/tb_wf_divu.cpp

MSG_OUT := $(HDL)/wf_axis_msg_out.sv $(HDL)/wf_sync_fifo.sv
$(OBJ_DIR)/wf_axis_msg_out/Vwf_axis_msg_out: $(MSG_OUT) $(TB)/tb_wf_axis_msg_out.cpp
	@mkdir -p $(OBJ_DIR)/wf_axis_msg_out
	$(VERILATOR) --lint-only -Wall -GBYTES=19 -GDEPTH=4 --top-module wf_axis_msg_out $(MSG_OUT)
	$(VERILATOR) --lint-only -Wall -GBYTES=16 -GDEPTH=32 --top-module wf_axis_msg_out $(MSG_OUT)
	$(VERILATOR) --lint-only -Wall -GBYTES=1 -GDEPTH=2 --top-module wf_axis_msg_out $(MSG_OUT)
	$(VERILATOR) --lint-only -Wall -GBYTES=14 -GDEPTH=8 -GDATA_W=64 --top-module wf_axis_msg_out $(MSG_OUT)
	$(VERILATOR) $(VFLAGS) -GBYTES=19 -GDEPTH=4 --Mdir $(OBJ_DIR)/wf_axis_msg_out \
	    --top-module wf_axis_msg_out $(MSG_OUT) $(TB)/tb_wf_axis_msg_out.cpp

clean:
	rm -rf $(OBJ_DIR)
