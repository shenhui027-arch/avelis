import { expect, test } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

const id = "e2e-a2ui-report";
const path = `/analysis/runs/${id}`;

for (const mode of ["saved", "chart edit", "duplicate", "highlighted"] as const) {
  test(`Report figures use the analysis catalog: ${mode}`, async ({ page }) => {
    await setThemeAndLang(page);
    await fastLogin(page);
    await page.route(url => url.pathname === `/api${path}`, async route => {
      const response = await route.fetch();
      const run = await response.json();
      const pie = run.datasets[0].charts.find((chart: { kind: string }) => chart.kind === "pie");
      expect(pie).toBeDefined();
      run.figures = [{ ref: "D1", title: "重点销售区域", chart: mode === "highlighted" ? { ...pie, highlight: ["华南"] } : pie }];
      if (mode === "saved" || mode === "chart edit") run.steps = [];
      if (mode === "chart edit") run.report.kind = "chart";
      await route.fulfill({ response, json: run });
    });
    await page.goto(path);
    const figure = page.locator(`[data-a2ui-surface="figure-${id}-D1"]`);
    if (mode === "duplicate") {
      await expect(page.locator('[data-a2ui-surface="analysis-ui-1"] canvas').first()).toBeVisible();
      await expect(figure).toHaveCount(0);
      await expect(page.locator(".av-figures")).toContainText("重点销售区域");
      return;
    }
    await expect(figure.locator('[data-a2ui-component="DatasetChart"] canvas').first()).toBeVisible();
    await figure.getByRole("button", { name: "表格", exact: true }).click();
    await expect(figure.getByRole("table")).toContainText("华南");
    if (mode !== "saved") return;

    await page.locator(".av-figure figcaption a").click();
    const evidence = page.locator("#dataset-D1");
    await expect(evidence.locator(`[data-a2ui-surface="evidence-${id}-D1"] canvas`).first()).toBeVisible();
    await expect(evidence.locator(".av-dataset__table")).toContainText("华南");
    await evidence.getByRole("button", { name: "展开", exact: true }).click();
    await expect(page.locator(`[data-a2ui-surface="dataset-${id}-D1"] canvas`).first()).toBeVisible();
    await expect(page.locator(".av-dsview__table")).toContainText("华北");
  });
}
