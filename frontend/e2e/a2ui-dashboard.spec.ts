import { expect, test, type Locator, type Page } from "@playwright/test";
import { fastLogin, setThemeAndLang } from "./m2-helpers";

const surfaces = '[data-a2ui-surface^="dashboard-"]';

async function componentOrder(surface: Locator) {
  return surface.locator("[data-a2ui-component]").evaluateAll(nodes => nodes.map(node => node.getAttribute("data-a2ui-component")));
}

async function visitBoard(page: Page, title: string) {
  const response = await page.request.get("/api/dashboards");
  expect(response.ok()).toBeTruthy();
  const boards = await response.json() as { id: string; title: string }[];
  const board = boards.find(item => item.title === title);
  if (!board) throw new Error(`Missing fixture dashboard: ${title}`);
  await page.goto(`/dashboards/${board.id}`);
  await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
  return board.id;
}

test("show_ui pin preserves ordered components and the selected pie, with fresh reader-specific data", async ({ page, browser, baseURL }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.goto("/analysis/runs/e2e-a2ui-report");
  const report = page.locator('[data-a2ui-surface="analysis-ui-1"]');
  const order = ["DatasetChart", "DatasetRanking", "DatasetCompare", "DatasetTable"];
  await expect.poll(() => componentOrder(report)).toEqual(order);
  await expect(report.getByRole("row", { name: /华南.*150/ }).last()).toBeVisible();
  await page.locator(".av-tool-surface > header").getByRole("button", { name: "固定到看板" }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("combobox", { name: "看板" }).click();
  await page.getByRole("option", { name: "新建看板…" }).click();
  await drawer.getByLabel("新看板名称").fill("地区销售验收");
  await expect(drawer.getByRole("group", { name: "呈现为" })).toHaveCount(0);
  const pinRequest = page.waitForResponse(res => res.request().method() === "POST" && /\/dashboards\/[^/]+\/cards$/.test(res.url()));
  await drawer.getByRole("button", { name: "固定", exact: true }).click();
  const pin = await pinRequest;
  expect(pin.status()).toBe(200);
  const board = await pin.json();
  expect(board.current_version).toBe(2);
  const sourceCards = board.cards as { id: string; x: number; y: number; width: number; height: number; presentation: { components: string[] } }[];
  expect(sourceCards.map(card => card.presentation.components)).toEqual([["chart"], ["ranking"], ["compare"], ["table"]]);
  expect(new Set(sourceCards.map(card => card.id)).size).toBe(4);
  expect(sourceCards.map(card => [card.x, card.y, card.width, card.height])).toEqual([
    [0, 0, 7, 6], [7, 0, 5, 6], [0, 6, 6, 6], [0, 12, 12, 6],
  ]);
  await page.getByRole("link", { name: "已固定，打开看板" }).click();
  const surface = page.locator(surfaces);
  await expect(surface).toHaveCount(4);
  await expect.poll(() => componentOrder(surface)).toEqual(order);
  await expect(surface.locator('[data-a2ui-component="DatasetChart"] canvas')).toBeVisible();
  await expect(page.getByRole("combobox", { name: "切换图种" })).toHaveText("饼图");
  await expect(surface.getByRole("img", { name: /饼图/ })).toBeVisible();
  await expect(surface.locator('[data-a2ui-component="DatasetTable"]').getByRole("row", { name: /华南.*160/ })).toBeVisible();
  const id = board.id;
  const cardId = board.cards[0].id;
  const dataPath = `/api/dashboards/${id}/cards/${cardId}/data`;
  const ownerData = await (await page.request.get(dataPath)).json();
  expect(ownerData.charts.map((chart: { kind: string }) => chart.kind)).toContain("pie");
  expect(ownerData.a2ui[0].createSurface.surfaceId).toBe(`dashboard-${cardId}`);
  await page.reload();
  await expect.poll(() => componentOrder(surface)).toEqual(order);

  const reader = await browser.newContext({ baseURL });
  const restricted = await browser.newContext({ baseURL });
  try {
    const allowed = await reader.newPage();
    const denied = await restricted.newPage();
    await setThemeAndLang(allowed);
    await setThemeAndLang(denied);
    await fastLogin(allowed, "analyst_user", "Analyst-e2e-password-2026!");
    await fastLogin(denied, "kick_user", "Kick-e2e-password-2026!");
    expect((await allowed.request.get(`/api/dashboards/${id}`)).status()).toBe(404);
    expect((await denied.request.get(dataPath)).status()).toBe(404);
    const share = await page.request.put(`/api/dashboards/${id}/shares`, { data: { shares: [
      { principal_type: "user", principal_id: "e2e-analyst-1", role: "viewer" },
      { principal_type: "user", principal_id: "e2e-kick-1", role: "viewer" },
    ] } });
    expect(share.ok()).toBeTruthy();
    await allowed.goto(`/dashboards/${id}`);
    await expect.poll(() => componentOrder(allowed.locator(surfaces))).toEqual(order);
    const allowedData = await (await allowed.request.get(dataPath)).json();
    expect(allowedData.answer_id).toBeTruthy();
    expect(allowedData.answer_id).not.toBe(ownerData.answer_id);
    expect(allowedData.rows).toEqual(expect.arrayContaining([["华南", 160], ["华东", 120]]));
    expect(allowedData.rows).toHaveLength(2);
    await expect(allowed.locator(surfaces).getByText("华北", { exact: true })).toHaveCount(0);
    await expect(allowed.getByRole("button", { name: "立即刷新" })).toHaveCount(0);
    expect((await allowed.request.post(`/api/dashboards/${id}/refresh`)).status()).toBe(403);
    await denied.goto(`/dashboards/${id}`);
    await expect(denied.getByRole("heading", { name: "地区销售验收", exact: true })).toBeVisible();
    await expect(denied.locator(surfaces)).toHaveCount(0);
    await expect(denied.getByRole("main")).not.toContainText("华南");
    for (const card of sourceCards) {
      const response = await denied.request.get(`/api/dashboards/${id}/cards/${card.id}/data`);
      expect(await response.json()).toEqual({ card_id: card.id, status: "forbidden" });
    }
    const refresh = page.waitForResponse(res => res.url().endsWith(`/dashboards/${id}/refresh`));
    await page.getByRole("button", { name: "立即刷新" }).click();
    expect((await refresh).status()).toBe(202);
    await expect.poll(async () => (await (await page.request.get(`/api/dashboards/${id}`)).json()).refresh)
      .toMatchObject({ status: "succeeded", cards: Object.fromEntries(sourceCards.map(card => [card.id, { status: "ok", row_count: 3 }])) });
    await allowed.reload();
    await expect.poll(() => componentOrder(allowed.locator(surfaces))).toEqual(order);
    await expect(allowed.locator(surfaces).getByText("华北", { exact: true })).toHaveCount(0);
  } finally {
    await reader.close();
    await restricted.close();
  }
});

for (const source of ["lookup-cards", "composition"] as const) {
  test(`lookup pin uses the requested ${source === "lookup-cards" ? "show_ui" : "manual"} presentation`, async ({ page }) => {
    await setThemeAndLang(page);
    await fastLogin(page);
    await page.goto(`/analysis/runs/e2e-a2ui-${source}`);
    const actions = source === "lookup-cards" ? page.locator('[data-a2ui-component="LookupActions"]') : page.getByRole("main");
    await actions.getByRole("button", { name: "固定到看板", exact: true }).click();
    const drawer = page.getByRole("dialog");
    await drawer.getByRole("combobox", { name: "看板" }).click();
    await page.getByRole("option", { name: "新建看板…" }).click();
    await drawer.getByLabel("新看板名称").fill("地区销售问数看板");
    const manualLayout = drawer.getByRole("group", { name: "呈现为" });
    if (source === "composition") await manualLayout.getByRole("button", { name: "表格" }).click();
    else await expect(manualLayout).toHaveCount(0);
    await drawer.getByRole("button", { name: "固定", exact: true }).click();
    await page.getByRole("link", { name: "已固定，打开看板" }).click();
    const surface = page.locator(surfaces);
    const expected = source === "composition" ? ["DatasetTable"] : ["DatasetChart", "DatasetRanking", "DatasetTable"];
    await expect(surface).toHaveCount(expected.length);
    await expect.poll(() => componentOrder(surface)).toEqual(expected);
    await expect(surface.getByRole("row", { name: /华南.*160/ }).last()).toBeVisible();
  });
}

test("edit, move, add a second query, and remove individual generated components", async ({ page }) => {
  test.setTimeout(60_000);
  await setThemeAndLang(page);
  await page.setViewportSize({ width: 1920, height: 1080 });
  await fastLogin(page);
  const title = `自定义地区看板 ${Date.now()}`;
  const created = await page.request.post("/api/dashboards", { data: { title } });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  const path = `/api/dashboards/${id}`;
  const pinResult = await page.request.post(`${path}/cards`, { data: {
    source: { type: "dataset", run_id: "e2e-a2ui-report", dataset_seq: 1 }, show_ui_step: 1,
  } });
  expect(pinResult.ok()).toBeTruthy();
  type Card = { id: string; title: string; x: number; y: number; width: number; height: number; presentation: { components: string[] } };
  const before = (await pinResult.json()).cards as Card[];
  expect(before).toHaveLength(4);
  const [chart, ranking, compare, table] = before;
  const readCards = async () => (await (await page.request.get(path)).json()).cards as Card[];
  const regionFor = (card: Card) => page.getByRole("region").filter({ has: page.locator(`[data-a2ui-surface="dashboard-${card.id}"]`) });
  const edit = page.getByRole("button", { name: "编辑", exact: true });
  const save = page.getByRole("button", { name: "保存", exact: true });
  await page.goto(`/dashboards/${id}`);
  await edit.click();
  const panel = page.getByRole("complementary", { name: "卡片设置" });
  await regionFor(chart).getByRole("button", { name: "卡片设置" }).click();
  await panel.getByLabel("卡片标题").fill("地区营收比例");
  await panel.getByRole("group", { name: "宽度" }).getByRole("button", { name: "1/4" }).click();
  await panel.getByRole("group", { name: "高度" }).getByRole("button", { name: "矮", exact: true }).click();
  const handle = regionFor(chart).locator(".av-dash-card__grip");
  await handle.scrollIntoViewIfNeeded();
  const box = await handle.boundingBox();
  const canvas = await page.locator(".av-dash-canvas").boundingBox();
  if (!box || !canvas) throw new Error("The editable grid and drag handle must be visible");
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + (canvas.width + 12) / 6, y, { steps: 18 });
  await page.mouse.up();
  await save.click();
  await expect(edit).toBeVisible();
  const edited = await readCards();
  const changedChart = edited.find(card => card.id === chart.id)!;
  expect(changedChart).toMatchObject({ title: "地区营收比例", width: 3, height: 3 });
  expect(changedChart.x).toBeGreaterThan(chart.x);
  for (const sibling of [ranking, compare, table]) {
    expect(edited.find(card => card.id === sibling.id)).toMatchObject({
      title: sibling.title, width: sibling.width, height: sibling.height, presentation: sibling.presentation,
    });
  }
  await edit.click();
  await regionFor(ranking).getByRole("button", { name: "卡片设置" }).click();
  await expect(panel.getByRole("combobox", { name: "指标" })).toBeVisible();
  await panel.getByRole("group", { name: "排序" }).getByRole("button", { name: "从低到高" }).click();
  await panel.getByRole("group", { name: "显示条数" }).getByRole("button", { name: "10", exact: true }).click();
  await regionFor(compare).getByRole("button", { name: "卡片设置" }).click();
  await panel.getByRole("group", { name: "默认对比行" }).getByRole("button", { name: "最高与最低" }).click();
  await save.click();
  await expect(edit).toBeVisible();
  await page.reload();
  await expect(regionFor(ranking).getByRole("listitem").first()).toContainText("华北");
  await expect(regionFor(compare).getByRole("combobox", { name: "基准行" })).toContainText("华南");
  await expect(regionFor(compare).getByRole("combobox", { name: "对比行" })).toContainText("华北");
  const configured = await readCards();
  expect(configured.find(card => card.id === ranking.id)?.presentation).toMatchObject({ ranking: { limit: 10, order: "asc" } });
  expect(configured.find(card => card.id === compare.id)?.presentation).toMatchObject({ compare: { order: "highest_lowest" } });
  expect(configured.find(card => card.id === chart.id)).toMatchObject(changedChart);

  // Pin a separately governed scalar answer into the same board through its own UI.
  await page.goto("/analysis/runs/e2e-a2ui-scalar");
  await page.getByRole("button", { name: "固定到看板", exact: true }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("combobox", { name: "看板" }).click();
  await page.getByRole("option", { name: title, exact: true }).click();
  await drawer.getByRole("button", { name: "固定", exact: true }).click();
  await page.getByRole("link", { name: "已固定，打开看板" }).click();
  const five = await readCards();
  expect(five).toHaveLength(5);
  const scalar = five.find(card => !before.some(previous => previous.id === card.id))!;
  expect(scalar.presentation.components).toEqual(["kpi"]);
  await expect(regionFor(scalar)).toContainText("375");
  await edit.click();
  await regionFor(compare).getByRole("button", { name: "卡片设置" }).click();
  await panel.getByRole("button", { name: "移除卡片" }).click();
  await save.click();
  await expect(edit).toBeVisible();
  await page.reload();
  await expect(page.locator(surfaces)).toHaveCount(4);
  expect((await readCards()).map(card => card.id).sort()).toEqual([chart.id, ranking.id, table.id, scalar.id].sort());
  await expect(regionFor(chart)).toHaveAccessibleName("地区营收比例");
  await expect(regionFor(scalar)).toContainText("375");
});

test("a lookup pin started while the A2UI renderer loads keeps its generated layout and open drawer", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  let release!: () => void;
  const rendererReady = new Promise<void>(resolve => { release = resolve; });
  const chunk = (url: URL) => /\/assets\/DatasetSurface-[^/]+\.js$/.test(url.pathname);
  await page.route(chunk, async route => {
    await rendererReady;
    await route.continue();
  });
  const loadingRenderer = page.waitForRequest(req => chunk(new URL(req.url())));
  await page.goto("/analysis/runs/e2e-a2ui-lookup-cards", { waitUntil: "domcontentloaded" });
  await loadingRenderer;
  const pin = page.getByRole("button", { name: "固定到看板", exact: true });
  const earlyPin = await pin.isVisible();
  try {
    if (earlyPin) await pin.click();
  } finally {
    release();
  }
  const actions = page.locator('[data-a2ui-component="LookupActions"]');
  await expect(actions).toBeAttached();
  if (!earlyPin) await actions.getByRole("button", { name: "固定到看板" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByRole("combobox", { name: "看板" })).toBeVisible();
  await expect(drawer.getByRole("group", { name: "呈现为" })).toHaveCount(0);
});

test("refreshing a lookup surface preserves the open pin form, edited title, source and tool step", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.clock.install();
  await page.goto("/analysis/runs/e2e-a2ui-report");
  await expect(page.locator('[data-a2ui-component="DatasetCompare"]')).toBeVisible();
  const runId = "e2e-a2ui-lookup-cards";
  const path = `/api/analysis/runs/${runId}`;
  await page.addInitScript(() => {
    // OpenAPI sends a streaming Request; Chromium omits its body from Playwright's request.postData().
    // Observe the browser's exact JSON while forwarding the original request unmodified.
    const send = window.fetch;
    window.fetch = (input, init) => {
      if (input instanceof Request && input.method === "POST" && /\/api\/dashboards\/[^/]+\/cards$/.test(input.url)) {
        void input.clone().json().then(body => sessionStorage.setItem("e2e.pin-submitted", JSON.stringify(body)));
      }
      return send(input, init);
    };
  });
  await page.goto(`/analysis/runs/${runId}`);
  const actions = page.locator('[data-a2ui-component="LookupActions"]');
  await actions.getByRole("button", { name: "固定到看板", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "固定到看板" });
  await drawer.getByRole("combobox", { name: "看板" }).click();
  await page.getByRole("option", { name: "新建看板…" }).click();
  await drawer.getByLabel("新看板名称").fill("重新取数后固定");
  await drawer.getByLabel("卡片标题").fill("更新过程中编辑的标题");
  const cardSource = { type: "dataset", run_id: runId, dataset_seq: 1 };
  await page.route(url => url.pathname === path, async route => {
    const response = await route.fetch();
    const run = await response.json();
    const tool = run.steps.find((step: { tool: string }) => step.tool === "show_ui");
    const chart = tool.output.ui[0].createSurface.components.find((c: { component: string }) => c.component === "DatasetChart");
    chart.kind = "donut";
    await route.fulfill({ response, json: run });
  });
  const refetch = page.waitForResponse(res => new URL(res.url()).pathname === path);
  // A network reconnection refetches a stale TanStack query without navigating.
  await page.clock.fastForward(11_000);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await refetch;
  await expect(page.locator('[data-a2ui-component="DatasetChart"] button[aria-pressed="true"]').first()).toHaveText("环形");
  await expect(drawer.getByLabel("卡片标题")).toHaveValue("更新过程中编辑的标题");
  const result = page.waitForResponse(res => res.request().method() === "POST" && /\/dashboards\/[^/]+\/cards$/.test(res.url()));
  await drawer.getByRole("button", { name: "固定", exact: true }).click();
  const pin = await result;
  expect(pin.status()).toBe(200);
  expect(await page.evaluate(() => JSON.parse(sessionStorage.getItem("e2e.pin-submitted") ?? "null")))
    .toMatchObject({ source: cardSource, show_ui_step: 1, title: "更新过程中编辑的标题" });
  const board = await pin.json();
  const cards = board.cards.filter((card: { title: string }) => card.title.startsWith("更新过程中编辑的标题"));
  expect(cards.map((card: { presentation: { components: string[] } }) => card.presentation.components))
    .toEqual([["chart"], ["ranking"], ["table"]]);
  for (const card of cards) expect(card.source).toMatchObject(cardSource);
});

