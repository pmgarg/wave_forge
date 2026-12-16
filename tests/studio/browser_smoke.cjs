// End-to-end test of WaveForge Studio in a real browser.
//
//   node browser_smoke.cjs <base url> <screenshot dir> [<url of a service started on a model path that does not exist>]
//
// Driven by tests/studio/test_studio_browser.py. The first service serves a temporary copy of the
// reference waveform; the optional second one was started in an empty folder and is used for the
// walk "template gallery -> Create -> Generate -> Build -> Test -> Run".
// Prints one JSON object on stdout:
//   {"ok": bool, "steps": [...], "skipped": [...], "failure": "...", "console_errors": [...]}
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
const freshUrl = process.argv[4] || null;
if (!baseUrl || !shotDir) {
  process.stderr.write("usage: node browser_smoke.cjs <base url> <screenshot dir> [<url of an empty-folder service>]\n");
  process.exit(2);
}

const steps = [];
const skipped = [];
const consoleErrors = [];
const JOB_TIMEOUT = 420000;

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
  let page = await context.newPage();
  const watch = (target) => {
    target.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    target.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
    target.on("response", (response) => {
      if (response.status() >= 400) consoleErrors.push(`HTTP ${response.status()} ${response.request().method()} ${response.url()}`);
    });
    target.on("dialog", (dialog) => dialog.dismiss().catch(() => undefined));
  };
  watch(page);

  const step = async (name, fn) => {
    await fn();
    steps.push(name);
  };
  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  const nodes = () => page.locator(".react-flow__node-instance");
  const edges = () => page.locator(".react-flow__edge");
  const count = async (id) => Number((await tid(id).innerText()).trim());
  const shot = (name) => page.screenshot({ path: path.join(shotDir, name) });
  // The page's CSP forbids eval, so comparisons are passed as data, not as code.
  const waitCount = (id, op, value, what) => page.waitForFunction(
    ([testId, operator, expected]) => {
      const el = document.querySelector(`[data-testid="${testId}"]`);
      if (!el) return false;
      const n = Number(el.textContent.trim());
      return operator === ">=" ? n >= expected : n === expected;
    },
    [id, op, value],
    { timeout: 30000 },
  ).catch((err) => { throw new Error(`waiting for ${what}: ${err.message.split("\n")[0]}`); });
  const waitEdges = (n) => page.waitForFunction((wanted) => document.querySelectorAll(".react-flow__edge").length === wanted, n, { timeout: 30000 })
    .catch(() => { throw new Error(`expected ${n} edges`); });
  const waitAttr = (id, attr, value, timeout = 30000) => page.waitForFunction(
    ([testId, name, wanted]) => document.querySelector(`[data-testid="${testId}"]`)?.getAttribute(name) === wanted,
    [id, attr, value], { timeout },
  ).catch(() => { throw new Error(`waiting for ${id} to have ${attr}=${value}`); });
  const waitText = (id, text, timeout = 30000) => page.waitForFunction(
    ([testId, wanted]) => Array.from(document.querySelectorAll(`[data-testid="${testId}"]`)).some((el) => el.textContent.includes(wanted)),
    [id, text], { timeout },
  ).catch(() => { throw new Error(`waiting for '${text}' in ${id}`); });
  const idle = (timeout = JOB_TIMEOUT) => page.waitForFunction(() => !document.querySelector('[data-testid="busy"]'), null, { timeout });
  const rules = () => page.locator('[data-testid="diagnostic"]').evaluateAll((rows) => rows.map((r) => r.getAttribute("data-rule")));
  const settle = () => page.waitForTimeout(700);   // debounce (250 ms) + validation round trip
  const centre = async (locator) => {
    const box = await locator.boundingBox();
    expect(box, "an element that should be on screen has no geometry");
    return { x: box.x + box.width / 2, y: box.y + box.height / 2, box };
  };
  const dragNode = async (id, to) => {
    const head = await centre(page.locator(`[data-testid="node-${id}"] .node-head`));
    await page.mouse.move(head.x, head.y);
    await page.mouse.down();
    await page.mouse.move(head.x + 10, head.y + 10, { steps: 3 });
    await page.mouse.move(to.x, to.y, { steps: 12 });
    await page.mouse.up();
  };
  const session = () => page.evaluate(async () => (await (await fetch("/api/session")).json()));
  const stepStates = () => page.locator('[data-testid="workflow"] .step').evaluateAll((els) => els.map((el) => `${el.textContent.trim()}=${el.dataset.state}`));

  try {
    // ------------------------------------------------------------------ the reference waveform
    await step("page loads", async () => {
      await page.goto(baseUrl, { waitUntil: "load" });
      await tid("node-app").waitFor({ timeout: 15000 });
      expect((await page.title()) === "WaveForge Studio", "unexpected page title");
    });
    const capabilities = (await session()).capabilities;
    const canRun = Boolean(capabilities.build && capabilities.run && capabilities.test);

    await step("three instance nodes and four edges render", async () => {
      await waitEdges(4);
      expect((await nodes().count()) === 3, `expected 3 nodes, found ${await nodes().count()}`);
      for (const id of ["app", "mac", "phy"]) expect(await tid(`node-${id}`).isVisible(), `node ${id} is not visible`);
      const label = await tid("edge-label-c_mac_phy").innerText();
      expect(label.includes("Burst") && label.includes("data"), `edge label should name message and class, got '${label}'`);
      expect(label.includes("local_queue"), `edge label should carry the transport badge, got '${label}'`);
    });

    await step("0 errors, AI off and heap guard on by default", async () => {
      await waitCount("count-notes", "==", 5, "the five notes of the illustrative zcu102 deployment");
      expect((await count("count-errors")) === 0, "expected 0 errors");
      expect((await count("count-warnings")) === 0, "expected 0 warnings");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "a freshly loaded model must not be dirty");
      expect((await tid("ai-switch").innerText()).trim() === "AI: off", "the AI switch must read 'AI: off'");
      expect((await tid("ai-switch").getAttribute("aria-checked")) === "false", "the AI switch must be off");
      expect(await tid("strict-input").isChecked(), "the heap guard must be on by default");
      expect((await tid("strict-toggle").innerText()).trim() === "heap guard", "heap guard label");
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
      await waitAttr("node-mac", "data-domain", "rpu");
      expect((await tid("node-mac").getAttribute("data-domain-kind")) === "rtos", "mac should be on the rtos domain in host_split");
      expect((await tid("node-app").getAttribute("data-domain")) === "apu", "app should stay on apu");
      const after = await tid("node-mac").evaluate((el) => getComputedStyle(el).borderTopColor);
      expect(before !== after, "the tint of mac did not change with the deployment");
      expect(await tid("legend-domain-rpu").isVisible(), "legend should list the rpu domain");
      await waitText("edge-label-c_app_mac", "shm_ring");
      expect((await tid("edge-label-c_app_mac").getAttribute("data-link-kind")) === "ipc", "a link between domains is drawn as an inter-domain link");
      await settle();
      await shot("studio-canvas.png");
    });

    await step("deployment tab: placements, transports with legality, target boards cannot run", async () => {
      await tid("deployment-select").selectOption("zcu102");
      await tid("illustrative-banner").waitFor();
      expect((await tid("illustrative-banner").innerText()).includes("generated code has not run on hardware"), "illustrative banner text");
      // Audit m1: nothing runs on a board from here.
      for (const id of ["btn-run", "btn-test"]) {
        expect(await tid(id).isDisabled(), `${id} must be disabled for a target board`);
        expect((await tid(id).getAttribute("title")).includes("cross-build only: nothing runs on a board from here"), `${id} tooltip`);
      }
      await tid("tab-deployment").click();
      await tid("placement-table").waitFor();
      expect((await tid("placement-domain-mac").inputValue()) === "rpu", "mac is placed on rpu in zcu102");
      const select = await tid("placement-domain-mac").boundingBox();
      expect(select && select.width >= 60, `the domain select is too narrow to read (${select && select.width}px)`);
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
      await shot("studio-deployment.png");
      await tid("binding-expand-c_app_mac").click();
      // Audit m4: "Add" asks for the id and refuses one that exists.
      await tid("add-deployment").click();
      await tid("add-deployment-form").waitFor();
      const suggested = await tid("add-deployment-id").inputValue();
      expect(suggested && !["host_linux", "host_split", "host_full", "zcu102"].includes(suggested), `a new id should be suggested, got '${suggested}'`);
      await tid("add-deployment-id").fill("host_split");
      expect(await tid("add-deployment-create").isDisabled(), "an existing deployment id must be refused");
      await tid("add-deployment-id").press("Escape");
      expect((await tid("add-deployment-form").count()) === 0, "Escape closes the form");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "nothing was added");
      await tid("deployment-select").selectOption("host_split");
      await tid("tab-selection").click();
      expect(!(await tid("btn-run").isDisabled()), "Run is available again on the host simulator");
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
      await waitEdges(3);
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
      await waitEdges(4);
      await waitCount("count-errors", "==", 0, "0 errors after undo");
      expect(!(await rules()).includes("E-PORT-04"), "E-PORT-04 should be gone after undo");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "undo back to the saved state should clear the dirty mark");
      await tid("btn-redo").click();
      await waitEdges(3);
      await tid("btn-undo").click();
      await waitEdges(4);
      await waitCount("count-errors", "==", 0, "0 errors after redo and undo");
    });

    await step("a forbidden character shows the compiler's diagnostic", async () => {
      await page.locator(".react-flow__pane").click({ position: { x: 30, y: 300 } });
      await tid("inspector-model").waitFor({ timeout: 5000 });
      const before = await tid("model-description").inputValue();
      await tid("model-description").fill("a <b>tag</b> in the text");
      await tid("model-description").press("Enter");
      await page.locator('[data-testid="diagnostic"][data-rule="E-SCHEMA-01"]').first().waitFor({ timeout: 10000 });
      const text = await page.locator('[data-testid="diagnostic"][data-rule="E-SCHEMA-01"]').first().innerText();
      expect(text.includes("not allowed"), `the diagnostic should say what is wrong, got: ${text}`);
      expect(await tid("btn-generate").isDisabled(), "Generate is blocked while the model has errors");
      await tid("btn-undo").click();
      await waitCount("count-errors", "==", 0, "0 errors after undoing the description");
      expect((await tid("model-description").inputValue()) === before, "undo restores the description");
    });

    await step("domain lanes: dragging a block into the RTOS lane places and re-binds it", async () => {
      await tid("deployment-select").selectOption("host_linux");
      await waitAttr("node-mac", "data-domain", "apu");
      await tid("layout-lanes").click();
      await tid("lane-rpu").waitFor({ timeout: 5000 });
      for (const lane of ["apu", "rpu", "pl"]) expect(await tid(`lane-${lane}`).isVisible(), `lane ${lane} should be shown`);
      await settle();
      const lane = await centre(tid("lane-rpu"));
      await dragNode("mac", { x: lane.x, y: lane.y });
      await waitAttr("node-mac", "data-domain", "rpu");
      expect((await tid("node-mac").getAttribute("data-domain-kind")) === "rtos", "mac should now be an RTOS block");
      expect((await page.locator('[data-testid="node-mac"] .node-foot').innerText()).includes("rtos_c"), "mac should use its RTOS implementation");
      // Its links crossed a domain boundary: they are re-bound to the first legal transport.
      await waitText("edge-label-c_app_mac", "shm_ring");
      await waitText("edge-label-c_mac_phy", "shm_ring");
      await waitCount("count-errors", "==", 0, "0 errors after moving mac to the RTOS lane");
      await settle();
      await tid("fit-view").click();
      await page.waitForTimeout(1200);
      for (const id of ["apu", "rpu", "pl"]) expect(await tid(`lane-${id}`).isVisible(), `lane ${id} should still be shown`);
      await shot("studio-lanes.png");
      await tid("btn-undo").click();
      await waitAttr("node-mac", "data-domain", "apu");
      await waitText("edge-label-c_app_mac", "local_queue");
      await waitCount("count-errors", "==", 0, "0 errors after undo");
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "placement and re-binding are one undo step");
      await tid("layout-free").click();
      await settle();
    });

    await step("quick connect: dragging from a port to empty canvas offers compatible blocks", async () => {
      const canvas = await tid("canvas").boundingBox();
      await tid("palette-search").fill("traffic");
      await tid("palette-library-TrafficGenerator").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.22, y: canvas.height - 150 } });
      await tid("node-traffic_generator").waitFor({ timeout: 5000 });
      await tid("palette-search").fill("");
      const handle = await centre(page.locator('[data-testid="node-traffic_generator"] .react-flow__handle[data-handleid="out"]'));
      await page.mouse.move(handle.x, handle.y);
      await page.mouse.down();
      await page.mouse.move(handle.x + 40, handle.y - 10, { steps: 5 });
      await page.mouse.move(handle.x + 230, handle.y - 30, { steps: 10 });
      await page.mouse.up();
      await tid("quick-connect").waitFor({ timeout: 5000 });
      const choices = await page.locator('[data-testid="quick-connect"] .ctx-item').allInnerTexts();
      expect(choices.some((c) => c.includes("StatsSink")), `StatsSink should be offered, got ${JSON.stringify(choices)}`);
      await tid("quick-StatsSink-input").click();
      await tid("node-stats_sink").waitFor({ timeout: 5000 });
      await waitEdges(5);
      await waitCount("count-errors", "==", 0, "0 errors after quick connect (the new link is bound in every deployment)");
      // One undo step takes the new block and its link away again.
      await tid("btn-undo").click();
      await waitEdges(4);
      expect((await tid("node-stats_sink").count()) === 0, "undo removes the block made by quick connect");
    });

    await step("dragging a second library block and wiring by hand; an illegal link is refused with a reason", async () => {
      const canvas = await tid("canvas").boundingBox();
      await tid("palette-library-StatsSink").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.70, y: canvas.height - 150 } });
      await tid("node-stats_sink").waitFor({ timeout: 5000 });
      expect((await nodes().count()) === 5, `expected 5 nodes after two drops, found ${await nodes().count()}`);
      await page.locator('[data-testid="diagnostic"][data-rule="E-PORT-04"]').first().waitFor({ timeout: 10000 });
      const target = await centre(page.locator('[data-testid="node-stats_sink"] .react-flow__handle[data-handleid="input"]'));
      // app.tx already has its one link: the drop is refused and the reason is shown.
      const taken = await centre(page.locator('[data-testid="node-app"] .react-flow__handle[data-handleid="tx"]'));
      await page.mouse.move(taken.x, taken.y);
      await page.mouse.down();
      await page.mouse.move(taken.x + 30, taken.y + 30, { steps: 5 });
      await page.mouse.move(target.x, target.y, { steps: 10 });
      await page.mouse.up();
      await waitText("toast", "Cannot connect", 5000);
      expect((await edges().count()) === 4, "the refused link must not be created");
      // Draw a connection from the generator's uses port to the sink's provides port.
      const source = await centre(page.locator('[data-testid="node-traffic_generator"] .react-flow__handle[data-handleid="out"]'));
      await page.mouse.move(source.x, source.y);
      await page.mouse.down();
      await page.mouse.move((source.x + target.x) / 2, source.y + 20, { steps: 6 });
      await page.mouse.move(target.x, target.y, { steps: 6 });
      await page.mouse.up();
      await waitEdges(5);
      await waitCount("count-errors", "==", 0, "0 errors after wiring the new components (auto-bound transports)");
      const label = await tid("edge-label-c_traffic_generator_stats_sink").innerText();
      expect(label.includes("Pdu") && !label.includes("unbound"), `new edge should be bound, got '${label}'`);
      await tid("bottom-tab-json").click();
      const json = JSON.parse(await tid("model-json").innerText());
      expect(json.components.some((c) => c.id === "StatsSink"), "the JSON view should contain the merged library component");
      expect(!("layout" in json) && !JSON.stringify(json).includes('"x"'), "positions must not be in the model");
      await tid("bottom-tab-diagnostics").click();
    });

    await step("auto-layout arranges the blocks left to right without overlap", async () => {
      await tid("auto-layout").click();
      await page.waitForTimeout(900);
      const boxes = await nodes().evaluateAll((els) => els.map((el) => {
        const r = el.getBoundingClientRect();
        return { id: el.getAttribute("data-id"), x: r.x, y: r.y, w: r.width, h: r.height };
      }));
      for (const a of boxes) {
        for (const b of boxes) {
          if (a.id >= b.id) continue;
          const apart = a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;
          expect(apart, `${a.id} and ${b.id} overlap after auto-layout`);
        }
      }
      const at = (id) => boxes.find((b) => b.id === id);
      expect(at("app").x < at("mac").x && at("mac").x < at("phy").x, "app, mac and phy should run left to right");
      expect(at("traffic_generator").x < at("stats_sink").x, "the generator should be left of the sink");
    });

    await step("the component editor refuses a duplicate id with a message", async () => {
      await tid("tab-components").click();
      await tid("new-component").click();
      await tid("component-dialog").waitFor();
      await tid("component-id").fill("StatsSink");
      await tid("component-id").press("Enter");
      await tid("component-id-note").waitFor({ timeout: 5000 });
      expect((await tid("component-id-note").innerText()).includes("StatsSink"), "the message should name the id that exists");
      await tid("dialog-cancel").click();
      expect((await tid("component-dialog").count()) === 0, "Cancel closes the dialog");
      await tid("tab-selection").click();
    });

    await step("saving writes the model and clears the dirty mark", async () => {
      await tid("btn-save").click();
      await waitAttr("dirty-indicator", "data-dirty", "false");
    });

    if (canRun) {
      await step("Run all: workflow steps turn done and counters appear on links and blocks", async () => {
        await tid("btn-run-all").click();
        await waitAttr("btn-run", "data-state", "done", JOB_TIMEOUT).catch(async (err) => {
          throw new Error(`${err.message}; workflow: ${JSON.stringify(await stepStates())}`);
        });
        await idle();
        const states = await stepStates();
        for (const name of ["Generate", "Build", "Test", "Run"]) expect(states.some((text) => text.endsWith(`${name}=done`)), `step ${name} should be done: ${JSON.stringify(states)}`);
        await tid("edge-counters-c_app_mac").waitFor({ timeout: 5000 });
        const counters = await tid("edge-counters-c_app_mac").innerText();
        expect(/2000\s*→\s*2000/.test(counters) && counters.includes("drop 0"), `c_app_mac should show 2000 sent and delivered, got '${counters}'`);
        const added = await tid("edge-counters-c_traffic_generator_stats_sink").innerText();
        expect(/^[1-9]\d*\s*→\s*[1-9]/.test(added.trim()), `library blocks dragged from the palette carry traffic too, got '${added}'`);
        const results = await tid("node-results-app").innerText();
        expect(results.includes("pdus_ok") && results.includes("2000"), `app should show its status values, got '${results}'`);
        await tid("bottom-tab-output").click();
        await tid("test-verdict").first().waitFor({ timeout: 5000 });
        expect((await tid("test-verdict").first().innerText()).includes("PASS"), "wf test verdict");
        expect((await tid("test-heap").first().innerText()).includes("0"), "the test reports heap violations with the guard on");
        expect((await tid("heap-fact").first().innerText()).includes("heap guard on"), "the run names the heap guard state");
        expect((await tid("run-explanation").count()) === 0 || !(await tid("run-explanation").first().innerText()).includes("No message crossed"), "traffic crossed the links");
        await tid("component-tests").first().waitFor({ timeout: 5000 });
        await page.locator(".react-flow__pane").click({ position: { x: 30, y: 30 } });
        await tid("fit-view").click();
        await page.waitForTimeout(600);
        await shot("studio-results.png");
      });

      await step("the code panel shows the generated API and the user code of the selected block", async () => {
        await tid("node-mac").click({ position: { x: 60, y: 14 } });
        await tid("bottom-tab-code").click();
        await waitText("code-content", "MacScheduler", 10000);
        await tid("code-tab-user").click();
        await waitText("code-content", "MacScheduler_on_", 10000);
        expect((await tid("code-note").count()) === 0 || !(await tid("code-note").first().innerText()).includes("not generated"), "code was generated for this deployment");
      });

      await step("an edit clears the results and marks the steps stale", async () => {
        await tid("node-app").click({ position: { x: 60, y: 14 } });
        await tid("prop-input-payload_len").waitFor({ timeout: 5000 });
        await tid("prop-input-payload_len").fill("48");
        await tid("prop-input-payload_len").press("Enter");
        await page.waitForFunction(() => !document.querySelector('[data-testid^="edge-counters-"]'), null, { timeout: 5000 });
        await waitAttr("btn-run", "data-state", "stale");
        await tid("btn-undo").click();
        await settle();
      });

      await step("with the heap guard off the result says 'not measured'", async () => {
        await tid("strict-input").uncheck();
        expect((await tid("strict-toggle").innerText()).trim() === "heap guard off", "the toggle names the state");
        await tid("btn-build").click();
        await waitAttr("btn-build", "data-state", "done", JOB_TIMEOUT);
        await idle();
        await tid("btn-run").click();
        await waitAttr("btn-run", "data-state", "done", JOB_TIMEOUT);
        await idle();
        await tid("bottom-tab-output").click();
        const facts = await tid("heap-fact").allInnerTexts();
        expect(facts.some((t) => t.includes("heap guard off: not measured")), `expected 'heap guard off: not measured', got ${JSON.stringify(facts.slice(0, 3))}`);
        const newest = await tid("output-entry").first().innerText();
        expect(!/heap violations:?\s*0/i.test(newest), "a run without the guard must not claim 0 heap violations");
        await tid("strict-input").check();
      });
    } else {
      skipped.push("run all / results on canvas / code panel / heap guard wording (wf build, wf run or wf test is not available)");
    }

    await step("Checks: findings, explain, propose a fix, apply it as the user, undo", async () => {
      await tid("deployment-select").selectOption("host_split");
      await waitAttr("node-mac", "data-domain", "rpu");
      await tid("bottom-tab-checks").click();
      await tid("agent-off").waitFor({ timeout: 5000 });
      await tid("ai-switch").click();
      await waitAttr("ai-switch", "aria-checked", "true");
      await tid("checks-run").click();
      await page.locator('[data-testid="finding"][data-rule="A-ARCH-03"]').first().waitFor({ timeout: 30000 });
      const row = page.locator('[data-testid="finding"][data-rule="A-ARCH-03"]').first();
      expect((await row.innerText()).includes("deadline"), "A-ARCH-03 is about a missing deadline");
      await row.locator('[data-testid="finding-explain"]').click();
      await tid("finding-explanation").first().waitFor({ timeout: 10000 });
      const before = (await session()).model.assembly.connections.filter((c) => c.deadline_us !== undefined).length;
      await row.locator('[data-testid="finding-propose"]').click();
      await tid("proposal-card").waitFor({ timeout: 20000 });
      const diff = await tid("proposal-diff").innerText();
      expect(diff.includes("deadline_us"), `the proposal should show the diff, got: ${diff.slice(0, 200)}`);
      // Nothing is applied until the user approves.
      expect((await session()).model.assembly.connections.filter((c) => c.deadline_us !== undefined).length === before, "a proposal alone must not change the model");
      // A taller bottom panel for the screenshot: drag its top edge up.
      const handle = await centre(page.locator(".resize-handle"));
      await page.mouse.move(handle.x, handle.y);
      await page.mouse.down();
      await page.mouse.move(handle.x, handle.y - 300, { steps: 6 });
      await page.mouse.up();
      await tid("proposal-apply").scrollIntoViewIfNeeded();
      await settle();
      await shot("studio-checks.png");
      await tid("proposal-apply").click();
      await page.waitForFunction(async (count) => {
        const body = await (await fetch("/api/session")).json();
        return body.model.assembly.connections.filter((c) => c.deadline_us !== undefined).length === count + 1;
      }, before, { timeout: 20000, polling: 500 });
      await tid("bottom-tab-json").click();
      await waitText("model-json", '"deadline_us": 5000');
      expect((await tid("dirty-indicator").getAttribute("data-dirty")) === "false", "the applied proposal is the saved model");
      // The applied change is one undo step in the editor.
      await tid("btn-undo").click();
      await page.waitForFunction(() => !document.querySelector('[data-testid="model-json"]')?.textContent.includes('"deadline_us": 5000'), null, { timeout: 5000 });
      await tid("btn-redo").click();
      await waitText("model-json", '"deadline_us": 5000');
      await tid("bottom-tab-proposals").click();
      await waitText("proposals-panel", "applied", 10000);
      await waitText("audit-log", "studio user", 10000);
      await tid("ai-switch").click();
      await waitAttr("ai-switch", "aria-checked", "false");
    });

    // ------------------------------------------------------------------ an empty folder
    if (freshUrl) {
      page = await context.newPage();
      watch(page);
      await step("empty folder: the template gallery is offered", async () => {
        await page.goto(freshUrl, { waitUntil: "load" });
        await tid("splash-new").waitFor({ timeout: 15000 });
        await tid("template-gallery").waitFor();
        for (const id of ["linux_rtos_fpga", "linux_chain", "dual_link_router", "linux_fpga_accelerator"]) {
          expect(await tid(`template-${id}`).isVisible(), `template ${id} should be offered`);
        }
        await settle();
        await shot("studio-templates.png");
      });

      await step("Create model opens the template with 0 errors", async () => {
        await Promise.all([
          page.waitForEvent("load", { timeout: 20000 }),
          tid("template-create-linux_chain").click(),
        ]);
        await tid("node-source").waitFor({ timeout: 15000 });
        await waitEdges(2);
        await waitCount("count-errors", "==", 0, "0 errors in a model made from a template");
        expect((await nodes().count()) === 3, "the linux chain has three blocks");
      });

      const freshCaps = (await session()).capabilities;
      if (freshCaps.build && freshCaps.run && freshCaps.test) {
        await step("Generate, Build, Test and Run of the new model show real traffic", async () => {
          await tid("btn-generate").click();
          await waitAttr("btn-generate", "data-state", "done", 60000);
          await idle();
          await tid("bottom-tab-output").click();
          await tid("seeded-logic").first().waitFor({ timeout: 5000 }).catch(() => undefined);
          await tid("btn-build").click();
          await waitAttr("btn-build", "data-state", "done", JOB_TIMEOUT);
          await idle();
          await tid("btn-run").click();
          await waitAttr("btn-run", "data-state", "done", JOB_TIMEOUT);
          await idle();
          for (const id of ["c_source_filter", "c_filter_sink"]) {
            const text = (await tid(`edge-counters-${id}`).innerText()).trim();
            expect(/^[1-9]\d*\s*→\s*[1-9]\d*/.test(text) && text.includes("drop 0"), `${id} should carry traffic, got '${text}'`);
          }
          expect((await tid("run-explanation").count()) === 0 || !(await tid("run-explanation").first().innerText()).includes("No message crossed"), "traffic crossed the links");
          await tid("btn-test").click();
          await waitAttr("btn-test", "data-state", "done", JOB_TIMEOUT);
          await idle();
          expect((await tid("test-verdict").first().innerText()).includes("PASS"), "wf test verdict of the new model");
        });
      } else {
        skipped.push("generate/build/test/run of the new model (wf build, wf run or wf test is not available)");
      }
    }

    await step("no console errors", async () => {
      expect(consoleErrors.length === 0, `console errors: ${JSON.stringify(consoleErrors.slice(0, 5))}`);
    });

    process.stdout.write(JSON.stringify({ ok: true, steps, skipped, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(0);
  } catch (err) {
    try {
      await page.screenshot({ path: path.join(shotDir, "failure.png") });
    } catch (_ignored) { /* the page may be gone */ }
    process.stdout.write(JSON.stringify({ ok: false, steps, skipped, failure: `after '${steps[steps.length - 1] ?? "start"}': ${err.message}`, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(1);
  }
}

main();
