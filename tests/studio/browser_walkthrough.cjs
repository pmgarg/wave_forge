// New-user walkthrough of WaveForge Studio in a real browser, from an empty folder to a tested waveform.
//
//   node browser_walkthrough.cjs <url A> <url B> <screenshot dir>
//
// Driven by tests/studio/test_studio_walkthrough.py. Both services were started on a model path that
// does not exist yet (`wf studio new/model.json` in an empty folder).
//   A: template gallery -> Linux + RTOS + FPGA template -> Types tab (request/reply and operations
//      interfaces) -> two new components with string, struct and sequence properties, kinds, units,
//      range and per-operation handlers -> drag, link -> instance values -> board deployment cannot run
//      -> Generate, Build, Test, Run.
//   B: the SCA showcase template: readable first layout, struct values in the Inspector, Run all.
// Prints one JSON object on stdout:
//   {"ok": bool, "steps": [...], "skipped": [...], "failure": "...", "console_errors": [...], "names": {...}}
// Exit code 0 on success, 1 on a failed expectation, 3 when Playwright or Chromium is unavailable.
"use strict";

let chromium;
try {
  ({ chromium } = require("playwright"));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, unavailable: true, failure: `playwright is not installed: ${err.message}` }) + "\n");
  process.exit(3);
}

const path = require("node:path");

const [urlA, urlB, shotDir] = process.argv.slice(2);
if (!urlA || !urlB || !shotDir) {
  process.stderr.write("usage: node browser_walkthrough.cjs <url A> <url B> <screenshot dir>\n");
  process.exit(2);
}

