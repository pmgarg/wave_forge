// Records the scenes of the WaveForge showcase video with Playwright and Chromium.
//
//   node record.cjs WORK CLIPS STORYBOARD DURATIONS PORT [scene ids...]
//
// WORK holds captures.json (real command transcripts, written by capture.py) and the empty folder
// my_radio where the Studio is started. Every scene is recorded into its own webm in CLIPS; the
// beat timings (relative to the first frame kept) go to CLIPS/<scene>.json. A beat lasts as long
// as its narration (DURATIONS, from tts.py) plus a short pause, and never less than MIN_BEAT, or
// as long as its action when the action is longer. assemble.py turns this into the video, the
// audio track, the captions and the chapters.
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

const [WORK, CLIPS, BOARD, DURS, PORT, ...ONLY] = process.argv.slice(2);
const VIEW = { width: 1600, height: 790 };      // the caption bar (110 px) is added below by assemble.py
const MIN_BEAT = 4.6;                           // seconds: every caption stays at least this long
const AFTER_SPEECH = 0.45;                      // pause after each beat's narration
const SCENE_TAIL = 0.6;                         // extra hold at the end of every scene
const JOB_TIMEOUT = 600000;

const cap = JSON.parse(fs.readFileSync(path.join(WORK, "captures.json"), "utf8"));
const board = JSON.parse(fs.readFileSync(BOARD, "utf8"));
const durs = JSON.parse(fs.readFileSync(DURS, "utf8"));
const STAGE = "file://" + path.join(__dirname, "stage.html");
const STUDIO = `http://127.0.0.1:${PORT}/`;
const E = (k) => {
  const e = cap.entries[k];
  if (!e) throw new Error(`no capture '${k}'`);
  return e;
};
const read = (k) => fs.readFileSync(cap.files[k], "utf8");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log("[record]", ...a);

// ------------------------------------------------------------------ a visible cursor in every page
const CURSOR_JS = () => {
  const install = () => {
    if (document.getElementById("__wf_cursor")) return;
    const c = document.createElement("div");
    c.id = "__wf_cursor";
    c.innerHTML = '<svg width="28" height="28" viewBox="0 0 28 28"><path d="M3 2 L3 22 L8.5 17 L12.5 26 L16 24.5 L12 16 L20 16 Z" fill="#111" stroke="#fff" stroke-width="1.6"/></svg>';
    Object.assign(c.style, { position: "fixed", left: "-50px", top: "-50px", zIndex: 2147483647, pointerEvents: "none", display: "none" });
    document.documentElement.appendChild(c);
    const hl = document.createElement("div");
    hl.id = "__wf_hl";
    Object.assign(hl.style, { position: "fixed", zIndex: 2147483646, pointerEvents: "none", border: "3px solid #ff3d7f", borderRadius: "8px",
      boxShadow: "0 0 0 4px rgba(255,61,127,.25)", display: "none", transition: "all .25s" });
    document.documentElement.appendChild(hl);
    document.addEventListener("mousemove", (e) => { if (e.clientX + e.clientY < 2) return; c.style.display = "block"; c.style.left = e.clientX - 3 + "px"; c.style.top = e.clientY - 2 + "px"; }, true);
    document.addEventListener("mousedown", (e) => {
      const r = document.createElement("div");
      Object.assign(r.style, { position: "fixed", left: e.clientX - 18 + "px", top: e.clientY - 18 + "px", width: "36px", height: "36px", borderRadius: "50%",
        background: "rgba(255,61,127,.45)", zIndex: 2147483645, pointerEvents: "none", transition: "transform .45s, opacity .45s" });
      document.documentElement.appendChild(r);
      requestAnimationFrame(() => { r.style.transform = "scale(2.2)"; r.style.opacity = "0"; });
      setTimeout(() => r.remove(), 600);
    }, true);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install); else install();
};

