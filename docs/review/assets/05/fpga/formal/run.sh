#!/bin/sh
# usage: run.sh <module> <chparam...> ; BMC 40 steps, k-induction, cover. Yosys 0.33 + yosys-smtbmc + z3/boolector.
set -u
top=$1; shift; tag=$1; shift
yosys -q -p "read_verilog -sv -formal -DFORMAL $* ${top}_fv.sv; hierarchy -top $top $CH; prep -top $top; memory_map; async2sync; dffunmap; write_smt2 -wires ${top}_${tag}.smt2" > ${top}_${tag}.yosys.log 2>&1 || { echo "yosys failed"; tail -5 ${top}_${tag}.yosys.log; exit 1; }
for s in z3; do
  printf "%s %s bmc(40) [%s]: " $top $tag $s; timeout 600 yosys-smtbmc -s $s -t 40 ${top}_${tag}.smt2 > ${top}_${tag}.bmc.$s.log 2>&1; tail -1 ${top}_${tag}.bmc.$s.log
  printf "%s %s induction(k<=12) [%s]: " $top $tag $s; timeout 600 yosys-smtbmc -s $s -i -t 12 ${top}_${tag}.smt2 > ${top}_${tag}.ind.$s.log 2>&1; tail -1 ${top}_${tag}.ind.$s.log
done
printf "%s %s cover(40) [z3]: " $top $tag; timeout 600 yosys-smtbmc -s z3 -c -t 40 ${top}_${tag}.smt2 > ${top}_${tag}.cover.log 2>&1; grep -c "Reached cover statement" ${top}_${tag}.cover.log | tr '\n' ' '; tail -1 ${top}_${tag}.cover.log
