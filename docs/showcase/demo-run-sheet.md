# WaveForge live demo: run sheet (SCA first)

These are the commands the showcase video runs, in the same order, so a live demo shows exactly
what was recorded and tested at the `showcase-final` commit (3972e70; the branch head adds only
docs and one test fix, and passes CI). Each step lists what to say and the line
to point at. All of it is host simulation on one Linux machine; nothing runs on a board.

WaveForge output is SCA 4.1-aligned. Do not call it SCA compliant, conformant or certified.

Time needed: about 10 minutes for the SCA part (steps 1 to 6), 15 minutes for everything.

## 0. Before the audience arrives

```
# once: the system packages the demo needs (Ubuntu/Debian names)
sudo apt-get install -y build-essential cmake ninja-build pkg-config \
    omniidl omniorb omniorb-nameserver libomniorb4-dev libomnithread4-dev
sudo apt-get install -y verilator iverilog yosys    # only for step 7 (RTL in the loop)
git clone -b claude/clever-heisenberg-72ubqw https://github.com/pmgarg/wave_forge.git ~/wave_forge
cd ~/wave_forge && git pull                        # if already cloned: be on the branch head
python3 -m venv ~/wf-venv && . ~/wf-venv/bin/activate   # Python 3.11 or later; activate it in each new shell
pip install -e ".[test,agent]"                     # once
third_party/fetch_freertos.sh && third_party/fetch_sca41_reference.sh   # once
mkdir -p ~/demo && cd ~/demo
ln -sfn ~/wave_forge/examples examples
ln -sfn ~/wave_forge/runtime runtime
ln -sfn ~/wave_forge/third_party third_party
rm -rf out agent_demo my_showcase *.ior *.log proposal.json   # a clean start
```

Do one full dry run in this directory, then clear `out/` again. The first build takes about a
minute; the later builds are cached.

## 1. Design: Studio (about 2 minutes)

```
cp -r examples/sca_showcase my_showcase      # Studio saves to the model it opens: use a copy
wf studio my_showcase/model.json
```

Opens the browser. Show the canvas (radio, ctl and modem components with their ports and
connections), the types view, a component's inspector, the deployment `host_linux` and then
`host_split` (the modem moves to the RTOS). Press Generate, Build, Test, Run in the bottom panel.

Say: the user draws components and links and defines the interfaces; WaveForge generates the
APIs, the skeletons, the threads and timers, and the SCA files; the user writes only the logic.

## 2. Validate and generate (1 minute)

```
wf validate examples/sca_showcase/model.json
wf deployments examples/sca_showcase/model.json
wf generate examples/sca_showcase/model.json --deployment host_linux --out out/showcase
```

Point at: `0 error(s)` from validate; the deployment table (host_linux, host_split, ...); the
generate summary listing the `sca` backend files.

## 3. Build and test, strict (2 minutes)

```
wf build out/showcase --strict
wf test out/showcase --strict
```

Point at: `RESULT: PASS`, `heap violations 0` and the line "heap guard armed". Say: strict means
no dynamic memory after start-up; the heap guard counts any allocator call and fails the run.

## 4. The SCA core framework: `sca_demo` (2 minutes) — the highlight

```
out/showcase/build/sca/framework/sca_demo --quiet
```

About 125 steps, every one OK. Scroll and name the groups as they pass:

- platform: DeviceManager, devices, AggregateDevice, domain registration; `load` and `execute`
  are refused "as expected" (a static image loads no code);
- install and create: ApplicationFactory capacity and affinity checks, SPD stack size and
  priority (SCA75), structured factory parameters, the `wf.users` capacity;
- events and the log service, the file system (FileManager), the time service;
- the CF interfaces on each component: query, configure, runTest, start/stop;
- a connection made and broken at run time, sends refused and accepted again;
- shutdown: stop, releaseObject, uninstall, DeviceManager shutdown.

Point at the last line: `SCA_DEMO_RESULT {"status": "ok", "steps": 125, "failed": 0, ...,
"heap_violations": 0}`.

