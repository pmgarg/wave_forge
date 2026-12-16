#!/usr/bin/env bash
# reviewer wrapper: run the CLONE's wf, not the editable install
export WF_HOME=/tmp/claude-0/s/343991668916/scratchpad/review1/wave_forge
export PYTHONPATH=$WF_HOME/host${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m wf "$@"
