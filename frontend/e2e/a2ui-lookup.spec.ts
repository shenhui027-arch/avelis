import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

import { assertCleanRuntime, fastLogin, jsonOk, setThemeAndLang, trackPageErrors } from "./m2-helpers";

const lookupPath = "/analysis/runs/e2e-a2ui-lookup";
const a2uiSurface = '[data-a2ui-surface="ask-result"]';

function isRunApi(url: URL) {
  return url.pathname === `/api${lookupPath}`;
}

async function visitLookup(page: Page, path = lookupPath) {
  const response = page.waitForResponse((res) => new URL(res.url()).pathname === `/api${path}`);
  await page.goto(path);
  const run = await response;
  expect(run.ok()).toBe(true);
  return (await run.json()).answer;
}

test("A2UI renders a saved sales trend and keeps data and actions usable at 390px", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await setThemeAndLang(page);
  await fastLogin(page);

  const answer = await visitLookup(page);
  expect(answer.result.rows).toEqual([["2026-12-01", 120], ["2026-12-02", 150], ["2026-12-03", 95]]);
  expect(answer.a2ui[0]).toMatchObject({
    version: "1.0",
    createSurface: { surfaceId: "ask-result", catalogId: "avelis:ask:v1" },
  });

  const surface = page.locator(a2uiSurface);
  const widget = (name: string) => surface.locator(`[data-a2ui-component="${name}"]`);
  await expect(widget("AnswerSummary")).toBeVisible();
  await expect(widget("MetricCards")).toBeVisible();
  await expect(widget("AnswerNarrative")).toContainText("12 月 2 日的销售额为 150 元");
  const chart = widget("ResultChart");
  await expect(chart.locator("canvas").first()).toBeVisible();
  const order = await surface.locator("[data-a2ui-component]").evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("data-a2ui-component")),
  );
  expect(order.indexOf("AnswerEvidence")).toBeLessThan(order.indexOf("ResultChart"));
  await chart.getByRole("button", { name: "表格", exact: true }).click();
  const table = chart.getByRole("table");
  await expect(table.getByRole("row", { name: /2026-12-02.*150/ })).toBeVisible();

  const evidence = widget("AnswerEvidence");
  await expect(evidence.getByRole("link", { name: "销售额 V1" })).toHaveAttribute("href", "/catalog/metrics?version_id=e2e-a2ui-sales-v1");
  await expect(evidence.getByRole("link", { name: "demo.public.sales" })).toHaveAttribute("href", "/catalog/assets/e2e-asset-1");
  await expect(evidence.getByText("查询时通过来源权限检查", { exact: false })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);

  const actions = widget("AnswerActions");
  await actions.getByRole("button", { name: "导出" }).click();
  const downloadPromise = page.waitForEvent("download");
  await actions.getByRole("menuitem", { name: "CSV" }).click();
  const download = await downloadPromise;
  expect(await readFile(await download.path(), "utf8")).toContain('"2026-12-02","150"');
  await assertCleanRuntime(page, errors);
});

test("A2UI displays the value for a scalar answer without a trend chart", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  const answer = await visitLookup(page, "/analysis/runs/e2e-a2ui-scalar");
  expect(answer.result.rows).toEqual([[365]]);
  const surface = page.locator(a2uiSurface);
  await expect(surface.locator('[data-a2ui-component="MetricCards"]')).toContainText("365");
  await expect(surface.locator('[data-a2ui-component="ResultChart"]')).toHaveCount(0);
});

for (const compatibility of ["legacy", "unsupported", "unknown-widget", "missing-child"] as const) {
  test(`Original result and actions remain available for the ${compatibility} answer`, async ({ page }) => {
    const errors = trackPageErrors(page);
    await setThemeAndLang(page);
    await fastLogin(page);
    await page.route(isRunApi, async (route) => {
      const response = await route.fetch();
      const run = await response.json();
      if (compatibility === "legacy") {
        delete run.answer.a2ui;
      } else if (compatibility === "unsupported") {
        run.answer.a2ui = [{ version: "9.9", createSurface: { surfaceId: "ask-result" } }];
      } else {
        const components = run.answer.a2ui[0].createSurface.components;
        components.find((component: { id: string }) => component.id === "root").children.push("invalid");
        if (compatibility === "unknown-widget") components.push({ id: "invalid", component: "UnknownWidget" });
      }
      await jsonOk(route, run);
    });
    await page.goto(lookupPath);
    const chart = page.getByRole("region", { name: "图表" });
    await expect(chart).toBeVisible();
    await chart.getByRole("button", { name: "表格", exact: true }).click();
    await expect(chart.getByRole("table").getByRole("row", { name: /2026-12-02.*150/ })).toBeVisible();
    await expect(page.getByRole("button", { name: "导出" })).toBeVisible();
    await expect(page.locator(a2uiSurface)).toHaveCount(0);
    await assertCleanRuntime(page, errors);
  });
}