Note for questions: in lines such as `ApplicationManager.stop -> OK ... OK` the first OK is what
the operation returned, the right-hand column is the step's verdict.

## 5. The same over CORBA (2 minutes)

```
cmake -S out/showcase/gen/sca_corba -B out/showcase/build-corba -G Ninja \
      -DWF_RUNTIME_DIR=$PWD/runtime -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON
cmake --build out/showcase/build-corba --target scashowcase_corba_server sca_corba_client
out/showcase/build-corba/scashowcase_corba_server --ior-file showcase.ior > server.log 2>&1 &
out/showcase/build-corba/sca_corba_client --ior-file showcase.ior --expect modem.frames_ok=400
cut -c1-150 server.log
```

Point at: the client's 65 steps and `RESULT ok`; in `server.log`, `400 of 400 frames returned
intact` and `heap_violations: 0`. Say: omniORB 4.3.2; the same components, now behind generated
CORBA servants; a separate JacORB (Java) client test checks the IDL from another ORB.

## 6. Two CPU domains under one framework (2 minutes)

```
wf generate examples/sca_showcase/model.json --deployment host_split --out out/split
wf test out/split --strict
WF_RUN_ID=demo out/split/build/wf_rpu_main --control > rpu.log 2>&1 &
WF_RUN_ID=demo out/split/build/sca/framework/sca_split_demo
```

Point at: `RESULT: PASS` for the split; `SCA_SPLIT_DEMO_RESULT` status ok, 38 steps, 0 failed,
`device_managers: 2`; `rpu.log` ends with the RTOS process's `WF_RESULT` status ok. Say: the modem runs on the FreeRTOS simulator as the
R5 would; the link between the domains is shared memory on the host, RPMsg on the board (not yet
run on hardware).

## 7. RTL in the loop (optional, 2 minutes)

```
wf generate examples/ref_waveform/model.json --deployment host_full --out out/full
wf test out/full --strict
```

Point at: `RESULT: PASS`; the PHY runs as Verilator RTL behind the generated AXI4-Lite registers.

## 8. The agent layer (optional, 2 minutes)

```
cp -r examples/sca_showcase agent_demo
wf agent check agent_demo/model.json --no-cppcheck
wf agent call agent_demo/model.json set_handler_context \
    '{"component": "Modem", "implementation": "linux_c", "port": "from_radio", "context": "rx_ctx", "create_context": {"priority": 55, "stack_bytes": 65536}}' > proposal.json
wf agent proposals agent_demo/model.json
wf agent apply agent_demo/model.json <id from the list> --approve
```

Expected: `check` gives 0 errors and 2 notes; the proposal is listed as `pending`; `apply` is
**refused** with `needs_acknowledgement` (exit code 2), naming the state field `crc` that the move
would make shared between two threads. That refusal is the point to show.

Say: the agent only proposes; a person applies, and the proposal is checked again on apply. Here
the check finds that moving the handler would create a data race in the user's code, so nothing is
applied until the user protects the state or accepts it explicitly (`--accept-shared-state`). No
language model is called in this part.

## 9. What is verified (1 minute)

```
cd ~/wave_forge
python3 -m pytest tests --collect-only -q -p no:cacheprovider | tail -n 1
python3 -m pytest tests/sca/test_sca_descriptors.py -q -p no:cacheprovider
```

Point at: the test count and the descriptor tests passing against the SCA 4.1 DTDs. The same suite
runs on every push in GitHub Actions (8 parallel shards, about 8 minutes).

What not to claim, if asked: no board runs; no SCA certification; IRSA not started; see
`docs/known-issues.md`.

## If something goes wrong on stage

- A port in use or a stale run: `pkill -f wf_rpu_main; pkill -f scashowcase_corba_server; rm -f *.ior`
- A build seems stale: `rm -rf out` and start again at step 2.
- Studio port taken: `wf studio my_showcase/model.json --port 8790`.
- Fall back to the video for any step: every step above is in it, in the same order.
