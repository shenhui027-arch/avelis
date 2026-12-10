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
  expect(board.cards).toHaveLength(1);
  expect(board.cards[0].presentation.components).toEqual(["chart", "ranking", "compare", "table"]);
  await page.getByRole("link", { name: "已固定，打开看板" }).click();
  const surface = page.locator(surfaces);
  await expect(surface).toHaveCount(1);
  await expect.poll(() => componentOrder(surface)).toEqual(order);
  await expect(surface.locator('[data-a2ui-component="DatasetChart"] canvas')).toBeVisible();
  await expect(surface.getByRole("button", { name: "饼图", exact: true })).toHaveAttribute("aria-pressed", "true");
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
    await expect(allowed.locator(surfaces)).not.toContainText("华北");
    await expect(allowed.getByRole("button", { name: "立即刷新" })).toHaveCount(0);
    expect((await allowed.request.post(`/api/dashboards/${id}/refresh`)).status()).toBe(403);
    await denied.goto(`/dashboards/${id}`);
    await expect(denied.getByRole("heading", { name: "地区销售验收", exact: true })).toBeVisible();
    await expect(denied.locator(surfaces)).toHaveCount(0);
    await expect(denied.getByRole("main")).not.toContainText("华南");
    expect(await (await denied.request.get(dataPath)).json()).toEqual({ card_id: cardId, status: "forbidden" });
    const refresh = page.waitForResponse(res => res.url().endsWith(`/dashboards/${id}/refresh`));
    await page.getByRole("button", { name: "立即刷新" }).click();
    expect((await refresh).status()).toBe(202);
    await expect.poll(async () => (await (await page.request.get(`/api/dashboards/${id}`)).json()).refresh)
      .toMatchObject({ status: "succeeded", cards: { [cardId]: { status: "ok", row_count: 3 } } });
    await allowed.reload();
    await expect.poll(() => componentOrder(allowed.locator(surfaces))).toEqual(order);
    await expect(allowed.locator(surfaces)).not.toContainText("华北");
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
    await page.getByRole("button", { name: "固定到看板", exact: true }).click();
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
    await expect.poll(() => componentOrder(surface)).toEqual(expected);
    await expect(surface.getByRole("row", { name: /华南.*160/ }).last()).toBeVisible();
  });
}

test("pre-A2UI data and text cards, manually added text, and generated dashboards use the same surface renderer", async ({ page }) => {
  await setThemeAndLang(page);
  await fastLogin(page);
  await visitBoard(page, "历史销售看板");
  const oldTable = page.locator('[data-a2ui-surface="dashboard-e2e-old-sales-table"]');
  await expect(oldTable.getByRole("row", { name: /华南.*160/ })).toBeVisible();
  const oldText = page.locator('[data-a2ui-surface="dashboard-e2e-old-sales-note"]');
  await expect(oldText).toContainText("上期统计备注");
  await page.getByRole("button", { name: "编辑", exact: true }).click();
  await page.getByRole("group", { name: "添加组件" }).getByRole("button", { name: "文字", exact: true }).click();
  const note = `销售按地区归属统计 ${Date.now()}`;
  await page.getByPlaceholder("写给读者的说明，例如这张看板怎么看").fill(note);
  await page.getByRole("button", { name: "保存", exact: true }).click();
  const manual = page.locator(surfaces).filter({ hasText: note });
  await expect(manual).toHaveCount(1);
  await expect(oldText).toContainText("上期统计备注");
  await expect(oldTable.getByRole("row", { name: /华南.*160/ })).toBeVisible();
  await page.reload();
  await expect(manual).toHaveCount(1);
  await visitBoard(page, "生成的销售看板");
  await expect(page.getByRole("link", { name: "AI 生成" })).toBeVisible();
  await expect(page.locator(surfaces)).toHaveCount(2);
  await expect(page.locator(surfaces).getByRole("heading", { name: "销售分布" })).toBeVisible();
  await expect(page.locator(surfaces).locator("canvas")).toBeVisible();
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
