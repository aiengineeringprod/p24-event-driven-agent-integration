import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const PRODUCER_KEY = process.env.P24_PRODUCER_KEY ?? "";

test.afterAll(() => {
  execFileSync("node", [fileURLToPath(new URL("./capture-screenshots.mjs", import.meta.url))],
    { timeout: 120000 });
});

test("connects, emits an event, watches the flow, and reads the knowledge base", async ({ page }) => {
  if (!PRODUCER_KEY) throw new Error("P24_PRODUCER_KEY is required for end-to-end testing");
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
  const questions = page.locator("article.question");
  await expect(questions).toHaveCount(7);
  for (let index = 0; index < 7; index += 1) {
    await questions.nth(index).getByRole("button").first().click();
  }
  await page.getByRole("button", { name: "Check all 7 answers" }).click();
  await expect(page.locator(".quiz-score[role='status']")).toContainText("/ 7 correct");
});

test("knowledge base menu is in the specified order", async ({ page }) => {
  await page.goto("/");
  const labels = await page.locator(".sidebar .nav-item").allTextContents();
  const order = ["About this Project", "From the Book", "Code Explained", "Tools & Frameworks", "Term Glossary", "API Explorer"];
  const positions = order.map((label) => labels.findIndex((text) => text.includes(label)));
  expect(positions.every((index) => index >= 0)).toBe(true);
  expect([...positions].sort((a, b) => a - b)).toEqual(positions);
  expect(labels[labels.length - 1].trim()).toBe("Check My Understanding");
});