class Scene {
  constructor(browser, id) {
    this.browser = browser;
    this.id = id;
    this.spec = board.scenes.find((s) => s.id === id);
    this.beats = [];
    this.mouse = { x: VIEW.width / 2, y: VIEW.height / 2 };
  }
  async open(url) {
    this.ctx = await this.browser.newContext({ viewport: VIEW, deviceScaleFactor: 1, recordVideo: { dir: CLIPS, size: VIEW } });
    await this.ctx.addInitScript(CURSOR_JS);
    this.tCreate = Date.now();
    this.page = await this.ctx.newPage();
    this.page.on("pageerror", (err) => log(`${this.id} pageerror: ${err.message}`));
    await this.page.goto(url, { waitUntil: "load" });
    if (url.startsWith("file:")) await this.page.waitForFunction(() => window.stageReady === true);
    await sleep(300);
    this.t0 = Date.now();
    return this.page;
  }
  now() { return (Date.now() - this.t0) / 1000; }
  // One beat: its caption and narration start now; the action runs meanwhile; the beat ends when
  // both the narration (plus a pause) and the action are done.
  async beat(id, action) {
    const spec = this.spec.beats.find((b) => b.id === id);
    if (!spec) throw new Error(`beat ${id} is not in scene ${this.id}`);
    const speech = durs[id] ? durs[id].seconds : 0;
    const start = this.now();
    const target = Math.max(MIN_BEAT, speech + AFTER_SPEECH);
    if (action) await action();
    const left = target - (this.now() - start);
    if (left > 0) await sleep(left * 1000);
    this.beats.push({ id, start, end: this.now(), speech });
    log(`${this.id}/${id}: ${start.toFixed(2)} -> ${this.now().toFixed(2)} (speech ${speech.toFixed(1)} s)`);
  }
  // Wait inside a beat until `at` seconds after its start (used to pace several steps in one beat).
  async until(at) {
    const b0 = this.beatStart;
    const left = at - (this.now() - b0);
    if (left > 0) await sleep(left * 1000);
  }
  async close() {
    await sleep(SCENE_TAIL * 1000);
    const end = this.now();
    const video = this.page.video();
    await this.ctx.close();
    const src = await video.path();
    const dst = path.join(CLIPS, `${this.id}.webm`);
    fs.renameSync(src, dst);
    const meta = { id: this.id, title: this.spec.title, trim_start: (this.t0 - this.tCreate) / 1000, duration: end, beats: this.beats, video: dst };
    fs.writeFileSync(path.join(CLIPS, `${this.id}.json`), JSON.stringify(meta, null, 1));
    log(`${this.id}: ${end.toFixed(1)} s -> ${dst}`);
  }

  // ---- helpers for the real Studio UI
  tid(id) { return this.page.locator(`[data-testid="${id}"]`); }
  async glide(x, y, ms = 550) {
    const steps = Math.max(8, Math.round(ms / 22));
    const { x: x0, y: y0 } = this.mouse;
    for (let i = 1; i <= steps; i++) {
      const t = i / steps, e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      await this.page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e);
      await sleep(ms / steps);
    }
    this.mouse = { x, y };
  }
  async highlight(box, ms = 700) {
    await this.page.evaluate(([b, ms]) => {
      const h = document.getElementById("__wf_hl");
      if (!h) return;
      Object.assign(h.style, { display: "block", left: b.x - 5 + "px", top: b.y - 5 + "px", width: b.width + 10 + "px", height: b.height + 10 + "px" });
      clearTimeout(window.__wf_hl_t);
      window.__wf_hl_t = setTimeout(() => { h.style.display = "none"; }, ms);
    }, [box, ms]);
  }
  // Move the visible cursor to an element, outline it, then click it for real.
  async click(locator, opts = {}) {
    await locator.scrollIntoViewIfNeeded();
    const box = await locator.boundingBox();
    if (!box) throw new Error("element has no box");
    const px = opts.position ? box.x + opts.position.x : box.x + box.width / 2;
    const py = opts.position ? box.y + opts.position.y : box.y + box.height / 2;
    await this.glide(px, py);
    await this.highlight(box, opts.hold || 900);
    await sleep(280);
    if (opts.select !== undefined) await locator.selectOption(opts.select);
    else await this.page.mouse.click(px, py);
    await sleep(200);
  }
  async point(locator, ms = 1100) {
    await locator.scrollIntoViewIfNeeded();
    const box = await locator.boundingBox();
    if (!box) return;
    await this.glide(box.x + box.width / 2, box.y + box.height / 2);
    await this.highlight(box, ms);
  }
  async waitJob(id) {
    await this.page.waitForFunction((id) => {
      const el = document.querySelector(`[data-testid="${id}"]`);
      return el && (el.dataset.state === "done" || el.dataset.state === "failed" || el.dataset.state === "error");
    }, id, { timeout: JOB_TIMEOUT, polling: 200 });
    const state = await this.tid(id).getAttribute("data-state");
    if (state !== "done") log(`WARNING: ${id} ended in state ${state}`);
    await sleep(500);
  }
}

