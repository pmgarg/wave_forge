// XCVR2 hook: the interface style `stream` in WaveForge Studio, in a real browser.
//
//   node browser_stream.cjs <url>
//
// Driven by tests/studio/test_studio_stream.py. The service was started on a copy of
// tests/native/fixtures/stream/model.json (a radio streams RxIq to a sink; Ctl goes back on CtlPush)
// and serves a build of the current studio/src.
//   canvas: the stream link is drawn as a stream with its sample type, block size and rate;
//   Types tab: the stream's fields, the generated message, a refused block size, an accepted one;
//   CtlPush turned into a stream: its handler stays, the last message can be removed, 0 errors;
//   Save (the test then reads the file: the streams and no message).
// Prints one JSON object on stdout: {"ok": bool, "steps": [...], "failure": "...", "console_errors": [...]}.
// Exit code 0 on success, 1 on a failed expectation, 3 when Playwright or Chromium is unavailable.
"use strict";

let chromium;
try {
  ({ chromium } = require("playwright"));
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, unavailable: true, failure: `playwright is not installed: ${err.message}` }) + "\n");
  process.exit(3);
}

const [url] = process.argv.slice(2);
if (!url) {
  process.stderr.write("usage: node browser_stream.cjs <url>\n");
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
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  page.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });
  page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
  page.on("response", (response) => {
    if (response.status() >= 400) consoleErrors.push(`HTTP ${response.status()} ${response.request().method()} ${response.url()}`);
  });

  const step = async (name, fn) => { await fn(); steps.push(name); };
  const tid = (id) => page.locator(`[data-testid="${id}"]`);
  const waitCount = (id, value, what) => page.waitForFunction(
    ([testId, expected]) => Number(document.querySelector(`[data-testid="${testId}"]`)?.textContent.trim()) === expected,
    [id, value], { timeout: 30000 },
  ).catch(async () => {
    const rows = await page.locator('[data-testid="diagnostic"]').allInnerTexts();
    throw new Error(`waiting for ${what}; diagnostics: ${JSON.stringify(rows.slice(0, 4))}`);
  });
  const modelJson = async () => {
    await tid("bottom-tab-json").click();
    const json = JSON.parse(await tid("model-json").innerText());
    await tid("bottom-tab-diagnostics").click();
    return json;
  };
  const commit = async (locator, text) => {
    await locator.click();
    await locator.fill(text);
    await locator.press("Enter");
  };

  try {
    await step("the stream link is drawn as a stream with its samples and rate", async () => {
      await page.goto(url, { waitUntil: "load" });
      await tid("node-radio").waitFor({ timeout: 15000 });
      await waitCount("count-errors", 0, "0 errors in the stream model");
      const label = tid("edge-label-c_iq");
      expect((await label.getAttribute("data-style")) === "stream", "the c_iq link should carry data-style=stream");
      const text = await label.innerText();
      expect(/stream/.test(text) && /ci16/.test(text) && /1\.92 MHz/.test(text), `the c_iq label should name the stream, got ${JSON.stringify(text)}`);
    });

    await step("Types tab: the stream's sample type, block size, rate and generated message", async () => {
      await tid("tab-types").click();
      await tid("types-panel").waitFor();
      expect((await tid("interface-style-RxIq").inputValue()) === "stream", "RxIq is a stream");
      const offered = await tid("interface-style-CtlPush").locator("option").evaluateAll((els) => els.map((el) => el.value));
      expect(offered.includes("stream"), `the style picker should offer stream, got ${JSON.stringify(offered)}`);
      expect((await tid("interface-sample-type-RxIq").inputValue()) === "ci16", "sample type ci16");
      expect((await tid("interface-block-samples-RxIq").inputValue()) === "64", "64 samples per block");
      expect((await tid("interface-rate-RxIq").inputValue()) === "1920000", "rate 1920000 Hz");
      expect((await tid("interface-stream-message-RxIq").innerText()).includes("RxIqBlock"), "the generated message is named");
    });

    await step("a block size outside 1..32767 is refused with a message; 128 is taken", async () => {
      const block = tid("interface-block-samples-RxIq");
      await block.click();
      await block.fill("40000");
      const error = page.locator(".field-error[role=alert]");
      await error.waitFor({ timeout: 5000 });
      expect((await error.innerText()).includes("1..32767"), "the refusal names the allowed range");
      await block.press("Enter");
      expect((await block.inputValue()) === "64", "a refused value is not kept");
      await commit(block, "128");
      await tid("interface-sample-type-RxIq").selectOption("cf32");
      const model = await modelJson();
      const rx = model.interfaces.find((i) => i.id === "RxIq");
      expect(rx.block_samples === 128 && rx.sample_type === "cf32", `RxIq should be cf32 x128, got ${JSON.stringify(rx)}`);
      await waitCount("count-errors", 0, "0 errors after editing the stream");
    });

    await step("CtlPush becomes a stream; its handler stays; the last message can then be removed", async () => {
      await tid("interface-style-CtlPush").selectOption("stream");
      await tid("interface-sample-type-CtlPush").waitFor({ timeout: 5000 });
      const remove = tid("message-Ctl").locator('button[title="remove message"]');
      await remove.waitFor({ timeout: 5000 });
      expect(!(await remove.isDisabled()), "with only streams the last message can be removed");
      await remove.click();
      const model = await modelJson();
      expect(model.messages.length === 0, "no message is left");
      const radio = model.components.find((c) => c.id === "Radio");
      expect(radio.implementations[0].handlers.some((h) => h.port === "ctl"), "the handler of the ctl port stays");
      await waitCount("count-errors", 0, "0 errors with only streams");
    });

    await step("Save writes the streams and no message", async () => {
      await tid("btn-save").click();
      await page.waitForFunction(() => document.querySelector('[data-testid="dirty-indicator"]')?.getAttribute("data-dirty") === "false",
        null, { timeout: 15000 }).catch(() => { throw new Error("the model should be saved"); });
    });
  } catch (err) {
    process.stdout.write(JSON.stringify({ ok: false, steps, failure: err.message, console_errors: consoleErrors }) + "\n");
    await browser.close();
    process.exit(1);
  }
  await browser.close();
  process.stdout.write(JSON.stringify({ ok: true, steps, console_errors: consoleErrors }) + "\n");
}

main();
