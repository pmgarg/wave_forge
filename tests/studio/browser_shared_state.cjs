// The A-CODE-11 acknowledgement in the Proposals panel, in a real browser.
//
//   node browser_shared_state.cjs <base url> <proposal id> <screenshot path>
//
// Driven by tests/studio/test_studio_shared_state.py: the service holds the reference waveform with its user
// code and one pending proposal that moves the MAC's from_app handler to a context of its own.
// Prints one JSON object: {"ok": bool, "failure": "...", "console_errors": [...]}; exit 3 when unavailable.
"use strict";

let chromium;
try {
  ({ chromium } = require("playwright"));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, unavailable: true, failure: `playwright is not installed: ${err.message}` }) + "\n");
  process.exit(3);
}

const [baseUrl, proposalId, shotPath] = process.argv.slice(2);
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
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })).newPage();
  page.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });
  page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  try {
    await page.goto(baseUrl, { waitUntil: "load" });
    await tid("node-mac").waitFor({ timeout: 15000 });
    await tid("bottom-tab-proposals").click();
    await tid("proposals-panel").waitFor({ timeout: 10000 });
    await page.locator(`[data-testid="proposal-item"]:has-text("${proposalId}")`).click();
    await tid("proposal-shared-state").waitFor({ timeout: 10000 });
    const warning = await tid("proposal-shared-state").innerText();
    expect(warning.includes("Warning") && warning.includes("A-CODE-11"), `the warning and the shared state are shown, got: ${warning.slice(0, 300)}`);
    expect(await tid("proposal-apply").isDisabled(), "Apply is disabled until the box is ticked");
    expect((await tid("proposal-apply").getAttribute("title")).includes("Tick the box"), "the Apply tooltip says why");
    // Drag the bottom panel up so the warning is in the screenshot.
    const handle = await page.locator(".resize-handle").boundingBox();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2, handle.y - 300, { steps: 6 });
    await page.mouse.up();
    await tid("proposal-accept-shared").check();
    await tid("proposal-shared-state").scrollIntoViewIfNeeded();
    await page.waitForTimeout(500);
    if (shotPath) await page.screenshot({ path: shotPath });
    expect(!(await tid("proposal-apply").isDisabled()), "Apply is enabled once the box is ticked");
    await tid("proposal-apply").click();
    await page.waitForFunction(async () => {
      const body = await (await fetch("/api/session")).json();
      const mac = body.model.components.find((c) => c.id === "MacScheduler");
      return mac.implementations.find((i) => i.id === "linux_c").handlers.some((h) => h.port === "from_app" && h.context === "from_app_ctx");
    }, null, { timeout: 20000, polling: 500 });
    expect(consoleErrors.length === 0, `console errors: ${JSON.stringify(consoleErrors.slice(0, 5))}`);
    process.stdout.write(JSON.stringify({ ok: true, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(0);
  } catch (err) {
    process.stdout.write(JSON.stringify({ ok: false, failure: err.message, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(1);
  }
}

main();