const steps = [];
const skipped = [];
const consoleErrors = [];
const names = {};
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
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  let page = await context.newPage();
  const watch = (target) => {
    target.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });
    target.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
    target.on("response", (response) => {
      if (response.status() >= 400) consoleErrors.push(`HTTP ${response.status()} ${response.request().method()} ${response.url()}`);
    });
    target.on("dialog", (dialog) => dialog.dismiss().catch(() => undefined));
  };
  watch(page);

  const step = async (name, fn) => { await fn(); steps.push(name); };
  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  const nodes = () => page.locator(".react-flow__node-instance");
  const shot = (name) => page.screenshot({ path: path.join(shotDir, name) });
  const settle = () => page.waitForTimeout(700);
  const idle = (timeout = JOB_TIMEOUT) => page.waitForFunction(() => !document.querySelector('[data-testid="busy"]'), null, { timeout });
  const waitCount = (id, value, what) => page.waitForFunction(
    ([testId, expected]) => Number(document.querySelector(`[data-testid="${testId}"]`)?.textContent.trim()) === expected,
    [id, value], { timeout: 30000 },
  ).catch(async () => {
    const rows = await page.locator('[data-testid="diagnostic"]').allInnerTexts();
    throw new Error(`waiting for ${what}; diagnostics: ${JSON.stringify(rows.slice(0, 4))}`);
  });
  const waitEdges = (n) => page.waitForFunction((wanted) => document.querySelectorAll(".react-flow__edge").length === wanted, n, { timeout: 30000 })
    .catch(() => { throw new Error(`expected ${n} edges`); });
  const waitAttr = (id, attr, value, timeout = 30000) => page.waitForFunction(
    ([testId, name, wanted]) => document.querySelector(`[data-testid="${testId}"]`)?.getAttribute(name) === wanted,
    [id, attr, value], { timeout },
  ).catch(() => { throw new Error(`waiting for ${id} to have ${attr}=${value}`); });
  const testIds = (prefix) => page.locator(`[data-testid^="${prefix}"]`).evaluateAll((els) => els.map((el) => el.dataset.testid));
  const centre = async (locator) => {
    const box = await locator.boundingBox();
    expect(box, "an element that should be on screen has no geometry");
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  };
  const connect = async (from, fromPort, to, toPort) => {
    const source = await centre(page.locator(`[data-testid="node-${from}"] .react-flow__handle[data-handleid="${fromPort}"]`));
    const target = await centre(page.locator(`[data-testid="node-${to}"] .react-flow__handle[data-handleid="${toPort}"]`));
    await page.mouse.move(source.x, source.y);
    await page.mouse.down();
    await page.mouse.move(source.x + 40, source.y + 20, { steps: 5 });
    await page.mouse.move(target.x, target.y, { steps: 10 });
    await page.mouse.up();
  };
  const modelJson = async () => {
    await tid("bottom-tab-json").click();
    const json = JSON.parse(await tid("model-json").innerText());
    await tid("bottom-tab-diagnostics").click();
    return json;
  };
  const session = () => page.evaluate(async () => (await (await fetch("/api/session")).json()));

  try {
    // ------------------------------------------------------------------ A: build a waveform of your own
    await step("an empty folder offers the template gallery with the SCA showcase", async () => {
      await page.goto(urlA, { waitUntil: "load" });
      await tid("template-gallery").waitFor({ timeout: 15000 });
      for (const id of ["linux_rtos_fpga", "linux_chain", "dual_link_router", "linux_fpga_accelerator", "sca_showcase"]) {
        expect(await tid(`template-${id}`).isVisible(), `template ${id} should be offered`);
      }
      await settle();
      await shot("01-template-gallery.png");
    });

    await step("Create model opens the Linux + RTOS + FPGA template with 0 errors and a 3 s run", async () => {
      await Promise.all([page.waitForEvent("load", { timeout: 20000 }), tid("template-create-linux_rtos_fpga").click()]);
      await tid("node-app").waitFor({ timeout: 15000 });
      await waitEdges(4);
      await waitCount("count-errors", 0, "0 errors in the new model");
      expect((await page.locator('[aria-label="run duration in milliseconds"]').inputValue()) === "3000", "the default run duration is 3000 ms");
      await settle();
      await shot("02-new-model.png");
    });

    await step("Types tab: a request/reply and an operations interface, readable in the side panel", async () => {
      await tid("tab-types").click();
      await tid("types-panel").waitFor();
      const before = new Set(await testIds("message-"));
      await tid("add-message").click();
      await tid("add-message").click();
      const added = (await testIds("message-")).filter((id) => !before.has(id)).map((id) => id.slice("message-".length));
      expect(added.length === 2, `two messages should be added, got ${JSON.stringify(added)}`);
      const [request, reply] = added;
      const ifacesBefore = new Set(await testIds("interface-style-"));
      await tid("add-interface").click();
      await tid("add-interface").click();
      const newIfaces = (await testIds("interface-style-")).filter((id) => !ifacesBefore.has(id)).map((id) => id.slice("interface-style-".length));
      expect(newIfaces.length === 2, `two interfaces should be added, got ${JSON.stringify(newIfaces)}`);
      const [rr, ops] = newIfaces;
      Object.assign(names, { request, reply, rr, ops });
      await tid(`interface-style-${rr}`).selectOption("request_reply");
      await tid(`interface-request-${rr}`).selectOption(request);
      await tid(`interface-reply-${rr}`).selectOption(reply);
      await tid(`interface-style-${ops}`).selectOption("operations");
      await tid(`add-operation-${ops}`).click();
      await page.waitForFunction((id) => document.querySelectorAll(`[data-testid="interface-ops-${id}"] .iface-op`).length === 2, ops, { timeout: 5000 });
      // The id and the message pickers must be wide enough to read in the 284 px side panel.
      const idBox = await tid(`interface-${rr}`).locator('[aria-label="interface id"]').boundingBox();
      expect(idBox && idBox.width >= 120, `the interface id field is too narrow to read (${idBox && idBox.width}px)`);
      const pick = await tid(`interface-request-${rr}`).boundingBox();
      expect(pick && pick.width >= 120, `the request picker is too narrow to read (${pick && pick.width}px)`);
      await waitCount("count-errors", 0, "0 errors after adding interfaces");
      await tid(`interface-${ops}`).scrollIntoViewIfNeeded();
      await settle();
      await shot("03-types-interfaces.png");
      // A message carried as a request cannot be removed while it is in use.
      const remove = tid(`message-${request}`).locator('button[title^="used by"]');
      expect(await remove.isDisabled(), "a message used as a request must not be removable");
    });

    await step("component editor: string, struct and sequence properties with kinds, units, range; handlers per operation", async () => {
      await tid("tab-components").click();
      await tid("new-component").click();
      await tid("component-dialog").waitFor();
      await tid("component-id").fill("Server");
      await tid("component-id").press("Enter");
      await tid("add-port").click();
      await tid("add-port").click();
      const ports = tid("component-dialog").locator("table").first().locator("tbody tr");
      for (const [row, iface] of [[0, names.rr], [1, names.ops]]) {
        await ports.nth(row).locator("select").nth(0).selectOption("provides");
        await ports.nth(row).locator("select").nth(1).selectOption(iface);
      }
      for (let i = 0; i < 4; i += 1) await tid("add-property").click();
      const props = (await testIds("property-row-")).map((id) => id.slice("property-row-".length));
      expect(props.length === 4, `four properties expected, got ${JSON.stringify(props)}`);
      const [rate, label, shape, hops] = props;
      Object.assign(names, { rate, label, shape, hops });
      // A scalar with units, a range and an explicit allocation kind besides configure and query.
      const rateRow = tid(`property-row-${rate}`);
      for (const kind of ["configure", "query", "allocation"]) await rateRow.getByRole("button", { name: kind, exact: true }).click();
      // The units, min and max inputs of the row, in that order.
      const extra = (n) => rateRow.locator('input[placeholder="none"]').nth(n);
      for (const [n, text] of [[0, "Hz"], [1, "1"], [2, "1000"]]) {
        await extra(n).fill(text);
        await extra(n).press("Enter");
      }
      await tid(`property-default-${rate}`).fill("10");
      await tid(`property-default-${rate}`).press("Enter");
      await tid(`property-type-${label}`).selectOption("string");
      await tid(`property-type-${shape}`).selectOption("struct");
      await tid(`property-row-${shape}`).getByText("Add field").click();
      await tid(`property-type-${hops}`).selectOption("sequence");
      await tid(`property-default-${hops}`).fill("1, 2, 3");
      await tid(`property-default-${hops}`).press("Enter");
      // One handler per served operation, each with a context picker.
      for (const handler of ["port_call", "port_2_call", "port_2_operation"]) {
        expect(await tid(`handler-${handler}`).isVisible(), `a handler picker for ${handler} should be shown`);
      }
      await page.waitForFunction(() => document.querySelector('[data-testid="dialog-diagnostics"]')?.textContent.includes("accepts this definition"), null, { timeout: 15000 })
        .catch(async () => { throw new Error(`the compiler should accept Server: ${await tid("dialog-diagnostics").innerText()}`); });
      await settle();
      await tid("component-dialog").screenshot({ path: path.join(shotDir, "04-component-server.png") });
      await tid("dialog-apply").click();

      await tid("new-component").click();
      await tid("component-id").fill("Client");
      await tid("component-id").press("Enter");
      await tid("add-port").click();
      await tid("add-port").click();
      for (const [row, iface] of [[0, names.rr], [1, names.ops]]) await ports.nth(row).locator("select").nth(1).selectOption(iface);
      // The calling side handles replies only: the operation without a reply has no handler.
      for (const handler of ["port_call_reply", "port_2_call_reply"]) expect(await tid(`handler-${handler}`).isVisible(), `reply handler ${handler}`);
      expect((await tid("handler-port_2_operation_reply").count()) === 0, "an operation without a reply has no reply handler");
      await page.waitForFunction(() => document.querySelector('[data-testid="dialog-diagnostics"]')?.textContent.includes("accepts this definition"), null, { timeout: 15000 });
      await tid("component-dialog").screenshot({ path: path.join(shotDir, "05-component-client.png") });
      await tid("dialog-apply").click();
    });

    await step("dragging both blocks and linking them gives 0 errors", async () => {
      const canvas = await tid("canvas").boundingBox();
      await tid("palette-model-Client").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.42, y: 70 } });
      await tid("node-client").waitFor({ timeout: 5000 });
      await tid("palette-model-Server").dragTo(tid("canvas"), { targetPosition: { x: canvas.width * 0.80, y: 70 } });
      await tid("node-server").waitFor({ timeout: 5000 });
      await connect("client", "port", "server", "port");
      await waitEdges(5);
      await connect("client", "port_2", "server", "port_2");
      await waitEdges(6);
      await waitCount("count-errors", 0, "0 errors once the new blocks are linked");
      expect((await tid("edge-label-c_client_server").getAttribute("data-style")) === "request_reply", "the request/reply link is drawn as such");
      expect((await tid("edge-label-c_client_server_2").getAttribute("data-style")) === "operations", "the operations link is drawn as such");
      await tid("auto-layout").click();
      await settle();
      await shot("06-linked.png");
    });

    await step("renaming an operation in the Types tab carries the handler of the serving component", async () => {
      await tid("tab-types").click();
      const opField = tid(`operation-${names.ops}-operation`).locator('[aria-label="operation id"]');
      await opField.fill("status");
      await opField.press("Enter");
      await waitCount("count-errors", 0, "0 errors after renaming the operation");
      const json = await modelJson();
      const server = json.components.find((c) => c.id === "Server");
      const handlers = server.implementations[0].handlers.map((h) => h.port);
      expect(handlers.includes("port_2_status") && !handlers.includes("port_2_operation"), `Server handlers should follow the rename, got ${JSON.stringify(handlers)}`);
      await tid("tab-components").click();
    });

    await step("the Inspector edits string, struct and sequence values of an instance", async () => {
      await tid("node-server").click({ position: { x: 60, y: 14 } });
      await tid("inspector-instance").waitFor();
      await tid(`prop-input-${names.label}`).fill("north");
      await tid(`prop-input-${names.label}`).press("Enter");
      await tid(`prop-input-${names.hops}`).fill("4, 5");
      await tid(`prop-input-${names.hops}`).press("Enter");
      const field = tid(`prop-input-${names.shape}-field_2`);
      await field.fill("7");
      await field.press("Enter");
      // A struct is edited in a full-width form: the field names stay readable.
      const nameBox = await tid(`prop-input-${names.shape}`).locator(".struct-field > span.mono").first().boundingBox();
      expect(nameBox && nameBox.width >= 50, `struct field names are too narrow (${nameBox && nameBox.width}px)`);
      await tid(`prop-input-${names.rate}`).fill("5000");
      await page.locator(".field-error").first().waitFor({ timeout: 5000 });
      await page.keyboard.press("Escape");
      await waitCount("count-errors", 0, "0 errors after the instance values");
      await tid(`prop-${names.shape}`).scrollIntoViewIfNeeded();
      await settle();
      await shot("07-inspector-values.png");
      await tid("btn-save").click();
      await waitAttr("dirty-indicator", "data-dirty", "false");
    });

    await step("a board deployment cannot be run from here, and says why", async () => {
      await tid("deployment-select").selectOption("zcu102");
      await tid("illustrative-banner").waitFor();
      for (const id of ["btn-run", "btn-test"]) {
        expect(await tid(id).isDisabled(), `${id} must be disabled for a target board`);
        expect((await tid(id).getAttribute("title")).includes("nothing runs on a board from here"), `${id} tooltip`);
      }
      await tid("btn-run").hover({ force: true });
      await settle();
      await shot("08-board-cannot-run.png");
      await tid("deployment-select").selectOption("host_linux");
      expect(!(await tid("btn-run").isDisabled()), "Run is available on the host simulator");
    });

    const caps = (await session()).capabilities;
    if (caps.build && caps.run && caps.test) {
      await step("Generate, Build, Test and Run: the template traffic and a passing test", async () => {
        for (const id of ["btn-generate", "btn-build", "btn-test", "btn-run"]) {
          await tid(id).click();
          await waitAttr(id, "data-state", "done", JOB_TIMEOUT).catch(async (err) => {
            await tid("bottom-tab-output").click();
            throw new Error(`${err.message}: ${(await tid("output-panel").innerText()).slice(0, 600)}`);
          });
          await idle();
        }
        const counters = (await tid("edge-counters-c_app_mac").innerText()).trim();
        expect(/^2000\s*→\s*2000/.test(counters), `c_app_mac should carry 2000 PDUs, got '${counters}'`);
        await tid("edge-counters-c_client_server").waitFor({ timeout: 5000 });
        await tid("bottom-tab-output").click();
        expect((await tid("test-verdict").first().innerText()).includes("PASS"), "wf test verdict");
        const output = await tid("output-panel").innerText();
        expect(!output.includes("[object Object]"), "struct values must be shown as values, not [object Object]");
        expect(/\{field=0, field_2=7\}/.test(output), "the struct value of server is shown field by field");
        await page.locator(".react-flow__pane").click({ position: { x: 20, y: 20 } });
        await tid("fit-view").click();
        await settle();
        await shot("09-run-results.png");
      });
    } else {
      skipped.push("generate/build/test/run of the new waveform (wf build, wf run or wf test is not available)");
    }

    // ------------------------------------------------------------------ B: the SCA showcase template
    page = await context.newPage();
    watch(page);
    await step("the SCA showcase opens with a first layout where no link runs over a block", async () => {
      await page.goto(urlB, { waitUntil: "load" });
      await tid("template-gallery").waitFor({ timeout: 15000 });
      await Promise.all([page.waitForEvent("load", { timeout: 20000 }), tid("template-create-sca_showcase").click()]);
      await tid("node-modem").waitFor({ timeout: 15000 });
      await waitEdges(4);
      await waitCount("count-errors", 0, "0 errors in the showcase");
      await settle();
      const boxes = await nodes().evaluateAll((els) => els.map((el) => {
        const r = el.getBoundingClientRect();
        return { id: el.dataset.id, x: r.x, y: r.y, w: r.width, h: r.height };
      }));
      const labels = await page.locator(".edge-label").evaluateAll((els) => els.map((el) => {
        const r = el.getBoundingClientRect();
        return { id: el.dataset.testid, x: r.x, y: r.y, w: r.width, h: r.height };
      }));
      for (const label of labels) {
        for (const box of boxes) {
          const apart = label.x + label.w <= box.x || box.x + box.w <= label.x || label.y + label.h <= box.y || box.y + box.h <= label.y;
          expect(apart, `${label.id} lies over block ${box.id}`);
        }
      }
    });

    await step("struct, sequence and string values in the Inspector", async () => {
      await tid("node-modem").click({ position: { x: 60, y: 14 } });
      await tid("inspector-instance").waitFor();
      expect((await tid("prop-input-waveform_name").inputValue()) === "SHOWCASE-1", "string override");
      expect((await tid("prop-input-hop_set").inputValue()).startsWith("433050, 433450"), "sequence override");
      expect(await tid("prop-input-framing-crc").isVisible(), "struct field editor");
      await tid("prop-framing").scrollIntoViewIfNeeded();
      await settle();
      await shot("10-showcase-inspector.png");
    });

    const capsB = (await session()).capabilities;
    if (capsB.build && capsB.run && capsB.test) {
      await step("Run all on the showcase: request/reply and operations links carry calls and replies", async () => {
        await tid("btn-run-all").click();
        await waitAttr("btn-run", "data-state", "done", JOB_TIMEOUT);
        await idle();
        for (const id of ["c_radio", "c_mgmt", "c_tx", "c_rx"]) {
          const text = (await tid(`edge-counters-${id}`).innerText()).trim();
          expect(/^[1-9]\d*\s*→\s*[1-9]\d*/.test(text) && text.includes("drop 0"), `${id} should carry traffic, got '${text}'`);
        }
        await tid("bottom-tab-output").click();
        expect((await tid("test-verdict").first().innerText()).includes("PASS"), "wf test verdict of the showcase");
        expect(!(await tid("output-panel").innerText()).includes("[object Object]"), "no [object Object] in the showcase report");
        await page.locator(".react-flow__pane").click({ position: { x: 20, y: 20 } });
        await tid("fit-view").click();
        await settle();
        await shot("11-showcase-run.png");
      });
    } else {
      skipped.push("run all of the SCA showcase (wf build, wf run or wf test is not available)");
    }

    await step("no console errors", async () => {
      expect(consoleErrors.length === 0, `console errors: ${JSON.stringify(consoleErrors.slice(0, 5))}`);
    });

    process.stdout.write(JSON.stringify({ ok: true, steps, skipped, console_errors: consoleErrors, names }) + "\n");
    await browser.close();
    process.exit(0);
  } catch (err) {
    try { await page.screenshot({ path: path.join(shotDir, "failure.png") }); } catch (_ignored) { /* the page may be gone */ }
    process.stdout.write(JSON.stringify({ ok: false, steps, skipped, names, failure: `after '${steps[steps.length - 1] ?? "start"}': ${err.message}`, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(1);
  }
}

main();
