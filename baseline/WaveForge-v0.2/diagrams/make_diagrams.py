#!/usr/bin/env python3
"""Regenerates the WaveForge v0.2 design diagrams (SVG) and design-diagrams.html.

Usage: python3 make_diagrams.py        (writes next to this file)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from svgkit import KINDS, LINE, MUTED, Dia  # noqa: E402

HERE = Path(__file__).resolve().parent
W = 1400


# ---------------------------------------------------------------------------------------------
def d01() -> Dia:
    d = Dia("01-system-overview", W, 800, "1. WaveForge at a glance",
            "From a drawn architecture to a running, tested waveform. Purple steps are done by the tool, "
            "yellow steps by the engineer.")
    steps = [
        ("user", "1 Draw", "Drag components, connect ports, place them on Linux, RTOS or FPGA"),
        ("tool", "2 Model", "model.json is the single source of truth; the canvas is a view of it"),
        ("tool", "3 Check", "Schema and semantic rules, resolved against the board pack"),
        ("tool", "4 Generate", "APIs, threads, timers, transports, SCA files, tests, documents"),
        ("user", "5 Write logic", "Scheduler, routing and application in the hook bodies"),
        ("tool", "6 Build", "One executable per process; heap guard in strict builds"),
        ("tool", "7 Run and test", "Component tests, then the system run with a report"),
        ("user", "8 Re-target", "Add a deployment or a board; user code does not change"),
    ]
    bw, gap, x0, y0, bh = 152, 18, 30, 100, 150
    for i, (kind, title, body) in enumerate(steps):
        x = x0 + i * (bw + gap)
        d.box(x, y0, bw, bh, kind, title, [body], tsize=16)
        if i:
            d.arrow([(x - gap + 1, y0 + bh / 2), (x - 1, y0 + bh / 2)], width=2.2)
    # loop back from re-target to generate
    xr = x0 + 7 * (bw + gap) + bw / 2
    xg = x0 + 3 * (bw + gap) + bw / 2
    d.arrow([(xr, y0 + bh), (xr, y0 + bh + 34), (xg, y0 + bh + 34), (xg, y0 + bh + 2)], "regenerate for the new deployment",
            (  (xr + xg) / 2, y0 + bh + 39), dashed=True)

    y1 = 320
    d.group(30, y1, 660, 250, "gen", "The tool generates", "disposable, replaced on every run")
    d.box(48, y1 + 40, 305, 194, "gen", "", [
        "- Message structs and wire codecs",
        "- Component API headers and plumbing",
        "- Threads or tasks, queues, timers and pools, all static",
        "- Transports between processes and domains",
    ], align="left", valign="top", size=14)
    d.box(367, y1 + 40, 305, 194, "gen", "", [
        "- FPGA shell: AXI4-Lite registers, AXI4-Stream ports",
        "- SCA descriptors, IDL and C++ interface adapters",
        "- Component test harness and tests",
        "- Architecture, interface and memory documents",
    ], align="left", valign="top", size=14)
    d.group(710, y1, 660, 250, "user", "The engineer writes", "created once from a template, never overwritten")
    d.box(728, y1 + 40, 305, 194, "user", "", [
        "- Hook bodies: on_<port>, on_timer_<t>, lifecycle hooks",
        "- The component state struct, fixed size",
        "- The FPGA core inside the generated shell",
        "- Logic tests on the generated harness",
    ], align="left", valign="top", size=14)
    d.box(1047, y1 + 40, 305, 194, "limit", "Rules for user code", [
        "- No allocation",
        "- No blocking or sleeping in hooks",
        "- Do not keep the msg pointer after the hook returns",
        "- Check the result of loan, commit and send",
    ], align="left", valign="top", size=14)

    y2 = 600
    d.text(30, y2 + 4, "One model, several deployments: each instance is placed on a domain, and the generated wiring "
           "follows.", 15, bold=True)
    dw = 440
    d.box(30, y2 + 22, dw, 100, "linux", "Linux domain", ["Cortex-A53 application cores. Threads with bounded queues. "
          "On the host: a normal process."], size=14)
    d.box(480, y2 + 22, dw, 100, "rtos", "RTOS domain", ["Cortex-R5 real-time cores. Static FreeRTOS tasks. "
          "On the host: the FreeRTOS POSIX simulator."], size=14)
    d.box(930, y2 + 22, dw, 100, "fpga", "FPGA domain", ["Programmable logic. Generated shell around the user's core. "
          "On the host: the RTL in Verilator."], size=14)
    d.legend(760, ["tool", "user", "gen", "linux", "rtos", "fpga", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
def d02() -> Dia:
    d = Dia("02-architecture-blocks", W, 1090, "2. Tool architecture",
            "Layers from authoring to a running system. Every backend is a pure function of the resolved IR, so the "
            "same model always gives the same files.")
    LX, LW = 30, 1340

    def row(y, h, kind, label, note=""):
        d.group(LX, y, LW, h, kind, label, note)

    def down(y1, y2, x=700, label=""):
        d.arrow([(x, y1), (x, y2)], label, (x + 8 + 0, (y1 + y2) / 2 + 4) if not label else None, width=2.2)

    # Authoring
    y = 90
    row(y, 140, "tool", "Authoring", "three front ends, one model")
    d.box(60, y + 40, 400, 84, "tool", "Studio", ["Drag-and-drop canvas served on the loopback interface; "
          "calls the real compiler for every check"])
    d.box(500, y + 40, 400, 84, "tool", "wf command line", ["validate, plan, generate, build, run, test, pack, "
          "studio, agent, mcp"])
    d.box(940, y + 40, 400, 84, "agent", "Agent layer", ["Optional and off by default. Proposes typed edits; "
          "never writes the model itself"], dashed=True)
    d.arrow([(260, y + 124), (260, y + 172), (420, y + 172), (420, y + 200)])
    d.arrow([(700, y + 124), (700, y + 200)])
    d.arrow([(1140, y + 124), (1140, y + 172), (760, y + 172), (760, y + 200)], "proposals, applied only after approval",
            (1010, y + 166), dashed=True, color="#BE185D")

    # Sources of truth
    y = 290
    row(y, 118, "tool", "Inputs")
    d.box(240, y + 34, 620, 70, "tool", "model.json", ["Messages, interfaces, components, assembly, deployments, "
          "standard. No generated content inside."])
    d.box(900, y + 34, 440, 70, "tool", "Board packs", ["Domains, links and transports, memory regions, "
          "qualification"])
    d.arrow([(550, y + 104), (550, y + 190)], width=2.2)
    d.arrow([(1120, y + 104), (1120, y + 150), (1010, y + 150), (1010, y + 190)], width=2.2)

    # Compiler
    y = 446
    row(y, 136, "tool", "Compiler", "diagnostics carry a stable rule id, a path and a hint")
    names = [("Load", "Duplicate keys and oversize files rejected"),
             ("Schema check", "JSON Schema 2020-12"),
             ("Semantic rules", "References, ports, properties, execution"),
             ("Resolve", "Placements and transports against the pack"),
             ("Resolved IR", "Processes, wiring, wire layouts, memory ledger, digests")]
    bw, gap = 240, 22
    for i, (t, b) in enumerate(names):
        x = 52 + i * (bw + gap)
        d.box(x, y + 38, bw, 84, "tool", t, [b])
        if i:
            d.arrow([(x - gap + 1, y + 80), (x - 1, y + 80)], width=2.2)
    d.arrow([(52 + 4 * (bw + gap) + bw / 2, y + 122), (52 + 4 * (bw + gap) + bw / 2, y + 152), (700, y + 152),
             (700, y + 206)], width=2.2)

    # Backends
    y = 618
    row(y, 124, "gen", "Backends", "plan(ir) returns a list of files; no timestamps, no host paths")
    backs = [("gen", "Native C", "Codecs, component code, process wiring, CMake, tests"),
             ("fpga", "FPGA", "Register block, stream ports, wrapper, top, simulation"),
             ("sca", "SCA", "SPD, SCD, PRF, SAD, DCD, IDL, C++ interfaces, matrix"),
             ("gen", "Documents", "Architecture, interface control, memory ledger")]
    bw, gap = 307, 24
    for i, (k, t, b) in enumerate(backs):
        d.box(52 + i * (bw + gap), y + 38, bw, 72, k, t, [b])
    d.arrow([(700, y + 110), (700, y + 172)], width=2.2)

    # Output
    y = 776
    row(y, 124, "gen", "Output", "generated and user code never share a file")
    d.box(52, y + 38, 520, 72, "gen", "OUT/gen/", ["Disposable. Replaced on every run. A hand edit is detected and "
          "refused."])
    d.box(596, y + 38, 250, 72, "gen", "wf-manifest.json", ["Hash and owner of every file"])
    d.box(870, y + 38, 478, 72, "user", "user/", ["Yours. Created once from templates, never overwritten."])
    d.arrow([(312, y + 110), (312, y + 166)], width=2.2)
    d.arrow([(1109, y + 110), (1109, y + 166)], width=2.2)

    # Build and run
    y = 934
    row(y, 110, "linux", "Build and run")
    d.box(52, y + 34, 330, 64, "gen", "Runtime library", ["C11, static memory, one public header"])
    d.box(404, y + 34, 300, 64, "tool", "wf build", ["CMake and Ninja, toolchain per domain"])
    d.box(726, y + 34, 300, 64, "tool", "wf run", ["All processes, one merged report"])
    d.box(1048, y + 34, 300, 64, "tool", "wf test", ["Component tests and system run"])
    d.arrow([(382, y + 66), (403, y + 66)])
    d.arrow([(704, y + 66), (725, y + 66)])
    d.arrow([(1026, y + 66), (1047, y + 66)])
    d.legend(1058, ["tool", "agent", "gen", "user", "fpga", "sca", "linux"])
    return d


# ---------------------------------------------------------------------------------------------
def d03() -> Dia:
    d = Dia("03-deployment-domains", W, 1130, "3. Domains, links and deployments",
            "The reference waveform on a heterogeneous SoC: where each part runs, what carries each link, and how the "
            "same model is deployed four ways.")
    cw = 330
    xs = [30, 535, 1040]
    y = 90
    kinds = ["linux", "rtos", "fpga"]
    heads = ["Linux domain (apu)", "RTOS domain (rpu)", "FPGA domain (pl)"]
    notes = ["Cortex-A53 x4", "Cortex-R5 x2", "Programmable logic"]
    comps = [("AppSource", "Application. Sends numbered PDUs and checks what returns."),
             ("MacScheduler", "Queues PDUs and releases a budget per slot tick as bursts."),
             ("PhyLoopback", "Device. Loops each burst back; counts in a status register.")]
    inproc = ["Threads with bounded queues", "Static FreeRTOS tasks", "Generated shell, user core"]
    for x, k, h, n, (ct, cb), ip in zip(xs, kinds, heads, notes, comps, inproc):
        d.group(x, y, cw, 250, k, h, n)
        d.box(x + 20, y + 44, cw - 40, 108, k, ct, [cb], tsize=17, size=14)
        d.box(x + 20, y + 166, cw - 40, 66, "plain", "", [ip, "Inside one process: direct or local_queue"], size=13)
    # links
    gx1a, gx1b = xs[0] + cw, xs[1]
    gx2a, gx2b = xs[1] + cw, xs[2]
    d.arrow([(gx1a + 2, y + 84), (gx1b - 2, y + 84)], "shm_ring|data", ((gx1a + gx1b) / 2, y + 62), both=True, width=2.4,
            lbold=True)
    d.arrow([(gx1a + 2, y + 150), (gx1b - 2, y + 150)], "rpmsg|control and events only", ((gx1a + gx1b) / 2, y + 176),
            both=True, dashed=True, color="#DC2626")
    d.arrow([(gx2a + 2, y + 84), (gx2b - 2, y + 84)], "axi_stream|data", ((gx2a + gx2b) / 2, y + 62), both=True,
            width=2.4, lbold=True)
    d.arrow([(gx2a + 2, y + 150), (gx2b - 2, y + 150)], "axi_lite|registers", ((gx2a + gx2b) / 2, y + 176), both=True)
    d.text(30, y + 276, "A Linux process reaches the FPGA with the same axi_stream and axi_lite transports. RPMsg is "
           "refused or warned about on data links: its payload limit and latency are not suited to them.", 13,
           fill=MUTED, width=1340)

    # execution
    y = 400
    d.text(30, y, "How each domain executes", 17, bold=True)
    d.text(30, y + 22, "The same generated code and the same user code in both rows.", 13, fill=MUTED)
    rows = [("Host board host_sim (experimental)", ["Native Linux process", "FreeRTOS kernel on its POSIX simulator "
             "port, in a process", "RTL compiled with Verilator into a process that bridges rings to AXI4-Stream"]),
            ("Zynq UltraScale+ board (target)", ["Cross-compiled for AArch64 Linux", "Built for the Cortex-R5 with the "
             "board's FreeRTOS port", "The same RTL in Vivado; AXI DMA and UIO or MMIO on the CPU side"])]
    for r, (label, cells) in enumerate(rows):
        yy = y + 40 + r * 118
        d.text(30, yy + 16, label, 14, bold=True)
        for x, k, c in zip(xs, kinds, cells):
            d.box(x, yy + 26, cw, 76, k, "", [c], size=14, dashed=(r == 1))
    d.text(30, y + 290, "Dashed blocks: defined in the design and in the board pack, not run on hardware in v0.2.", 13,
           fill=MUTED)

    # deployments
    y = 730
    d.text(30, y, "Four deployments of one model and one set of user code", 17, bold=True)
    lw = 210
    cx = [30 + lw + 14, 30 + lw + 14 + 372, 30 + lw + 14 + 744]
    cwid = 358
    for x, k, h in zip(cx, kinds, ["Linux", "RTOS", "FPGA"]):
        d.text(x + cwid / 2, y + 30, h, 14, bold=True, anchor="middle", fill=KINDS[k][1])
    deps = [("host_linux", "one process", ["app + mac + phy model", None, None]),
            ("host_split", "two processes", ["app + phy model", "mac on the simulator", None]),
            ("host_full", "three processes", ["app", "mac on the simulator", "phy as RTL in Verilator"]),
            ("zcu102", "illustrative pack", ["app, cross-compiled", "mac, compile check", "phy RTL, Vivado script"])]
    for r, (name, sub, cells) in enumerate(deps):
        yy = y + 42 + r * 70
        last = r == 3
        d.box(30, yy, lw, 58, "limit" if last else "plain", name, [sub], tmono=True, size=13)
        for x, k, c in zip(cx, kinds, cells):
            if c:
                d.box(x, yy, cwid, 58, k, "", [c], size=14, dashed=last)
            else:
                d.el.append(f'<rect x="{x}" y="{yy}" width="{cwid}" height="58" rx="10" fill="#F8FAFC" '
                            f'stroke="#CBD5E1" stroke-width="1" stroke-dasharray="3 4"/>')
    d.text(30, y + 42 + 4 * 70 + 12, "zcu102: the board pack is illustrative. Code is generated and cross-compiled for "
           "it; nothing has run on hardware.", 13, fill="#B91C1C")
    d.legend(1094, ["linux", "rtos", "fpga", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
def d04() -> Dia:
    d = Dia("04-runtime-blocks", W, 1260, "4. Runtime library",
            "A small C11 library with one public header. Every object lives in storage the generated code defines "
            "statically; no runtime function calls the allocator.")
    y = 90
    d.group(30, y, 1340, 396, "gen", "Runtime objects", "runtime/include/wf/wf.h")
    d.box(52, y + 40, 1296, 62, "gen", "wf_app  application manager", ["Drives every component through initialize, "
          "configure, start, stop and release in start order, with rollback on failure. SCA-shaped lifecycle."],
          tmono=True)
    objs = [("wf_context", "One thread or task with a bounded event queue. Everything in a context is serialised."),
            ("wf_timer", "Periodic, delivered in a context. Overrun policy skip or coalesce; missed periods counted."),
            ("wf_conn", "Sending side of a connection: loan a block, fill it in place, commit. Bounded, with an "
             "overflow policy and an optional deadline."),
            ("wf_ingress", "Receiving side across a process boundary: receive, check, decode, post."),
            ("wf_pool", "Fixed-block pool sized by the model. All message storage comes from pools.")]
    bw, gap = 243, 20
    for i, (t, b) in enumerate(objs):
        d.box(52 + i * (bw + gap), y + 116, bw, 132, "gen", t, [b], tmono=True)
    d.box(52, y + 262, 640, 58, "gen", "wf_transport_v1  transport plug-ins", ["shm_ring, unix_socket, and board "
          "transports supplied by a board support package"], tmono=True)
    d.box(708, y + 262, 640, 58, "limit", "Heap guard", ["Link-time wrappers around malloc and friends; counts calls "
          "from strict contexts after the freeze point"])
    d.box(52, y + 334, 1296, 48, "plain", "", ["OS abstraction: thread or task, mutex, semaphore, clock, sleep"],
          size=14)
    d.chip(880, y + 347, "POSIX / Linux", "linux")
    d.chip(1010, y + 347, "FreeRTOS", "rtos")
    d.chip(1108, y + 347, "Zephyr: planned", "plain")

    # message path
    y = 520
    d.text(30, y, "One message across a process boundary", 17, bold=True)
    d.text(30, y + 22, "Inside one process the block is handed over without a copy; the path below is used between "
           "processes and domains.", 13, fill=MUTED)
    bw, gap, x0 = 196, 28, 52
    send = [("1 loan", "Take a block from the connection's pool"), ("2 fill in place", "The component writes the "
            "message into the block"), ("3 commit", "Hand the block to the connection"),
            ("4 encode", "Little endian, no padding, bounds checked"),
            ("5 frame header", "24 bytes: type hash, sequence, length, flags, send time"),
            ("6 try_send", "Non-blocking; block returned to the pool")]
    recv = [("7 try_recv", "Ingress polls the transport from an I/O context"),
            ("8 validate", "Type hash, length, sequence gap; bad frames counted"),
            ("9 decode", "Into a block from the receiver's pool"),
            ("10 post", "Event to the handler's context; overflow policy applies"),
            ("11 handler", "on_<port>(self, msg) runs in its context"),
            ("12 release", "Block goes back to the pool after the call")]
    ys, yr = y + 44, y + 300
    d.group(30, ys, 1340, 132, "linux", "Sender process", "for example the application on Linux")
    d.group(30, yr, 1340, 132, "rtos", "Receiver process", "for example the MAC on the RTOS")
    for i, (t, b) in enumerate(send):
        x = x0 + i * (bw + gap)
        d.box(x, ys + 36, bw, 84, "linux", t, [b])
        if i:
            d.arrow([(x - gap + 1, ys + 78), (x - 1, ys + 78)])
    for i, (t, b) in enumerate(recv):
        x = x0 + i * (bw + gap)
        d.box(x, yr + 36, bw, 84, "rtos", t, [b])
        if i:
            d.arrow([(x - gap + 1, yr + 78), (x - 1, yr + 78)])
    ring_y = ys + 156
    d.box(250, ring_y, 900, 64, "gen", "shm_ring: single-producer single-consumer ring of fixed slots in shared "
          "memory", ["Header with magic, version and epoch, so a stale region or a restarted peer is detected"])
    xl = x0 + 5 * (bw + gap) + bw / 2
    d.arrow([(xl, ys + 120), (xl, ring_y + 32), (1152, ring_y + 32)], width=2.2)
    xf = x0 + bw / 2
    d.arrow([(248, ring_y + 32), (xf, ring_y + 32), (xf, yr + 34)], width=2.2)

    # memory profiles
    y = 980
    d.text(30, y, "Memory profiles and the freeze point", 17, bold=True)
    ty = y + 22
    phases = [("wf_runtime_init", 190), ("static wiring", 170), ("wf_app_initialize", 200), ("configure", 150)]
    x = 30
    for name, w in phases:
        d.box(x, ty, w, 40, "plain", "", [name], mono=True)
        x += w + 8
    d.box(x, ty - 6, 190, 52, "limit", "wf_heap_freeze", [], tmono=True)
    x += 198
    for name, w in [("wf_app_start", 160), ("running", 150), ("stop, release, report", 230)]:
        d.box(x, ty, w, 40, "gen", "", [name], mono=True)
        x += w + 8
    profs = [("STATIC_ONLY", "No allocator call at any time. Counted by the heap guard."),
             ("NO_HEAP", "The same for RTOS targets built with dynamic allocation off."),
             ("INIT_ONLY", "Allocation allowed before the freeze point, none after it."),
             ("MANAGED", "Ordinary code for non-real-time parts. Not checked.")]
    bw, gap = 320, 20
    for i, (t, b) in enumerate(profs):
        d.box(30 + i * (bw + gap), ty + 62, bw, 84, "limit" if i < 3 else "plain", t, [b], tmono=True)
    d.text(30, ty + 172, "On Linux the C library and the kernel allocate on their own behalf (thread creation, for "
           "example). The claim covers generated code, the runtime and checked user contexts, not the whole process.",
           13, fill=MUTED, width=1340)
    d.legend(1228, ["gen", "linux", "rtos", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
def d05() -> Dia:
    d = Dia("05-generated-structure", W, 1090, "5. Generated code structure (Linux deployment)",
            "What wf generate writes. Grey blocks are generated and replaced on every run; yellow blocks are yours and "
            "are never overwritten.")
    y = 90
    d.group(30, y, 920, 566, "gen", "OUT/", "generated, disposable, never edited by hand")
    bw, gap = 280, 20
    X = [50 + i * (bw + gap) for i in range(3)]
    r1, r2, r3, r4 = y + 40, y + 160, y + 300, y + 468
    d.box(X[0], r1, bw, 104, "gen", "wf-manifest.json", ["Every generated file with its hash; detects hand edits"],
          tmono=True)
    d.box(X[1], r1, bw, 104, "gen", "gen/CMakeLists.txt", ["One executable per process, the tests, the SCA adapter "
          "library. gen/README.md describes the tree."], tmono=True)
    d.box(X[2], r1, bw, 104, "gen", "gen/common/", ["Message structs and codecs: Pdu.h, Pdu_codec.c, Burst.h, "
          "wf_model.h"], tmono=True)
    d.box(X[0], r2, bw, 124, "gen", "gen/components/<C>/", ["<C>.h: the API between the tool and your code. "
          "<C>_gen.c: ports, properties, lifecycle plumbing."], tmono=True)
    d.box(X[1], r2, bw, 124, "gen", "gen/processes/<p>/", ["assembly.c: every thread, queue, pool and connection, "
          "defined statically. wf_main.c: lifecycle and the result report."], tmono=True)
    d.box(X[2], r2, bw, 124, "gen", "gen/tests/<C>/", ["Generated component test and the harness: inject a message, "
          "fire a timer, read what was sent."], tmono=True)
    d.group(X[0], r3, 2 * bw + gap, 152, "sca", "gen/sca/", "SCA-targeting output")
    sw = 132
    chips = [("Descriptors", "SPD, SCD, PRF, SAD, DCD"), ("idl/", "Base and port interfaces"),
             ("include/CF/", "C++ abstract interfaces"), ("components/", "Adapter class per component")]
    for i, (t, b) in enumerate(chips):
        d.box(X[0] + 12 + i * (sw + 8), r3 + 38, sw, 100, "sca", t, [b], tsize=14)
    d.box(X[2], r3, bw, 152, "gen", "gen/docs/", ["architecture.md with a diagram, interfaces.md with byte-level "
          "layouts, memory.md with the ledger"], tmono=True)
    d.box(X[0], r4, 3 * bw + 2 * gap, 82, "fpga", "gen/fpga/   only when the deployment has FPGA parts",
          ["AXI4-Lite register block, AXI4-Stream wrapper, top level, C register header, register map, Verilator "
           "testbench, Vivado script (untested)"], tmono=True)

    d.group(970, y, 400, 566, "user", "user/", "yours, kept next to the model")
    ub = [("<C>/<C>_state.h", "Your state struct, fixed size"),
          ("<C>/<C>_<impl>.c", "Your logic: one file per implementation, for example MacScheduler_linux_c.c"),
          ("<C>/test_<C>.c", "Your behavioural tests on the generated harness"),
          ("<C>/<C>_core.sv", "Your FPGA core inside the generated shell")]
    hs = [96, 132, 112, 112]
    yy = y + 40
    for (t, b), h in zip(ub, hs):
        d.box(990, yy, 360, h, "user", t, [b], tmono=True, size=14)
        yy += h + 16

    # API contract
    y = 690
    d.text(30, y, "The contract between generated code and user code, for a component MacScheduler", 17, bold=True)
    hooks = ["wf_status MacScheduler_on_initialize(MacScheduler *self);",
             "wf_status MacScheduler_on_start(MacScheduler *self);",
             "wf_status MacScheduler_on_stop(MacScheduler *self);",
             "wf_status MacScheduler_on_release(MacScheduler *self);",
             "wf_status MacScheduler_on_configure(MacScheduler *self,",
             "                                    uint32_t prop_index);",
             "void MacScheduler_on_from_app(MacScheduler *self,",
             "                              const Pdu *msg);",
             "void MacScheduler_on_timer_slot(MacScheduler *self,",
             "                                uint64_t now_us);"]
    api = ["wf_status MacScheduler_to_phy_loan(MacScheduler *self, Burst **msg);",
           "wf_status MacScheduler_to_phy_commit(MacScheduler *self, Burst *msg);",
           "wf_status MacScheduler_to_phy_cancel(MacScheduler *self, Burst *msg);",
           "wf_status MacScheduler_to_phy_send(MacScheduler *self,",
           "                                   const Burst *msg);",
           "uint32_t  MacScheduler_get_slot_budget(const MacScheduler *self);",
           "void      MacScheduler_set_slots(MacScheduler *self, uint32_t v);",
           "void      MacScheduler_request_stop(MacScheduler *self);",
           "MacScheduler_state *MacScheduler_state_of(MacScheduler *self);"]
    d.group(30, y + 18, 660, 316, "user", "Hooks you implement", "one per port, timer and lifecycle step")
    yy = y + 76
    for line in hooks:
        d._text(52, yy, line, 13, mono=True)
        yy += 23
    d.group(710, y + 18, 660, 316, "gen", "API the tool gives you", "one set per output port and property")
    yy = y + 76
    for line in api:
        d._text(728, yy, line, 13, mono=True)
        yy += 23
    d.text(728, yy + 12, "Where a message goes after commit is decided by the generated wiring, so the same user file "
           "builds for every deployment.", 13, fill=MUTED, width=620)
    d.legend(1052, ["gen", "user", "sca", "fpga"])
    return d


DIAGRAMS = [d01, d02, d03, d04, d05]
