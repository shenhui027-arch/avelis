import { expect, test } from "@playwright/test";

import { assertCleanRuntime, fastLogin, jsonOk, setThemeAndLang, trackPageErrors } from "./m2-helpers";

test("saved ask threads use the same interactive answer surface and can read older replies", async ({ page }) => {
  const errors = trackPageErrors(page);
  await setThemeAndLang(page);
  await fastLogin(page);
  const response = await page.request.get("/api/analysis/runs/e2e-a2ui-composition");
  expect(response.ok()).toBe(true);
  const { answer } = await response.json();
  const thread = "e2e-ask-thread-layout";
  await page.route(`**/api/ask/threads/${thread}`, route => jsonOk(route, {
    id: thread, title: answer.question, status: "active",
    answers: [
      answer,
      { ...answer, id: "legacy", a2ui: null },
      { ...answer, id: "malformed", a2ui: [{ version: "1.0", createSurface: {} }] },
      { ...answer, id: "denied", status: "denied", result: {}, sql: null, message: "无权查看该指标" },
    ],
  }));
  await page.goto(`/ask/${thread}`);
  const cards = page.locator("article.av-answer");
  await expect(cards).toHaveCount(4);
  const surface = cards.nth(0).locator('[data-a2ui-surface="ask-result"]');
  await expect(surface.locator('[data-a2ui-component="ResultRanking"]')).toBeVisible();
  await expect(surface.getByRole("button", { name: "固定到看板" })).toBeVisible();
  for (const index of [1, 2]) {
    await expect(cards.nth(index).locator("[data-a2ui-surface]")).toHaveCount(0);
    await expect(cards.nth(index).getByRole("button", { name: "深入分析" })).toBeVisible();
    await expect(cards.nth(index).getByRole("button", { name: "固定到看板" })).toBeVisible();
  }
  await expect(cards.nth(3)).toContainText("无权查看该指标");
  await expect(cards.nth(3).locator("[data-a2ui-surface]")).toHaveCount(0);
  await expect(cards.nth(3).getByRole("button", { name: "固定到看板" })).toHaveCount(0);
  await assertCleanRuntime(page, errors);
});