test("migrated cards, a mobile edit drawer, and an AI-generated dashboard use the same surface renderer", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await visitBoard(page, "历史销售看板");
  const oldTable = page.locator('[data-a2ui-surface="dashboard-e2e-old-sales-table"]');
  await expect(oldTable.getByRole("row", { name: /华南.*160/ })).toBeVisible();
  const oldText = page.locator('[data-a2ui-surface="dashboard-e2e-old-sales-note"]');
  await expect(oldText).toContainText("上期统计备注");
  await page.getByRole("button", { name: "编辑", exact: true }).click();
  await page.getByRole("group", { name: "添加组件" }).getByRole("button", { name: "文字", exact: true }).click();
  const note = `销售按地区归属统计 ${Date.now()}`;
  const settings = page.getByRole("dialog", { name: "卡片设置" });
  await settings.getByPlaceholder("写给读者的说明，例如这张看板怎么看").fill(note);
  await settings.getByRole("button", { name: "关闭" }).click();
  await expect(settings).toHaveCount(0);
  await page.getByRole("button", { name: "保存", exact: true }).click();
  const manual = page.locator(surfaces).filter({ hasText: note });
  await expect(manual).toHaveCount(1);
  await expect(oldText).toContainText("上期统计备注");
  await expect(oldTable.getByRole("row", { name: /华南.*160/ })).toBeVisible();
  await page.reload();
  await expect(manual).toHaveCount(1);
  await page.getByRole("button", { name: "编辑", exact: true }).click();
  await page.getByRole("region").filter({ has: manual }).getByRole("button", { name: "卡片设置" }).click();
  await expect(settings.getByPlaceholder("写给读者的说明，例如这张看板怎么看")).toHaveValue(note);
  await settings.getByRole("button", { name: "关闭" }).click();
  await expect(settings).toHaveCount(0);
  await visitBoard(page, "生成的销售看板");
  await expect(page.getByRole("link", { name: "AI 生成" })).toBeVisible();
  await expect(page.locator(surfaces)).toHaveCount(2);
  const heading = page.locator(surfaces).getByRole("heading", { name: "销售分布" });
  await expect(heading).toBeVisible();
  expect(await heading.evaluate(el => {
    const text = document.createRange();
    text.selectNodeContents(el);
    return el.clientWidth > 40 && text.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1;
  })).toBe(true);
  await expect(page.locator(surfaces).locator("canvas")).toBeVisible();
  await page.getByRole("button", { name: "编辑", exact: true }).click();
  await page.getByRole("group", { name: "添加组件" }).getByRole("button", { name: "分隔线", exact: true }).click();
  const divider = page.locator(surfaces).getByRole("separator");
  await expect(divider).toBeVisible();
  expect(await divider.evaluate(el => el.clientWidth / el.closest("header")!.clientWidth)).toBeGreaterThan(0.8);
  await settings.getByRole("button", { name: "关闭" }).click();
  await page.getByRole("button", { name: "取消", exact: true }).click();
});

