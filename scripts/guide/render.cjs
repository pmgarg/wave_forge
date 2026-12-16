// Rendering jobs of the illustrated guide in headless Chromium (Node Playwright).
//
//   node render.cjs JOBS.json
//
// JOBS.json: {"images": [{"url", "out", "selector"?, "width", "height", "scale"}],
//             "pdf": {"url", "out", "header", "footer"}?}
// An image job opens the URL at the given viewport and device scale and screenshots the selector (or the
// page). The PDF job prints the URL on A4 with a header and a footer that carries the page number.
"use strict";

const fs = require("node:fs");
const { chromium } = require("playwright");

async function main() {
  const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const browser = await chromium.launch();
  try {
    for (const job of jobs.images || []) {
      const context = await browser.newContext({ viewport: { width: job.width || 1100, height: job.height || 800 }, deviceScaleFactor: job.scale || 2 });
      const page = await context.newPage();
      await page.goto(job.url, { waitUntil: "load" });
      if (job.selector) await page.locator(job.selector).first().screenshot({ path: job.out });
      else await page.screenshot({ path: job.out, fullPage: true });
      await context.close();
    }
    if (jobs.pdf) {
      const page = await browser.newPage();
      await page.goto(jobs.pdf.url, { waitUntil: "networkidle" });
      await page.pdf({
        path: jobs.pdf.out, format: "A4", printBackground: true, displayHeaderFooter: true,
        margin: { top: "18mm", bottom: "18mm", left: "16mm", right: "16mm" },
        headerTemplate: jobs.pdf.header, footerTemplate: jobs.pdf.footer,
      });
    }
  } finally {
    await browser.close();
  }
}

main().catch((err) => { process.stderr.write(`render: ${err.stack || err}\n`); process.exit(1); });