// ------------------------------------------------------------------ the scenes
const term = (page, title) => page.evaluate((t) => window.stage.termOpen(t), title);
const run = (page, key, opt) => page.evaluate(([e, o]) => window.stage.termRun(e, o), [E(key), opt || {}]);
const clear = (page) => page.evaluate(() => window.stage.termClear());

async function s01_title(browser) {
  const s = new Scene(browser, "s01_title");
  const p = await s.open(STAGE);
  await p.evaluate(() => window.stage.slide(`
    <h1><span class="w">Wave</span>Forge</h1>
    <div class="sub">From a block diagram to a running SCA 4.1-aligned waveform on Linux, RTOS and FPGA</div>
    <div class="agenda" id="ag"><b>Agenda:</b> Studio design &rarr; Generate, Build, Test, Run &rarr; the generated tree &rarr; the code &rarr;
      build and test &rarr; the SCA layer and CORBA &rarr; move to the RTOS &rarr; agent checks &rarr; what is verified</div>`));
  await s.beat("t1");
  await s.beat("t2", () => p.evaluate(() => window.stage.reveal("#ag")));
  await s.close();
}

async function s02_idea(browser) {
  const s = new Scene(browser, "s02_idea");
  const p = await s.open(STAGE);
  await p.evaluate(() => window.stage.slide(`
    <h2>The problem, and the idea</h2>
    <div class="row fade" id="r1">
      <div class="card"><h3>Linux <span class="tag t-linux">LINUX</span></h3><p>threads, POSIX, the control plane</p></div>
      <div class="card"><h3>RTOS <span class="tag t-rtos">RTOS</span></h3><p>FreeRTOS tasks, the timing-critical parts</p></div>
      <div class="card"><h3>FPGA <span class="tag t-fpga">FPGA</span></h3><p>RTL with AXI4-Stream and AXI4-Lite</p></div>
      <div class="card"><h3>Bare metal <span class="tag t-plan">HOST SIM</span></h3><p>a superloop executive, run in host simulation</p></div>
    </div>
    <div class="flow fade" id="r1b"><span class="box">component</span><span class="arrow">&rarr;</span><span class="box">link: queue, shared-memory ring, AXI stream</span><span class="arrow">&rarr;</span><span class="box">component</span>
      <span style="color:#8a93a8;margin-left:16px">interfaces: push &middot; request/reply &middot; operations</span></div>
    <div class="split fade" id="r2" style="margin-top:30px">
      <div class="col gen"><b>Generated by WaveForge</b><br>component APIs &middot; plumbing between components &middot; threads and tasks &middot; timers &middot;
        static queues and pools (no heap) &middot; tests &middot; SCA descriptors, IDL, adapters &middot; CORBA server and client &middot; FPGA wrappers</div>
      <div class="col user"><b>Written by you</b><br>the core logic of each component: what happens when a message arrives or a timer fires.<br>Never overwritten by the generator.</div>
    </div>
    <div class="flow fade" id="r3" style="margin-top:30px"><span class="box">model.json</span><span class="arrow">&larr;</span><span class="box">Studio</span>
      <span class="arrow">&rarr;</span><span class="box">wf compiler</span><span class="arrow">&rarr;</span><span class="box">C / C++ &middot; SCA XML &middot; CORBA &middot; RTL</span></div>`));
  await s.beat("i1", async () => { await p.evaluate(() => window.stage.reveal("#r1")); await sleep(2200); await p.evaluate(() => window.stage.reveal("#r1b")); });
  await s.beat("i2", () => p.evaluate(() => window.stage.reveal("#r2")));
  await s.beat("i3", () => p.evaluate(() => window.stage.reveal("#r3")));
  await s.close();
}

async function waitStudio() {
  for (let i = 0; i < 100; i++) {
    const ok = await new Promise((res) => http.get(STUDIO, (r) => { r.resume(); res(r.statusCode === 200); }).on("error", () => res(false)));
    if (ok) return;
    await sleep(200);
  }
  throw new Error("the Studio did not start");
}

