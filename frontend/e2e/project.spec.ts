import { expect, test } from "@playwright/test";

const PRODUCER_KEY = process.env.P24_PRODUCER_KEY ?? "";
test.skip(!PRODUCER_KEY, "Set P24_PRODUCER_KEY (from the local .env) to run the browser smoke test");

test("connects, emits an event, watches the flow, and reads the knowledge base", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("API key").fill(PRODUCER_KEY);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("img", { name: /Event flow/ })).toBeVisible();
  await page.getByRole("button", { name: "Emit event" }).click();
  await expect(page.getByRole("status").filter({ hasText: "written to the outbox" })).toBeVisible();
  await expect(page.getByText("Customer placed a paid order").first()).toBeVisible();

  await page.getByRole("button", { name: "Check My Understanding" }).click();
  await expect(page.getByRole("heading", { name: "Check My Understanding" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Check all 7 answers" })).toBeDisabled();
});

test("knowledge base menu is in the specified order", async ({ page }) => {
  await page.goto("/");
  const labels = await page.locator("nav[aria-label='Main navigation'] .nav-item").allTextContents();
  const order = ["About this Project", "Code Explained", "Tools & Frameworks", "Term Glossary", "API Explorer"];
  const positions = order.map((label) => labels.findIndex((text) => text.includes(label)));
  expect(positions.every((index) => index >= 0)).toBe(true);
  expect([...positions].sort((a, b) => a - b)).toEqual(positions);
});
