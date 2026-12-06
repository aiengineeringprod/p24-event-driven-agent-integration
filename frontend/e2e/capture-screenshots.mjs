// Captures the running app into docs/screenshots/. Run with node, not npx:
//   node e2e/capture-screenshots.mjs
// Needs P24_PRODUCER_KEY and P24_OPERATOR_KEY in the environment (from the local .env, never committed).
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, expect } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));
const out = process.env.P24_SCREENSHOT_DIR || resolve(here, "..", "..", "docs", "screenshots");
const base = process.env.P24_BASE_URL || "http://127.0.0.1:5224";
const producerKey = process.env.P24_PRODUCER_KEY;
const operatorKey = process.env.P24_OPERATOR_KEY;
if (!producerKey || !operatorKey) throw new Error("Set P24_PRODUCER_KEY and P24_OPERATOR_KEY");
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const shots = [];
const shoot = async (page, name) => {
  await page.screenshot({ path: resolve(out, name), fullPage: false });
  shots.push(name);
};
const connect = async (page, key) => {
  await page.goto(base);
  await page.getByLabel("API key").fill(key);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByLabel("API key")).toHaveCount(0);
  if (key === operatorKey) {
    await expect(page.getByRole("heading", { name: "Dead Letters", exact: true })).toBeVisible();
  } else {
    await page.getByRole("img", { name: /Event flow/ }).waitFor();
  }
};
const go = async (page, label) => {
  await page.locator(".nav-item", { hasText: label }).first().click();
};

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce" });
  const page = await context.newPage();
  const emit = async () => {
    const pending = page.waitForResponse((response) =>
      response.request().method() === "POST" && new URL(response.url()).pathname === "/api/v1/events");
    await page.getByRole("button", { name: "Emit event" }).click();
    const response = await pending;
    expect(response.status()).toBe(202);
    const event = await response.json();
    await expect(page.getByRole("status").filter({ hasText: event.event_id.slice(0, 8) }))
      .toContainText("written to the outbox");
    return event;
  };
  const read = async (path) => {
    const response = await context.request.get(`${base}/api/v1/${path}`, {
      headers: { "X-API-Key": operatorKey },
    });
    if (!response.ok()) throw new Error(`Pipeline evidence request failed: HTTP ${response.status()}`);
    return response.json();
  };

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
    await emit();
  }
  await page.getByLabel("Event type").selectOption("order.created");
  await page.getByLabel("Purpose").fill("Transient outage, retried with backoff");
  await page.getByLabel("Correlation ID").fill("fault-transient-01");
  await page.getByLabel("Fault injection").selectOption("transient");
  const transient = await emit();
  await page.getByLabel("Fault injection").selectOption("poison");
  await page.getByLabel("Purpose").fill("Poison payload, must reach the DLQ");
  await page.getByLabel("Correlation ID").fill("fault-poison-0001");
  const poison = await emit();
  await expect.poll(async () => {
    const [effects, dead, deliveries] = await Promise.all([
      read("effects?limit=20"), read("dlq"), read("delivery-log?limit=40"),
    ]);
    return {
      applied: effects.some((row) => row.event_id === transient.event_id),
      retried: deliveries.some((row) => row.event_id === transient.event_id && row.attempt >= 2),
      dead: dead.some((row) => row.event_id === poison.event_id && row.state === "dead"),
    };
  }, { timeout: 30000 }).toEqual({ applied: true, retried: true, dead: true });
  await expect(page.locator(".stat-card").filter({ hasText: "DEAD LETTERS" }).locator("strong")).not.toHaveText("00");
  await shoot(page, "02-event-flow.png");
  await page.getByRole("button", { name: "Disconnect" }).click();

  // Operator: inspect and replay dead letters.
  await connect(page, operatorKey);
  await go(page, "Dead Letters");
  const poisonCard = page.locator(".hit-card").filter({ hasText: poison.event_id.slice(0, 8) });
  await expect(poisonCard).toBeVisible();
  await shoot(page, "03-dead-letters.png");
  await poisonCard.getByRole("button", { name: "Replay this message" }).click();
  await expect(page.getByRole("status")).toContainText("Replayed 1 message");
  await go(page, "Delivery Log");
  await shoot(page, "04-delivery-log.png");
  await go(page, "Event Flow");
  const pendingTick = page.waitForResponse((response) =>
    response.request().method() === "POST" && new URL(response.url()).pathname === "/api/v1/pipeline/tick");
  await page.getByRole("button", { name: "Run one pass now" }).click();
  expect((await pendingTick).ok()).toBe(true);
  await expect(page.locator(".muted[role='status']")).toBeVisible();
  await expect(page.locator(".muted[role='status']")).not.toContainText("No pass has run yet");
  await shoot(page, "05-operator-tick.png");
  await page.getByRole("button", { name: "Disconnect" }).click();

  // Knowledge Base, in menu order, then the quiz.
  await connect(page, producerKey);
  await go(page, "About this Project");
  await shoot(page, "06-kb-about.png");
  await go(page, "Code Explained");
  await expect(page.locator(".source-code")).toContainText("def ");
  await shoot(page, "07-kb-code-explained.png");
  await go(page, "Tools & Frameworks");
  await shoot(page, "08-kb-tools.png");
  await go(page, "Term Glossary");
  await shoot(page, "09-kb-glossary.png");
  await go(page, "API Explorer");
  await expect(page.locator(".api-row").first()).toBeVisible();
  await shoot(page, "10-kb-api-explorer.png");
  await go(page, "Check My Understanding");
  await shoot(page, "11-check-my-understanding.png");
  await context.close();

  // Phone width: no horizontal scroll expected.
  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
  const phone = await mobile.newPage();
  await connect(phone, producerKey);
  const overflow = await phone.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await shoot(phone, "12-mobile-event-flow.png");
  console.log(JSON.stringify({ phoneHorizontalOverflowPx: overflow }));
  await mobile.close();
} finally {
  await browser.close();
}
console.log(`captured ${shots.length} screenshots into docs/screenshots/`);