async function s03_studio(browser) {
  const s = new Scene(browser, "s03_studio");
  const p = await s.open(STAGE);
  await term(p, "~/demo — bash");
  await s.beat("d1", async () => {
    await run(p, "mkdir", { outMs: 200 });
    await run(p, "ls", { outMs: 200 });
    await run(p, "studio", { outMs: 600 });
    await sleep(1200);
  });
  await s.beat("d2", async () => {
    await p.goto(STUDIO, { waitUntil: "load" });
    await s.tid("template-gallery").waitFor({ timeout: 20000 });
    await sleep(1800);
    await s.point(s.tid("template-sca_showcase"), 1500);
    await sleep(1600);
    await s.click(s.tid("template-create-sca_showcase"));
    await s.tid("node-modem").waitFor({ timeout: 20000 });
    await sleep(800);
  });
  await s.beat("d3", async () => {
    for (const n of ["node-radio", "node-modem", "node-ctl"]) { await s.point(s.tid(n).locator(".react-flow__node-instance, div").first(), 1300); await sleep(900); }
    const labels = p.locator(".edge-label");
    const count = await labels.count();
    for (let i = 0; i < Math.min(count, 4); i++) { await s.point(labels.nth(i), 1100); await sleep(700); }
  });
  await s.beat("d4", async () => {
    await s.click(s.tid("tab-types"));
    await sleep(1200);
    for (const id of ["FramePush", "RadioControl", "ModemMgmt"]) {
      const el = s.tid(`interface-${id}`);
      if (await el.count()) { await el.evaluate((n) => n.scrollIntoView({ behavior: "smooth", block: "start" })); await sleep(900); await s.point(el, 1600); await sleep(1300); }
    }
  });
  await s.beat("d5", async () => {
    await s.click(s.tid("tab-components"));
    await s.click(s.tid("node-modem"), { position: { x: 60, y: 14 } });
    await s.tid("inspector-instance").waitFor({ timeout: 10000 });
    await sleep(800);
    for (const id of ["prop-waveform_name", "prop-framing", "prop-hop_set"]) {
      const el = s.tid(id);
      if (await el.count()) { await s.point(el, 1700); await sleep(1900); }
    }
  });
  await s.beat("d6", async () => {
    await s.click(s.tid("tab-deployment"));
    await sleep(600);
    await s.point(s.tid("placement-table"), 2200);
  });
  await s.beat("d7", async () => {
    await s.click(s.tid("deployment-select"), { select: "host_split" });
    await sleep(1200);
    await s.point(s.tid("placement-modem"), 1800);
    await sleep(1800);
    await s.point(s.tid("node-modem"), 1800);
    await sleep(1800);
  });
  await s.click(s.tid("deployment-select"), { select: "host_linux" });
  await sleep(600);
  await s.close();
}

async function s04_run(browser) {
  const s = new Scene(browser, "s04_run");
  const p = await s.open(STUDIO);
  await s.tid("node-modem").waitFor({ timeout: 20000 });
  if ((await s.tid("deployment-select").inputValue()) !== "host_linux") await s.tid("deployment-select").selectOption("host_linux");
  // A taller bottom panel, so the results are readable.
  const handle = await p.locator(".resize-handle").boundingBox();
  if (handle) {
    await p.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await p.mouse.down();
    await p.mouse.move(handle.x + handle.width / 2, handle.y - 150, { steps: 6 });
    await p.mouse.up();
  }
  await s.tid("fit-view").click();
  await sleep(600);
  s.t0 = Date.now();          // keep the frames from here on
  const job = async (btn) => {
    await s.click(s.tid(btn));
    await s.waitJob(btn);
    await s.tid("bottom-tab-output").click().catch(() => {});
    await sleep(400);
  };
  await s.beat("r1", () => job("btn-generate"));
  await s.beat("r2", () => job("btn-build"));
  await s.beat("r3", async () => {
    await job("btn-test");
    const v = s.tid("test-verdict").first();
    if (await v.count()) await s.point(v, 1600);
  });
  await s.beat("r4", async () => {
    await job("btn-run");
    await s.tid("fit-view").click().catch(() => {});
    await sleep(600);
    for (const text of ["400 of 400 frames returned intact", "heap guard on: 0 violations"]) {
      const el = p.getByText(text).last();
      if (await el.count()) { await s.point(el, 2200); await sleep(2000); }
    }
    for (const id of ["edge-counters-c_tx", "edge-counters-c_rx"]) if (await s.tid(id).count()) { await s.point(s.tid(id), 1500); await sleep(1200); }
  });
  await s.close();
}

