import { expect, test } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

test("show_ui selection shares one member across chart, ranking and table and rechecks a daily trend", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.goto("/analysis/runs/e2e-a2ui-report");
  const surface = page.locator('[data-a2ui-surface="analysis-ui-1"]');
  const actions = page.getByRole("group", { name: "选中维度" });
  const requests: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && /\/api\/(ask|analysis)\b/.test(request.url())) requests.push(new URL(request.url()).pathname);
  });
  const chart = surface.locator('[data-a2ui-component="DatasetChart"] canvas');
  await expect(chart).toBeVisible();
  const width = await chart.evaluate(el => el.clientWidth);
  // First clockwise sector of the sales pie, away from the label and legend.
  await chart.click({ position: { x: width * (width >= 560 ? 0.33 : 0.5) + 42, y: 108 } });
  await expect(actions).toContainText("华南");
  await expect(actions).toContainText("375元");
  const row = surface.locator('[data-a2ui-component="DatasetTable"]');
  const ranking = surface.locator('[data-a2ui-component="DatasetRanking"]');
  await expect(row.getByRole("button", { name: "华南", pressed: true })).toBeVisible();
  await expect(ranking.getByRole("button", { name: "华南", pressed: true })).toBeVisible();
  await actions.getByRole("button", { name: "依据" }).click();
  await expect(page.locator(".av-member-details .av-answer-basis")).toContainText("demo.public.sales");
  const trend = page.waitForResponse(res => res.url().endsWith("/api/ask/drill"));
  await actions.getByRole("button", { name: "按日趋势" }).click();
  const response = await trend;
  expect(response.status()).toBe(200);
  const daily = await response.json();
  expect(daily.evidence.selection).toMatchObject({
    run_id: "e2e-a2ui-report", step_seq: 1, value: "华南", dimension: "region",
  });
  expect(daily.intent).toMatchObject({ start_date: "2026-12-01", end_date: "2026-12-03", time_grain: "day" });
  // This warehouse has a newer sale. Keep the saved 150 alongside the rechecked 160.
  expect(daily.result.rows).toEqual([["2026-12-02", 160]]);
  await expect(page.getByRole("heading", { name: /华南.*按日趋势/ })).toBeVisible();
  await expect(row).toContainText("150");
  await ranking.getByRole("button", { name: "华东" }).press("Enter");
  await expect(actions).toContainText("华东");
  await expect(page.getByRole("heading", { name: /华南.*按日趋势/ })).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 840 });
  const north = row.getByRole("button", { name: "华北" });
  await north.press("Space");
  await expect(actions).toContainText("华北");
  expect(await actions.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  await actions.getByRole("button", { name: "清除" }).press("Escape");
  await expect(actions).toHaveCount(0);
  await expect(north).toBeFocused();
  expect(requests).toEqual(["/api/ask/selection", "/api/ask/drill", "/api/ask/selection", "/api/ask/selection"]);
});

test("late selections cannot replace newer ones and revocation hides the source", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.goto("/analysis/runs/e2e-a2ui-lookup-cards");
  const ranking = page.locator('[data-a2ui-component="DatasetRanking"]');
  const actions = page.getByRole("group", { name: "选中维度" });
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let started!: () => void;
  const first = new Promise<void>(resolve => { started = resolve; });
  await page.route("**/api/ask/selection", async route => {
    const response = await route.fetch();
    started();
    await held;
    await route.fulfill({ response });
  }, { times: 1 });
  await ranking.getByRole("button", { name: "华南" }).click();
  await first;
  await ranking.getByRole("button", { name: "华东" }).click();
  await expect(actions).toContainText("华东");
  release();
  await expect(ranking.getByRole("button", { name: "华东", pressed: true })).toBeVisible();
  await page.route("**/api/ask/drill", route => route.fulfill({ status: 404, json: { detail: "denied" } }));
  await actions.getByRole("button", { name: "按日趋势" }).click();
  await expect(page.locator(".av-tool-surface")).toContainText("没有访问权限");
  await expect(page.locator(".av-tool-surface")).not.toContainText("375");
  await expect(actions).toHaveCount(0);
  await expect(ranking).toHaveCount(0);
});
