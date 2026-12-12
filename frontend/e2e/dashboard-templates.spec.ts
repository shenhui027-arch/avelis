import { expect, test } from "@playwright/test";
import { assertCleanRuntime, emptyWorkbench, fastLogin, jsonOk, setThemeAndLang, trackPageErrors } from "./m2-helpers";

// Exercise both layouts against the same published warehouse metric. A template
// must work independently of the industry names suggested in its static copy.
for (const [title, layout, chartKinds] of [
  ["销售经营", "ranking", ["环形", "折线"]],
  ["制造生产", "trend", ["折线", "条形"]],
] as const) {
  test(`创建并打开${title}模板看板`, async ({ page }) => {
    test.setTimeout(60_000);
    const errors = trackPageErrors(page);
    await setThemeAndLang(page);
    // The SQLite harness cannot evaluate the PostgreSQL JSON operator on the landing page.
    await page.route("**/api/workbench", (route) => jsonOk(route, emptyWorkbench()));
    await fastLogin(page);
    await page.goto("/dashboards");
    const label = layout === "ranking" ? "所属地区" : "region";
    await page.route("**/api/dashboard-templates/metrics", async (route) => {
      const response = await route.fetch();
      expect(response.ok()).toBeTruthy();
      const metrics = await response.json();
      const metric = metrics.find((item: { code: string }) => item.code === "a2ui_sales");
      // Vary only the optional display metadata. Never substitute a query key or data response.
      if (layout === "ranking") metric.dimension_labels = { region: label };
      else delete metric.dimension_labels;
      await route.fulfill({ response, json: metrics });
    });
    await page.getByRole("button", { name: "从模板创建" }).click();
    const drawer = page.getByRole("dialog", { name: "从模板创建" });
    await drawer.getByRole("radio", { name: title }).check();
    await expect(drawer.getByLabel("看板名称")).toHaveValue(title);
    const submit = drawer.getByRole("button", { name: "创建", exact: true });
    await expect(submit).toBeDisabled();
    await drawer.getByRole("combobox", { name: "主指标" }).fill("a2ui_sales");
    await page.getByRole("option", { name: /a2ui_sales/ }).click();
    await expect(drawer.getByRole("combobox", { name: "分组维度" })).toHaveText(label);
    for (const [field, date] of [["开始日期", "2026-12-01"], ["结束日期", "2026-12-03"]]) {
      await drawer.getByRole("button", { name: field, exact: true }).click();
      const input = page.getByLabel("输入日期（YYYY-MM-DD）");
      await input.fill(date);
      await input.press("Enter");
      await expect(input).toHaveCount(0);
    }
    const created = page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/api/dashboards/from-template"));
    await submit.click();
    const response = await created;
    expect(response.request().postDataJSON()).toMatchObject({
      title, layout, metric_code: "a2ui_sales", dimension: "region", start_date: "2026-12-01", end_date: "2026-12-03",
    });
    expect(response.status()).toBe(201);
    const board = await response.json();
    await expect(page).toHaveURL(new RegExp(`/dashboards/${board.id}$`));
    await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    const surfaces = page.locator('[data-a2ui-surface^="dashboard-"]');
    await expect(surfaces).toHaveCount(4);
    await expect(surfaces.locator('[data-a2ui-component="DatasetKpi"]')).toContainText("375");
    await expect(surfaces.locator('[data-a2ui-component="DatasetChart"] canvas')).toHaveCount(2);
    await expect(page.getByRole("combobox", { name: "切换图种" })).toHaveText([...chartKinds]);
    await expect(surfaces.locator('[data-a2ui-component="DatasetTable"]').getByRole("row", { name: /华南.*160/ })).toBeVisible();
    await assertCleanRuntime(page, errors);
  });
}