const TREE_DESC = {
  "CMakeLists.txt": "one executable per process, plus the tests",
  "README.md": "a description of this tree",
  "wf-ir.json": "the resolved model that build, run and test read",
  "common/": "message structs and codecs (Frame.h, Frame_codec.c, ...)",
  "components/": "per component: <C>.h the API, <C>_gen.c the plumbing",
  "processes/": "assembly.c: every thread, queue, pool, statically; wf_main.c",
  "tests/": "generated component tests and the test harness",
  "sca/": "SCA descriptors, IDL, C++ CF interfaces and adapters",
  "sca_corba/": "CORBA server and client (omniORB)",
  "docs/": "architecture, interface control document, memory ledger",
  "fpga/": "RTL shell, register maps, simulation (reference waveform, host_full)",
};
async function s05_tree(browser) {
  const s = new Scene(browser, "s05_tree");
  const p = await s.open(STAGE);
  await term(p, "~/demo — bash");
  await s.beat("g1", async () => {
    await run(p, "validate", { outMs: 400 });
    await run(p, "deployments", { outMs: 400 });
    await run(p, "generate", { outMs: 500 });
    await sleep(800);
  });
  const rows = [];
  for (const r of cap.tree) {
    rows.push({ name: r.name, files: r.files, subs: r.name === "sca/" ? [] : r.subs, desc: TREE_DESC[r.name] || "" });
    if (r.name === "sca/") rows.push({ name: "sca/framework/", files: null, subs: [], desc: "core-framework facade and the sca_demo program" });
  }
  await p.evaluate(([rows, meta]) => window.stage.tree("out/showcase/gen/", meta, rows), [rows, `${cap.gen_files} files generated for ScaShowcase / host_linux`]);
  await s.beat("g2", async () => {
    await sleep(600);
    for (const set of [["common/"], ["components/"], ["processes/"]]) { await p.evaluate((n) => window.stage.treeFocus(n), set); await sleep(2900); }
  });
  await s.beat("g3", async () => {
    for (const set of [["tests/"], ["sca/", "sca/framework/"], ["sca_corba/"], ["docs/"], ["fpga/"]]) { await p.evaluate((n) => window.stage.treeFocus(n), set); await sleep(2700); }
  });
  await s.close();
}

async function s06_code(browser) {
  const s = new Scene(browser, "s06_code");
  const p = await s.open(STAGE);
  const show = (title, key, kind, badge) => p.evaluate(([t, x, k, b]) => window.stage.code(t, x, k, b), [title, read(key), kind, badge]);
  const focus = async (from, to) => {
    const r = await p.evaluate(([f, t]) => window.stage.find(f, t), [from, to]);
    if (r) await p.evaluate(([a, b]) => window.stage.focus(a, b), r); else log(`WARNING: focus ${from} not found`);
  };
  await show("out/showcase/gen/components/Modem/Modem.h", "modem_h", "c", "generated");
  await s.beat("c1", async () => { await sleep(1200); await focus("---- hooks:", "Modem_on_timer_tick\\("); });
  await s.beat("c2", async () => {
    await focus("---- API generated", "Modem_to_radio_send");
    await sleep(4300);
    await focus("Value types of the string", "Modem_set_status_text");
  });
  await show("examples/sca_showcase/user/Modem/Modem_linux_c.c", "modem_linux", "c", "your code");
  await s.beat("c3", async () => { await sleep(900); await focus("^#include \"Modem.h\"", "modem_tick\\(self"); });
  await show("examples/sca_showcase/user/Modem/Modem_logic.h", "modem_logic", "c", "your code");
  await s.beat("c4", async () => {
    await sleep(800);
    await focus("static inline void modem_tick", "Modem_to_radio_commit");
    await sleep(6000);
    await focus("static inline void modem_from_radio", "modem_finish\\(self, \\(atomic");
  });
  await show(`out/showcase/gen/processes/${cap.process}/assembly.c`, "assembly_c", "c", "generated");
  await s.beat("c5", async () => {
    await focus("^/\\* Process", "allocates from the heap");
    await sleep(3000);
    await focus("^static \\w+ inst_", "^static wf_component comp_ctl");
    await sleep(2600);
    await focus("^static wf_event queue_ctx_modem", "queue_capacity");
    await sleep(2800);
    await focus("^/\\* c_tx:", "pool_storage_bytes");
  });
  await s.close();
}

