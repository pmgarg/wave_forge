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
    d = Dia("01-system-overview", W, 760, "1. WaveForge at a glance",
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
    d.group(30, y1, 660, 212, "gen", "The tool generates", "disposable, replaced on every run")
    d.box(48, y1 + 40, 305, 156, "gen", "", [
        "- Message structs and wire codecs",
        "- Component API headers and plumbing",
        "- Threads or tasks, queues, timers and pools, all static",
        "- Transports between processes and domains",
    ], align="left", valign="top", size=14)
    d.box(367, y1 + 40, 305, 156, "gen", "", [
        "- FPGA shell: AXI4-Lite registers, AXI4-Stream ports",
        "- SCA descriptors, IDL and C++ interface adapters",
        "- Component test harness and tests",
        "- Architecture, interface and memory documents",
    ], align="left", valign="top", size=14)
    d.group(710, y1, 660, 212, "user", "The engineer writes", "created once from a template, never overwritten")
    d.box(728, y1 + 40, 305, 156, "user", "", [
        "- Hook bodies: on_<port>, on_timer_<t>, lifecycle hooks",
        "- The component state struct, fixed size",
        "- The FPGA core inside the generated shell",
        "- Logic tests on the generated harness",
    ], align="left", valign="top", size=14)
    d.box(1047, y1 + 40, 305, 156, "limit", "Rules for user code", [
        "- No allocation",
        "- No blocking or sleeping in hooks",
        "- Do not keep the msg pointer after the hook returns",
        "- Check the result of loan, commit and send",
    ], align="left", valign="top", size=14)

    y2 = 562
    d.text(30, y2 + 4, "One model, several deployments: each instance is placed on a domain, and the generated wiring "
           "follows.", 15, bold=True)
    dw = 440
    d.box(30, y2 + 22, dw, 100, "linux", "Linux domain", ["Cortex-A53 application cores. Threads with bounded queues. "
          "On the host: a normal process."], size=14)
    d.box(480, y2 + 22, dw, 100, "rtos", "RTOS domain", ["Cortex-R5 real-time cores. Static FreeRTOS tasks. "
          "On the host: the FreeRTOS POSIX simulator."], size=14)
    d.box(930, y2 + 22, dw, 100, "fpga", "FPGA domain", ["Programmable logic. Generated shell around the user's core. "
          "On the host: the RTL in Verilator."], size=14)
    d.legend(722, ["tool", "user", "gen", "linux", "rtos", "fpga", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
def d02() -> Dia:
    d = Dia("02-architecture-blocks", W, 1090, "2. Tool architecture",
            "Layers from authoring to a running system. Every backend is a pure function of the resolved IR, so the "
            "same model always gives the same files.")
    LX, LW = 30, 1340

    def row(y, h, kind, label, note=""):
        d.group(LX, y, LW, h, kind, label, note)


    # Authoring
    y = 90
    row(y, 140, "tool", "Authoring", "three front ends, one model")
    d.box(60, y + 40, 400, 84, "tool", "Studio", ["Drag-and-drop canvas served on the loopback interface; "
          "calls the real compiler for every check"])
    d.box(500, y + 40, 400, 84, "tool", "wf command line", ["validate, plan, generate, build, run, test, pack, "
          "studio, agent, mcp"])
    d.box(940, y + 40, 400, 84, "agent", "Agent layer", ["Optional and off by default. Proposes typed edits; "
          "never writes the model itself"], dashed=True)

    # Sources of truth
    y = 290
    row(y, 118, "tool", "Inputs")
    d.box(240, y + 34, 620, 70, "tool", "model.json", ["Messages, interfaces, components, assembly, deployments, "
          "standard. No generated content inside."])
    d.box(900, y + 34, 440, 70, "tool", "Board packs", ["Domains, links and transports, memory regions, "
          "qualification"])

    # Compiler
    y = 446
    d.group(LX, y, LW, 136, "tool", "Compiler", "diagnostics carry a stable rule id, a path and a hint",
            note_right=True)
    names = [("Load", "Duplicate keys and oversize files rejected"),
             ("Schema check", "JSON Schema 2020-12"),
             ("Semantic rules", "References, ports, properties, execution"),
             ("Resolve", "Placements and transports against the pack"),
             ("Resolved IR", "Processes, wiring, wire layouts, memory ledger, digests")]
    bw, gap = 240, 22
    for i, (t, b) in enumerate(names):
        x = 52 + i * (bw + gap)
        d.box(x, y + 38, bw, 84, "tool", t, [b])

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

    # Output
    y = 776
    row(y, 124, "gen", "Output", "generated and user code never share a file")
    d.box(52, y + 38, 520, 72, "gen", "OUT/gen/", ["Disposable. Replaced on every run. A hand edit is detected and "
          "refused."])
    d.box(596, y + 38, 250, 72, "gen", "wf-manifest.json", ["Hash and owner of every file"])
    d.box(870, y + 38, 478, 72, "user", "user/", ["Yours. Created once from templates, never overwritten."])

    # Build and run
    y = 934
    row(y, 110, "linux", "Build and run")
    d.box(52, y + 34, 330, 64, "gen", "Runtime library", ["C11, static memory, one public header"])
    d.box(404, y + 34, 300, 64, "tool", "wf build", ["CMake and Ninja, toolchain per domain"])
    d.box(726, y + 34, 300, 64, "tool", "wf run", ["All processes, one merged report"])
    d.box(1048, y + 34, 300, 64, "tool", "wf test", ["Component tests and system run"])
    # arrows last, so no block hides an arrowhead
    d.arrow([(260, 214), (260, 262), (480, 262), (480, 323)], width=2.2)
    d.arrow([(700, 214), (700, 323)], width=2.2)
    d.arrow([(1140, 214), (1140, 262), (790, 262), (790, 323)], "proposals, applied only after approval",
            (968, 257), dashed=True, color="#BE185D", width=2.2)
    d.arrow([(550, 394), (550, 427), (172, 427), (172, 483)], width=2.2)
    d.arrow([(1120, 394), (1120, 427), (958, 427), (958, 483)], width=2.2)
    for i in range(1, 5):
        x = 52 + i * 262
        d.arrow([(x - 21, 526), (x - 1, 526)], width=2.2)
    d.arrow([(1220, 568), (1220, 600), (700, 600), (700, 617)], width=2.2)
    d.arrow([(700, 742), (700, 775)], width=2.2)
    d.arrow([(312, 886), (312, 933)], width=2.2)
    d.arrow([(1109, 886), (1109, 933)], width=2.2)
    for x in (382, 704, 1026):
        d.arrow([(x + 1, 1000), (x + 21, 1000)], width=2.2)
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
    inproc = [("Threads with bounded queues", "Inside one process: direct or local_queue"),
              ("Static FreeRTOS tasks", "Inside one process: direct or local_queue"),
              ("Generated shell, user core", "Between FPGA parts: axi_stream")]
    for x, k, h, n, (ct, cb), ip in zip(xs, kinds, heads, notes, comps, inproc):
        d.group(x, y, cw, 250, k, h, n)
        d.box(x + 20, y + 44, cw - 40, 108, k, ct, [cb], tsize=17, size=14)
        d.box(x + 20, y + 166, cw - 40, 66, "plain", "", list(ip), size=13)
    # links
    gx1a, gx1b = xs[0] + cw, xs[1]
    gx2a, gx2b = xs[1] + cw, xs[2]
    d.arrow([(gx1a + 2, y + 84), (gx1b - 2, y + 84)], "shm_ring|data", ((gx1a + gx1b) / 2, y + 52), both=True, width=2.4,
            lbold=True)
    d.arrow([(gx1a + 2, y + 150), (gx1b - 2, y + 150)], "rpmsg|control and events only", ((gx1a + gx1b) / 2, y + 176),
            both=True, dashed=True, color="#DC2626")
    d.arrow([(gx2a + 2, y + 84), (gx2b - 2, y + 84)], "axi_stream|data", ((gx2a + gx2b) / 2, y + 52), both=True,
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
    d = Dia("04-runtime-blocks", W, 1300, "4. Runtime library",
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
          size=14, align="left")
    d.chip(560, y + 347, "POSIX / Linux", "linux")
    d.chip(690, y + 347, "FreeRTOS", "rtos")
    d.chip(788, y + 347, "Zephyr: planned", "plain")

    # message path
    y = 520
    d.text(30, y, "One message across a process boundary", 17, bold=True)
    d.text(30, y + 22, "Inside one process the block is handed over without a copy; the path below is used between "
           "processes and domains.", 13, fill=MUTED)
    bw, gap, x0 = 190, 28, 60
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
    ys, yr = y + 44, y + 302
    d.group(30, ys, 1340, 148, "linux", "Sender process", "for example the application on Linux", note_right=True)
    d.group(30, yr, 1340, 148, "rtos", "Receiver process", "for example the MAC on the RTOS", note_right=True)
    for i, (t, b) in enumerate(send):
        x = x0 + i * (bw + gap)
        d.box(x, ys + 36, bw, 98, "linux", t, [b])
        if i:
            d.arrow([(x - gap + 1, ys + 85), (x - 1, ys + 85)])
    for i, (t, b) in enumerate(recv):
        x = x0 + i * (bw + gap)
        d.box(x, yr + 36, bw, 98, "rtos", t, [b])
        if i:
            d.arrow([(x - gap + 1, yr + 85), (x - 1, yr + 85)])
    ring_y = ys + 170
    d.box(250, ring_y, 900, 64, "gen", "shm_ring: single-producer single-consumer ring of fixed slots in shared "
          "memory", ["Header with magic, version and epoch, so a stale region or a restarted peer is detected"])
    xl = x0 + 5 * (bw + gap) + bw / 2
    d.arrow([(xl, ys + 134), (xl, ring_y + 32), (1152, ring_y + 32)], width=2.2)
    xf = x0 + bw - 24
    d.arrow([(248, ring_y + 32), (xf, ring_y + 32), (xf, yr + 35)], width=2.2)

    # memory profiles
    y = 1016
    d.text(30, y, "Memory profiles and the freeze point", 17, bold=True)
    ty = y + 22
    phases = [("wf_runtime_init", 150), ("static wiring", 135), ("wf_app_initialize", 165), ("configure", 105)]
    x = 30
    for name, w in phases:
        d.box(x, ty, w, 40, "plain", "", [name], mono=True)
        x += w + 8
    d.box(x, ty - 6, 170, 52, "limit", "wf_heap_freeze", [], tmono=True)
    x += 178
    for name, w in [("wf_app_start", 130), ("running", 95), ("stop, release, report", 200)]:
        d.box(x, ty, w, 40, "gen", "", [name], mono=True)
        x += w + 8
    profs = [("STATIC_ONLY", "No allocator call after the freeze point. Counted by the heap guard."),
             ("NO_HEAP", "Enforced the same way in v0.2; on an RTOS the kernel heap is off too."),
             ("INIT_ONLY", "Allocation allowed before the freeze point, none after it."),
             ("MANAGED", "Ordinary code for non-real-time parts. Not checked.")]
    bw, gap = 320, 20
    for i, (t, b) in enumerate(profs):
        d.box(30 + i * (bw + gap), ty + 62, bw, 84, "limit" if i < 3 else "plain", t, [b], tmono=True)
    d.text(30, ty + 172, "On Linux the C library and the kernel allocate on their own behalf (thread creation, for "
           "example). The claim covers generated code, the runtime and checked user contexts, not the whole process.",
           13, fill=MUTED, width=1340)
    d.legend(1266, ["gen", "linux", "rtos", "limit"])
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
    d.box(X[1], r1, bw, 104, "gen", "gen/CMakeLists.txt", ["One executable per process and the component tests. "
          "gen/README.md describes the tree."], tmono=True)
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



# ---------------------------------------------------------------------------------------------
def d06() -> Dia:
    d = Dia("06-sca-mapping", W, 1130, "6. Model to SCA 4.1 mapping",
            "The model was shaped around SCA concepts, so the SCA output is a projection of it rather than an "
            "afterthought.")
    xm, xa, xs, cw = 30, 510, 990, 380
    y0, rh, gap = 126, 62, 10
    for x, label, kind in [(xm, "WaveForge model", "tool"), (xa, "Generated in gen/sca/", "gen"),
                           (xs, "SCA 4.1 concept", "sca")]:
        d.text(x + cw / 2, 108, label, 16, bold=True, anchor="middle", fill=KINDS[kind][1])

    def ry(i):
        return y0 + i * (rh + gap)

    rows = [
        (("Component kind", "application, device or service"), ("<C>.scd.xml", "component type"),
         ("Component type", "resource, device, service")),
        (("Ports and push interfaces", "uses and provides, one message each"),
         ("SCD ports, idl/<Interface>.idl", "one operation per interface"),
         ("Uses and provides ports", "interfaces described in IDL")),
        (("Properties", "read-write or read-only, typed, with defaults"), ("<C>.prf.xml", "simple properties"),
         ("PropertySet", "configure, query")),
        (("on_initialize, on_release", "lifecycle hooks"), None, ("LifeCycle", "initialize, releaseObject")),
        (("on_start, on_stop", "control hooks"), None, ("ControllableInterface", "start, stop, started")),
        (("run_test operation", "self test entry"), None, ("TestableInterface", "runTest")),
        (("Instance id and connections", "static wiring in v0.2"), None,
         ("ComponentIdentifier, PortAccessor", "connect and disconnect validate static tables")),
        (("Implementations", "one per target kind: linux, rtos, fpga"), ("<C>.spd.xml", "code, OS, processor"),
         ("Software Package Descriptor", "implementations of a component")),
        (("Assembly", "instances, connections, start order"), ("<Model>.sad.xml", "placements and connections"),
         ("Software Assembly Descriptor", "with an assembly controller")),
        (("Device instances and FPGA parts", "per CPU domain"), ("<Board>_<domain>.dcd.xml", "device components"),
         ("Device Configuration Descriptor", "FPGA parts behind a device proxy")),
    ]
    for i, (m, a, sc) in enumerate(rows):
        y = ry(i)
        d.box(xm, y, cw, rh, "tool", m[0], [m[1]])
        if a:
            d.box(xa, y, cw, rh, "gen", a[0], [a[1]], tmono=True)
        d.box(xs, y, cw, rh, "sca", sc[0], [sc[1]])
        d.arrow([(xm + cw + 2, y + rh / 2), (xa - 2, y + rh / 2)])
        d.arrow([(xa + cw + 2, y + rh / 2), (xs - 2, y + rh / 2)])
    # one adapter block for rows 3..6
    ya, yb = ry(3), ry(6) + rh
    d.box(xa, ya, cw, yb - ya, "gen", "Adapter and interface code", [
        "- components/<C>/<C>_sca.hpp and .cpp: class <C>_Resource implements the base interfaces by delegating "
        "to the generated component (wf_component_ops)",
        "- include/CF/: the base interfaces as C++ abstract classes, without heap or exceptions",
        "- idl/CF_base.idl: the base interfaces as IDL",
        "- The runtime's application manager drives the same operations in start order",
    ], align="left", size=13)
    # transport row
    y = ry(10)
    d.box(xm, y, cw, rh, "tool", "Connection and transport binding", ["class, queue depth, overflow, deadline"])
    d.box(xa, y, cw, rh, "gen", "Generated wiring", ["runtime transports per deployment"])
    d.box(xs, y, cw, rh, "limit", "WaveForge transport", ["not a standardised SCA transfer mechanism"])
    d.arrow([(xm + cw + 2, y + rh / 2), (xa - 2, y + rh / 2)])
    d.arrow([(xa + cw + 2, y + rh / 2), (xs - 2, y + rh / 2)])

    y = ry(11) + 14
    d.box(30, y, 860, 128, "limit", "What this output is, and is not", [
        "- SCA-targeting. Not compliant and not certified: only an accredited test laboratory can decide that, on a "
        "real operating environment with a core framework.",
        "- The official SCA 4.1 DTDs, IDL and requirements list could not be downloaded in the build environment, so "
        "descriptors and interfaces are not yet validated against them.",
        "- The traceability matrix is organised by capability; the official tag column is left empty.",
    ], align="left", size=13)
    d.box(910, y, 460, 128, "sca", "IRSA: the second profile", ["Planned as a second profile over the same model, "
          "with its own descriptor and traceability output, after the SCA gate. Not built in v0.2."], dashed=True)
    d.legend(y + 150, ["tool", "gen", "sca", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
def d07() -> Dia:
    d = Dia("07-agent-security", W, 950, "7. Optional agent layer and its security design",
            "Off by default. Deterministic tools decide; a language model may only explain, rank and propose.")
    y = 90
    bw, gap = 433, 20
    layers = [
        ("1 Deterministic analysers", "no model, no cost", False, [
            "- Architecture rules: RPMsg on a data path, a queue too small for the producer, a deadline the "
            "receiver cannot meet, a managed part feeding a strict one",
            "- Code rules on user files: allocation, blocking calls in hooks, a retained msg pointer, unchecked send "
            "results, missing hooks"]),
        ("2 Typed tool kernel and MCP server", "no model, no cost", False, [
            "- Read and compute: catalogue search and get, model slice, validate, plan summary, legal transports, "
            "checks",
            "- Typed edits: add instance, connect ports, set property, place instance, bind transport",
            "- The same tools for any MCP client over stdio: wf mcp MODEL"]),
        ("3 Bounded assistant", "only if a provider is configured", True, [
            "- Explains diagnostics, ranks findings, proposes edits through the same tools",
            "- Drafts a model from a description; the compiler re-validates every draft",
            "- Hosted provider or a local OpenAI-compatible server; stable prompt prefix for caching"]),
    ]
    for i, (t, chip, dashed, body) in enumerate(layers):
        x = 30 + i * (bw + gap)
        d.box(x, y, bw, 196, "agent", t, body, align="left", valign="top", dashed=dashed, tsize=16)
        d.chip(x + bw - 12, y + 166, chip, "agent", anchor="end")

    y = 330
    d.text(30, y, "How a change reaches the model", 17, bold=True)
    d.text(30, y + 22, "A proposal is never applied by the model. Applying needs a person, a flag on the server and a "
           "fresh validation.", 13, fill=MUTED)
    flow = [("agent", "Caller", "Language model or MCP client; typed tool calls only"),
            ("agent", "Tool kernel", "Input checked against a schema; output capped; call audited"),
            ("agent", "Propose tool", "Typed edit as a dry run; never writes the model"),
            ("gen", "Pending proposal", "Diff, diagnostics before and after, digest of the base model"),
            ("user", "Engineer approves", "Explicit approval; server started with --allow-apply"),
            ("tool", "Compiler re-validates", "A stale base digest is refused; the real rules run again"),
            ("tool", "model.json", "Written atomically, with a backup")]
    fw, fg, fy, fh = 176, 18, y + 44, 124
    for i, (k, t, b) in enumerate(flow):
        x = 30 + i * (fw + fg)
        d.box(x, fy, fw, fh, k, t, [b])
        if i:
            d.arrow([(x - fg + 1, fy + fh / 2), (x - 1, fy + fh / 2)], width=2.2)
    xk = 30 + (fw + fg) + fw / 2
    d.box(30 + (fw + fg) - 40, fy + fh + 40, fw + 80 + fw + fg, 62, "agent", "Read and compute tools",
          ["validate, plan, checks, catalogue: no side effects"])
    d.arrow([(xk, fy + fh), (xk, fy + fh + 39)])
    d.box(30 + 4 * (fw + fg) - 20, fy + fh + 40, 3 * fw + 2 * fg + 20, 62, "limit", "Without --allow-apply",
          ["the apply, generate, build and run tools are not registered at all"])

    y = 640
    d.text(30, y, "Security controls", 17, bold=True)
    ctrls = [("Off by default", "No model calls and no network use unless a provider is configured"),
             ("No general tools", "No shell tool, no general file tool, no network tool"),
             ("Project scope", "Paths are resolved inside one project; traversal and symlinks are rejected"),
             ("Pinned tool manifest", "Names and schemas are hashed; a changed definition stops the server"),
             ("Hard budgets", "Steps, tokens, wall time and result size are capped per run"),
             ("Audit log", "Every call is recorded with digests of its arguments and result"),
             ("Tool output is data", "Results and file contents are delimited and never treated as instructions"),
             ("Catalogue ids only", "Components are chosen from the catalogue, never invented")]
    cw2, cg, ch = 320, 20, 104
    for i, (t, b) in enumerate(ctrls):
        d.box(30 + (i % 4) * (cw2 + cg), y + 18 + (i // 4) * (ch + 16), cw2, ch, "limit", t, [b])
    d.legend(y + 18 + 2 * (ch + 16) + 14, ["agent", "gen", "user", "tool", "limit"])
    return d


# ---------------------------------------------------------------------------------------------
TAG = {"KEPT": "#64748B", "CHANGED": "#6D28D9", "PARTLY": "#DC2626", "ADDED": "#0F172A"}


def d08() -> Dia:
    d = Dia("08-v01-to-v02-changes", W, 1500, "8. From the v0.1 baseline to v0.2",
            "What was kept from the attached baseline, what the design review changed, and what the owner's decisions "
            "added.")
    # kept
    y = 100
    d.text(30, y, "Kept from the baseline as written", 17, bold=True)
    kept = [("Four memory profiles", "STATIC_ONLY, NO_HEAP, INIT_ONLY, MANAGED"),
            ("One C11 runtime interface", "the same on every target"),
            ("Explicit little-endian codec", "no raw struct crosses a link"),
            ("SCA-targeting wording", "no compliance claim without an assessment"),
            ("Transport plug-ins with qualification", "illustrative, experimental, qualified"),
            ("Agent off by default", "proposal only, budgets per run")]
    kw, kg = 433, 20
    for i, (t, b) in enumerate(kept):
        x, yy = 30 + (i % 3) * (kw + kg), y + 30 + (i // 3) * 82
        d.box(x, yy, kw, 62, "plain", t, [b])
        d.chip(x + 10, yy - 11, "KEPT", color=TAG["KEPT"])

    xl, wl, xr, wr = 30, 560, 680, 690

    def pair(yy, h, left, kind, right, tag):
        d.box(xl, yy, wl, h, "plain", "", [left], size=14)
        d.box(xr, yy, wr, h, kind, "", [right], size=14)
        d.arrow([(xl + wl + 2, yy + h / 2), (xr - 2, yy + h / 2)], width=2.2)
        d.chip(xr + 12, yy - 11, tag, color=TAG[tag])

    y = 316
    d.text(30, y, "Changed by the design review", 17, bold=True)
    d.text(xl + wl / 2, y + 28, "v0.1 baseline", 14, bold=True, anchor="middle", fill=MUTED)
    d.text(xr + wr / 2, y + 28, "v0.2", 14, bold=True, anchor="middle", fill=MUTED)
    changes = [
        ("1  A component carries its own target, execution and memory profile", "tool",
         "Five entities: definition, implementation, instance, domain, deployment. One component can have several "
         "implementations and placements.", "CHANGED"),
        ("2  Copy-only transport interface: try_send(data, len)", "gen",
         "loan, commit and cancel are in the generated port API from the first version; no copy inside a process.",
         "CHANGED"),
        ("3  Profile fixed to native; SCA arrives at gate D, after the FPGA", "sca",
         "Properties, interfaces, component kinds and the lifecycle are in the model; the SCA backend is part of the "
         "first build.", "CHANGED"),
        ("4  RPMsg and shared memory listed side by side; overflow is return_full or drop_new", "tool",
         "Link classes control, data and event; RPMsg is warned about on data links; drop_oldest, keep_latest and a "
         "deadline are added.", "CHANGED"),
        ("5  Gate A carries 47 of 78 requirements; its demo is three Linux threads", "linux",
         "The Linux demo comes first, then a thin slice across the RTOS and the FPGA; signing, sandboxing and role "
         "separation come later.",
         "CHANGED"),
        ("6  Host simulation only; everything else is BLOCKED until a board exists", "rtos",
         "The host_sim board runs the RTOS part on the FreeRTOS POSIX simulator and the FPGA part in Verilator. "
         "Full-system emulation (QEMU, Renode) is still to do.", "PARTLY"),
        ("7  Board packs are signed manifests; nothing says how board facts get into one", "fpga",
         "Pack SDK: new, validate, import from HWH, XSA or DTS, test. No invented addresses. The Lopper flow, a reused "
         "register generator and Zephyr are still to do.", "PARTLY"),
        ("8  Nine agent tools; model edits through one free-form patch", "agent",
         "Catalogue search and get, typed edit operations with a dry run, typed and size-capped results, and a "
         "draft-from-description flow.", "CHANGED"),
    ]
    yy = y + 48
    for left, kind, right, tag in changes:
        pair(yy, 70, left, kind, right, tag)
        yy += 88

    y = yy + 14
    d.text(30, y, "Added by the owner's decisions", 17, bold=True)
    added = [("sca", "SCA 4.1 is the first standard; IRSA is the second, as another profile over the same model."),
             ("tool", "Boards are added as data: one board pack per board, no board-specific code in the compiler or "
              "the runtime."),
             ("linux", "Focus on Linux, RTOS and FPGA interfaces; bare metal is deferred (not in the v0.2 schema)."),
             ("fpga", "Zynq UltraScale+ is the first SoC family; the zcu102 pack stays illustrative until it runs on "
              "hardware."),
             ("linux", "Demo minimum on Linux: complete generated code structure, SCA interfaces, tests and a user "
              "guide.")]
    yy = y + 30
    for kind, right in added:
        d.box(xl, yy, wl, 56, "plain", "", ["Not in the baseline. Decided by the owner on 16 December 2026."], size=14,
              dashed=True)
        d.box(xr, yy, wr, 56, kind, "", [right], size=14)
        d.arrow([(xl + wl + 2, yy + 28), (xr - 2, yy + 28)], width=2.2)
        d.chip(xr + 12, yy - 11, "ADDED", color=TAG["ADDED"])
        yy += 74
    # tag key + legend
    d.text(30, yy + 22, "Tags", 13, bold=True, fill=MUTED)
    cx = 92
    for tag, meaning in [("KEPT", "adopted as written"), ("CHANGED", "designed into v0.2"),
                         ("PARTLY", "started, remainder listed"), ("ADDED", "new in v0.2")]:
        w = d.chip(cx, yy + 6, tag, color=TAG[tag])
        d.text(cx + w + 8, yy + 22, meaning, 13)
        cx += w + 8 + len(meaning) * 6.6 + 26
    d.legend(yy + 48, ["tool", "gen", "sca", "linux", "rtos", "fpga", "agent"])
    d.h = int(yy + 86)
    return d


# ---------------------------------------------------------------------------------------------
def d09() -> Dia:
    d = Dia("09-implementation-plan", W, 985, "9. How the implementation is organised",
            "Interfaces were frozen first, so seven packages could be built in parallel and meet at integration.")
    y = 90
    d.group(30, y, 1340, 132, "tool", "Step 1  Foundations, frozen before any parallel work")
    found = [("Schemas", "model and board pack"), ("Board packs", "host_sim, zcu102"),
             ("Reference waveform", "three components, four deployments"),
             ("Compiler core", "validate, plan, generate, writer"), ("Runtime API", "wf.h, one header"),
             ("contracts.md", "ownership, IR, wire format, process contract")]
    fw, fg = 204, 16
    for i, (t, b) in enumerate(found):
        d.box(46 + i * (fw + fg), y + 38, fw, 80, "tool", t, [b])

    y = 262
    d.group(30, y, 1340, 272, "gen", "Step 2  Seven work packages in parallel", "each owns its directories; no "
            "package edits another's files", note_right=True)
    pk = [("gen", "R  Runtime", "Pools, contexts, timers, connections, transports, heap guard; POSIX and FreeRTOS"),
          ("gen", "K  Native generator", "Codecs, component code, wiring, CMake, tests; wf build, run, test"),
          ("fpga", "F  FPGA backend", "Register block, stream shell, top level, testbench; Verilated process"),
          ("sca", "C  SCA and documents", "Descriptors, IDL, C++ interfaces, adapters, matrix; design documents"),
          ("tool", "S  Studio", "Canvas, inspectors, deployment view, local service"),
          ("agent", "M  Agent tools", "Analysers, tool kernel, MCP server, bounded assistant"),
          ("tool", "P  Pack SDK", "new, validate, import, test; further board packs")]
    pw, pg, px, py, ph = 174, 16, 46, y + 40, 150
    for i, (k, t, b) in enumerate(pk):
        d.box(px + i * (pw + pg), py, pw, ph, k, t, [b])
    xr_, xk, xf = px + pw / 2, px + (pw + pg) + pw / 2, px + 2 * (pw + pg) + pw / 2
    yb = py + ph
    d.arrow([(xr_ - 20, yb), (xr_ - 20, yb + 30), (xk, yb + 30), (xk, yb + 2)], width=2.2)
    d.arrow([(xr_ + 20, yb), (xr_ + 20, yb + 64), (xf, yb + 64), (xf, yb + 2)], width=2.2)
    d.text(xf + 26, yb + 35, "BUILD_READY marker: K runs its end-to-end tests once the POSIX runtime is usable", 13)
    d.text(xf + 26, yb + 69, "FREERTOS_READY marker: gates the RTOS split and the Verilated FPGA process", 13)
    d.arrow([(700, 222), (700, 261)], "contracts bind every package", (850, 246), width=2.2)

    y = 572
    d.box(30, y, 1340, 76, "tool", "Step 3  Integration", ["Bring the packages together, fix contract mismatches, run "
          "every test, check each command in the user guide, write the status report"], tsize=16, size=14)
    d.arrow([(700, 534), (700, 571)], width=2.2)

    y = 690
    d.text(30, y, "Acceptance ladder: the reference waveform, one rung at a time", 17, bold=True)
    rungs = [("linux", "1  host_linux", "Demo minimum. One Linux process: complete structure, SCA output, tests, run",
              False),
             ("rtos", "2  host_split", "MAC on the FreeRTOS simulator; shared-memory rings between processes", False),
             ("fpga", "3  host_full", "PHY as RTL in Verilator; three domains on the host", False),
             ("plain", "4  zcu102 cross-compile", "Builds for AArch64 and the Cortex-R5; nothing runs", True),
             ("limit", "5  Hardware", "Future gate: board bring-up, timing, a qualified pack", True)]
    rw, rg, rh = 250, 22, 104
    for i, (k, t, b, dashed) in enumerate(rungs):
        x = 30 + i * (rw + rg)
        yy = y + 120 - i * 22
        d.box(x, yy, rw, rh, k, t, [b], dashed=dashed, tmono=False)
        if i:
            d.arrow([(x - rg + 1, yy + rh / 2 + 11), (x - 1, yy + rh / 2 + 11)], width=2.2)
    d.text(30, y + 24, "Each rung uses the same model and the same user code. Dashed rungs are outside what v0.2 runs.",
           13, fill=MUTED)
    d.legend(946, ["tool", "gen", "fpga", "sca", "agent", "linux", "rtos", "limit"])
    return d


DIAGRAMS = [d01, d02, d03, d04, d05, d06, d07, d08, d09]


# ---------------------------------------------------------------------------------------------
NOTES = {
    "01-system-overview": (
        "The workflow",
        "The engineer draws and places components; the tool turns that into one model file, checks it and generates "
        "everything that is plumbing. The engineer then writes only the logic, in files the tool never overwrites. "
        "Moving a part to another domain or board is a new deployment of the same model, not a rewrite."),
    "02-architecture-blocks": (
        "The tool, layer by layer",
        "Studio, command line and the optional agent layer all edit the same model, and all checks go through one "
        "compiler. Backends are pure functions of the resolved plan, which is what makes generation repeatable and "
        "lets each backend be built and tested on its own. Generated files and user files are kept in separate trees, "
        "with a manifest that detects hand edits."),
    "03-deployment-domains": (
        "Linux, RTOS and FPGA",
        "Each link type has a transport suited to it: shared-memory rings for data between Linux and the RTOS, RPMsg "
        "for control and events only, AXI4-Stream and AXI4-Lite towards the FPGA. On the host board every domain runs "
        "as a process, so a three-domain system can be exercised without hardware. The same model and user code are "
        "deployed four ways; the board deployment is cross-compiled only and has not run on hardware."),
    "04-runtime-blocks": (
        "The runtime and its memory rules",
        "A connection lends a block, the component fills it in place and commits it; inside a process nothing is "
        "copied, and across processes the message is encoded behind a small header that lets the receiver detect "
        "version mismatches, gaps and late arrivals. All storage is static and sized from the model. The heap guard "
        "turns the no-allocation rule into a test result instead of a promise."),
    "05-generated-structure": (
        "What is generated",
        "The generated tree is disposable and self-describing; the user tree holds state, logic, tests and FPGA cores. "
        "The component header is the contract between the two: hooks the engineer implements and calls the tool "
        "provides. Because user code only sees that contract, the same file builds for every deployment."),
    "06-sca-mapping": (
        "SCA 4.1 mapping",
        "Component kinds, ports, properties and the lifecycle are first-class in the model, so descriptors, IDL and "
        "interface adapters are generated from it directly. The output is SCA-targeting: it has not been validated "
        "against the official DTDs or requirements, and compliance can only be decided by an accredited laboratory. "
        "IRSA is planned as a second profile over the same model."),
    "07-agent-security": (
        "The optional agent layer",
        "Most of the value needs no language model: deterministic analysers and typed tools cost nothing to run. Where "
        "a model is used it can only call typed tools and create proposals; a person approves, and the compiler "
        "validates again before anything is written. The controls at the bottom limit what a compromised prompt or "
        "tool result could do."),
    "08-v01-to-v02-changes": (
        "What changed from the v0.1 baseline",
        "The baseline's memory profiles, single C runtime, explicit codec, careful SCA wording, transport plug-ins and "
        "agent posture are kept. The design review changed eight things, two of them only partly so far, and the "
        "owner's decisions added the SCA-first order, addable boards, the Linux, RTOS and FPGA focus, the first SoC "
        "family and the Linux demo minimum."),
    "09-implementation-plan": (
        "How the work is organised",
        "Schemas, the compiler core, the runtime header and a written contract were fixed first, so seven packages "
        "could proceed in parallel without editing each other's files. Two marker files signal when dependent "
        "packages may start their end-to-end tests. Acceptance climbs one rung at a time, starting with the Linux "
        "demo; hardware is a future gate."),
}

PAGE_CSS = """
:root {
  /* layout: one column, text at reading width, figures at full width with their own sideways scroll */
  --ink: #0f172a; --muted: #475569; --paper: #f4f6fa; --card: #ffffff; --rule: #cbd5e1; --accent: #6d28d9;
  --font-body: "Helvetica Neue", Helvetica, Arial, "Liberation Sans", sans-serif;
  --font-display: "Helvetica Neue", Helvetica, Arial, "Liberation Sans", sans-serif;
  color-scheme: light;
}
* { box-sizing: border-box; }
html { background: var(--paper); }
body { margin: 0; background: var(--paper); color: var(--ink); font-family: var(--font-body); font-size: 16px;
  line-height: 1.55; }
.wrap { max-width: 1440px; margin: 0 auto; padding: 32px 20px 64px; }
header h1 { font-family: var(--font-display); font-size: 34px; line-height: 1.15; margin: 0 0 10px;
  letter-spacing: -0.01em; text-wrap: balance; }
header p, section > p { max-width: 68ch; margin: 0 0 12px; }
.meta { color: var(--muted); font-size: 14px; }
.key { display: flex; flex-wrap: wrap; gap: 8px 10px; margin: 18px 0 6px; padding: 0; list-style: none; }
.key li { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; padding: 5px 12px 5px 8px;
  border-radius: 999px; background: var(--card); border: 1px solid var(--rule); }
.key i { width: 16px; height: 16px; border-radius: 4px; border: 2px solid; display: inline-block; }
nav { margin: 22px 0 8px; padding: 16px 20px; background: var(--card); border: 1px solid var(--rule);
  border-radius: 12px; }
nav h2 { font-size: 14px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); margin: 0 0 8px; }
nav ol { margin: 0; padding-left: 22px; columns: 2 320px; column-gap: 40px; }
nav a { color: var(--accent); text-decoration: none; }
nav a:hover, nav a:focus-visible { text-decoration: underline; }
a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
section { margin-top: 44px; }
section h2 { font-family: var(--font-display); font-size: 24px; margin: 0 0 8px; text-wrap: balance; }
figure { margin: 16px 0 0; }
.scroll { overflow-x: auto; background: var(--card); border: 1px solid var(--rule); border-radius: 12px; }
.scroll svg { display: block; width: 100%; min-width: 980px; height: auto; }
figcaption { color: var(--muted); font-size: 14px; margin-top: 8px; max-width: 80ch; }
footer { margin-top: 48px; padding-top: 16px; border-top: 1px solid var(--rule); color: var(--muted);
  font-size: 14px; max-width: 80ch; }
"""


def inline_svg(svg: str, prefix: str, label: str) -> str:
    import re
    from html import escape
    svg = re.sub(r' width="\d+" height="\d+"', "", svg, count=1)
    svg = svg.replace('aria-labelledby="t d"', f'aria-label="{escape(label, quote=True)}"')
    svg = svg.replace('<title id="t">', "<title>").replace('<desc id="d">', "<desc>")
    svg = re.sub(r'id="(a[es][0-9A-Fa-f]{6})"', lambda m: f'id="{prefix}{m.group(1)}"', svg)
    svg = re.sub(r'url\(#(a[es][0-9A-Fa-f]{6})\)', lambda m: f"url(#{prefix}{m.group(1)})", svg)
    return svg.strip()


def build_html(dias: list[Dia]) -> str:
    from html import escape
    key = "".join(f'<li><i style="background:{KINDS[k][0]};border-color:{KINDS[k][1]}"></i>{escape(KINDS[k][3])}</li>'
                  for k in ["linux", "rtos", "fpga", "tool", "gen", "user", "sca", "agent", "limit"])
    toc, body = [], []
    for i, d in enumerate(dias, 1):
        head, note = NOTES[d.name]
        anchor = f"d{i}"
        toc.append(f'<li><a href="#{anchor}">{escape(head)}</a></li>')
        body.append(
            f'<section id="{anchor}"><h2>{i}. {escape(head)}</h2><p>{escape(note)}</p>'
            f'<figure><div class="scroll">{inline_svg(d.svg(), f"g{i}", d.title + ". " + d.subtitle)}</div>'
            f'<figcaption>Figure {i}. {escape(d.subtitle)} File: {d.name}.svg</figcaption></figure></section>')
    search = ("Nine colour block diagrams of the WaveForge v0.2 design: workflow, tool architecture, Linux, RTOS and "
              "FPGA domains, runtime, generated code structure, SCA 4.1 mapping, agent layer security, changes from "
              "the v0.1 baseline and the implementation plan. A reader scrolls through the figures, each with a short "
              "explanation. An engineering design review page, also called an architecture diagram set.")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WaveForge v0.2 design diagrams</title>
<meta name="claude:search" content="{escape(search, quote=True)}">
<style>{PAGE_CSS}</style>
</head>
<body>
<div class="wrap">
<header>
<h1>WaveForge v0.2 design diagrams</h1>
<p>WaveForge turns a drawn architecture of a radio waveform into buildable, SCA-targeting code for a heterogeneous
system-on-chip: Linux, an RTOS and an FPGA. These nine diagrams show what the design is and why it was built this
way. They belong to the v0.2 review package and are embedded in its numbered documents.</p>
<p class="meta">Design as of 16 December 2026. The diagrams describe the design; the status document in the package
records what has been built and run. Nothing shown here has run on hardware, and the SCA output is not a statement of
compliance.</p>
<ul class="key" aria-label="Colour key">{key}</ul>
</header>
<nav aria-label="Contents"><h2>Contents</h2><ol>{"".join(toc)}</ol></nav>
<main>
{"".join(body)}
</main>
<footer>Regenerate the figures with <code>python3 make_diagrams.py</code> in this folder. Each figure is also a
standalone SVG file next to this page.</footer>
</div>
</body>
</html>
"""


def main() -> int:
    dias = [f() for f in DIAGRAMS]
    for d in dias:
        (HERE / f"{d.name}.svg").write_text(d.svg(), encoding="utf-8")
    (HERE / "design-diagrams.html").write_text(build_html(dias), encoding="utf-8")
    problems = sum(len(d.problems) for d in dias)
    print(f"wrote {len(dias)} SVG files and design-diagrams.html" + (f"; {problems} layout problem(s)" if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
