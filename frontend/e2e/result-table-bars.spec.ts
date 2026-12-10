import { expect, test } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

for (const width of [1280, 390]) {
  test(`result table keeps its number and bar scales legible at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await setThemeAndLang(page, width === 390 ? "dark" : "light", width === 390 ? "en" : "zh-CN");
    await fastLogin(page);
    const path = "/analysis/runs/e2e-a2ui-report";
    await page.route(url => url.pathname === `/api${path}`, async route => {
      const response = await route.fetch();
      const run = await response.json();
      Object.assign(run.datasets[0], {
        columns: ["region", "sales", "share"],
        rows: [["华南", 150, 0.411], ["华东", 120, 0.329], ["华北", 95, 0.26], ["未确认", null, null]],
        row_count: 4, truncated: false,
        column_roles: { region: { role: "dimension" }, sales: { role: "measure" }, share: { role: "measure" } },
        units: { sales: { kind: "level", unit: width === 390 ? " Canadian dollars" : "元", additive: true }, share: { kind: "share" } },
      });
      await route.fulfill({ response, json: run });
    });
    await page.goto(path);
    const table = page.locator('[data-a2ui-surface="analysis-ui-1"] [data-a2ui-component="DatasetTable"] table');
    await expect(table.getByRole("row")).toHaveCount(6);
    const rows = await table.locator("tbody tr").evaluateAll(nodes => nodes.map(row =>
      Array.from(row.querySelectorAll(".av-answer-table__measure:has(.av-answer-table__track)")).map(cell => {
        const track = cell.querySelector(".av-answer-table__track")!.getBoundingClientRect();
        const bar = cell.querySelector(".av-answer-table__bar")!.getBoundingClientRect();
        const value = cell.querySelector(".av-answer-table__value")!.getBoundingClientRect();
        return { gap: track.left - value.right, track: track.width, fraction: bar.width / track.width,
          right: value.right, withinCell: track.right <= cell.closest("td")!.getBoundingClientRect().right };
      }),
    ));
    expect(rows.map(row => row.length)).toEqual([2, 2, 2, 0]);
    for (const row of rows.slice(0, 3)) {
      row.forEach((cell, index) => {
        expect(cell.track).toBeGreaterThan(0);
        expect(cell.track).toBeCloseTo(rows[0][index].track, 1);
        expect(cell.gap).toBeGreaterThanOrEqual(3);
        expect(cell.gap).toBeLessThanOrEqual(9);
        expect(cell.withinCell).toBe(true);
        expect(cell.right).toBeCloseTo(rows[0][index].right, 1);
      });
    }
    expect(rows[0][0].fraction).toBeCloseTo(1, 2);
    expect(rows[1][0].fraction).toBeCloseTo(120 / 150, 2);
    expect(rows[0][1].fraction).toBeCloseTo(0.411, 2);
    expect(rows[1][1].fraction).toBeCloseTo(0.329, 2);
    await expect(table.locator("tbody tr").last().getByText("—", { exact: true })).toHaveCount(2);
    await expect(table.locator("tfoot")).toContainText("365");
    await expect(table.locator("tfoot .av-answer-table__track")).toHaveCount(0);
    const total = await table.locator("tfoot .av-answer-table__value").boundingBox();
    expect(total!.x + total!.width).toBeCloseTo(rows[0][0].right, 1);
    const headers = table.locator("th.has-scale .av-answer-table__head");
    for (const index of [0, 1]) {
      const header = (await headers.nth(index).boundingBox())!;
      expect(header.x + header.width).toBeCloseTo(rows[0][index].right, 1);
    }
    await headers.first().click();
    const sorted = (await headers.first().boundingBox())!;
    const sortedValue = (await table.locator("tbody tr").first().locator(".av-answer-table__value").first().boundingBox())!;
    expect(sorted.x + sorted.width).toBeCloseTo(sortedValue.x + sortedValue.width, 1);
    if (width === 1280) {
      expect(await table.evaluate(el => {
        const wrap = el.parentElement!;
        return wrap.scrollWidth - wrap.clientWidth;
      })).toBeLessThanOrEqual(1);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}
