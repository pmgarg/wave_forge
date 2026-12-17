// Studio screenshots for the illustrated user guide (docs/guide/user-guide-illustrated.md).
//
//   node shots.cjs <url A> <url B> <url C> <proposal id> <image dir> <url D> <url E> <url F>
//
// Driven by scripts/guide/shots.py. A is an empty folder (template gallery, then a waveform of your own),
// B an empty folder for the SCA showcase template, C the reference waveform with one pending proposal,
// D examples/cpp_pmr_demo (a C++ component), E examples/ref_waveform/baremetal (a bare-metal domain),
// F the stream-interface model of tests/native/fixtures/stream.
// The flow follows tests/studio/browser_walkthrough.cjs; each picture marks the control the guide
// describes with a red box drawn over the page (an overlay, the UI itself is not changed).
// Prints one JSON object: {"ok": bool, "shots": [...], "texts": {...}, "failure": "..."}.
"use strict";

const { chromium } = require("playwright");
const path = require("node:path");

const [urlA, urlB, urlC, proposalId, imgDir, urlPmr, urlBm, urlStream] = process.argv.slice(2);
const shots = [];
const texts = {};
const JOB_TIMEOUT = 600000;

function expect(condition, message) {
  if (!condition) throw new Error(message);
}

async function main() {
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  let page = await context.newPage();
  page.on("dialog", (d) => d.dismiss().catch(() => undefined));

  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  const settle = (ms = 700) => page.waitForTimeout(ms);
  const idle = () => page.waitForFunction(() => !document.querySelector('[data-testid="busy"]'), null, { timeout: JOB_TIMEOUT });
  const waitEdges = (n) => page.waitForFunction((w) => document.querySelectorAll(".react-flow__edge").length === w, n, { timeout: 30000 });
  const waitAttr = (id, attr, value, timeout = 30000) => page.waitForFunction(
    ([t, a, v]) => document.querySelector(`[data-testid="${t}"]`)?.getAttribute(a) === v, [id, attr, value], { timeout });
  const waitCount = (id, value) => page.waitForFunction(
    ([t, v]) => Number(document.querySelector(`[data-testid="${t}"]`)?.textContent.trim()) === v, [id, value], { timeout: 30000 });
  const testIds = (prefix) => page.locator(`[data-testid^="${prefix}"]`).evaluateAll((els) => els.map((el) => el.dataset.testid));
  const centre = async (loc) => { const b = await loc.boundingBox(); return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
  const connect = async (from, fromPort, to, toPort) => {
    const s = await centre(page.locator(`[data-testid="node-${from}"] .react-flow__handle[data-handleid="${fromPort}"]`));
    const t = await centre(page.locator(`[data-testid="node-${to}"] .react-flow__handle[data-handleid="${toPort}"]`));
    await page.mouse.move(s.x, s.y);
    await page.mouse.down();
    await page.mouse.move(s.x + 40, s.y + 20, { steps: 5 });
    await page.mouse.move(t.x, t.y, { steps: 10 });
    await page.mouse.up();
  };

  // Red boxes over the controls being described. Each box is a fixed overlay at the element's rectangle.
  // The label sits above the box; with inset = true the box is drawn inside the element and the label in
  // its top-left corner, with inset = "right" the box is the element's and the label in its top-right corner.
  const mark = async (locators, labels = [], inset = false) => {
    await unmark();
    const rects = [];
    for (const loc of locators) {
      const n = await loc.count();
      for (let i = 0; i < n; i += 1) {
        const b = await loc.nth(i).boundingBox();
        if (!b) continue;
        // Inside the viewport; inset boxes are drawn inside the element so neighbours do not overlap.
        const x = Math.max(b.x, 0), y = Math.max(b.y, 0);
        const r = { x, y, width: Math.min(b.x + b.width, 1440) - x, height: Math.min(b.y + b.height, 900) - y };
        rects.push(inset === true ? { x: r.x + 10, y: r.y + 10, width: r.width - 20, height: r.height - 20 } : r);
      }
    }
    await page.evaluate(([rs, ls, ins]) => {
      rs.forEach((r, i) => {
        const d = document.createElement("div");
        d.className = "wf-guide-mark";
        Object.assign(d.style, {
          position: "fixed", left: `${r.x - 4}px`, top: `${r.y - 4}px`, width: `${r.width + 8}px`, height: `${r.height + 8}px`,
          border: "3px solid #e0132b", borderRadius: "6px", boxShadow: "0 0 0 3px rgba(224,19,43,0.18)",
          pointerEvents: "none", zIndex: 2147483647,
        });
        if (ls[i]) {
          const tag = document.createElement("span");
          tag.textContent = ls[i];
          Object.assign(tag.style, {
            position: "absolute", left: ins === "right" ? "auto" : ins ? "6px" : "-3px", right: ins === "right" ? "6px" : "auto",
            top: ins ? "6px" : "-24px", background: "#e0132b", color: "#fff",
            font: "600 12px/18px system-ui, sans-serif", padding: "1px 7px", borderRadius: "4px", whiteSpace: "nowrap",
          });
          d.appendChild(tag);
        }
        document.body.appendChild(d);
      });
    }, [rects, labels, inset]);
  };
  const unmark = () => page.evaluate(() => document.querySelectorAll(".wf-guide-mark").forEach((el) => el.remove()));
  const save = async (name, opts = {}) => {
    const file = path.join(imgDir, name);
    if (opts.region) {
      // The union of the given locators, padded, kept inside the viewport.
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const loc of opts.region) {
        const b = await loc.boundingBox();
        if (!b) continue;
        x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height);
      }
      const pad = opts.pad ?? 12;
      const clip = { x: Math.max(0, x0 - pad), y: Math.max(0, y0 - pad) };
      clip.width = Math.min(1440, x1 + pad) - clip.x;
      let bottom = Math.min(900, y1 + pad);
      if (opts.above) {
        // Stop at the top of another element (the bottom panel overlaps the side panels).
        const limit = await opts.above.boundingBox();
        if (limit) bottom = Math.min(bottom, limit.y - 2);
      }
      clip.height = bottom - clip.y;
      await page.screenshot({ path: file, clip });
    } else if (opts.element) {
      await opts.element.screenshot({ path: file });
    } else {
      await page.screenshot({ path: file });
    }
    shots.push(name);
    await unmark();
  };
  const dragPanelUp = async (by) => {
    const handle = await page.locator(".resize-handle").first().boundingBox();
    if (!handle) return;
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2, handle.y - by, { steps: 6 });
    await page.mouse.up();
  };
  const names = {};

  try {
    // ---------------------------------------------------------------- A: a waveform of your own
    await page.goto(urlA, { waitUntil: "load" });
    await tid("template-gallery").waitFor({ timeout: 20000 });
    await settle();
    await mark([tid("template-create-linux_rtos_fpga")], ["1. Create model"]);
    await save("studio-01-template-gallery.png", { region: [tid("template-gallery")], pad: 10 });

    await Promise.all([page.waitForEvent("load", { timeout: 30000 }), tid("template-create-linux_rtos_fpga").click()]);
    await tid("node-app").waitFor({ timeout: 20000 });
    await waitEdges(4);
    await waitCount("count-errors", 0);
    await settle();
    await save("studio-02-canvas.png");
    await mark([tid("workflow"), tid("palette"), tid("canvas"), tid("inspector"), tid("bottom-panel")],
      ["1 Workflow", "2 Palette (Components, Types)", "3 Canvas", "4 Inspector", "5 Diagnostics, Output, Code, Files, Proposals"], true);
    await save("studio-03-layout.png");

    // Types tab: messages and the three interface styles.
    await tid("tab-types").click();
    await tid("types-panel").waitFor();
    const before = new Set(await testIds("message-"));
    await tid("add-message").click();
    await tid("add-message").click();
    const added = (await testIds("message-")).filter((id) => !before.has(id)).map((id) => id.slice("message-".length));
    const [request, reply] = added;
    const ifBefore = new Set(await testIds("interface-style-"));
    await tid("add-interface").click();
    await tid("add-interface").click();
    const newIf = (await testIds("interface-style-")).filter((id) => !ifBefore.has(id)).map((id) => id.slice("interface-style-".length));
    const [rr, ops] = newIf;
    Object.assign(names, { request, reply, rr, ops });
    await tid(`interface-style-${rr}`).selectOption("request_reply");
    await tid(`interface-request-${rr}`).selectOption(request);
    await tid(`interface-reply-${rr}`).selectOption(reply);
    await tid(`interface-style-${ops}`).selectOption("operations");
    await tid(`add-operation-${ops}`).click();
    await waitCount("count-errors", 0);
    await tid(`message-${request}`).scrollIntoViewIfNeeded();
    await settle();
    await mark([tid(`message-${request}`), tid(`message-${reply}`)], ["new message", "new message"]);
    await save("studio-04-types-messages.png", { region: [tid("types-panel")], pad: 4, above: tid("bottom-panel") });
    const pushIf = (await testIds("interface-style-")).map((id) => id.slice("interface-style-".length)).find((id) => !newIf.includes(id));
    await tid(`interface-${pushIf}`).scrollIntoViewIfNeeded();
    await settle(300);
    await mark([tid(`interface-style-${pushIf}`), tid(`interface-style-${rr}`)], ["push", "request/reply"]);
    await save("studio-05-types-push-rr.png", { region: [tid("types-panel")], pad: 4, above: tid("bottom-panel") });
    await tid(`interface-${ops}`).scrollIntoViewIfNeeded();
    await settle(300);
    await mark([tid(`interface-style-${ops}`), tid(`interface-ops-${ops}`)], ["operations", "named operations"]);
    await save("studio-06-types-operations.png", { region: [tid("types-panel")], pad: 4, above: tid("bottom-panel") });

    // A new component.
    await tid("tab-components").click();
    await settle(300);
    await mark([tid("new-component")], ["New component"]);
    await save("studio-07-new-component.png", { region: [tid("palette")], pad: 4, above: tid("bottom-panel") });
    await tid("new-component").click();
    await tid("component-dialog").waitFor();
    await tid("component-id").fill("Server");
    await tid("component-id").press("Enter");
    await tid("add-port").click();
    await tid("add-port").click();
    const ports = tid("component-dialog").locator("table").first().locator("tbody tr");
    for (const [row, iface] of [[0, rr], [1, ops]]) {
      await ports.nth(row).locator("select").nth(0).selectOption("provides");
      await ports.nth(row).locator("select").nth(1).selectOption(iface);
    }
    await settle();
    await mark([tid("component-id"), tid("component-dialog").locator("table").first(), tid("add-port")], ["Name", "Ports: direction and interface", "Add port"]);
    await save("studio-08-component-ports.png", { element: tid("component-dialog") });

    for (let i = 0; i < 4; i += 1) await tid("add-property").click();
    const props = (await testIds("property-row-")).map((id) => id.slice("property-row-".length));
    const [rate, label, shape, hops] = props;
    Object.assign(names, { rate, label, shape, hops });
    const rateRow = tid(`property-row-${rate}`);
    for (const kind of ["configure", "query", "allocation"]) await rateRow.getByRole("button", { name: kind, exact: true }).click();
    const extra = (n) => rateRow.locator('input[placeholder="none"]').nth(n);
    for (const [n, text] of [[0, "Hz"], [1, "1"], [2, "1000"]]) { await extra(n).fill(text); await extra(n).press("Enter"); }
    await tid(`property-default-${rate}`).fill("10");
    await tid(`property-default-${rate}`).press("Enter");
    await tid(`property-type-${label}`).selectOption("string");
    await tid(`property-type-${shape}`).selectOption("struct");
    await tid(`property-row-${shape}`).getByText("Add field").click();
    await tid(`property-type-${hops}`).selectOption("sequence");
    await tid(`property-default-${hops}`).fill("1, 2, 3");
    await tid(`property-default-${hops}`).press("Enter");
    await page.waitForFunction(() => document.querySelector('[data-testid="dialog-diagnostics"]')?.textContent.includes("accepts this definition"), null, { timeout: 20000 });
    await tid(`property-row-${rate}`).scrollIntoViewIfNeeded();
    await settle();
    await mark([rateRow.getByRole("button", { name: "allocation", exact: true }), extra(0), extra(1), extra(2),
      tid(`property-type-${label}`), tid(`property-type-${shape}`), tid(`property-type-${hops}`)],
    ["kinds", "units", "min", "max"]);
    await save("studio-09-component-properties.png", { element: tid("component-dialog") });
    await tid("handler-port_call").scrollIntoViewIfNeeded();
    await settle(300);
    await mark([tid("handler-port_call"), tid("handler-port_2_call"), tid("handler-port_2_operation"), tid("dialog-diagnostics")],
      ["port_call", "port_2_call", "port_2_operation", "compiler check"]);
    await save("studio-10-component-handlers.png", { element: tid("component-dialog") });
    texts.dialog = await tid("dialog-diagnostics").innerText();
    await tid("dialog-apply").click();

    await tid("new-component").click();
    await tid("component-id").fill("Client");
    await tid("component-id").press("Enter");
    await tid("add-port").click();
    await tid("add-port").click();
    for (const [row, iface] of [[0, rr], [1, ops]]) await ports.nth(row).locator("select").nth(1).selectOption(iface);
    await page.waitForFunction(() => document.querySelector('[data-testid="dialog-diagnostics"]')?.textContent.includes("accepts this definition"), null, { timeout: 20000 });
    await tid("dialog-apply").click();

    // Drag both onto the canvas: before they are linked, the diagnostics panel reports the open ports.
    const canvas = await tid("canvas").boundingBox();
    await tid("palette-model-Client").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.42, y: 70 } });
    await tid("node-client").waitFor({ timeout: 5000 });
    await tid("palette-model-Server").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.80, y: 70 } });
    await tid("node-server").waitFor({ timeout: 5000 });
    await settle(1500);
    await mark([tid("palette-model-Client"), tid("palette-model-Server"), tid("node-client"), tid("node-server")], ["drag", "drag", "Client", "Server"]);
    await save("studio-11-dragged.png");
    await tid("bottom-tab-diagnostics").click();
    await settle(300);
    texts.diagnostics_unlinked = await tid("diagnostics-panel").innerText();
    texts.count_errors_unlinked = (await tid("count-errors").innerText()).trim();
    texts.count_warnings_unlinked = (await tid("count-warnings").innerText()).trim();
    await mark([tid("count-errors"), tid("count-warnings"), tid("diagnostic").first()], ["errors", "warnings", "rule, path and hint"]);
    await save("studio-12-diagnostics.png", { region: [tid("bottom-panel"), tid("count-errors"), tid("count-warnings")], pad: 6 });

    await connect("client", "port", "server", "port");
    await waitEdges(5);
    await connect("client", "port_2", "server", "port_2");
    await waitEdges(6);
    await waitCount("count-errors", 0);
    await tid("auto-layout").click();
    await settle(1200);
    await mark([tid("edge-label-c_client_server"), tid("edge-label-c_client_server_2")], ["request/reply link", "operations link"]);
    await save("studio-13-linked.png");

    // Inspector: values of one instance, checked as you type.
    await tid("node-server").click({ position: { x: 60, y: 14 } });
    await tid("inspector-instance").waitFor();
    await tid(`prop-input-${label}`).fill("north");
    await tid(`prop-input-${label}`).press("Enter");
    await tid(`prop-input-${hops}`).fill("4, 5");
    await tid(`prop-input-${hops}`).press("Enter");
    await tid(`prop-input-${shape}-field_2`).fill("7");
    await tid(`prop-input-${shape}-field_2`).press("Enter");
    await tid(`prop-input-${rate}`).fill("5000");
    await page.locator(".field-error").first().waitFor({ timeout: 5000 });
    texts.range_error = await page.locator(".field-error").first().innerText();
    await tid(`prop-${rate}`).scrollIntoViewIfNeeded();
    await settle();
    await mark([tid(`prop-${rate}`), tid(`prop-${label}`), tid(`prop-${shape}`), tid(`prop-${hops}`)], ["range checked", "string", "struct", "sequence"]);
    await save("studio-14-inspector.png", { region: [tid("inspector-instance")], pad: 8 });
    await page.keyboard.press("Escape");
    await waitCount("count-errors", 0);
    await tid("btn-save").click();
    await waitAttr("dirty-indicator", "data-dirty", "false");

    // Deployment tab: placement and transports.
    await tid("deployment-select").selectOption("host_split");
    await tid("tab-deployment").click();
    await tid("deployment-panel").waitFor();
    await settle();
    await mark([tid("deployment-select"), tid("placement-table")], ["deployment", "where each instance runs"]);
    await save("studio-15-deployment-placement.png", { region: [tid("deployment-panel")], pad: 6 });
    const firstBinding = (await testIds("binding-expand-"))[0];
    if (firstBinding) {
      await tid(firstBinding).click();
      await settle(400);
    }
    await tid("binding-table").scrollIntoViewIfNeeded();
    await settle(300);
    await mark([firstBinding ? tid(firstBinding.replace("binding-expand-", "binding-")) : tid("binding-table")], ["transport of one connection, with its options"]);
    await save("studio-16-deployment-transports.png", { region: [tid("deployment-panel")], pad: 6 });

    // A board deployment: Run and Test are disabled.
    await tid("deployment-select").selectOption("zcu102");
    await tid("illustrative-banner").waitFor();
    texts.board_run_title = await tid("btn-run").getAttribute("title");
    await tid("btn-run").hover({ force: true });
    await settle(900);
    await mark([tid("btn-run"), tid("btn-test"), tid("illustrative-banner")], ["Run disabled", "Test disabled", "illustrative board"]);
    await save("studio-17-board-cannot-run.png");

    // Generate, Build, Test, Run on the host.
    await tid("deployment-select").selectOption("host_linux");
    await settle();
    await mark([tid("btn-generate"), tid("btn-build"), tid("btn-test"), tid("btn-run"), tid("btn-run-all")],
      ["1 Generate", "2 Build", "3 Test", "4 Run", "all four"]);
    await save("studio-18-workflow-buttons.png", { region: [tid("btn-validate"), tid("btn-run-all"), tid("strict-toggle")], pad: 34 });
    for (const id of ["btn-generate", "btn-build", "btn-test", "btn-run"]) {
      await tid(id).click();
      await waitAttr(id, "data-state", "done", JOB_TIMEOUT);
      await idle();
      if (id === "btn-test") {
        await tid("bottom-tab-output").click();
        await settle();
        texts.test_verdict = await tid("test-verdict").first().innerText();
        await mark([tid("test-verdict").first()], ["wf test verdict"]);
        await save("studio-19-test-output.png");
      }
    }
    await tid("bottom-tab-output").click();
    await page.locator(".react-flow__pane").click({ position: { x: 20, y: 20 } });
    await tid("fit-view").click();
    await settle(1200);
    texts.counters_app_mac = (await tid("edge-counters-c_app_mac").innerText()).trim();
    await mark([tid("edge-counters-c_app_mac"), tid("edge-counters-c_client_server")], ["sent → delivered", "calls and replies"]);
    await save("studio-20-run-results.png");

    // Code and Files panels.
    await tid("node-mac").click({ position: { x: 60, y: 14 } });
    await tid("bottom-tab-code").click();
    await tid("code-panel").waitFor();
    await dragPanelUp(260);
    await tid("code-tab-user").click();
    await settle(900);
    await mark([tid("code-tab-api"), tid("code-tab-user"), tid("code-tab-tests"), tid("code-tab-sca")], ["API", "Your code", "Tests", "SCA"]);
    await save("studio-21-code-panel.png", { region: [tid("bottom-panel")], pad: 0 });
    await tid("bottom-tab-files").click();
    await tid("files-panel").waitFor();
    await settle(900);
    const firstFile = page.locator('[data-testid="files-panel"] li, [data-testid="files-panel"] button').first();
    if (await firstFile.count()) { await firstFile.click().catch(() => undefined); await settle(600); }
    await mark([tid("bottom-tab-files")], ["Files"]);
    await save("studio-22-files-panel.png", { region: [tid("bottom-panel")], pad: 0 });

    // ---------------------------------------------------------------- B: the SCA showcase template
    page = await context.newPage();
    page.on("dialog", (d) => d.dismiss().catch(() => undefined));
    await page.goto(urlB, { waitUntil: "load" });
    await tid("template-gallery").waitFor({ timeout: 20000 });
    await settle();
    await mark([tid("template-create-sca_showcase")], ["SCA showcase"]);
    await save("studio-23-gallery-showcase.png", { element: tid("template-sca_showcase") });
    await Promise.all([page.waitForEvent("load", { timeout: 30000 }), tid("template-create-sca_showcase").click()]);
    await tid("node-modem").waitFor({ timeout: 20000 });
    await waitEdges(4);
    await tid("node-modem").click({ position: { x: 60, y: 14 } });
    await tid("inspector-instance").waitFor();
    await tid("prop-framing").scrollIntoViewIfNeeded();
    await settle();
    await mark([tid("prop-framing"), tid("prop-hop_set")], ["struct", "sequence"]);
    await save("studio-24-showcase-inspector.png");
    await tid("btn-run-all").click();
    await waitAttr("btn-run", "data-state", "done", JOB_TIMEOUT);
    await idle();
    await tid("bottom-tab-output").click();
    await page.locator(".react-flow__pane").click({ position: { x: 20, y: 20 } });
    await tid("fit-view").click();
    await settle(1200);
    texts.showcase_verdict = await tid("test-verdict").first().innerText();
    await mark([tid("edge-counters-c_mgmt"), tid("edge-counters-c_radio"), tid("test-verdict").first()], ["operations", "request/reply", "verdict"]);
    await save("studio-25-showcase-run.png");

    // ---------------------------------------------------------------- C: a proposal that needs the acknowledgement
    page = await context.newPage();
    page.on("dialog", (d) => d.dismiss().catch(() => undefined));
    await page.goto(urlC, { waitUntil: "load" });
    await tid("node-mac").waitFor({ timeout: 20000 });
    await tid("bottom-tab-proposals").click();
    await tid("proposals-panel").waitFor({ timeout: 10000 });
    await page.locator(`[data-testid="proposal-item"]:has-text("${proposalId}")`).click();
    await tid("proposal-shared-state").waitFor({ timeout: 10000 });
    await dragPanelUp(330);
    await tid("proposal-shared-state").scrollIntoViewIfNeeded();
    await settle();
    expect(await tid("proposal-apply").isDisabled(), "Apply is disabled before the box is ticked");
    await mark([tid("proposal-shared-state"), tid("proposal-accept-shared"), tid("proposal-apply")], ["shared state (A-CODE-11)", "tick to acknowledge", "Apply"]);
    await save("studio-26-proposal-shared-state.png", { region: [tid("bottom-panel")], pad: 0 });
    await tid("proposal-accept-shared").check();
    await settle(400);
    expect(!(await tid("proposal-apply").isDisabled()), "Apply is enabled once the box is ticked");
    await mark([tid("proposal-accept-shared"), tid("proposal-apply")], ["ticked", "Apply enabled"]);
    await save("studio-27-proposal-acknowledged.png", { region: [tid("bottom-panel")], pad: 0 });

    // ---------------------------------------------------------------- D: a C++ component with std::pmr
    page = await context.newPage();
    page.on("dialog", (d) => d.dismiss().catch(() => undefined));
    await page.goto(urlPmr, { waitUntil: "load" });
    await tid("node-stats").waitFor({ timeout: 20000 });
    await waitCount("count-errors", 0);
    await tid("edit-component-Stats").click();
    await tid("component-dialog").waitFor({ timeout: 10000 });
    await tid("impl-cpp-linux_cpp").waitFor({ timeout: 10000 });
    // The implementations at the top of the dialog body, with their heading.
    await tid("impl-linux_cpp").evaluate((el) => {
      el.scrollIntoView({ block: "start" });
      let sc = el.parentElement;
      while (sc && sc.scrollHeight <= sc.clientHeight + 1) sc = sc.parentElement;
      if (sc) sc.scrollTop -= 64;
    });
    await settle();
    texts.pmr_card = await tid("impl-cpp-linux_cpp").innerText();
    await mark([tid("impl-cpp-linux_cpp"), tid("impl-cpp-rtos_cpp")], ["Linux: pool arena", "RTOS: monotonic arena"], "right");
    await save("studio-28-pmr-cpp-editor.png", { element: tid("component-dialog") });
    await page.keyboard.press("Escape");

    // ---------------------------------------------------------------- E: a bare-metal domain
    page = await context.newPage();
    page.on("dialog", (d) => d.dismiss().catch(() => undefined));
    await page.goto(urlBm, { waitUntil: "load" });
    await tid("node-mac").waitFor({ timeout: 20000 });
    await waitEdges(4);
    await waitCount("count-errors", 0);
    await tid("deployment-select").selectOption("host_baremetal");
    await tid("fit-view").click();
    await settle(1200);
    await tid("tab-deployment").click();
    await tid("deployment-panel").waitFor();
    await settle();
    texts.bm_placement = await tid("placement-mac").innerText();
    await mark([tid("node-mac"), tid("placement-mac"), tid("diagnostic").first()], ["MacScheduler on the bare-metal domain"]);
    await save("studio-29-baremetal-deployment.png");

    // ---------------------------------------------------------------- F: a stream interface
    page = await context.newPage();
    page.on("dialog", (d) => d.dismiss().catch(() => undefined));
    await page.goto(urlStream, { waitUntil: "load" });
    await tid("node-radio").waitFor({ timeout: 20000 });
    await waitEdges(2);
    await tid("tab-types").click();
    await tid("interface-stream-RxIq").waitFor({ timeout: 10000 });
    await tid("interface-stream-RxIq").scrollIntoViewIfNeeded();
    await settle();
    texts.stream_message = await tid("interface-stream-message-RxIq").innerText();
    await mark([tid("edge-label-c_iq"), tid("interface-style-RxIq"), tid("interface-stream-RxIq")], ["ci16, 64 samples per block, 1.92 MHz"]);
    await save("studio-30-stream-interface.png");

    process.stdout.write(JSON.stringify({ ok: true, shots, texts, names }) + "\n");
    await browser.close();
    process.exit(0);
  } catch (err) {
    try { await page.screenshot({ path: path.join(imgDir, "..", "shots-failure.png") }); } catch (_e) { /* gone */ }
    process.stdout.write(JSON.stringify({ ok: false, shots, texts, failure: err.message.split("\n").slice(0, 6).join(" ") }) + "\n");
    await browser.close();
    process.exit(1);
  }
}

main();
