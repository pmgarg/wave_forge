// End-to-end smoke test of WaveForge Studio in a real browser.
//
//   node browser_smoke.cjs <base url> <screenshot dir>
//
// Driven by tests/studio/test_studio_browser.py against a service that serves a temporary
// copy of the reference waveform. Prints one JSON object on stdout:
//   {"ok": bool, "steps": [...], "failure": "...", "console_errors": [...]}
// Exit code 0 on success, 1 on a failed expectation, 3 when Playwright is unavailable.
"use strict";

let chromium;
try {
  ({ chromium } = require("playwright"));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, unavailable: true, failure: `playwright is not installed: ${err.message}` }) + "\n");
  process.exit(3);
}

const path = require("node:path");

const baseUrl = process.argv[2];
const shotDir = process.argv[3];
if (!baseUrl || !shotDir) {
  process.stderr.write("usage: node browser_smoke.cjs <base url> <screenshot dir>\n");
  process.exit(2);
}

const steps = [];
const consoleErrors = [];

function expect(condition, message) {
  if (!condition) throw new Error(message);
}

async function main() {
  let browser;
  try {
    browser = await chromium.launch();
  } catch (err) {
    process.stdout.write(JSON.stringify({ ok: false, unavailable: true, failure: `chromium cannot start: ${err.message.split("\n")[0]}` }) + "\n");
    process.exit(3);
  }
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
  page.on("response", (response) => {
    if (response.status() >= 400) consoleErrors.push(`HTTP ${response.status()} ${response.request().method()} ${response.url()}`);
  });
  page.on("dialog", (dialog) => dialog.dismiss().catch(() => undefined));

  const step = async (name, fn) => {
    await fn();
    steps.push(name);
  };
  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  const nodes = () => page.locator(".react-flow__node");
  const edges = () => page.locator(".react-flow__edge");
  const count = async (id) => Number((await tid(id).innerText()).trim());
  // The page's CSP forbids eval, so the comparison is passed as data, not as code.
  const waitCount = (id, op, value, what) => page.waitForFunction(
    ([testId, operator, expected]) => {
      const el = document.querySelector(`[data-testid="${testId}"]`);
      if (!el) return false;
      const n = Number(el.textContent.trim());
      return operator === ">=" ? n >= expected : n === expected;
    },
    [id, op, value],
    { timeout: 10000 },
  ).catch((err) => { throw new Error(`waiting for ${what}: ${err.message.split("\n")[0]}`); });
  const rules = () => page.locator('[data-testid="diagnostic"]').evaluateAll((rows) => rows.map((r) => r.getAttribute("data-rule")));
  const settle = () => page.waitForTimeout(700);   // debounce (250 ms) + validation round trip

  try {
    await step("page loads", async () => {
      await page.goto(baseUrl, { waitUntil: "load" });
      await tid("node-app").waitFor({ timeout: 15000 });
      expect((await page.title()) === "WaveForge Studio", "unexpected page title");
    });

    await step("three instance nodes and four edges render", async () => {
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 4, null, { timeout: 10000 });
      expect((await nodes().count()) === 3, `expected 3 nodes, found ${await nodes().count()}`);
      expect((await edges().count()) === 4, `expected 4 edges, found ${await edges().count()}`);
      for (const id of ["app", "mac", "phy"]) expect(await tid(`node-${id}`).isVisible(), `node ${id} is not visible`);
      const label = await tid("edge-label-c_mac_phy").innerText();
      expect(label.includes("Burst") && label.includes("data"), `edge label should name message and class, got '${label}'`);
    });

    await step("diagnostics panel shows 0 errors for the reference model", async () => {
      await waitCount("count-notes", "==", 5, "the five notes of the illustrative zcu102 deployment");
      expect((await count("count-errors")) === 0, "expected 0 errors");
      expect((await count("count-warnings")) === 0, "expected 0 warnings");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "a freshly loaded model must not be dirty");
      expect((await tid("ai-indicator").innerText()).trim() === "AI: off", "the AI indicator must read 'AI: off'");
    });

    await step("selecting a node shows its properties", async () => {
      await tid("node-app").click({ position: { x: 60, y: 14 } });
      await tid("inspector-instance").waitFor();
      expect((await tid("instance-id").inputValue()) === "app", "inspector does not show instance app");
      expect((await tid("prop-input-total_pdus").inputValue()) === "2000", "total_pdus override should read 2000");
      expect((await tid("prop-input-payload_len").inputValue()) === "", "payload_len has no override");
      expect(await tid("prop-pdus_ok").isVisible(), "read-only property pdus_ok should be listed");
      // Range check in the form: 70000 does not fit a u16 and must not reach the model.
      await tid("prop-input-payload_len").fill("70000");
      await page.locator(".field-error").waitFor();
      expect((await page.locator(".field-error").innerText()).includes("u16"), "expected a u16 range message");
      await page.keyboard.press("Escape");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "a rejected value must not change the model");
    });

    await step("switching deployment to host_split re-tints nodes by domain", async () => {
      for (const id of ["app", "mac", "phy"]) {
        expect((await tid(`node-${id}`).getAttribute("data-domain-kind")) === "linux", `${id} should be on a linux domain in host_linux`);
      }
      const before = await tid("node-mac").evaluate((el) => getComputedStyle(el).borderTopColor);
      await tid("deployment-select").selectOption("host_split");
      await page.waitForFunction(() => document.querySelector('[data-testid="node-mac"]')?.getAttribute("data-domain") === "rpu");
      expect((await tid("node-mac").getAttribute("data-domain-kind")) === "rtos", "mac should be on the rtos domain in host_split");
      expect((await tid("node-app").getAttribute("data-domain")) === "apu", "app should stay on apu");
      const after = await tid("node-mac").evaluate((el) => getComputedStyle(el).borderTopColor);
      expect(before !== after, "the tint of mac did not change with the deployment");
      expect(await tid("legend-domain-rpu").isVisible(), "legend should list the rpu domain");
      await page.waitForFunction(() => document.querySelector('[data-testid="edge-label-c_app_mac"]')?.textContent.includes("shm_ring"));
      await settle();
      await page.screenshot({ path: path.join(shotDir, "studio-canvas.png") });
    });

    await step("deployment tab lists placements and transports with legality from the service", async () => {
      await tid("deployment-select").selectOption("zcu102");
      await tid("illustrative-banner").waitFor();
      expect((await tid("illustrative-banner").innerText()).includes("generated code has not run on hardware"), "illustrative banner text");
      await tid("tab-deployment").click();
      await tid("placement-table").waitFor();
      expect((await tid("placement-domain-mac").inputValue()) === "rpu", "mac is placed on rpu in zcu102");
      // Only implementations whose target kind matches the domain are offered.
      const impls = await tid("placement-impl-mac").locator("option").allInnerTexts();
      expect(impls.length === 1 && impls[0].trim() === "rtos_c", `mac on rpu should offer only rtos_c, got ${JSON.stringify(impls)}`);
      await page.waitForFunction(() => document.querySelectorAll('[data-testid="binding-transport-c_app_mac"] option').length >= 2);
      const options = await tid("binding-transport-c_app_mac").locator("option").evaluateAll((els) => els.map((o) => ({ value: o.value, disabled: o.disabled })));
      const rpmsg = options.find((o) => o.value === "rpmsg");
      const shm = options.find((o) => o.value === "shm_ring");
      expect(rpmsg && rpmsg.disabled, "rpmsg must be disabled for a data link");
      expect(shm && !shm.disabled, "shm_ring must be selectable");
      await tid("binding-expand-c_app_mac").click();
      const details = await tid("transport-options-c_app_mac").innerText();
      expect(details.includes("does not carry data links"), `the reason for the illegal option should be shown, got: ${details}`);
      expect(details.includes("illustrative"), "qualification badge should be shown");
      await settle();
      await page.screenshot({ path: path.join(shotDir, "studio-deployment.png") });
      await tid("binding-expand-c_app_mac").click();
      await tid("deployment-select").selectOption("host_split");
      await tid("tab-selection").click();
    });

    await step("deleting a connection through the UI raises E-PORT-04", async () => {
      expect((await count("count-errors")) === 0, "expected 0 errors before the edit");
      const edge = page.locator('.react-flow__edge[data-id="c_app_mac"] .react-flow__edge-interaction');
      const box = await edge.boundingBox();
      expect(box, "edge c_app_mac has no geometry");
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      await tid("inspector-connection").waitFor({ timeout: 5000 });
      expect((await tid("connection-id").inputValue()) === "c_app_mac", "clicking the edge should select c_app_mac");
      await page.keyboard.press("Delete");
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 3, null, { timeout: 5000 });
      await waitCount("count-errors", ">=", 1, "an error after deleting the connection");
      await page.locator('[data-testid="diagnostic"][data-rule="E-PORT-04"]').first().waitFor({ timeout: 10000 });
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "true", "the edit should mark the model dirty");
      const text = await page.locator('[data-testid="diagnostic"][data-rule="E-PORT-04"]').first().innerText();
      expect(text.includes("app.tx"), `E-PORT-04 should name app.tx, got: ${text}`);
      // Clicking the diagnostic selects the element at its path.
      await page.locator('[data-testid="diagnostic"][data-rule="E-PORT-04"]').first().click();
      await tid("inspector-instance").waitFor();
      expect((await tid("instance-id").inputValue()) === "app", "clicking the diagnostic should select instance app");
    });

    await step("undo removes the error again", async () => {
      await tid("btn-undo").click();
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 4, null, { timeout: 5000 });
      await waitCount("count-errors", "==", 0, "0 errors after undo");
      expect(!(await rules()).includes("E-PORT-04"), "E-PORT-04 should be gone after undo");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "undo back to the saved state should clear the dirty mark");
      await tid("btn-redo").click();
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 3);
      await tid("btn-undo").click();
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 4);
      await waitCount("count-errors", "==", 0, "0 errors after redo and undo");
    });

    await step("dragging library components onto the canvas and wiring them", async () => {
      const canvas = await tid("canvas").boundingBox();
      await tid("palette-library-TrafficGenerator").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.30, y: canvas.height - 90 } });
      await tid("node-traffic_generator").waitFor({ timeout: 5000 });
      await tid("palette-library-StatsSink").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.72, y: canvas.height - 90 } });
      await tid("node-stats_sink").waitFor({ timeout: 5000 });
      expect((await nodes().count()) === 5, `expected 5 nodes after two drops, found ${await nodes().count()}`);
      await page.locator('[data-testid="diagnostic"][data-rule="E-PORT-04"]').first().waitFor({ timeout: 10000 });
      // Draw a connection from the generator's uses port to the sink's provides port.
      const source = await page.locator('[data-testid="node-traffic_generator"] .react-flow__handle[data-handleid="out"]').boundingBox();
      const target = await page.locator('[data-testid="node-stats_sink"] .react-flow__handle[data-handleid="input"]').boundingBox();
      expect(source && target, "handles of the dropped nodes were not found");
      await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
      await page.mouse.down();
      await page.mouse.move((source.x + target.x) / 2, source.y + 20, { steps: 6 });
      await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 6 });
      await page.mouse.up();
      await page.waitForFunction(() => document.querySelectorAll(".react-flow__edge").length === 5, null, { timeout: 5000 });
      // The new link is bound in every deployment through /api/transports, so the model resolves again.
      await waitCount("count-errors", "==", 0, "0 errors after wiring the new components (auto-bound transports)");
      const label = await tid("edge-label-c_traffic_generator_stats_sink").innerText();
      expect(label.includes("Pdu") && !label.includes("unbound"), `new edge should be bound, got '${label}'`);
      await tid("bottom-tab-json").click();
      const json = JSON.parse(await tid("model-json").innerText());
      expect(json.components.some((c) => c.id === "StatsSink"), "the JSON view should contain the merged library component");
      expect(!("layout" in json) && !JSON.stringify(json).includes('"x"'), "positions must not be in the model");
      await tid("bottom-tab-diagnostics").click();
    });

    await step("saving writes the model and clears the dirty mark", async () => {
      await tid("btn-save").click();
      await page.waitForFunction(() => document.querySelector('[data-testid="dirty-indicator"]')?.getAttribute("data-dirty") === "false", null, { timeout: 10000 });
    });

    await step("no console errors", async () => {
      expect(consoleErrors.length === 0, `console errors: ${JSON.stringify(consoleErrors.slice(0, 5))}`);
    });

    process.stdout.write(JSON.stringify({ ok: true, steps, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(0);
  } catch (err) {
    try {
      await page.screenshot({ path: path.join(shotDir, "failure.png") });
    } catch (_ignored) { /* the page may be gone */ }
    process.stdout.write(JSON.stringify({ ok: false, steps, failure: `after '${steps[steps.length - 1] ?? "start"}': ${err.message}`, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(1);
  }
}

main();
