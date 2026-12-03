// Captures the running app into docs/screenshots/. Run with node, not npx:
//   node e2e/capture-screenshots.mjs
// Needs P24_PRODUCER_KEY and P24_OPERATOR_KEY in the environment (from the local .env, never committed).
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));
const out = resolve(here, "..", "..", "docs", "screenshots");
const base = process.env.P24_BASE_URL || "http://127.0.0.1:5224";
const producerKey = process.env.P24_PRODUCER_KEY;
const operatorKey = process.env.P24_OPERATOR_KEY;
if (!producerKey || !operatorKey) throw new Error("Set P24_PRODUCER_KEY and P24_OPERATOR_KEY");
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const shots = [];
const shoot = async (page, name) => {
  await page.waitForTimeout(400);
  await page.screenshot({ path: resolve(out, name), fullPage: false });
  shots.push(name);
};
const connect = async (page, key) => {
  await page.goto(base);
  await page.getByLabel("API key").fill(key);
  await page.getByRole("button", { name: "Connect" }).click();
  await page.getByRole("img", { name: /Event flow/ }).waitFor();
};
const go = async (page, label) => {
  await page.locator(".nav-item", { hasText: label }).first().click();
  await page.waitForTimeout(300);
};

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce" });
  const page = await context.newPage();

  await page.goto(base);
  await shoot(page, "01-connect.png");

  // Producer: emit a mix of events, including one transient and one poison fault.
  await connect(page, producerKey);
  const samples = [
    { type: "order.created", purpose: "Customer placed a paid order", corr: "checkout-7f3a9c21" },
    { type: "order.created", purpose: "Second paid order in the same batch", corr: "checkout-7f3a9c22" },
    { type: "payment.failed", purpose: "Card declined, dunning starts", corr: "payment-retry-0001" },
    { type: "inventory.low", purpose: "Stock below threshold for SKU-100", corr: "stock-check-0001" },
  ];
  for (const sample of samples) {
    await page.getByLabel("Event type").selectOption(sample.type);
    await page.getByLabel("Purpose").fill(sample.purpose);
    await page.getByLabel("Correlation ID").fill(sample.corr);
    await page.getByRole("button", { name: "Emit event" }).click();
    await page.getByRole("status").filter({ hasText: "written to the outbox" }).waitFor();
  }
  await page.getByLabel("Event type").selectOption("order.created");
  await page.getByLabel("Purpose").fill("Transient outage, retried with backoff");
  await page.getByLabel("Correlation ID").fill("fault-transient-01");
  await page.getByLabel("Fault injection").selectOption("transient");
  await page.getByRole("button", { name: "Emit event" }).click();
  await page.getByLabel("Fault injection").selectOption("poison");
  await page.getByLabel("Purpose").fill("Poison payload, must reach the DLQ");
  await page.getByLabel("Correlation ID").fill("fault-poison-0001");
  await page.getByRole("button", { name: "Emit event" }).click();
  await page.waitForTimeout(3500); // background pass runs each second; the retry is due after 1s
  await shoot(page, "02-event-flow.png");
  await page.getByRole("button", { name: "Disconnect" }).click();

  // Operator: inspect and replay dead letters.
  await connect(page, operatorKey);
  await go(page, "Dead Letters");
  await shoot(page, "03-dead-letters.png");
  await go(page, "Delivery Log");
  await shoot(page, "04-delivery-log.png");
  await go(page, "Event Flow");
  await page.getByRole("button", { name: "Run one pass now" }).click();
  await shoot(page, "05-operator-tick.png");
  await page.getByRole("button", { name: "Disconnect" }).click();

  // Knowledge Base, in menu order, then the quiz.
  await connect(page, producerKey);
  await go(page, "About this Project");
  await shoot(page, "06-kb-about.png");
  await go(page, "Code Explained");
  await shoot(page, "07-kb-code-explained.png");
  await go(page, "Tools & Frameworks");
  await shoot(page, "08-kb-tools.png");
  await go(page, "Term Glossary");
  await shoot(page, "09-kb-glossary.png");
  await go(page, "API Explorer");
  await page.waitForTimeout(800);
  await shoot(page, "10-kb-api-explorer.png");
  await go(page, "Check My Understanding");
  await shoot(page, "11-check-my-understanding.png");
  await context.close();

  // Phone width: no horizontal scroll expected.
  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
  const phone = await mobile.newPage();
  await connect(phone, producerKey);
  const overflow = await phone.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  await shoot(phone, "12-mobile-event-flow.png");
  console.log(JSON.stringify({ phoneHorizontalOverflowPx: overflow }));
  await mobile.close();
} finally {
  await browser.close();
}
console.log(`captured ${shots.length} screenshots into docs/screenshots/`);
