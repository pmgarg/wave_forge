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
      $(OBJ_DIR)/wf_time_counter/Vwf_time_counter $(OBJ_DIR)/wf_axis_time_gate/Vwf_axis_time_gate
	$(OBJ_DIR)/wf_sync_fifo/Vwf_sync_fifo
	$(OBJ_DIR)/wf_axis_register_slice/Vwf_axis_register_slice
	$(OBJ_DIR)/wf_time_counter/Vwf_time_counter
	$(OBJ_DIR)/wf_axis_time_gate/Vwf_axis_time_gate

$(OBJ_DIR)/wf_sync_fifo/Vwf_sync_fifo: $(HDL)/wf_sync_fifo.sv $(TB)/tb_wf_sync_fifo.cpp
	@mkdir -p $(OBJ_DIR)/wf_sync_fifo
	$(VERILATOR) $(VFLAGS) -GWIDTH=24 -GDEPTH=8 --Mdir $(OBJ_DIR)/wf_sync_fifo \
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

clean:
	rm -rf $(OBJ_DIR)
