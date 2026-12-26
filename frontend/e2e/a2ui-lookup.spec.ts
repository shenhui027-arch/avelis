import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

import { assertCleanRuntime, fastLogin, jsonOk, setThemeAndLang, trackPageErrors } from "./m2-helpers";

const lookupPath = "/analysis/runs/e2e-a2ui-lookup";
const a2uiSurface = '[data-a2ui-surface="ask-result"]';

function isRunApi(url: URL) {
  return url.pathname === `/api${lookupPath}`;
}

async function visitRun(page: Page, path: string) {
  const response = page.waitForResponse((res) => new URL(res.url()).pathname === `/api${path}`);
  await page.goto(path);
  const run = await response;
  expect(run.ok()).toBe(true);
  return run.json();
}

async function visitLookup(page: Page, path = lookupPath) {
  return (await visitRun(page, path)).answer;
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

test("A2UI switches between share charts and compares ranked regions on desktop and mobile", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await setThemeAndLang(page);
  await fastLogin(page);
  const answer = await visitLookup(page, "/analysis/runs/e2e-a2ui-composition");
  expect(answer.result.rows).toEqual([["华南", 150], ["华东", 120], ["华北", 95]]);
  expect(answer.result.charts.map((chart: { kind: string }) => chart.kind)).toEqual(
    expect.arrayContaining(["donut", "pie"]),
  );

  const surface = page.locator(a2uiSurface);
  const chart = surface.locator('[data-a2ui-component="ResultChart"]');
  for (const name of ["环形", "饼图"]) {
    const mode = chart.getByRole("button", { name, exact: true });
    await mode.click();
    await expect(mode).toHaveAttribute("aria-pressed", "true");
    await expect(chart.locator("canvas").first()).toBeVisible();
  }

  const ranking = surface.locator('[data-a2ui-component="ResultRanking"]');
  const sort = ranking.getByRole("combobox", { name: "排序" });
  await expect(ranking.getByRole("listitem").first()).toContainText("华南");
  await sort.click();
  await page.getByRole("listbox", { name: "排序" }).getByRole("option", { name: "从低到高" }).click();
  await expect(ranking.getByRole("listitem").first()).toContainText("华北");

  await page.setViewportSize({ width: 390, height: 844 });
  const comparison = surface.locator('[data-a2ui-component="RowComparison"]');
  await comparison.getByText("行间对比", { exact: true }).click();
  await expect(comparison.getByRole("combobox", { name: "基准行" })).toContainText("华南");
  await comparison.getByRole("combobox", { name: "对比行" }).click();
  await page.getByRole("listbox", { name: "对比行" }).getByRole("option", { name: "华北" }).click();
  await expect(comparison).toContainText(/55\s*元/);
  await chart.getByRole("button", { name: "表格", exact: true }).click();
  await expect(chart.getByRole("row", { name: /华北.*95/ })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await assertCleanRuntime(page, errors);
});

test("The analysis report renders the interactive layout recorded by show_ui", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.setViewportSize({ width: 1280, height: 720 });
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.getByRole("button", { name: "收起侧边栏", exact: true }).click();
  const run = await visitRun(page, "/analysis/runs/e2e-a2ui-report");
  expect(run.steps).toHaveLength(1);
  expect(run.steps[0]).toMatchObject({
    tool: "show_ui",
    status: "ok",
    dataset: "D1",
    output: {
      ui: [{
        version: "1.0",
        createSurface: {
          surfaceId: "analysis-ui-1",
          catalogId: "avelis:analysis:v1",
          components: [
            { component: "AnalysisColumn", children: ["chart", "ranking", "compare", "table"] },
            { component: "DatasetChart", kind: "pie" },
            { component: "DatasetRanking" },
            { component: "DatasetCompare" },
            { component: "DatasetTable" },
          ],
        },
      }],
    },
  });

  await expect(page.getByRole("heading", { name: "地区销售额构成" })).toBeVisible();
  const surface = page.locator('[data-a2ui-surface="analysis-ui-1"]');
  const widget = (name: string) => surface.locator(`[data-a2ui-component="${name}"]`);
  const chart = widget("DatasetChart");
  const ranking = widget("DatasetRanking");
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect(chart.getByRole("button", { name: "饼图", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(ranking.getByRole("listitem").first()).toContainText("华南");
  await expect(widget("DatasetCompare")).toBeVisible();
  const table = widget("DatasetTable");
  await expect(table.getByRole("columnheader", { name: "地区" })).toBeVisible();
  await expect(table.getByRole("columnheader", { name: "销售额" })).toBeVisible();
  await expect(table.getByRole("row", { name: /华南.*150/ })).toBeVisible();
  const [desktopSurface, desktopChart, desktopRanking] = await Promise.all([
    surface.boundingBox(), chart.boundingBox(), ranking.boundingBox(),
  ]);
  if (!desktopSurface || !desktopChart || !desktopRanking) throw new Error("The desktop report cards must be visible");
  expect(desktopSurface.width).toBeGreaterThanOrEqual(720);
  expect(desktopSurface.width).toBeLessThan(820);
  expect(Math.abs(desktopChart.y - desktopRanking.y)).toBeLessThanOrEqual(1);
  expect(desktopChart.x + desktopChart.width).toBeLessThan(desktopRanking.x);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(table.getByRole("row", { name: /华北.*95/ })).toBeVisible();
  const layout = await surface.evaluate((root) => {
    const { left, width } = root.getBoundingClientRect();
    const cards = Array.from(root.querySelectorAll("[data-a2ui-component]"), (card) => {
      const { left, width, top, bottom } = card.getBoundingClientRect();
      return { name: card.getAttribute("data-a2ui-component"), left, width, top, bottom };
    });
    return { left, width, cards };
  });
  expect(layout.width).toBeGreaterThanOrEqual(300);
  expect(layout.cards.map((card) => card.name)).toEqual(["DatasetChart", "DatasetRanking", "DatasetCompare", "DatasetTable"]);
  for (const [index, card] of layout.cards.entries()) {
    expect(Math.abs(card.left - layout.left), `${card.name} left edge`).toBeLessThanOrEqual(1);
    expect(Math.abs(card.width - layout.width), `${card.name} width`).toBeLessThanOrEqual(1);
    if (index > 0) expect(card.top, `${card.name} must start below the previous card`).toBeGreaterThanOrEqual(layout.cards[index - 1].bottom);
  }
  const toolbar = await chart.locator(".av-chartpanel__bar").evaluate((el) => ({
    width: el.clientWidth, contentWidth: el.scrollWidth,
  }));
  expect(toolbar.contentWidth).toBeLessThanOrEqual(toolbar.width + 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await assertCleanRuntime(page, errors);
});

test("A lookup with show_ui displays its chosen layout once and retains the answer evidence and SQL", async ({ page }) => {
  const errors = trackPageErrors(page);
  await setThemeAndLang(page);
  await fastLogin(page);
  const run = await visitRun(page, "/analysis/runs/e2e-a2ui-lookup-cards");
  expect(run.datasets[0].answer_id).toBe(run.answer.id);
  const surface = page.locator('[data-a2ui-surface="analysis-ui-1"]');
  await expect(page.locator("[data-a2ui-surface]")).toHaveCount(1);
  await expect.poll(() => surface.locator("[data-a2ui-component]").evaluateAll(nodes => nodes.map(node => node.getAttribute("data-a2ui-component"))))
    .toEqual(["LookupMeta", "DatasetChart", "DatasetRanking", "DatasetTable", "LookupNarrative", "LookupEvidence", "LookupActions"]);
  await expect(surface.getByRole("button", { name: "饼图", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(surface.locator('[data-a2ui-component="DatasetRanking"]')).toContainText("华南");
  await expect(surface.locator('[data-a2ui-component="DatasetTable"]').getByRole("row", { name: /华北.*95/ })).toBeVisible();
  await expect(page.getByText(/365\s*元/).filter({ visible: true })).toHaveCount(1);
  await expect(surface.getByText("缓存", { exact: true })).toBeVisible();
  await expect(surface.getByRole("group", { name: "回答反馈" })).toBeVisible();
  await expect(surface.getByRole("button", { name: "复制 SQL", exact: true })).toBeVisible();
  await expect(surface.getByRole("button", { name: "深入分析", exact: true })).toBeVisible();
  await surface.getByRole("button", { name: "导出", exact: true }).click();
  await expect(surface.getByRole("menuitem", { name: "CSV" })).toBeVisible();
  await surface.getByRole("button", { name: "导出", exact: true }).click();
  await surface.locator('[data-a2ui-component="LookupNarrative"] summary').click();
  await expect(surface.getByText("销售额合计为 365 元，华南地区销售额最高。")).toBeVisible();
  const transcript = page.getByRole("region", { name: "思考与过程" });
  await transcript.getByRole("button", { name: /已处理/ }).click();
  await expect(transcript.getByRole("button", { name: /展示交互卡片.*D1.*3 行/ })).toBeVisible();

  await page.route("**/api/analysis/runs/e2e-a2ui-lookup-cards", async route => {
    const run = await (await route.fetch()).json();
    run.steps[0].output.ui[0].version = "9.9";
    await jsonOk(route, run);
  });
  await page.reload();
  const fallbackChart = page.locator(".av-tool-surface").getByRole("region", { name: "图表" });
  await fallbackChart.getByRole("button", { name: "表格", exact: true }).click();
  await expect(fallbackChart.getByRole("row", { name: /华北.*95/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "复制 SQL", exact: true })).toBeVisible();
  await assertCleanRuntime(page, errors);
});

test("A live show_ui step carries its dataset and labels the 50-row preview", async ({ page }) => {
  const errors = trackPageErrors(page);
  const path = "/analysis/runs/e2e-a2ui-preview";
  const apiPath = `/api${path}`;
  const eventName = "e2e-a2ui-step";
  let calls = 0;
  let frame = "";
  await setThemeAndLang(page);
  await page.addInitScript(({ streamPath, eventName }) => {
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (new URL(url, location.origin).pathname !== streamPath) return originalFetch(input, init);
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          window.addEventListener(eventName, (event) => {
            controller.enqueue(new TextEncoder().encode((event as CustomEvent<string>).detail));
          }, { once: true });
          document.documentElement.dataset.a2uiStreamReady = "true";
        },
      });
      // Keep the browser stream open and omit done so only the actual step can supply the dataset.
      return new Response(stream, { headers: { "Content-Type": "text/event-stream" } });
    };
  }, { streamPath: `${apiPath}/stream`, eventName });
  await fastLogin(page);
  await page.route((url) => url.pathname === apiPath, async (route) => {
    const response = await route.fetch();
    const run = await response.json();
    if (++calls === 1) {
      expect(run.datasets[0].row_count).toBe(51);
      expect(run.datasets[0].rows).toHaveLength(50);
      const streamUrl = new URL(`${apiPath}/stream?after_seq=0`, route.request().url());
      const streamResponse = await route.fetch({ url: streamUrl.href });
      expect(streamResponse.ok()).toBe(true);
      const message = (await streamResponse.text()).split(/\r?\n\r?\n/).find((item) => /^event: step\r?$/m.test(item));
      expect(message).toBeDefined();
      frame = `${message}\n\n`;
      const data = message?.split(/\r?\n/).find((line) => line.startsWith("data: "));
      expect(JSON.parse(data?.slice(6) ?? "null")).toMatchObject({
        step: { tool: "show_ui", status: "ok", dataset: "D1" },
        dataset: { ref: "D1", row_count: 51 },
      });
    }
    await jsonOk(route, { ...run, status: "running", steps: [], datasets: [] });
  });
  await page.goto(path);
  await page.waitForFunction(() => document.documentElement.dataset.a2uiStreamReady === "true");
  expect(calls).toBe(1);
  await page.evaluate(({ eventName, frame }) => window.dispatchEvent(new CustomEvent(eventName, { detail: frame })), {
    eventName, frame,
  });
  const surface = page.locator('[data-a2ui-surface="analysis-ui-1"]');
  await expect(surface).toBeVisible();
  expect(calls).toBe(1);
  const table = surface.locator('[data-a2ui-component="DatasetTable"]');
  await expect(table.getByRole("row", { name: /地区50.*50/ })).toBeVisible();
  await expect(table.getByText("地区51", { exact: true })).toHaveCount(0);
  await expect(table.getByText("合计", { exact: true })).toHaveCount(0);
  const ranking = surface.locator('[data-a2ui-component="DatasetRanking"]');
  await expect(ranking.getByText("仅比较已显示的 50 行")).toBeVisible();
  await assertCleanRuntime(page, errors);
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

test("A delayed renderer never exposes a temporary chart that drops a table selection", async ({ page }) => {
  const errors = trackPageErrors(page);
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.route(isRunApi, async (route) => {
    const run = await (await route.fetch()).json();
    run.answer.a2ui = [{ version: "9.9", createSurface: { surfaceId: "ask-result" } }];
    await jsonOk(route, run);
  });
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const surfaceChunk = /\/assets\/AskSurface[^/]*\.js$/;
  const requested = page.waitForRequest(surfaceChunk);
  await page.route(surfaceChunk, async (route) => {
    await gate;
    await route.continue();
  });
  const result = page.getByRole("region", { name: "结果", exact: true });
  const chart = result.getByRole("region", { name: "图表" });
  try {
    await page.goto(lookupPath, { waitUntil: "domcontentloaded" });
    await requested;
    await expect(result.locator('[aria-busy="true"]')).toBeVisible();
    await expect(chart).toHaveCount(0);
  } finally {
    release();
  }
  await chart.getByRole("button", { name: "表格", exact: true }).click();
  await expect(chart.getByRole("row", { name: /2026-12-02.*150/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "导出" })).toBeVisible();
  await assertCleanRuntime(page, errors);
});
