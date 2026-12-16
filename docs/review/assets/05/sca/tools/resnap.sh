#!/bin/sh
# Reviewer: read-only snapshot of the repository HEAD into scratch (git archive; nothing is written to the repository).
set -e
R=/tmp/claude-0/s/343991668916/scratchpad/review5
H=$(cd /home/user/wave_forge && git rev-parse HEAD)
D=$R/snap_$(echo $H | cut -c1-7)
if [ ! -d $D ]; then mkdir $D && (cd /home/user/wave_forge && git archive $H) | tar -x -C $D; fi
echo $D