for (const change of ["definition-forbidden", "data-forbidden"] as const) {
  test(`a same-version permission change clears previously opened dashboard details (${change})`, async ({ page }) => {
    await setThemeAndLang(page);
    await fastLogin(page);
    await page.clock.install();
    const id = await visitBoard(page, "历史销售看板");
    const cardId = "e2e-old-sales-table";
    const boardPath = `/api/dashboards/${id}`;
    const dataPath = `${boardPath}/cards/${cardId}/data`;
    const card = page.getByRole("region", { name: "旧版地区明细" });
    const before = await (await page.request.get(boardPath)).json();
    await expect(card.getByRole("row", { name: /华南.*160/ })).toBeVisible();
    const open = change === "definition-forbidden" ? "放大查看" : "查看取数依据";
    await card.getByRole("button", { name: open }).click();
    const details = page.getByRole("dialog");
    await expect(details).toBeVisible();
    let readsAfterRevocation = 0;
    await page.route(url => url.pathname === dataPath, async route => {
      readsAfterRevocation += 1;
      await route.fulfill({ status: 403, json: { detail: "无权限" } });
    });
    const revoked = structuredClone(before);
    if (change === "definition-forbidden") {
      // Simulate the next application poll observing an ACL change without a content version change.
      const index = revoked.cards.findIndex((c: { id: string }) => c.id === cardId);
      revoked.cards[index] = { id: cardId, kind: "table", title: "旧版地区明细", access: "forbidden", x: 0, y: 0, width: 12, height: 7 };
    } else {
      // A completed refresh makes the client re-read the card; the data API now denies that request.
      revoked.refresh.last_refreshed_at = "2026-12-10T20:00:00Z";
    }
    await page.route(url => url.pathname === boardPath, route => route.fulfill({ json: revoked }));
    const poll = page.waitForResponse(res => new URL(res.url()).pathname === boardPath);
    await page.clock.fastForward(61_000);
    await poll;
    await expect(details).toHaveCount(0);
    await expect(card).not.toContainText("华南");
    await expect(card.locator("footer")).toHaveCount(0);
    await expect(card.getByRole("button", { name: "放大查看" })).toHaveCount(0);
    await expect(card.getByRole("button", { name: "查看取数依据" })).toHaveCount(0);
    if (change === "definition-forbidden") expect(readsAfterRevocation).toBe(0);
    else expect(readsAfterRevocation).toBeGreaterThan(0);
  });
}
