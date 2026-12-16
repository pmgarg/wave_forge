#!/bin/sh
# build.sh <name> <model.json> <deployment> <Comp> <data_w> <gen_fpga_dir> <core.sv|mirror> [skeleton]
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
name=$1; model=$2; dep=$3; comp=$4; w=$5; gen=$6; core=$7; skel=$8
D=$HERE/build_$name; mkdir -p $D
if [ "$core" = mirror ]; then python3 $HERE/gen_harness.py $model $dep $comp $w $D mirror $skel; corefile=$D/${comp}_core.sv
else python3 $HERE/gen_harness.py $model $dep $comp $w $D none; corefile=$core; fi
verilator --cc --exe --build -j 4 -O3 --x-assign unique --x-initial unique --top-module harness -Wno-fatal -Wno-PINCONNECTEMPTY \
  --Mdir $D/obj -o sim -CFLAGS "-I$D -O2 -std=c++17" \
  $gen/rtl/lib/wf_axis_register_slice.sv $gen/rtl/lib/wf_sync_fifo.sv $gen/rtl/${comp}_regs_pkg.sv $gen/rtl/${comp}_regs.sv $corefile $gen/rtl/${comp}_wrapper.sv $D/harness.sv $HERE/tb.cpp > $D/build.log 2>&1 || { tail -30 $D/build.log; exit 1; }
echo built $D/obj/sim