async function s07_test(browser) {
  const s = new Scene(browser, "s07_test");
  const p = await s.open(STAGE);
  await term(p, "~/demo — bash");
  await s.beat("b1", async () => { await run(p, "build", { outMs: 600 }); });
  await s.beat("b2", async () => { await run(p, "test", { outMs: 1500 }); });
  await s.close();
}

async function s08_sca(browser) {
  const s = new Scene(browser, "s08_sca");
  const p = await s.open(STAGE);
  const show = (title, key, kind) => p.evaluate(([t, x, k]) => window.stage.code(t, x, k, "generated"), [title, read(key), kind]);
  const focus = async (from, to) => {
    const r = await p.evaluate(([f, t]) => window.stage.find(f, t), [from, to]);
    if (r) await p.evaluate(([a, b]) => window.stage.focus(a, b), r);
  };
  await show("out/showcase/gen/sca/ScaShowcase.sad.xml", "sad", "xml");
  await s.beat("a1", async () => {
    await sleep(800);
    await focus("<partitioning>", "</partitioning>");
    await sleep(3500);
    await focus("<assemblycontroller>", "</connectinterface>");
  });
  await show("out/showcase/gen/sca/Modem.prf.xml", "prf", "xml");
  await s.beat("a2", async () => { await sleep(700); await focus("<struct id=\"framing\"", "</simplesequence>"); });
  // The generated SCA interfaces, the C++ adapter, the life cycle and the states.
  await p.evaluate(([t, x]) => window.stage.code(t, x, "c", "generated", true), ["out/showcase/gen/sca/idl/ScaShowcase.components.idl", read("comp_idl")]);
  await s.beat("a2b", async () => {
    await sleep(700);
    await focus("interface Modem :", "interface Modem :");
    await sleep(5200);
    await show("out/showcase/gen/sca/idl/ModemMgmt.idl", "mgmt_idl", "c");
    await sleep(400);
    await focus("^\\s+interface ModemMgmt", "^\\s+};");
  });
  await show("out/showcase/gen/sca/components/Modem/Modem_sca.hpp", "modem_sca_hpp", "c");
  await s.beat("a2c", async () => {
    await sleep(600);
    await focus("Modem_Resource implements", "over the runtime");
    await sleep(3600);
    await focus("// Port names", "PORT_MGMT_RESET_STATS");
    await sleep(3200);
    await focus("// Typed helpers", "query_status_text");
  });
  await show("out/showcase/gen/sca/include/wf_sca/Resource.hpp", "resource_hpp", "c");
  await s.beat("a2d", async () => {
    await sleep(600);
    await focus("^class Resource : public CF::ComponentIdentifier", "public CF::PortAccessor \\{");
    await sleep(3600);
    await focus("// CF::LifeCycle\\.", "CF::Status releaseObject\\(\\)");
    await sleep(4200);
    await focus("CF::Status start\\(\\) noexcept", "CF::Status query\\(");
  });
  await show("out/showcase/gen/sca/src/Resource.cpp", "resource_cpp", "c");
  await s.beat("a2e", async () => {
    await sleep(600);
    await focus("^CF::Status Resource::stop\\(\\)", "STOP_ERROR;");
    await sleep(4200);
    await focus("^bool Resource::propertiesLive", "^    return true;");
    await sleep(3000);
    await show("out/showcase/gen/sca/include/wf_sca/Device.hpp", "device_hpp", "c");
    await sleep(400);
    await focus("operationalState\\(\\) const", "usageState\\(\\) const");
  });
  await term(p, "~/demo — bash");
  // DEMO-AUDIT: the sca_demo transcript told in four beats: platform, install and create, the
  // component interfaces, then start to shut-down. Each beat prints its part of the real output.
  const demo = E("scademo");
  const all = demo.output.split("\n");
  const cut = [/DomainManager\.installApplication\(/, /_ScaAssembly: \d+ adapter/, /ApplicationManager\.start -> /]
    .map((re) => all.findIndex((l) => re.test(l)));
  const marks = [0, ...cut.map((c) => (c > 0 ? c : all.length)), all.length];
  for (let i = 1; i < marks.length; i++) if (marks[i] < marks[i - 1]) marks[i] = marks[i - 1];
  const part = (i) => Object.assign({}, demo, { output: all.slice(marks[i], marks[i + 1]).join("\n"), rc: i === 3 ? demo.rc : 0 });
  if (cut.some((c) => c <= 0)) log("WARNING: sca_demo transcript not split as expected", JSON.stringify(cut));
  await s.beat("a3", () => p.evaluate(([e, o]) => window.stage.termRun(e, o), [part(0), { outMs: 2600 }]));
  await s.beat("a3b", () => p.evaluate(([e, o]) => window.stage.termRun(e, o), [part(1), { outMs: 2600, outputOnly: true }]));
  await s.beat("a3c", () => p.evaluate(([e, o]) => window.stage.termRun(e, o), [part(2), { outMs: 2600, outputOnly: true }]));
  await s.beat("a3d", () => p.evaluate(([e, o]) => window.stage.termRun(e, o), [part(3), { outMs: 2600, outputOnly: true }]));
  await clear(p);
  await s.beat("a4", async () => {
    await run(p, "corba_cfg", { outMs: 400, typeMs: 12 });
    await run(p, "corba_build", { outMs: 900, typeMs: 14 });
  });
  await clear(p);
  await s.beat("a5", async () => {
    await run(p, "corba_server", { typeMs: 14 });
    await run(p, "corba_client", { outMs: 2600, typeMs: 14 });
    await run(p, "corba_log", { outMs: 500 });
  });
  await s.close();
}

async function s09_rtos(browser) {
  const s = new Scene(browser, "s09_rtos");
  const p = await s.open(STAGE);
  await term(p, "~/demo — bash");
  await s.beat("m1", async () => { await run(p, "split_gen", { outMs: 400 }); });
  await s.beat("m2", async () => { await run(p, "split_test", { outMs: 1500 }); });
  await clear(p);
  // DEMO-AUDIT: the same split under one core framework (two CPU domains, host simulation).
  await s.beat("m2b", async () => {
    await run(p, "split_rpu", { typeMs: 14 });
    await run(p, "split_sca", { outMs: 2600, typeMs: 14 });
  });
  await clear(p);
  await s.beat("m3", async () => {
    await run(p, "full_gen", { outMs: 400, typeMs: 18 });
    await run(p, "full_test", { outMs: 1500 });
  });
  await s.close();
}

async function s10_agent(browser) {
  const s = new Scene(browser, "s10_agent");
  const p = await s.open(STAGE);
  await term(p, "~/demo — bash");
  await s.beat("x1", async () => {
    await run(p, "agent_cp", { typeMs: 18 });
    await run(p, "agent_check", { outMs: 800, typeMs: 20 });
  });
  await clear(p);
  await s.beat("x2", async () => {
    await run(p, "agent_call", { typeMs: 11 });
    await run(p, "agent_list", { outMs: 300, typeMs: 18 });
  });
  await s.beat("x3", async () => {
    await run(p, "agent_show", { outMs: 900, typeMs: 9 });
    await sleep(1200);
    await run(p, "agent_apply", { outMs: 300, typeMs: 18 });
  });
  await s.close();
}

async function s11_claims(browser) {
  const s = new Scene(browser, "s11_claims");
  const p = await s.open(STAGE);
  await term(p, "~/wave_forge — bash");
  await s.beat("v1", async () => {
    await run(p, "collect", { outMs: 200, typeMs: 18 });
    await run(p, "descriptors", { outMs: 300, typeMs: 18 });
    await run(p, "xmllint", { outMs: 200, typeMs: 9 });
  });
  const tests = (E("collect").output.match(/(\d+) tests? collected/) || [])[1] || "?";
  const descr = (E("descriptors").output.match(/(\d+) passed/) || [])[1] || "?";
  // Only what the captured runs show: the verdict and the heap-violation line of every strict test.
  const runs = [["host_linux", "test"], ["host_split (FreeRTOS)", "split_test"], ["host_full (Verilator RTL)", "full_test"]];
  const passed = runs.filter(([, k]) => /RESULT: PASS/.test(E(k).output)).map(([n]) => n);
  const heapZero = runs.every(([, k]) => /heap violations\s+0\b/.test(E(k).output)) && /"heap_violations": 0/.test(E("scademo").output);
  // DEMO-AUDIT: the step counts and the DTD set as the captured runs print them.
  const demoResult = (k, tag) => { try { return JSON.parse((E(k).output.match(new RegExp(tag + " (\\{.*\\})")) || [])[1]); } catch (_) { return null; } };
  const sd = demoResult("scademo", "SCA_DEMO_RESULT");
  const ssd = cap.entries.split_sca ? demoResult("split_sca", "SCA_SPLIT_DEMO_RESULT") : null;
  const steps = [sd ? `sca_demo ${sd.steps} steps, ${sd.failed} failed` : "", ssd ? `sca_split_demo (two CPU domains) ${ssd.steps} steps, ${ssd.failed} failed` : ""].filter(Boolean).join("; ");
  const dtds = /official \(third_party\/sca41-official/.test(E("descriptors").output) ? "the SCA 4.1 DTDs rebuilt from the official release" : "a third-party copy of the SCA 4.1 DTDs";
  await p.evaluate(([tests, descr, heapZero, passed, steps, dtds]) => window.stage.slide(`
    <h2>What is verified, and what is not claimed</h2>
    <div class="split">
      <div class="col"><div class="gen"><b class="ok">Verified (shown in this video, run live)</b>
        <ul class="claims"><li>${tests} tests in the suite (collected live); per-package results in docs/status.md</li>
        <li>${descr} descriptor tests passed: every generated descriptor against ${dtds}</li>
        ${steps ? `<li>${steps}</li>` : ""}
        <li>heap guard: ${heapZero ? "0 violations in every strict run shown" : "see the runs: not every one reported 0 violations"}</li>
        <li>RESULT PASS: ${passed.join(", ") || "none"}</li></ul></div></div>
      <div class="col"><div class="user"><b class="no">Not claimed</b>
        <ul class="claims"><li>SCA compliance or certification: the output is SCA 4.1-aligned only</li>
        <li>hardware runs: board packs are illustrative, nothing ran on a board</li>
        <li>bare metal and C++ PMR components: host simulation only, not run on a core</li>
        <li>IRSA: not started</li></ul></div></div>
    </div>`), [tests, descr, heapZero, passed, steps, dtds]);
  await s.beat("v2");
  await p.evaluate(() => window.stage.slide(`<h1><span class="w">Wave</span>Forge</h1>
    <div class="sub" style="margin-top:30px;font-size:28px;color:#8a93a8">From a block diagram to a running SCA 4.1-aligned waveform</div>`, "closing"));
  await s.beat("v3");
  await s.close();
}

const SCENES = { s01_title, s02_idea, s03_studio, s04_run, s05_tree, s06_code, s07_test, s08_sca, s09_rtos, s10_agent, s11_claims };

async function main() {
  fs.mkdirSync(CLIPS, { recursive: true });
  const wanted = ONLY.length ? ONLY : board.scenes.map((x) => x.id);
  const needsStudio = wanted.some((w) => w === "s03_studio" || w === "s04_run");
  let studio;
  if (needsStudio) {
    const dir = path.join(WORK, "my_radio");
    if (wanted.includes("s03_studio")) {
      for (const f of fs.readdirSync(dir)) fs.rmSync(path.join(dir, f), { recursive: true, force: true });
    }
    studio = spawn("wf", ["studio", "model.json", "--no-browser", "--port", String(PORT)], { cwd: dir, stdio: ["ignore", "pipe", "pipe"] });
    studio.stdout.on("data", (d) => process.stdout.write(`[studio] ${d}`));
    studio.stderr.on("data", (d) => process.stdout.write(`[studio] ${d}`));
    await waitStudio();
  }
  const browser = await chromium.launch();
  let rc = 0;
  try {
    for (const id of wanted) {
      log(`scene ${id}`);
      await SCENES[id](browser);
    }
  } catch (err) {
    console.error("[record] FAILED:", err);
    rc = 1;
  } finally {
    await browser.close();
    if (studio) studio.kill("SIGINT");
  }
  process.exit(rc);
}

main();
